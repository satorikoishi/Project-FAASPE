"""Send a private Cloudburst checkout recipe to node 1, collect its verification logs."""
import argparse
import io
from pathlib import Path
import subprocess
import tarfile
import uuid

from cloudlab import ssh
from param_parser import read_nodes


def main(mode):
    node = read_nodes()[1].conn_addr()
    tag = "cloudburst-" + uuid.uuid4().hex[:12]
    remote = "projects/" + tag
    out = Path("revision/runs") / tag
    out.mkdir(parents=True)
    print(tag, mode, flush=True)
    bundle = io.BytesIO()
    with tarfile.open(fileobj=bundle, mode="w:gz") as tar:
        for name in ("cloudburst_cloud.py", "cloudburst_setup.sh", "cloudburst_node.py"):
            tar.add(Path("revision") / name, arcname=name)
        tar.add("revision/evidence/checked-950b0cbb326b/arms.jsonl", arcname="reference.jsonl")
    command = (f"set -e; umask 077; mkdir -p projects; mkdir {remote}; cd {remote}; "
               "tar xzf -; sed -i 's/\\r$//' cloudburst_setup.sh; "
               f"bash cloudburst_setup.sh {mode}")
    task = subprocess.run(ssh(node, command), input=bundle.getvalue())
    data = subprocess.check_output(ssh(node, f"cd {remote} && tar czf - output"))
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(out, filter="data")
    print(out, flush=True)
    task.check_returncode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", choices=["smoke", "verify"], required=True)
    main(parser.parse_args().run)
