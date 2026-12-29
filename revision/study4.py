"""CloudLab only. Real J-KV calls, no injected delay in any T4 mode."""
import asyncio
import gzip
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
from statistics import median

from run import ROOT, OUT, CONFIG, MODEL, workload, digest
from policies import (make_policy, registered, FULL, ARBITER, COMPUTE, STORAGE, JOINT, TRIGGER, FEEDBACK)
from refined import COMBINED, LIMITS, margin
from access_meta import InvocationAccessMeta, JKVAccessMeta
from storage_heartbeat import StorageHeartbeatMonitor
from transport4 import Bus, now, Request, Response, work, reference, cpu_fields, timing
from worker4 import worker
from delta4 import ADJUSTED, MODEL_DELTA, DISABLE_SIZE, CostModel, fit
from report import table

CFG = json.loads((ROOT/"revision/t4.json").read_text())
NO_HB = "FaaSPE-NoHeartbeat"
BLIND = "FaaSPE-Blind"
GATE = "Arbiter-Gate"
PING_ONLY = "Arbiter-Ping"
PAIR = "Arbiter-2Ping"
LOCAL_ONLY = "Arbiter-Local"
N = 1_000_000_000
RAW = OUT/"raw"
SEED = CFG["seed"]
CPU_POLICY = "Combined-Delta"


def trigger_floor(model, depth, load, costs):
    """First size for which modeled saved transfer covers load and CPU difference.

    This T4 workload repeats the same GET. Charge a dispatch margin and never
    assume benefits outside the measured size range if no bucket wins.
    """
    c,s = costs or (0.,0.)
    remote = model.storage_latency_us(load) + s
    floor = CFG["threshold_bytes"]
    for entry in model.cache_object_size_latency_us:
        if entry["max_bytes"] < floor:
            continue
        if model.cache_latency_us(depth, floor)+c > remote + margin(remote):
            return floor
        floor = entry["max_bytes"]+1
    return None


def save(meta, rows):
    path = RAW/(meta["name"]+".jsonl.gz")
    with gzip.open(path, "xt", compresslevel=2) as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":"))+"\n")
    with (OUT/"arms.jsonl").open("a") as f:
        print(json.dumps(dict(meta, records=len(rows))), file=f)


class Lane:
    """A closed-loop lane owns a single FaaSPE instance and its sequential profile."""
    def __init__(self, bus, variant, monitor, quotas, correction=None):
        self.bus, self.variant, self.monitor, self.quotas = bus, variant, monitor, quotas
        base = FULL if variant in (NO_HB,BLIND) or variant in ADJUSTED else variant
        if variant in (GATE,LOCAL_ONLY,PING_ONLY,PAIR):
            base = ARBITER
            self.slow = (-1,0.)
        if variant == CPU_POLICY:
            base = COMBINED
        if variant == MODEL_DELTA:
            base = ARBITER
        self.trigger = base in TRIGGER and variant != DISABLE_SIZE
        self.feedback = base in FEEDBACK
        self.policy = make_policy(base, CONFIG, {"d": CFG["d"], "unknown": "native"})
        self.arb = registered(MODEL, "placement-trace", ["t4"], base)
        if variant == CPU_POLICY:
            # Ignore small differences on identical resource profiles. The
            # absolute common cost is still included in post-hoc predictions.
            correction = dict(correction or {})
            if quotas[0] == quotas[1]:
                correction = {key: (median(pair),)*2 for key,pair in correction.items()}
        if variant in ADJUSTED or variant == CPU_POLICY:
            self.arb = CostModel(self.arb, correction or {})

    def load_signal(self):
        load = self.monitor.latest_load_us() if self.feedback else 0.
        if self.variant == BLIND:
            return 0.
        if self.variant == PAIR:
            return min(self.monitor.latest_load_us(),self.monitor.previous_load_us)
        if self.variant in (GATE,PING_ONLY):
            load = self.monitor.latest_load_us()
        if self.variant in (GATE,LOCAL_ONLY):
            if self.slow[0] == self.monitor.sample_count():
                load = max(load,self.slow[1])
        return load

    async def invoke(self, i, key, depth, size, loops=0, seed=SEED):
        start = now()
        load = self.load_signal()
        params = {"depth": depth, "storage_load_us": load, "loops": loops}
        plan = self.policy.choose("t4", params, self.arb)
        meta = InvocationAccessMeta()
        row = dict(channel="fg", seq=i, start=start, depth=depth, size=size, loops=loops,
                   load_us=load, initial=plan.placement, side=None, trigger=False, error="",
                   estimated_c_us=plan.compute_latency_us, estimated_s_us=plan.storage_latency_us,
                   policy_phase=plan.reason)
        if self.variant in ADJUSTED or self.variant == CPU_POLICY:
            row["calibrated"] = self.arb.get("t4",params) is not None
        floor = CFG["threshold_bytes"]
        if self.variant in (CPU_POLICY, COMBINED) and plan.placement == "native":
            model = self.arb.base if self.variant == CPU_POLICY else self.arb
            costs = self.arb.get("t4",params) if self.variant == CPU_POLICY else None
            floor = trigger_floor(model.latency_model, depth, load, costs)
            row["floor"] = floor
        op = now()
        try:
            result = None
            if plan.placement == "native":
                for j in range(depth):
                    safe = self.trigger and not j and floor is not None
                    token = f"safe-cost {floor}" if "floor" in row else "safe"
                    r = await self.bus.call(Request.GET, key, f"{token} {loops} {seed}" if safe else "",
                                            depth if safe else 0)
                    if r.resptype == Response.FUNC:
                        if not safe or size < floor:
                            raise ValueError("unsafe trigger")
                        result = r
                        row["trigger"] = True
                        meta.add_jkv_meta(JKVAccessMeta(op="get", trigger_used=True))
                        break
                    if not r.access_meta.cache_hit or len(r.payload.value) != size or r.payload.version != 1:
                        raise ValueError("unexpected cache state")
                    meta.add_jkv_meta(JKVAccessMeta(op="get", object_size=size, cache_hit=True))
            else:
                result = await self.bus.call(Request.FUNC, "T1", f"{key} {depth} {loops} {seed}")
            if result is not None:
                row.update(timing(result))
                info = result.payload.value.split()
                if list(map(int, info[:3])) != [depth, 0, size*depth]:
                    raise ValueError("wrong FUNC work")
                fields = info[4:]
                side, percent = "func", self.quotas[1]
            else:
                fields = work(loops, seed) if loops else []
                side, percent = "native", self.quotas[0]
            end = now()
            if loops:
                row.update(cpu_fields(fields, loops, seed, percent))
            elapsed = (end-op)/1000
            if self.variant in (GATE,LOCAL_ONLY) and side == "func":
                # Lane-local excess expires with the next successful heartbeat.
                base = self.arb.latency_model.storage_latency_us()
                if elapsed > 2*base:
                    self.slow = (self.monitor.sample_count(),elapsed-base)
            self.policy.record("t4", side, elapsed, plan, params, meta, self.arb)
            if hasattr(self.policy, "action"):
                row["feedback_action"] = self.policy.action
            row.update(side=side, executor_us=elapsed, decision_us=(op-start)/1000,
                       expected_us=getattr(self.policy,"expected",None))
        except asyncio.TimeoutError:
            row["error"] = "timeout"
        except RuntimeError as exc:
            row["error"] = str(exc)
        row["end"] = now()
        return row


def monitor():
    mon = StorageHeartbeatMonitor("", "", manual=True, enabled=True, interval_ms=CFG["heartbeat_ms"])
    mon.previous_load_us = 0.
    return mon


async def ping(bus, mon, index):
    start = now()
    try:
        r = await bus.call(Request.PING, f"HEARTBEAT:{index}", "0", index, "hb")
        stop = now()
        mon.previous_load_us = mon.latest_load_us()
        mon._record_sample(0, (stop-start)/1000, True)
        return dict(channel="hb", start=start, end=stop, error="", **timing(r))
    except (asyncio.TimeoutError, RuntimeError) as e:
        return dict(channel="hb", start=start, end=now(), error=type(e).__name__)


async def initialize(bus, key, size):
    await bus.call(Request.PUT, key, "a"*size, 1, "init")


def hetero_points(mode):
    if mode == "feedback":
        return [(1,1024,1200000),(5,1024,1200000),(1,262144,1200000)]
    if mode == "smoke":
        return [(d, 1024, w) for d,w in zip([1,8], CFG["iterations"])]
    return [(d, 1024, w) for w in CFG["iterations"] for d in CFG["depths"]] + [
        (1, 262144, CFG["iterations"][-1])]


async def calibrate(bus,group,quotas):
    data = []
    training_seed = SEED+100
    count = CFG["calibration_n"]
    key = "1:t04-training/value-1024"
    await initialize(bus,key,1024)
    for loops in CFG["iterations"]:
        reference(loops,training_seed)
        for v in (COMPUTE, STORAGE):
            lane = Lane(bus,v,monitor(),quotas)
            for i in range(count):
                r = await lane.invoke(i,key,1,1024,loops,training_seed)
                data.append(dict(r, split="calibration", seed=training_seed, function="t4"))
    result = fit(data,count,training_seed)
    save(dict(name="cal-"+group,kind="cal",group=group,quotas=quotas),data)
    summary = []
    for (name,loops),(c,s) in result.items():
        sub = [r for r in data if r["loops"]==loops]
        summary.append(dict(group=group,function=name,loops=loops,n=len(sub),compute_us=c,
                            storage_us=s,delta_us=s-c,cost_us=sum((r["end"]-r["start"])/1000 for r in sub)))
    table(OUT/("calibration-"+group+".csv"), summary)
    return result


async def heterogeneous(bus, mode, group, quotas, delta):
    reps, warm, n = CFG["repetitions"], CFG["hetero_warmup"], CFG["hetero_n"]
    if mode in ("pilot","feedback"):
        reps, warm, n = CFG["pilot_repetitions"], CFG["pilot_warmup"], CFG["pilot_n"]
    if mode == "smoke":
        reps, warm, n = 1, 2, 5
    for loops in CFG["iterations"]:
        reference(loops, SEED)
    costs = await calibrate(bus, group, quotas) if delta else {}
    for d, size, loops in hetero_points(mode):
        key = f"1:t04-{d}-{size}-{loops}/value-{size}"
        await initialize(bus, key, size)
        for rep in range(reps):
            order = [COMPUTE, STORAGE, ARBITER, FULL]
            if delta:
                order.extend(ADJUSTED)
            if mode == "feedback":
                order = [COMPUTE, STORAGE, FULL, ADJUSTED[0], COMBINED, CPU_POLICY]
            random.Random(SEED+rep+loops+d).shuffle(order)
            for v in order:
                name = f"{group}-{d}-{size}-{loops}-{rep}-{v}"
                mon = monitor()
                lane = Lane(bus, v, mon, quotas, costs)
                rows = []
                next_hb = 0
                for i in range(-warm, n):
                    if now() >= next_hb or not i:
                        rows.append(await ping(bus, mon, len(rows)))
                        next_hb = now()+CFG["heartbeat_ms"]*10**6
                    rows.append(await lane.invoke(i, key, d, size, loops))
                save(dict(name=name, kind="cpu", group=group, quotas=quotas, variant=v,
                          depth=d, size=size, loops=loops, rep=rep, n=n, warm=warm), rows)
        print("cpu", group, d, size, loops, reps, flush=True)


async def main(mode, tag, group, local, storage, correction="off"):
    if ROOT.name != tag or not tag.startswith("t4-") or not (ROOT/"source.json").is_file():
        raise SystemExit("use t4cloud.py from the project venv")
    RAW.mkdir(exist_ok=True)
    if group == "equal":
        shutil.copy(ROOT/"revision/t4.json", OUT)
        (OUT/"design.json").write_text(json.dumps(dict(tag=tag, mode=mode, model=MODEL,
                 measurement="real-func", injected_us=0, unit="us", clock="perf_counter_ns",
                 shard_workers=1, lanes="independent profiles", config=CFG, correction=correction), indent=2))
    quotas = (int(local), int(storage))
    env = dict(os.environ, JKV_OBJECT_SIZE_TRIGGER_ENABLED="1", JKV_OBJECT_SIZE_TRIGGER_FUNC_NAME="T1",
               JKV_OBJECT_SIZE_TRIGGER_THRESHOLD_BYTES=str(CFG["threshold_bytes"]))
    with worker(quotas[0], "output/workers.txt"), (OUT/(group+".cache")).open("x") as log:
        cache = subprocess.Popen(["./build/cache_server"], cwd="jkv", env=env, stdout=log, stderr=log)
        bus = Bus(CFG["timeout_ms"])
        try:
            if (await ping(bus, monitor(), 0))["error"] or cache.poll() is not None:
                raise RuntimeError("T4 unavailable")
            if mode not in ("contention","signal","gate"):
                await heterogeneous(bus, mode, group, quotas, correction=="delta")
            if group == "equal" and mode in ("contention", "smoke", "full", "feedback", "signal", "gate"):
                from contention4 import run
                await run(bus, mode)
        finally:
            cache.terminate()
            cache.wait(timeout=10)
            await bus.close()


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
