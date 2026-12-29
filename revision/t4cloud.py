"""Windows venv orchestration only. All builds, workloads, tests and analysis run on CloudLab."""
import argparse
import io
import json
import re
from concurrent.futures import ThreadPoolExecutor
import subprocess
from pathlib import Path
import tarfile
import uuid

from cloudlab import ssh, bundle, check

PY = "~/t01-env/bin/python"
HOSTS = json.loads(Path("revision/t4.json").read_text())["cpu_percent"]


def run(mode, compact, delta):
    from param_parser import read_nodes
    client, store = [n.conn_addr() for n in read_nodes()]
    if client == store:
        raise ValueError("two distinct nodes required")
    if (HOSTS["equal"] != [100,100] or HOSTS["slow-storage"][0] != 100
            or HOSTS["slow-compute"][1] != 100 or any(
                type(p) != int or p < 25 or p > 100 for pair in HOSTS.values() for p in pair)):
        raise ValueError("keep the reference at 100% and limit only the selected side")
    tag = "t4-"+uuid.uuid4().hex[:12]
    base = "projects/"+tag
    out = Path("revision/runs")/tag
    out.mkdir(parents=True)
    print(tag, mode, client, store, flush=True)
    archive = bundle()
    def deploy(pair):
        host, target = pair
        cmd = (f"set -e; umask 077; mkdir -p projects; mkdir {base}; cd {base}; "
               f"tar xzf -; sed -i 's/\\r$//' revision/setup.sh; bash revision/setup.sh {target} t4")
        subprocess.run(ssh(host, cmd), input=archive, check=True)

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(deploy, [(client, "cache_server"), (store, "jkv_server")]))
    def remote(cmd):
        subprocess.run(ssh(client, f"cd {base} && set -eo pipefail && "+cmd), check=True)
    try:
        if mode != "preflight":
            remote(f"{PY} -m pytest -q faaspe/tests/test_profiling_meta.py revision/test_*.py | tee output/tests.txt")
        for case in ("equal","slow-storage","slow-compute"):
            local, storage = HOSTS[case]
            if mode in ("contention","signal","gate") and case != "equal":
                continue
            command = f"cd {base} && T4_RUN=1 python3 -u revision/worker4.py {storage}"
            with subprocess.Popen(ssh(store, command), stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
                try:
                    if p.stdout.readline().strip() != b"ready":
                        raise RuntimeError("storage startup failed")
                    if mode == "preflight":
                        remote(f"cp revision/t4.json output/; {PY} -c 'import sys; sys.path.insert(0,\"revision\"); "
                               f"from worker4 import worker; ctx=worker({local},\"output/workers.txt\"); "
                               "ctx.__enter__(); ctx.__exit__(None,None,None)'")
                    else:
                        correction = "delta" if delta else "off"
                        remote(f"{PY} -u revision/study4.py {mode} {tag} {case} {local} {storage} {correction}")
                finally:
                    p.stdin.close()
                    if p.wait(timeout=35):
                        raise RuntimeError("storage worker or SSH failure")
        if mode != "preflight":
            remote(f"{PY} revision/report4.py output output/derived")
    finally:
        omit = "--exclude=output/raw" if compact else ""
        for host, name, files in [(client,"output",omit+" output"), (store,"storage","--ignore-failed-read storage.txt workers.txt server.log")]:
            with (out/(name+".tar.gz")).open("xb") as stream:
                subprocess.run(ssh(host, f"cd {base} && tar czf - {files}"), stdout=stream, check=True)
            with tarfile.open(out/(name+".tar.gz")) as data:
                data.extractall(out, filter="data")
    print(out)


def analyze(tag, events, compact):
    """Analyze a finished run without starting cache, worker or server processes."""
    from param_parser import read_nodes
    if not re.fullmatch("t4-[0-9a-f]{12}",tag):
        raise ValueError("invalid T4 id")
    client = read_nodes()[0].conn_addr()
    base = "projects/"+tag
    name = "analysis-"+uuid.uuid4().hex[:8]
    out = Path("revision/runs")/tag/name
    out.mkdir(parents=True)
    print(out,flush=True)
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive,mode="w:gz") as data:
        for source in ("report4.py","plot4.py"):
            data.add(Path("revision")/source,arcname=source)
    extra = "--events" if events else ""
    cmd = (f"set -eu; cd {base}; test -s output/arms.jsonl; mkdir {name}; tar xzf - -C {name}; "
           f"export PYTHONPATH=$PWD/{name}:$PWD/revision; {PY} {name}/report4.py output {name}/derived {extra}; "
           f"cd {name}; sha256sum *.py > analysis.sha256")
    subprocess.run(ssh(client,cmd),input=archive.getvalue(),check=True)
    with (out/"derived.tar.gz").open("xb") as f:
        omit = "--exclude=derived/events.csv.gz" if compact else ""
        subprocess.run(ssh(client,f"cd {base}/{name} && tar czf - {omit} derived analysis.sha256"),
                       stdout=f,check=True)
    with tarfile.open(out/"derived.tar.gz") as data:
        data.extractall(out,filter="data")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    task = parser.add_mutually_exclusive_group()
    task.add_argument("--run", choices=["preflight", "pilot", "smoke", "contention", "heterogeneous", "full", "feedback", "signal", "gate"])
    task.add_argument("--analyze",metavar="T4_ID")
    parser.add_argument("--events",action="store_true",help="With --analyze export events.csv.gz on node 0")
    parser.add_argument("--keep-raw-remote", action="store_true")
    parser.add_argument("--delta", action="store_true", help="Add calibrated variants to heterogeneity comparisons")
    args = parser.parse_args()
    check()
    if args.events and not args.analyze:
        parser.error("--events requires --analyze")
    if args.analyze:
        analyze(args.analyze,args.events,args.keep_raw_remote)
    if args.run:
        if args.delta and args.run not in ("heterogeneous","full","smoke"):
            parser.error("--delta requires heterogeneous, full or smoke")
        run(args.run, args.keep_raw_remote, args.delta or args.run == "feedback")
