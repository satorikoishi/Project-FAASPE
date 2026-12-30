"""SSH orchestration for a private two-host Cloudburst correctness check."""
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


def launch(mode, prepared):
    client, store = [n.conn_addr() for n in read_nodes()]
    if client == store:
        raise ValueError("separate compute and storage nodes required")
    if prepared and not re.fullmatch(r"cloudburst-pair-[0-9a-f]{12}", prepared):
        raise ValueError("invalid checkout ID")
    tag = prepared or ("cloudburst-pair-" + uuid.uuid4().hex[:12])
    base = "projects/" + tag
    print(tag, mode, flush=True)
    hosts = [("client", client), ("store", store)]

    def deploy(item):
        role, host = item
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            for name in ("cloudburst_split_setup.sh", "cloudburst_split.py", "cloudburst_node.py"):
                tar.add(Path("revision") / name, arcname=name)
            if role == "client":
                tar.add("revision/evidence/checked-950b0cbb326b/arms.jsonl", arcname="reference.jsonl")
        cmd = (f"set -e; umask 077; mkdir -p projects; mkdir {base}; cd {base}; tar xzf -; "
               f"sed -i 's/\\r$//' cloudburst_split_setup.sh; bash cloudburst_split_setup.sh {role}")
        subprocess.run(ssh(host, cmd), input=buf.getvalue(), check=True)

    if not prepared:
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            list(pool.map(deploy, hosts))
    if mode == "build":
        return
    batch = mode + "-" + uuid.uuid4().hex[:8]
    out = Path("revision/runs") / tag / batch
    out.mkdir(parents=True)
    print(out, flush=True)
    body = Path("revision/cloudburst_remote.py").read_bytes()
    for role, host in hosts:
        cmd = (f"set -e; umask 077; cd {base}; mkdir output/{batch}; "
               f"cat > {batch}.py; sha256sum {batch}.py > output/{batch}/runner.sha256")
        subprocess.run(ssh(host, cmd), input=body, check=True)
    cmd = (f"cd {base} && umask 077 && export PYTHONPATH=$PWD/cb:$PWD/anna/client/python "
           "LD_LIBRARY_PATH=$PWD/pkg/usr/lib/x86_64-linux-gnu OPENBLAS_NUM_THREADS=1 "
           "OMP_NUM_THREADS=1 SERVER_TYPE=memory && exec taskset -c 26-31 nice -n 12 ")
    try:
        for path in ("tcp", "ipc"):
            args = f" -u {batch}.py {path} {mode} output/{batch}"
            with subprocess.Popen(ssh(store, cmd + "python3" + args + " store"),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
                try:
                    if proc.stdout.readline().strip() != b"ready":
                        raise RuntimeError("remote Anna failed")
                    subprocess.run(ssh(client, cmd + "venv/bin/python" + args + " client"), check=True)
                finally:
                    proc.stdin.close()
                    if proc.wait(timeout=20):
                        raise RuntimeError("Anna exited with an error")
    finally:
        for role, host in hosts:
            files = f"output/{batch} output/*.txt output/*.sha256 output/*.diff output/*.yml"
            data = subprocess.check_output(ssh(host, f"cd {base} && tar czf - {files}"))
            with tarfile.open(fileobj=io.BytesIO(data)) as tar:
                tar.extractall(out / role, filter="data")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", choices=["build", "smoke", "verify"], required=True)
    parser.add_argument("--prepared", help="Reuse a known private build ID on both nodes")
    options = parser.parse_args()
    launch(options.run, options.prepared)
