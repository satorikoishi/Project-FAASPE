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


def run(mode):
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
                cmd = (f"cd {remote} && set -eo pipefail && "
                       f"{py} -m pytest -q revision/test_offload.py revision/test_t4.py "
                       f"| tee output/tests.txt && {py} -u revision/offload_study.py {tag} {mode}")
                subprocess.run(ssh(client,cmd),check=True)
            finally:
                server.stdin.close()
                if server.wait(timeout=20):
                    raise RuntimeError("J-KV or SSH exited with error")
    finally:
        with (local/"output.tar.gz").open("xb") as stream:
            subprocess.run(ssh(client,f"cd {remote} && tar czf - output"),stdout=stream,check=True)
        with tarfile.open(local/"output.tar.gz") as data:
            data.extractall(local,filter="data")
    print(local,flush=True)


def verify(tag):
    if not re.fullmatch("offload-[a-f0-9]{12}",tag):
        raise ValueError("invalid run")
    client = read_nodes()[0].conn_addr()
    name = "audit-"+uuid.uuid4().hex[:8]
    folder = Path("revision/runs")/tag/name
    folder.mkdir(parents=True)
    cmd = (f"set -eu; cd projects/{tag}; mkdir {name}; cat > {name}/validate.py; "
           f"PYTHONPATH=$PWD/revision ~/t01-env/bin/python {name}/validate.py {name}/results; "
           f"cd {name}; sha256sum validate.py > results/analysis.sha256")
    subprocess.run(ssh(client,cmd),input=Path("revision/offload_verify.py").read_bytes(),check=True)
    with (folder/"audit.tar.gz").open("xb") as f:
        subprocess.run(ssh(client,f"cd projects/{tag}/{name} && tar czf - results"),stdout=f,check=True)
    with tarfile.open(folder/"audit.tar.gz") as tar:
        tar.extractall(folder,filter="data")
    print(folder,flush=True)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    task = parser.add_mutually_exclusive_group(required=True)
    task.add_argument("--run",choices=("smoke","matrix"))
    task.add_argument("--verify",metavar="RUN_ID")
    args = parser.parse_args()
    if args.run:
        run(args.run)
    else:
        verify(args.verify)
