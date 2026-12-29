"""Local static check or SSH orchestration only. No local build or workload."""
import argparse
import ast
import concurrent.futures
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import uuid
import zlib

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "faaspe/scripts"))


def check():
    for path in [*Path("revision").glob("*.py"), Path("faaspe/lib/profiler.py")]:
        ast.parse(path.read_text("utf8"), str(path))
    json.loads(Path("revision/paper.json").read_text())
    print("Static syntax and configuration OK")
    paper = ROOT.parent / "Paper-prototype/FaaSPE"
    for name in ("figures/ev_real_app.pdf", "paper.pdf"):
        path = ROOT / "docs" / name if (ROOT / "docs" / name).exists() else paper / name
        if not path.exists():
            continue
        pdf = path.read_bytes()
        for start in re.finditer(rb"\bstream\r?\n", pdf):
            try:
                content = zlib.decompress(pdf[start.end():])
            except zlib.error:
                continue
            labels = re.findall(rb"1 0 -0 1 ([\d.]+) ([\d.]+) cm\s+BT /F1 12 Tf\s+0 0 Td\s+\[ \((\d+)\) \] TJ", content)
            if b"File-replicator" in content or len([x for x in labels if x[1] == b"237.973"]) == 4:
                print(name, hashlib.sha256(pdf).hexdigest(), [x for x in labels if x[1] == b"237.973"])


def sources():
    for pattern in ("jkv/src/**/*", "jkv/CMakeLists.txt", "jkv/config/config.example",
                    "jkv/proto/jkv.proto", "faaspe/lib/*.py", "faaspe/lib/*.json",
                    "faaspe/tests/test_profiling_meta.py", "faaspe/functions/placement-trace/*.*",
                    "faaspe/functions/k-hop/*.csv", "faaspe/functions/k-hop/facebook_combined.txt",
                    "faaspe/functions/dynamic-storage-load/dynamic_storage_load_trace.csv",
                    "revision/*.py", "revision/paper.json", "revision/t4.json", "revision/*.sh",
                    "faaspe/results/*-remote/*.csv", "faaspe/results/revision/*/*oracle_metrics.csv"):
        for path in sorted(Path(".").glob(pattern)):
            if path.is_file() and path.suffix in (".cpp", ".h", ".hpp", ".txt", ".json", ".csv", ".example", ".py", ".sh", ".proto"):
                yield path


def bundle():
    paths = list(sources())
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as tar:
        for path in paths:
            tar.add(path, arcname=path.as_posix())
        git = lambda *args: subprocess.check_output(["git", *args])
        metadata = {"commit": git("rev-parse", "HEAD").decode().strip(),
                    "status": git("status", "--short").decode(),
                    "sha256": {p.as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}}
        for name, raw in [("source.json", json.dumps(metadata, indent=2).encode()),
                          ("tracked.diff", git("diff", "HEAD", "--", "jkv/src", "faaspe/lib", "revision", "faaspe/tests/test_profiling_meta.py"))]:
            info = tarfile.TarInfo(name)
            info.size = len(raw)
            tar.addfile(info, io.BytesIO(raw))
    return data.getvalue()


def ssh(node, cmd):
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
            "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=6", node, cmd]


def launch(args):
    from param_parser import read_nodes
    client, store = [node.conn_addr() for node in read_nodes()]
    if client == store:
        raise ValueError("two distinct CloudLab nodes required")
    study = args.run.startswith("t23-")
    checked = args.run.startswith("checked-")
    tag = ("checked-" if checked else "t23-" if study else "t01-") + uuid.uuid4().hex[:12]
    remote = "projects/" + tag
    out = Path("revision/runs") / tag
    out.mkdir(parents=True)
    print(tag, client, store, flush=True)
    archive = bundle()

    def deploy(item):
        host, role = item
        cmd = (f"set -e; umask 077; mkdir -p projects; mkdir {remote}; cd {remote}; "
               f"tar xzf -; sed -i 's/\\r$//' revision/setup.sh; bash revision/setup.sh {role} "
               + ("t23" if args.run=="checked-lean" and role=="jkv_server"
                  else "checked" if checked else "t23" if study else ""))
        subprocess.run(ssh(host, cmd), input=archive, check=True)

    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        list(pool.map(deploy, [(client, "cache_server"), (store, "jkv_server")]))
    # Keep the isolated server tied to this SSH connection, never pkill other runs.
    server = (f"cd {remote}/jkv && "
              'python3 -u ../revision/server.py')
    with subprocess.Popen(ssh(store, server), stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            if proc.stdout.readline().strip() != b"ready":
                raise RuntimeError("storage failed to start")
            cmd = (f"cd {remote} && set -o pipefail && ~/t01-env/bin/python -m pytest -q "
                   "faaspe/tests/test_profiling_meta.py revision/test_t01.py | tee output/tests.txt && "
                   "~/t01-env/bin/python revision/historical.py output/history && "
                   f"~/t01-env/bin/python -u revision/run.py {args.run} {tag} && "
                   "~/t01-env/bin/python revision/verify.py output | tee output/verified.txt")
            if study:
                py = "~/t01-env/bin/python"
                cmd = (f"cd {remote} && set -o pipefail && {py} -m pytest -q "
                       "faaspe/tests/test_profiling_meta.py revision/test_t01.py revision/test_t23.py "
                       "revision/test_metrics23.py revision/test_refined.py "
                       f"| tee output/tests.txt && {py} -u revision/study.py {args.run[4:]} {tag} "
                       f"&& {py} revision/analysis23.py output output/derived")
            if checked:
                py = "~/t01-env/bin/python"
                cmd = (f"cd {remote} && set -eo pipefail && {py} -m pytest -q "
                       "faaspe/tests/test_profiling_meta.py revision/test_*.py | tee output/tests.txt && "
                       f"{py} -u revision/checked.py {args.run[8:]} {tag} && "
                       f"{py} revision/checked_report.py output output/derived")
            subprocess.run(ssh(client, cmd), check=True)
        finally:
            proc.stdin.close()
            status = proc.wait(timeout=30)
            files = "output"
            if (checked or study) and args.keep_raw_remote:
                files = "--exclude=output/raw --exclude=output/derived/requests.csv.gz output"
            with (out / "output.tar.gz").open("xb") as f:
                subprocess.run(ssh(client, f"cd {remote} && tar czf - {files}"), stdout=f, check=True)
            with tarfile.open(out / "output.tar.gz") as tar:
                tar.extractall(out, filter="data")
            with (out / "storage.txt").open("xb") as f:
                subprocess.run(ssh(store, f"cat {remote}/storage.txt"), stdout=f, check=True)
            if status:
                raise RuntimeError(f"Storage SSH exited {status}. Check {remote}/server.log and port 54101")
    print(out)


def reanalyze(tag, compact):
    """Upload only analysis and tests. Never restart the cluster or change a raw log."""
    from param_parser import read_nodes
    if not re.fullmatch(r"(?:t23|checked)-[0-9a-f]{12}", tag):
        raise ValueError("expected a CloudLab study id")
    checked = tag.startswith("checked-")
    client = read_nodes()[0].conn_addr()
    remote = "projects/" + tag
    dest = "analysis-" + uuid.uuid4().hex[:8]
    out = Path("revision/runs") / tag / dest
    out.mkdir(parents=True)
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as tar:
        modules = (("checked.py","checked_report.py","test_checked.py") if checked else
                   ("analysis23.py", "metrics23.py", "plot23.py", "plot_refined.py",
                    "refined.py", "test_metrics23.py"))
        for name in modules:
            tar.add(Path("revision") / name, arcname=name)
    py = "~/t01-env/bin/python"
    verify = ("test -s output/arms.jsonl; (cd output && sha256sum --quiet -c derived/raw.sha256)"
              if checked else "test -s output/arms.csv")
    test,report = (("test_checked.py","checked_report.py") if checked else
                   ("test_metrics23.py","analysis23.py"))
    cmd = (f"set -eo pipefail; cd {remote}; {verify}; mkdir {dest}; "
           f"tar xzf - -C {dest}; export PYTHONPATH=$PWD/{dest}:$PWD/revision; "
           f"{py} -m pytest -q faaspe/tests/test_profiling_meta.py revision/test_t01.py "
           f"revision/test_t23.py {dest}/{test} | tee {dest}/tests.txt; "
           f"{py} {dest}/{report} output {dest}/derived; "
           f"cd {dest}; sha256sum *.py > analysis.sha256")
    print(tag, dest, flush=True)
    subprocess.run(ssh(client, cmd), input=data.getvalue(), check=True)
    exclude = "--exclude=derived/requests.csv.gz" if compact else ""
    with (out / "derived.tar.gz").open("xb") as f:
        subprocess.run(ssh(client, f"cd {remote}/{dest} && tar czf - {exclude} derived tests.txt analysis.sha256"),
                       stdout=f, check=True)
    with tarfile.open(out / "derived.tar.gz") as tar:
        tar.extractall(out, filter="data")
    print(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep-raw-remote", action="store_true",
                        help="For large T23 batches retrieve summaries, retaining raw logs on node 0")
    task = parser.add_mutually_exclusive_group()
    task.add_argument("--run", choices=["smoke", "full", "audit", "t23-smoke", "t23-matrix", "t23-full",
                                        "t23-profiler", "t23-holdout", "t23-confirm", "t23-cache",
                                        "checked-smoke", "checked-main", "checked-long", "checked-lean","checked-learn"])
    task.add_argument("--analyze", metavar="STUDY_ID")
    args = parser.parse_args()
    check()
    if args.run:
        launch(args)
    if args.analyze:
        reanalyze(args.analyze, args.keep_raw_remote)
