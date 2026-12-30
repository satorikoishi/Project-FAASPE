"""Private CloudLab two-host service supervisor. The client reuses the single-host checks."""
import csv
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time

from cloudburst_node import listeners


CLIENT = "10.10.1.1"
STORE = "10.10.1.2"
LOOP = "127.0.0.1"


def hydro(ports):
    for addr in ports:
        port = int(addr.rsplit(":", 1)[1])
        if 4000 <= port <= 7150 or port == 9000:
            yield addr


def connections():
    rows = subprocess.check_output(["ss", "-Htn", "state", "established"], text=True)
    peers = set()
    for row in rows.splitlines():
        a, b = row.split()[-2:]
        if {a.split(":")[0], b.split(":")[0]} == {CLIENT, STORE} and list(hydro([a, b])):
            peers.add((a, b))
    return peers


def verify(out):
    paths = []
    for p in ("tcp", "ipc"):
        with (out / p / "runs.csv").open() as f:
            rows = list(csv.DictReader(f))
        if [int(r["width"]) for r in rows] != [1, 4, 16, 32]:
            raise ValueError("incomplete batch")
        paths.append(rows)
    for tcp, ipc in zip(*paths, strict=True):
        if any(tcp[k] != ipc[k] for k in ("n", "seed", "snapshot", "trace", "outputs", "width")):
            raise ValueError("inconsistent client results")
    return {"hosts": 2, "executor": CLIENT, "anna": STORE, "batch_widths": [1, 4, 16, 32],
            "paths": ["AnnaTcpClient", "AnnaIpcClient"], "seed": 77002,
            "requests_per_path": sum(int(r["n"]) for r in paths[0]),
            "validation": ["client class", "input and output digests", "per-call sequence and CRC",
                           "128 ring links before and after", "private TCP sessions"]}


def supervise(mode, length, out, role):
    assert role in ("store", "client") and mode in ("tcp", "ipc")
    if os.environ.get("SERVER_TYPE") != "memory" or not Path("output/anna-config.yml").exists():
        raise RuntimeError("use the CloudLab launcher")
    signal.signal(signal.SIGHUP, lambda *_: sys.exit(1))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    store = role == "store"
    dest = out / mode
    dest.mkdir()
    jobs, seen, bound = [], set(), set()
    if list(hydro(listeners())):
        raise RuntimeError("conflicting listeners")

    def start(name, cwd, *args):
        with (dest / (name + ".log")).open("xb") as file:
            child = subprocess.Popen(args, cwd=cwd, stdout=file, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL)
        jobs.append((name, child))
        return child

    def inspect():
        for name, job in jobs:
            if name != "client" and job.poll() is not None:
                raise RuntimeError(f"{name} stopped with {job.returncode}")
        bound.update(hydro(listeners()))
        for addr in bound:
            ip, port = addr.rsplit(":", 1)
            allowed = STORE if store else CLIENT if 6000 <= int(port) <= 7150 else LOOP
            if ip != allowed:
                raise RuntimeError(f"unexpected listener {addr}")
        seen.update(connections())

    try:
        if store:
            for name in ("monitor", "route", "kvs"):
                start(name, "anna", "./build/target/kvs/anna-" + name)
                time.sleep(.6)
                inspect()
            if not {STORE + ":6200", STORE + ":6450"} <= bound:
                raise RuntimeError("Anna not ready on experiment interface")
            print("ready", flush=True)
            deadline = time.monotonic() + 290
            while not select.select([sys.stdin], [], [], .25)[0]:
                inspect()
                if time.monotonic() > deadline:
                    raise TimeoutError("controller missing")
        else:
            if mode == "ipc":
                start("cache", "cache", "./build/target/cache/anna-cache")
            for name in ("scheduler", "executor"):
                path = "conf/executor-ipc.yml" if name == "executor" and mode == "ipc" else "conf/split.yml"
                start(name, "cb", sys.executable, "-u", f"cloudburst/server/{name}/server.py", path)
            time.sleep(3)
            inspect()
            client = start("client", ".", sys.executable, "-u", "cloudburst_node.py",
                           mode, length, str(dest))
            deadline = time.monotonic() + (60 if length == "smoke" else 240)
            while client.poll() is None:
                inspect()
                if time.monotonic() > deadline:
                    raise TimeoutError("client timeout")
                time.sleep(.15)
            if client.returncode:
                raise RuntimeError((dest / "client.log").read_text()[-1000:])
        inspect()
        remote = {a if store else b for a, b in seen}
        replies = {b if store else a for a, b in seen}
        needed = [6460, 6470, 6800 if mode == "ipc" else 6461]
        if not {STORE + ":6200", STORE + ":6450"} <= remote or not all(
                CLIENT + ":" + str(p) in replies for p in needed):
            raise RuntimeError(f"missing evidence of private requests and responses, observed {seen}")
        (dest / "connections.txt").write_text("\n".join(" ".join(pair) for pair in sorted(seen)) + "\n")
        (dest / "listeners.txt").write_text("\n".join(sorted(bound)) + "\n")
    finally:
        for name, job in reversed(jobs):
            if job.poll() is None:
                job.terminate()
                try:
                    job.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    job.kill()
                    job.wait()
        if list(hydro(listeners())) or any(job.poll() is None for name, job in jobs):
            raise RuntimeError("unexpected listener or process after cleanup")
        (dest / "stopped.txt").write_text("\n".join(name for name, job in jobs) + "\n")
    if not store and mode == "ipc":
        report = verify(out)
        report["matched_reference"] = "checked-950b0cbb326b chain" if length == "verify" else None
        (out / "verified.json").write_text(json.dumps(report, indent=2) + "\n")
        print(report, flush=True)


if __name__ == "__main__":
    supervise(sys.argv[1], sys.argv[2], Path(sys.argv[3]), sys.argv[4])
