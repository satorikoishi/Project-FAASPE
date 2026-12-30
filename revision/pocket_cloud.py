"""Orchestrate the Pocket DRAM experiment over SSH. Invoke from the project root."""
import argparse
import concurrent.futures
import io
from pathlib import Path
import re
import subprocess
import tarfile
import uuid

from cloudlab import ssh
from param_parser import read_nodes


def launch(mode, reuse):
    client, store = [node.conn_addr() for node in read_nodes()]
    if client == store:
        raise ValueError("requires separate nodes")
    if reuse and not re.fullmatch("pocket-[a-z0-9]{6,16}", reuse):
        raise ValueError("invalid build directory")
    tag = "pocket-" + uuid.uuid4().hex[:12]
    print(tag, mode, flush=True)
    run = Path("revision/runs") / tag
    run.mkdir(parents=True)
    base = "projects/" + tag
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for p in sorted(Path("revision/pocket").iterdir()):
            if p.is_file() and p.suffix in (".sh", ".cc", ".py"):
                tar.add(p, arcname=p.name)
        tar.add("revision/pocket_cloud.py", arcname="pocket_cloud.py")
        tar.add("faaspe/functions/k-hop/facebook_combined.txt", arcname="facebook.txt")
    def deploy(pair):
        role, node = pair
        cmd = (f"set -eu; umask 077; mkdir -p projects; mkdir {base}; cd {base}; "
               f"tar xzf -; mkdir output; sed -i 's/\\r$//' build.sh; "
               f"bash build.sh {role} {reuse or 'new'}")
        subprocess.run(ssh(node, cmd), input=buf.getvalue(), check=True)
    nodes = [("client", client), ("store", store)]
    def fetch(pair):
        role, node = pair
        data = subprocess.check_output(ssh(node, f"cd {base} && tar czf - output"))
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            tar.extractall(run/role, filter="data")
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        try:
            list(pool.map(deploy, nodes))
            with subprocess.Popen(ssh(store, f"cd {base} && python3 -u store.py"),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE) as server:
                try:
                    if server.stdout.readline().strip() != b"ready":
                        raise RuntimeError("storage initialization failed")
                    cmd = (f"set -eo pipefail; cd {base}; ulimit -c 0; "
                           f"timeout 500 ~/t01-env/bin/python -u study.py {mode} "
                           "| tee output/client.log | grep -v '^connected to '")
                    subprocess.run(ssh(client, cmd), check=True)
                finally:
                    server.stdin.close()
                    if server.wait(timeout=18):
                        raise RuntimeError("storage session failed")
        finally:
            list(pool.map(fetch, nodes))
    print(run)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", choices=("smoke","full"), required=True)
    parser.add_argument("--reuse", help="Optional previous build on both hosts")
    args = parser.parse_args()
    launch(args.run, args.reuse)
