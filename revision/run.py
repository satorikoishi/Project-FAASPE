"""CloudLab node 0 only. Closed loop, fresh cache and private in-memory namespace per arm."""
import base64
from collections import defaultdict
from contextlib import contextmanager
import csv
import hashlib
import json
from multiprocessing import Pipe, Process
import os
from pathlib import Path
import random
import subprocess
import sys
import time

import numpy as np
from observe import (FORCED, ROOT, ObservedProfiler, RevalidatedProfiler, ReplayClient, invoke)
from arbiter import Arbiter, PlacementLatencyModel
from invocation_log import InvocationLogger
from storage_heartbeat import StorageHeartbeatMonitor

FUNCTIONS = ROOT / "faaspe/functions"
TRACE = FUNCTIONS / "placement-trace"
sys.path.insert(0, str(TRACE))
from handler import load_depth_trace

OUT = ROOT / "output"
CONFIG = json.loads((ROOT / "revision/paper.json").read_text())
MODEL = json.loads((ROOT / "faaspe/lib/placement_latency_model.json").read_text())


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def workload(case, cfg):
    if case.startswith("khop"):
        path = FUNCTIONS / "k-hop"
        graph = defaultdict(list)
        for edge in (path / "facebook_combined.txt").read_text().splitlines():
            a, b = edge.split()
            graph[a].append(b)
        suffix = "_stable" if case == "khop-stable" else ""
        with (path / f"khop_trace{suffix}.csv").open() as f:
            trace = [("graph-" + r["key"], 1 if case == "khop1" else int(r["k"]))
                     for r in csv.DictReader(f)]
        # K=2 visits only vertices present as sources, as in KHop.k_hop.
        # Materialize that projection on both sides. Keep unmodified K=1 data.
        snapshot = {"graph-" + k: " ".join(v if case == "khop1" else
                                           [x for x in v if x in graph]) for k, v in graph.items()}
        return "k-hop", trace, snapshot
    if case == "copy":
        data = random.Random(cfg["seed"]).randbytes(1024**2)
        return "file-replicator", [("source", 1)], {"source": base64.b64encode(data).decode()}
    if case == "dynamic":
        rows = load_depth_trace(TRACE / "depth_size_trace.csv")
    elif case == "boundary":
        rows = [dict(size=cfg["trigger_bytes"] + i, depth=1) for i in (-1, 0, 1)]
    else:
        rows = [dict(size=cfg["object_bytes"], depth=cfg["static_depth"])]
    trace = [(f"value-{r['size']}", r["depth"]) for r in rows]
    return "placement-trace", trace, {k: "a" * int(k.split("-")[1]) for k, _ in trace}


def policy(cfg, variant):
    cls = RevalidatedProfiler if variant == "revalidated" else ObservedProfiler
    return cls(violation_factor=cfg["gamma"], violation_slack_us=cfg["delta_us"],
               violation_window=cfg["window"], violation_limit=cfg["limit"],
               explore_samples=cfg["samples_per_side"], recheck_interval=cfg["recheck"],
               explore_on_unknown=True)


@contextmanager
def session(run, cfg, variant, *, client_type=ReplayClient, trigger=None):
    if trigger is None:
        trigger = variant not in FORCED
    env = dict(os.environ, JKV_OBJECT_SIZE_TRIGGER_ENABLED=str(int(trigger)),
               JKV_OBJECT_SIZE_TRIGGER_THRESHOLD_BYTES=str(cfg["trigger_bytes"]),
               JKV_OBJECT_SIZE_TRIGGER_FUNC_NAME="T1")
    with (OUT / (run + ".cache")).open("x") as log:
        cache = subprocess.Popen(["./build/cache_server"], cwd=ROOT / "jkv", env=env,
                                 stdout=log, stderr=log)
        client = client_type(cfg["timeout_ms"])
        try:
            if not client.heartbeat(0)[0] or cache.poll() is not None:
                raise RuntimeError("isolated cache unavailable")
            yield client
        finally:
            client.close()
            cache.terminate()
            cache.wait(timeout=10)


def requester(pipe, trace, warmup, n):
    # Only this process measures client round trips. Never subtract clocks across hosts.
    for i in range(warmup + n):
        if (i == 0 or i == warmup) and pipe.recv() != "ready":
            raise RuntimeError("invalid phase barrier")
        index = i if i < warmup else i - warmup
        item = trace[index % len(trace)]
        start = time.perf_counter_ns()
        pipe.send(item)
        result = pipe.recv()
        elapsed = (time.perf_counter_ns() - start) / 1000
        pipe.send((result, elapsed))
    pipe.close()


@contextmanager
def requests(trace, warmup, n):
    local, remote = Pipe()
    process = Process(target=requester, args=(remote, trace, warmup, n))
    process.start()
    remote.close()
    try:
        yield local
    finally:
        local.close()
        process.join(timeout=1)
        if process.is_alive():
            process.terminate()
            process.join()


def run_arm(pipe, client, run, cfg, variant, case, rep, serial, workload_data, warmup, n):
    name, trace, data = workload_data
    prefix = f"1:t01-{serial:05d}/"
    for key, value in data.items():
        if not client.put(prefix + key, value, 1):
            raise RuntimeError("initialization failed")
    arbiter = Arbiter(latency_model=PlacementLatencyModel.from_dict(MODEL))
    profiler = policy(cfg, variant)
    monitor = StorageHeartbeatMonitor("", "", enabled=True, interval_ms=cfg["heartbeat_interval_ms"], manual=True)
    monitor.attach_client(client)
    log = InvocationLogger()
    log.enabled = variant != "nolog"
    log.path = str(OUT / (run + ".jsonl"))
    if warmup + n > log.max_records:
        raise ValueError("logger capacity exceeded")
    output = []
    results = []
    e2e = []
    triggers = 0
    next_ping = 0
    try:
        for sequence in range(warmup + n):
            measured = sequence >= warmup
            index = sequence - warmup if measured else sequence
            if sequence == warmup:
                if variant == "cold":
                    profiler = policy(cfg, variant)
                started = time.perf_counter_ns()
            if time.monotonic() >= next_ping:
                if not monitor.sample_once(0):
                    raise RuntimeError("heartbeat failed")
                next_ping = time.monotonic() + monitor.interval_ms / 1000
            if sequence == 0 or sequence == warmup:
                # Exclude initialization and the phase barrier from the first client RTT.
                pipe.send("ready")
            item, arg = pipe.recv()
            size = len(data[item])
            if case == "copy":
                arg = sequence + 1
                inputs = {}
            elif name == "k-hop":
                inputs = {"k": arg}
            else:
                inputs = {"depth": arg, "object_size": size}
            fields = dict(run=run, repetition=rep, trace_index=index, source_index=index % len(trace),
                          request_id=f"{run}-{sequence}", phase="measure" if measured else "warmup",
                          input_key=item, input_bucket=inputs, object_size_bytes=size)
            actual, trigger, result = invoke(client, name, prefix + item, arg, inputs,
                                              profiler, arbiter, monitor, variant, log, fields)
            pipe.send(result)
            received, elapsed = pipe.recv()
            if log.enabled:
                log.records[-1]["client_e2e_us"] = elapsed
            if measured:
                results.append(received)
                output.append(actual)
                e2e.append(elapsed)
                triggers += trigger
                if case == "boundary" and trigger != (size >= cfg["trigger_bytes"] and variant not in FORCED):
                    raise RuntimeError("incorrect threshold behavior")
        wall = (time.perf_counter_ns() - started) / 1000
    finally:
        if log.is_enabled():
            log.flush_to_file()
    # Bypass the prepopulated cache for validation. The trigger requires explicit permission.
    client.clear()
    final = dict(data)
    if case == "copy":
        final["target"] = data["source"]
    for key, expected in final.items():
        value, version, ok = client.get(prefix + key)
        if not ok or value != expected or version != (warmup + n if key == "target" else 1):
            raise RuntimeError(f"snapshot mismatch {key}")
    records = [r for r in log.snapshot() if r["phase"] == "measure"]
    if log.enabled and len(records) != n:
        raise RuntimeError("incomplete log")
    for r in records:
        item, arg = trace[r["source_index"]]
        gets = (1 + (len(data[item].split()) if arg == 2 else 0)) if name == "k-hop" else arg
        if r["actual_gets"] != gets or r["actual_puts"] != int(case == "copy"):
            raise RuntimeError(f"operation mismatch {r['request_id']}")
    summary = dict(run=run, case=case, variant=variant, rep=rep, warmup=warmup, n=n,
                   seed=cfg["seed"], trace_sha256=digest(trace), snapshot_sha256=digest(data),
                   final_sha256=digest(final), output_sha256=digest(results),
                   wall_us_per_op=wall/n, client_p50_us=np.median(e2e),
                   executor_p50_us=np.median(output), executor_p95_us=np.percentile(output, 95),
                   executor_p99_us=np.percentile(output, 99), redirects=triggers)
    events = dict(starts=lambda r: bool(r["exploration_start"]), completed=lambda r: r["exploration_completed"],
                  samples=lambda r: r["fallback_phase"] == "explore", overrides=lambda r: r["override"],
                  rechecks=lambda r: r["recheck"])
    for label, event in events.items():
        summary[label] = sum(map(event, records)) if records else None
        summary[label + "_rate"] = summary[label] / n if records else None
    return summary


def write_csv(path, rows):
    with path.open("x", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def main(mode, tag):
    cfg = CONFIG
    if not (ROOT.name == tag and tag.startswith("t01-") and (ROOT / "source.json").exists()):
        raise SystemExit("use cloudlab.py")
    if (cfg["outstanding"], cfg["actual_topology"]["shards"], cfg["isolation"], cfg["cache"],
        cfg["consistency"], cfg["linear_depth"], cfg["object_bytes"]) != (
            1, 1, "none", "hot", "LWW", MODEL["linear_start_depth"], MODEL["cache_object_size_latency_us"][0]["max_bytes"]):
        raise ValueError("unsupported replay configuration or latency model")
    (OUT / "manifest.json").write_text(json.dumps(dict(
        mode=mode, config=cfg, model=MODEL, clock="perf_counter_ns", load="no injection",
        executor="execute only", client="separate requester, node 0, Pipe send through reply",
        wall="measurement loop including buffering and heartbeat, excluding flush", unit="us"), indent=2))
    cases = [("boundary", 0, 3, 1)]
    if mode != "audit":
        for case in ("static", "dynamic"):
            cases.append((case, cfg["warmup"], cfg["measured"], cfg["repetitions"])
                         if mode == "full" else (case, 2, 12, 1))
    if mode != "smoke":
        cases.extend([("copy", 1, 5, 1), ("khop1", 0, 100, 1),
                      ("khop-random", 0, 300, 1), ("khop-stable", 0, 300, 1)])
    rows = []
    for case, warmup, n, reps in cases:
        data = workload(case, cfg)
        variants = ["local", "remote", "faaspe"]
        if case != "boundary":
            variants.append("revalidated")
        if case in ("static", "dynamic"):
            variants.extend(["cold", "nolog"])
        for rep in range(reps):
            order = variants[rep:] + variants[:rep]
            if rep % 2:
                order.reverse()
            for variant in order:
                run = f"{tag}-{case}-{rep}-{variant}"
                print(run, flush=True)
                with requests(data[1], warmup, n) as pipe, session(run, cfg, variant) as client:
                    row = run_arm(pipe, client, run, cfg, variant, case, rep, len(rows), data, warmup, n)
                for prior in rows:
                    if prior["case"] == case and any(row[k] != prior[k] for k in
                            ("trace_sha256", "snapshot_sha256", "final_sha256", "output_sha256")):
                        raise RuntimeError("inconsistent replay")
                rows.append(row)
                with (OUT / "completed.jsonl").open("a") as f:
                    f.write(json.dumps(row) + "\n")
    write_csv(OUT / "runs.csv", rows)
    from report import summarize
    summarize(OUT)


if __name__ == "__main__":
    main(*sys.argv[1:])
