"""Venv launcher. Package extraction, tests, timing and summaries run on CloudLab."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import secrets
import subprocess
import tarfile
import uuid

from cloudlab import ssh
from param_parser import read_nodes


def launch(mode):
    client, storage = [node.conn_addr() for node in read_nodes()]
    if client == storage:
        raise ValueError("two nodes required")
    tag = "redis-" + uuid.uuid4().hex[:12]
    print(tag, mode, flush=True)
    folder = Path("revision/runs") / tag
    folder.mkdir(parents=True)
    base = "projects/" + tag
    bundle = io.BytesIO()
    with tarfile.open(fileobj=bundle, mode="w:gz") as archive:
        for name in ("redis_cloud.py", "redis_study.py", "test_redis.py"):
            archive.add(Path("revision")/name, arcname=name)
        if mode=="mixed":
            for name in ("ast_analyzer.py","arbiter.py","profiler.py"):
                archive.add(Path("faaspe/lib")/name,arcname=name)
            for name in ("redis_mixed.py","test_redis_mixed.py"):
                archive.add(Path("revision")/name,arcname=name)
    for role, node in (("store",storage),("client",client)):
        ip = "10.10.1.2" if role=="store" else "10.10.1.1"
        cmd = (f"set -e; umask 077; hostname -I | grep -qw {ip}; mkdir -p projects; "
               f"mkdir {base}; cd {base}; tar xzf -; mkdir output; "
               "sha256sum *.py > output/source.sha256; (uname -sr; lscpu) > output/host.txt; ")
        if role=="store":
            cmd += ("apt-get download redis-server redis-tools libjemalloc2 liblua5.1-0 liblzf1 lua-bitop lua-cjson; "
                    "sha256sum *.deb > output/packages.sha256; "
                    "for f in *.deb; do dpkg-deb -x \"$f\" root; done")
        else:
            cmd += "set -o pipefail; ~/t01-env/bin/python -m pytest -q test_redis*.py | tee output/tests.txt"
        subprocess.run(ssh(node,cmd),input=bundle.getvalue(),check=True)
    token = (secrets.token_hex(24)+"\n").encode()
    with subprocess.Popen(ssh(storage,f"cd {base} && python3 -u redis_study.py serve"),
                          stdin=subprocess.PIPE,stdout=subprocess.PIPE) as server:
        try:
            server.stdin.write(token)
            server.stdin.flush()
            if server.stdout.readline().strip()!=b"ready":
                raise RuntimeError("Redis failed to start")
            cmd = f"cd {base} && ~/t01-env/bin/python -u redis_study.py {mode}"
            subprocess.run(ssh(client,cmd),input=token,check=True)
        finally:
            server.stdin.close()
            if server.wait(timeout=20):
                raise RuntimeError("storage process failed")
    for name,node in (("client",client),("store",storage)):
        result = subprocess.check_output(ssh(node,f"cd {base} && tar czf - output"))
        with tarfile.open(fileobj=io.BytesIO(result)) as ar:
            ar.extractall(folder/name,filter="data")
    print(folder)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run",choices=("smoke","full","mixed"),required=True)
    launch(parser.parse_args().run)
