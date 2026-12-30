"""Run on the second CloudLab node in the pinned Hydro checkout only."""
import csv
import hashlib
import json
import os
from pathlib import Path
import random
import signal
import subprocess
import sys
import time


ROOT = Path.cwd()
ADDRESS = "127.0.0.1"


def walk(lib, key, depth, seq):
    import zlib
    checksum = 0
    for _ in range(depth):
        key = lib.get(key)
        checksum = zlib.crc32(key.encode() + b"\x00", checksum)
    return seq, checksum


def probe(lib, key):
    return type(lib.anna_client).__name__, lib.get(key)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def call(mode, length, dest):
    import zlib
    from cloudburst.client.client import CloudburstConnection
    client = CloudburstConnection(ADDRESS, ADDRESS, local=True)
    square = client.register(lambda _, x: x*x, "square")
    if square(2).get() != 4:
        raise RuntimeError("Cloudburst registration or future failed")
    print("square verified", flush=True)
    ring = {f"list-{i}": f"list-{(i+1)%128}" for i in range(128)}
    for key, value in ring.items():
        client.put_object(key, value)
    check = client.register(probe, "check_client")
    expected = "AnnaTcpClient" if mode == "tcp" else "AnnaIpcClient"
    for key, value in ring.items():
        result = check(key).get()
        if result != (expected, value):
            raise RuntimeError((result, expected, key, value))
    print("client and ring verified", expected, flush=True)
    run = client.register(walk, "walk")
    calls, runs = [], []
    n = 32 if length == "smoke" else 1000
    seed = 77002
    rng = random.Random(seed)
    trace = [(rng.choice(list(ring)), rng.choice((1, 2, 4, 6, 8, 16))) for _ in range(n)]
    reference = [x for x in map(json.loads, Path("reference.jsonl").read_text().splitlines())
                 if x["case"] == "chain" and x["seed"] == seed]
    if not reference:
        raise ValueError("reference manifest missing")
    for width in (1, 4, 16, 32):
        output = []
        for start in range(0, n, width):
            batch = trace[start:start+width]
            futures = [run(key, depth, len(calls) + j) for j, (key, depth) in enumerate(batch)]
            for j, ((key, depth), future) in enumerate(zip(batch, futures, strict=True)):
                offset = int(key.split("-")[1])
                payload = b"".join(f"list-{(offset+k+1)%128}\0".encode() for k in range(depth))
                seq, crc = future.get()
                if (seq, crc) != (len(calls), zlib.crc32(payload)):
                    raise ValueError((width, start+j, key, depth, seq, crc))
                output.append(crc)
                calls.append(dict(path=mode, width=width, i=start+j, seq=seq, key=key, arg=depth, crc=crc))
        row = dict(path=mode, width=width, seed=seed, n=n, trace=digest(trace),
                   outputs=digest(output), snapshot=digest([ring, sorted(ring)]))
        if length == "verify":
            for ref in reference:
                if any(ref[field] != row[field] for field in ("n", "trace", "outputs", "snapshot")):
                    raise ValueError("J-KV chain evidence mismatch")
        runs.append(row)
        print(width, row, flush=True)
    if any(client.get_object(k) != v for k, v in ring.items()):
        raise ValueError("mutated final state")
    for name, rows in (("calls", calls), ("runs", runs)):
        with (dest / (name + ".csv")).open("x", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def listeners():
    # No public sockets, no interference with pre-existing services.
    lines = subprocess.check_output(["ss", "-H", "-lnt"], text=True)
    return {line.split()[3] for line in lines.splitlines()}


def launch(mode, length, dest):
    before = listeners()
    ports = [int(x.rsplit(":", 1)[1]) for x in before]
    if any(4000 <= p <= 7150 or p == 9000 for p in ports):
        raise RuntimeError("Anna/Cloudburst port range already in use")
    jobs = []
    dest.mkdir()

    def start(name, base, *cmd):
        with (dest / (name + ".log")).open("xb") as log:
            job = subprocess.Popen(cmd, cwd=base, stdout=log, stderr=subprocess.STDOUT)
            jobs.append((name, job))
        return job

    def check():
        for name, job in jobs:
            if job.poll() is not None:
                raise RuntimeError(f"{name} exited with {job.returncode}")

    try:
        for name in ("monitor", "route", "kvs"):
            start(name, "anna", "./build/target/kvs/anna-" + name)
            time.sleep(.4)
            check()
        if mode == "ipc":
            start("cache", "cache", "./build/target/cache/anna-cache")
        for service in ("scheduler", "executor"):
            conf = ("conf/executor-ipc.yml" if mode == "ipc" and service == "executor"
                    else "conf/cloudburst-local.yml")
            start(service, "cb", sys.executable, "-u", f"cloudburst/server/{service}/server.py", conf)
        time.sleep(3)
        check()
        addresses = sorted(listeners() - before)
        if not addresses or any(not x.startswith(ADDRESS + ":") for x in addresses):
            raise RuntimeError("unexpected listeners")
        (dest / "listeners.txt").write_text("\n".join(addresses) + "\n")
        client = start("client", ".", sys.executable, "-u", __file__, mode, length, str(dest))
        rc = client.wait(timeout=60 if length == "smoke" else 240)
        jobs.pop()
        if rc:
            raise RuntimeError(f"client exited with {rc}")
        check()
    finally:
        for name, job in reversed(jobs):
            if job.poll() is None:
                job.terminate()
                try:
                    job.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    job.kill()
                    job.wait()


def run(length, out):
    if os.environ.get("SERVER_TYPE") != "memory" or not (ROOT / "anna/build/target/kvs/anna-kvs").is_file():
        raise RuntimeError("use cloudburst_cloud.py on the configured CloudLab nodes")
    signal.signal(signal.SIGHUP, lambda *_: sys.exit(1))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    result = {}
    for mode in ("tcp", "ipc"):
        print("Starting", mode, flush=True)
        launch(mode, length, out / mode)
        with (out / mode / "runs.csv").open() as stream:
            result[mode] = list(csv.DictReader(stream))
    for pair in zip(*result.values(), strict=True):
        for field in ("width", "seed", "trace", "n", "outputs", "snapshot"):
            if pair[0][field] != pair[1][field]:
                raise ValueError("unmatched replay")
    report = dict(design=length, host_count=1, tcp_bind="127.0.0.1",
                  paths=["AnnaTcpClient", "AnnaIpcClient"], future_batch_widths=[1, 4, 16, 32],
                  requests_per_path=sum(int(r["n"]) for r in result["tcp"]),
                  checks=["square", "executor client class", "128 links via executor", "per-call CRC",
                          "unique request sequence", "same traces and results", "final 128 links via direct Anna client"],
                  matched_reference="checked-950b0cbb326b chain seed 77002" if length == "verify" else None)
    print(report, flush=True)
    (out / "verified.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    if sys.argv[1] == "launch":
        run(sys.argv[2], Path(sys.argv[3]))
    else:
        call(sys.argv[1], sys.argv[2], Path(sys.argv[3]))
