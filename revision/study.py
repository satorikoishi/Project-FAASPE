"""T2/T3 collection on CloudLab node 0. All policies share this loop."""
import csv
import gzip
import json
import random
import sys
import time
from collections import defaultdict
from statistics import median

from run import (CONFIG, MODEL, ROOT, OUT, FUNCTIONS, requests, session, workload, digest,
                 InvocationLogger, StorageHeartbeatMonitor, invoke, write_csv)
from policies import (COMPUTE, STORAGE, DIRECT, TRIGGER, FEEDBACK, VARIANTS, StudyClient,
                      make_policy, registered, JOINT, FULL, NO_V)
from refined import REFINED, LIMITS, COMBINED, REUSE, BUDGET, SELECTIVE

RAW = OUT / "raw"
DEPTHS = (1, 2, 3, 4, 6, 8)
SIZES = (1024, 4096, 16384, 65536, 262144, 1048576)
DYNAMIC = ("dynamic", "load", "khop-random", "khop-stable")
RARE = (1, 5, 20, 100)


def design(mode):
    if mode == "cache":
        return ["cache-0","cache-25","cache-75","cache-100","cache-switch"], 5
    if mode == "confirm":
        return ["dynamic","load","khop-stable","khop-random","mixed-new",
                "cache-0","cache-50","cache-100"], 5
    if mode == "profiler":
        return ["depth-3", "list-4", *DYNAMIC, "alternating", "boundary-mix"], 3
    if mode == "holdout":
        return ["depth-5", "depth-6", "mixed-new", "sizes-new", "graph-new",
                "rare-1", "rare-5", "rare-20", "rare-100"], 5
    if mode == "smoke":
        return ["depth-1", "size-131072", "load", "khop-random", "list-4", "copy", "rare-1"], 2
    cases = ([f"depth-{d}" for d in DEPTHS] + [f"size-{b}" for b in SIZES] +
             list(DYNAMIC) + [f"list-{d}" for d in (1, 4, 16)] +
             [f"rare-{n}" for n in RARE] + ["copy"])
    return cases, CONFIG["repetitions"] if mode == "full" else 3


def inputs(case, mode):
    """item, FUNC argument, injected service time. Only the argument is policy-visible."""
    kind, _, value = case.partition("-")
    identities = 1
    warm, n = CONFIG["warmup"], CONFIG["measured"]
    if mode == "confirm":
        warm,n = 0,300
    if mode == "cache":
        warm,n = 0,240
    if mode in ("profiler", "holdout"):
        warm, n = (30, 150) if mode == "profiler" else (0, 240)
    if mode == "matrix":
        warm, n = (10, 300) if case in DYNAMIC else (5, 30)
    if mode == "smoke":
        warm, n = 0, 25 if case == "load" else 3
    if kind == "rare":
        identities = {"smoke": 2, "matrix": 4, "full": 10, "holdout": 6}[mode]
        warm, n = 0, int(value)
        trace = [("value-1024", d, 0) for d in (1, 8, 2, 4)]
        data = {"value-1024": "a"*1024}
        name = "placement-trace"
    elif kind == "cache":
        # Unique keys. The fraction refers to first GETs, not all 3 reads.
        name = "placement-trace"
        data = {f"value-{i}": "a"*1024 for i in range(n)}
        trace = [(k,3,0) for k in data]
        if value != "switch":
            random.Random(67523 if mode=="cache" else 32117).shuffle(trace)
    elif case in ("alternating", "boundary-mix", "mixed-new", "sizes-new"):
        name = "placement-trace"
        rng = random.Random({"holdout":91273, "confirm":32117}.get(mode,481))
        pairs = [(d, 1024) for d in range(3,8)]
        if case == "alternating":
            pairs = [(1,1024), (8,1024)]
        elif case == "sizes-new":
            pairs = [(d, b*1024) for b in range(16,257,16) for d in (1,2,4)]
        elif case == "mixed-new":
            pairs = [(d, 1024) for d in range(1,9)]
        pairs = [pairs[i % len(pairs)] for i in range(n)]
        if case != "alternating":
            rng.shuffle(pairs)
        data = {f"value-{b}": "a"*b for d,b in set(pairs)}
        trace = [(f"value-{b}",d,0) for d,b in pairs]
    elif case == "graph-new":
        name, _, graph = workload("khop-random", CONFIG)
        rng = random.Random(91273)
        groups = [[key for key,v in graph.items() if lo <= len(v.split()) <= hi]
                  for lo,hi in ((0,1),(2,4),(5,12))]
        trace = [(rng.choice(groups[i%3]), 1+i%2, 0) for i in range(n)]
        rng.shuffle(trace)
        keys = {key for key,d,_ in trace}
        keys.update("graph-"+x for key,d,_ in trace if d==2 for x in graph[key].split())
        data = {key: graph[key] for key in sorted(keys)}
    elif kind in ("depth", "size"):
        name = "placement-trace"
        d, size = (int(value), 1024) if kind == "depth" else (1, int(value))
        data = {f"value-{size}": "a"*size}
        trace = [(f"value-{size}", d, 0)]
    elif kind == "list":
        name = "list-traversal"
        # Same ring as the legacy list, fixed starts, including wrap-around.
        trace = [(f"list-{(997 + i*37)%1000}", int(value), 0) for i in range(min(n, 16))]
        data = {f"list-{(int(k[5:])+j)%1000}": f"list-{(int(k[5:])+j+1)%1000}"
                for k, d, _ in trace for j in range(d)}
    elif case == "load":
        name = "dynamic-storage-load"
        with (FUNCTIONS / name / "dynamic_storage_load_trace.csv").open() as f:
            trace = [("value-load" + r["storage_load_us"], int(r["depth"]),
                      int(r["storage_load_us"])) for r in csv.DictReader(f)]
        if set(t[2] for t in trace) != {0, 2000}:
            raise ValueError("load schedule")
        data = {k: "a"*1024 for k, _, _ in trace}
    elif case in ("dynamic", "copy", "khop-random", "khop-stable"):
        name, pairs, data = workload(case, CONFIG)
        trace = [(k, arg, 0) for k, arg in pairs]
        if case == "copy":
            warm, n = 1, 3  # isolated read + write validation only
        if kind == "khop":
            # Only materialize reachable keys, preserving every adjacency string.
            roots = trace[:max(n, warm)]
            keys = {k for k, _, _ in roots}
            keys.update("graph-" + x for k, d, _ in roots if d == 2 for x in data[k].split())
            data = {k: data[k] for k in sorted(keys)}
    else:
        raise ValueError(case)
    # Different identities see different first depths, identical across strategies/repetitions.
    schedule = [(identity, i, *trace[(i+identity) % len(trace)])
                for identity in range(identities) for i in range(n)]
    return name, data, schedule, warm


def checked_access(r, data):
    k, arg = r["input_key"], r["argument"]
    if k.startswith("graph-"):
        count = 1 + (len(data[k].split()) if arg == 2 else 0)
    else:
        count = 1 if k == "source" else arg
    if (r["actual_gets"], r["actual_puts"]) != (count, int(k == "source")):
        raise RuntimeError("unexpected GET/PUT count " + r["request_id"])
    if r["strategy"] == DIRECT and (r["cache_hits"] or r["cache_misses"] != count or
                                    r["storage_gets"] or r["storage_puts"] or r["trigger_used"]):
        raise RuntimeError("invalid bypass")
    if r["strategy"] not in TRIGGER and r["trigger_used"]:
        raise RuntimeError("unexpected trigger")
    if r["strategy"] in (COMPUTE, STORAGE, DIRECT):
        if r["selected_side"] != ("storage" if r["strategy"] == STORAGE else "compute"):
            raise RuntimeError("forced placement changed")


def arm(client, tag, serial, case, spec, rep, variant, frozen):
    name, data, schedule, warm = spec
    run = f"{tag}-{case}-{rep}-{variant}"
    n = len(schedule)
    seed = CONFIG["seed"] + rep
    random.seed(seed)
    prefix = f"1:t01-{serial:06d}/"
    client.clear()
    for key, value in data.items():
        if not client.put(prefix+key, value, 1):
            raise RuntimeError("init failed")
    if case.startswith("cache-"):
        client.clear()
        hot = (set(list(data)[n//3:2*n//3]) if case=="cache-switch" else
               set(list(data)[:n*int(case.split("-")[1])//100]))
        for key in sorted(hot):
            if client.get(prefix+key) != (data[key],1,True):
                raise RuntimeError("cache preparation failed")
    client.direct = variant == DIRECT
    names = [f"{name}/{case}/{rep}/{i}" for i in range(schedule[-1][0]+1)]
    arb = registered(MODEL, name, names, variant)
    policy = make_policy(variant, CONFIG, frozen)
    monitor = StorageHeartbeatMonitor("", "", enabled=True, manual=True,
                                      interval_ms=CONFIG["heartbeat_interval_ms"])
    monitor.attach_client(client)
    log = InvocationLogger()
    log.enabled = True
    next_ping = 0
    results = []
    if warm+n > log.max_records:
        raise ValueError("insufficient log capacity")
    try:
        with requests(schedule, warm, n) as pipe:
            for seq in range(n+warm):
                i = seq if seq < warm else seq-warm
                # Same sampling traffic for every arm. Only feedback policies consume RTT.
                sample = (i % 5 == 0) if case == "load" else time.monotonic() >= next_ping
                if i == 0 or sample:
                    if not monitor.sample_once(schedule[i % n][-1]):
                        raise RuntimeError("heartbeat failed")
                    next_ping = time.monotonic() + monitor.interval_ms / 1000
                if i == 0:
                    pipe.send("ready")
                identity, index, key, arg, delay = pipe.recv()
                if name == "file-replicator":
                    arg = seq+1
                params = ({"k": arg} if name == "k-hop" else
                          {} if name == "file-replicator" else {"depth": arg})
                fields = dict(run=run, case=case, repetition=rep, request_id=f"{run}-{seq}",
                              trace_index=i, phase="warmup" if seq < warm else "measure",
                              identity=identity, identity_index=index, input_key=key, argument=arg,
                              input_bucket=params, object_size_bytes=len(data[key]), injected_us=delay,
                              supported=name not in ("k-hop", "file-replicator"))
                _, _, output = invoke(client, names[identity], prefix+key, arg, params, policy, arb,
                                      monitor, variant, log, fields, allow_trigger=variant in TRIGGER,
                                      use_load=variant in FEEDBACK)
                pipe.send(output)
                received, elapsed = pipe.recv()
                row = log.records[-1]
                row["client_e2e_us"] = elapsed
                if received is not True:
                    raise RuntimeError("invalid application result")
                results.append(received)
                checked_access(row, data)
                if case.startswith("cache-") and row["selected_side"]=="compute":
                    if row["cache_misses"] != int(key not in hot) or row["cache_hits"]+row["cache_misses"] != arg:
                        raise RuntimeError("unexpected cache initialization")
    finally:
        client.active = client.direct = False
        with gzip.open(RAW / (run + ".jsonl.gz"), "xt", compresslevel=2) as f:
            for row in log.records:
                f.write(json.dumps(row, separators=(",", ":"))+"\n")
    client.clear()
    expected = dict(data)
    if "source" in data:
        expected["target"] = data["source"]
    actual = {}
    for key in expected:
        val, ver, ok = client.get(prefix+key)
        if not ok or ver != (warm+n if key == "target" else 1) or val != expected[key]:
            raise RuntimeError("invalid final state: " + run)
        actual[key] = (val, ver)
    return dict(run=run, case=case, rep=rep, variant=variant, n=n, warmup=warm, seed=seed,
                trace=digest(schedule), snapshot=digest(data), final=digest(actual),
                output=digest(results), identities=len(names), supported=name not in ("k-hop", "file-replicator"))


def freeze(rows):
    """Minimize summed calibration cost. Ties prefer the smaller d, then compute."""
    pairs = defaultdict(lambda: defaultdict(list))
    for r in rows:
        pairs[(r["kind"], r["depth"])][r["variant"]].append(r["latency_us"])
    def score(d, unknown):
        return sum(median(costs[unknown if k == "graph" else STORAGE if depth >= d else COMPUTE])
                   for (k, depth), costs in pairs.items())
    score_us, d, unknown = min((score(d, side), d, side) for d in range(1, 10)
                               for side in (COMPUTE, STORAGE))
    return dict(d=d, unknown="native" if unknown == COMPUTE else "func", score_us=score_us)


def calibrate(client, tag, serial):
    rows = []
    # Dedicated keys, values, graph and requests. No evaluation samples are read.
    for kind in ("known", "graph"):
        if kind == "known":
            data = {"value-cal": "c"*1024}
            trace = [(0, i, "value-cal", i%8+1, 0) for i in range(80)]
            name = "placement-trace"
        else:
            data = {"graph-cal": "a b c", **{"graph-"+x: "a" for x in "abc"}}
            trace = [(0, i, "graph-cal", 1+i%2, 0) for i in range(40)]
            name = "k-hop"
        for j, v in enumerate((COMPUTE, STORAGE)):
            rec = arm(client, tag, serial+j, "cal-"+kind, (name, data, trace, 4), 0, v, {})
            with gzip.open(RAW / (rec["run"]+".jsonl.gz"), "rt") as f:
                for r in map(json.loads, f):
                    if r["phase"] == "measure":
                        rows.append(dict(kind=kind, variant=v, depth=r["argument"],
                                         latency_us=r["actual_execution_latency_us"], run=rec["run"]))
        serial += 2
    write_csv(OUT/"calibration.csv", rows)
    frozen = freeze(rows)
    (OUT/"frozen.json").write_text(json.dumps(frozen, indent=2))
    return frozen


def run(mode, tag):
    if ROOT.name != tag or not tag.startswith("t23-") or not (ROOT/"source.json").exists():
        raise SystemExit("use cloudlab.py on the two CloudLab nodes")
    cases, reps = design(mode)
    RAW.mkdir()
    variants = VARIANTS
    if mode in ("profiler", "holdout", "confirm", "cache"):
        variants = [COMPUTE, STORAGE, JOINT, FULL, NO_V]
        variants.extend(REFINED if mode == "profiler" else [COMBINED])
        if mode == "confirm":
            variants.extend([REUSE,BUDGET])
        if mode == "cache":
            variants.extend([BUDGET,SELECTIVE])
    manifest = dict(mode=mode, config=CONFIG, cases=cases, repetitions=reps, variants=variants,
                    model=MODEL, tag=tag, load="0/2000 us injected on storage FUNC, PING every 5",
                    clock="perf_counter_ns", unit="us", cache="hot", executor="execute",
                    client="same-host Pipe RTT", consistency="single shard LWW, L0")
    if COMBINED in variants:
        manifest.update(limits=LIMITS, trace_seed=91273 if mode=="holdout" else 481)
        if mode=="confirm":
            manifest.update(trace_seed=32117, cache="hot except cache-N: N% of first GETs hot", budget_per_side=3)
        if mode=="cache":
            manifest.update(trace_seed=67523,cache="first GET: N% hot or cold-hot-cold thirds",budget_per_side=3)
    (OUT/"study.json").write_text(json.dumps(manifest, indent=2))
    records = []
    with session(tag, CONFIG, "study", client_type=StudyClient, trigger=True) as client:
        frozen = calibrate(client, tag, 0)
        print("frozen", frozen, flush=True)
        for case in cases:
            spec = inputs(case, mode)
            baseline = None
            for rep in range(reps):
                order = list(variants[2:])
                random.Random(CONFIG["seed"]+rep+cases.index(case)*100).shuffle(order)
                # Alternate forced-side reference order. Keep online policies blind to results.
                order = ([COMPUTE, STORAGE] if rep % 2 == 0 else [STORAGE, COMPUTE]) + order
                for v in order:
                    rec = arm(client, tag, len(records)+4, case, spec, rep, v, frozen)
                    check = tuple(rec[k] for k in ("trace", "snapshot", "final", "output"))
                    if baseline is not None and baseline != check:
                        raise RuntimeError("replay mismatch " + rec["run"])
                    baseline = check
                    records.append(rec)
                    with (OUT/"completed.jsonl").open("a") as f:
                        f.write(json.dumps(rec)+"\n")
                print(case, rep+1, "/", reps, "verified", len(records), flush=True)
    write_csv(OUT/"arms.csv", records)


if __name__ == "__main__":
    run(*sys.argv[1:])
