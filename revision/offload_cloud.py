"""Only SSH and archival on the workstation. Use the repository virtualenv."""
import argparse
import re
import subprocess
import tarfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from cloudlab import bundle, ssh
from param_parser import read_nodes


def run_id(tag):
    if not re.fullmatch("offload-[a-f0-9]{12}",tag):
        raise argparse.ArgumentTypeError("invalid offload run ID")
    return tag


def download(client,tag,local,compact,require_complete=False):
    # Each recovery writes to a fresh directory, even after an interrupted SSH transfer.
    check = "test -s output/verified.json && " if require_complete else ""
    omit = "--exclude=output/raw " if compact else ""
    cmd = f"cd projects/{run_id(tag)} && {check}tar czf - {omit}output"
    with (local/"output.tar.gz").open("xb") as stream:
        subprocess.run(ssh(client,cmd),stdout=stream,check=True)
    with tarfile.open(local/"output.tar.gz") as data:
        data.extractall(local,filter="data")
    print(local,flush=True)


def run(mode,compact,resume=None):
    client,store = [n.conn_addr() for n in read_nodes()]
    if client==store:
        raise ValueError("two distinct nodes required")
    tag = "offload-"+uuid.uuid4().hex[:12]
    remote = "projects/"+tag
    local = Path("revision/runs")/tag
    local.mkdir(parents=True)
    print(tag,mode,flush=True)
    archive = bundle()
    def deploy(pair):
        host,role = pair
        command = (f"set -eu; umask 077; mkdir -p projects; mkdir {remote}; cd {remote}; "
                   f"tar xzf -; sed -i 's/\\r$//' revision/setup.sh; bash revision/setup.sh {role} offload")
        subprocess.run(ssh(host,command),input=archive,check=True)
    with ThreadPoolExecutor(2) as workers:
        list(workers.map(deploy,[(client,"cache_server"),(store,"jkv_server")]))
    py = "~/t01-env/bin/python"
    startup = f"cd {remote}/jkv && python3 -u ../revision/server.py"
    try:
        with subprocess.Popen(ssh(store,startup),stdin=subprocess.PIPE,stdout=subprocess.PIPE) as server:
            try:
                if server.stdout.readline()!=b"ready\n":
                    raise RuntimeError("J-KV startup")
                mixed = mode.startswith("mixed-")
                tests = ("faaspe/tests/test_profiling_meta.py revision/test_*.py" if mixed
                         else "revision/test_offload.py revision/test_t4.py")
                study = "mixed_study.py" if mixed else "offload_study.py"
                cmd = (f"cd {remote} && set -eo pipefail && "
                       f"{py} -m pytest -q {tests} | tee output/tests.txt && "
                       f"{py} -u revision/{study} {tag} {mode}"
                       + (" "+run_id(resume) if resume else ""))
                subprocess.run(ssh(client,cmd),check=True)
            finally:
                server.stdin.close()
                if server.wait(timeout=20):
                    raise RuntimeError("J-KV or SSH exited with error")
    finally:
        download(client,tag,local,compact)


def verify(tag,mixed=False):
    run_id(tag)
    client = read_nodes()[0].conn_addr()
    name = "audit-"+uuid.uuid4().hex[:8]
    folder = Path("revision/runs")/tag/name
    folder.mkdir(parents=True)
    cmd = (f"set -eu; cd projects/{tag}; mkdir {name}; cat > {name}/validate.py; "
           f"PYTHONPATH=$PWD/revision ~/t01-env/bin/python {name}/validate.py {name}/results; "
           f"cd {name}; sha256sum validate.py > results/analysis.sha256")
    checker = "mixed_report.py" if mixed else "offload_verify.py"
    subprocess.run(ssh(client,cmd),input=(Path("revision")/checker).read_bytes(),check=True)
    with (folder/"audit.tar.gz").open("xb") as f:
        subprocess.run(ssh(client,f"cd projects/{tag}/{name} && tar czf - results"),stdout=f,check=True)
    with tarfile.open(folder/"audit.tar.gz") as tar:
        tar.extractall(folder,filter="data")
    print(folder,flush=True)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    task = parser.add_mutually_exclusive_group(required=True)
    task.add_argument("--run",choices=("smoke","matrix","mixed-smoke","mixed-main",
                                      "mixed-holdout","mixed-confirm","mixed-thresholds"))
    task.add_argument("--verify",metavar="RUN_ID",type=run_id)
    task.add_argument("--verify-mixed",metavar="RUN_ID",type=run_id)
    task.add_argument("--resume-mixed",metavar="RUN_ID",type=run_id,
                      help="Reuse complete paired rounds in a fresh mixed run")
    task.add_argument("--collect",metavar="RUN_ID",type=run_id,
                      help="Retrieve a completed run again without restarting services")
    parser.add_argument("--keep-raw-remote",action="store_true",
                        help="Omit per-call logs from --run or --collect downloads")
    args = parser.parse_args()
    if args.run:
        run(args.run,args.keep_raw_remote)
    elif args.resume_mixed:
        run("mixed-resume",args.keep_raw_remote,args.resume_mixed)
    elif args.collect:
        folder = Path("revision/runs")/args.collect/("collect-"+uuid.uuid4().hex[:8])
        folder.mkdir(parents=True)
        download(read_nodes()[0].conn_addr(),args.collect,folder,args.keep_raw_remote,True)
    elif args.keep_raw_remote:
        parser.error("--verify always processes raw logs on CloudLab")
    else:
        verify(args.verify or args.verify_mixed, bool(args.verify_mixed))
