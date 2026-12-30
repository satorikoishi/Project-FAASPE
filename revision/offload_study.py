"""CloudLab-only policy study. Shared read-only ring and a single J-KV service thread."""
import asyncio
import ctypes
import gzip
import hashlib
import json
import random
import subprocess
import sys
from statistics import median,mean

import numpy as np

from transport4 import Bus,Request,Response,now,reference
from study4 import Lane,monitor,FULL
from access_meta import InvocationAccessMeta,JKVAccessMeta
from run import ROOT,OUT,digest,MODEL,CONFIG
from report import table
from metrics23 import aggregate
from offload_control import Control

POLICIES = ("Remote-GET","Storage","FaaSPE-Direct","FaaSPE-Hot","Kayak-Loop","ASFP-Ready")
CAPS = (1,4,16,32,64)
SLO = 5000
START = 841
RING = 64


def key(i):
    return f"ring-{i%RING:04d}"


def value(i):
    return key(i+1).ljust(100,".")


def expected(i,depth,loops):
    state = START
    for step in range(1,depth+1):
        state = reference(loops,state^((i+step)%RING))
    return key(i+depth),state


def trace(case,seed,n):
    rng = random.Random(seed)
    return [(rng.randrange(RING),rng.choice([2,4,8]),0 if case=="read" else 24000)
            for _ in range(n)]


def check_push(stats,d,extra,depth):
    n,c,old,new,prior,poll = stats
    if not (0<n<depth and c>=(n-1)*d-extra and old>=16 and 16<=new<=32 and prior>poll):
        raise ValueError("out-of-policy pushback")


async def calibration(bus):
    for i in range(RING):
        await bus.call(Request.PUT,key(i),value(i),1,channel="init")
    rows = []
    for j in range(110):
        k = key(j)
        for side in (["get","invoke"] if j%2 else ["invoke","get"]):
            if side=="get":
                r = await bus.call(Request.GET,k,channel="probe")
                if r.payload.value!=value(j) or r.payload.version!=1:
                    raise ValueError("ring init")
            else:
                r = await bus.call(Request.FUNC,"calibrate",f"{k} 1 0 841 1 0")
            if j>=10:
                rows.append(dict(sample=j-10,kind=side,cpu_ns=r.update_set[0].version))
    table(OUT/"calibration.csv",rows)
    get,invoke = [round(median(r["cpu_ns"] for r in rows if r["kind"]==side))
                  for side in ("get","invoke")]
    if min(get,invoke)<=0:
        raise ValueError("nonpositive calibration")
    return get,max(0,invoke-get)


async def invoke(bus,kernel,policy,profiler,cal,inputs,remote):
    idx,depth,loops = inputs
    k,state = key(idx),START
    start = now()
    saved = []
    records = (0,)*6
    meta = InvocationAccessMeta()
    if profiler:
        params = {"depth":depth,"storage_load_us":0}
        plan = profiler.policy.choose("t4",params,profiler.arb)
        remote = plan.placement=="func"
    begin = now()
    pushed = False
    if remote:
        d,extra = cal
        action = "asfp" if policy=="ASFP-Ready" else "walk"
        r = await bus.call(Request.FUNC,action,f"{k} {depth} {loops} {START} {d} {extra}")
        status,last,answer,*fields = r.payload.value.split()
        records = tuple(map(int,fields))
        if r.resptype!=Response.FUNC or len(records)!=6 or status not in ("push","done"):
            raise ValueError("invalid invocation response")
        pushed = status=="push"
        if pushed:
            if policy!="ASFP-Ready" or len(r.update_set)!=records[0] or last!=key(idx+records[0]):
                raise ValueError("incomplete pushback")
            check_push(records,d,extra,depth)
            saved = list(r.update_set)
        else:
            if records[0]!=depth or r.update_set:
                raise ValueError("unverified storage work")
            k,state = last,int(answer)
    if not remote or pushed:
        # The invocation restarts on pushback and reads the returned prefix first.
        hot = policy=="FaaSPE-Hot"
        for j in range(depth):
            if j<len(saved):
                pair = saved[j]
                if pair.key!=k:
                    raise ValueError("unordered read set")
            else:
                r = await bus.call(Request.GET,k,channel="fg" if hot else "probe")
                if r.resptype!=Response.GET or bool(r.access_meta.cache_hit)!=hot:
                    raise ValueError("incorrect path")
                pair = r.payload
            if pair.version!=1 or pair.value!=value(idx+j):
                raise ValueError("read corruption")
            if profiler:
                meta.add_jkv_meta(JKVAccessMeta(op="get",object_size=100,cache_hit=hot))
            k = pair.value[:9]
            state = kernel(loops,state^int(k[5:]))
    end = now()
    if profiler:
        profiler.policy.record("t4","func" if remote else "native",(end-begin)/1000,plan,
                               params,meta,profiler.arb)
    done = now()
    return dict(start=start,end=done,us=(done-start)/1000,answer=(k,state),initial=remote,
                index=idx,depth=depth,loops=loops,
                storage=remote and not pushed,pushed=pushed,visits=records[0],cpu_ns=records[1],
                old=records[2],fresh=records[3],prior_ns=records[4],dispatch_ns=records[5],
                remote_gets=0 if (remote and not pushed) or policy=="FaaSPE-Hot" else depth-len(saved))


async def arm(bus,kernel,cal,case,rep,policy,cap,inputs,oracle,seed,slo):
    rng = random.Random(seed+1701)
    profiles = [(Lane(bus,FULL,monitor(),(100,100)) if policy.startswith("FaaSPE") else None)
                for _ in range(cap)]
    free = list(range(cap))
    rows,pending,seq = [],{},0
    start = now()
    control = Control(cap,slo,start) if policy=="Kayak-Loop" else None
    peak = 0
    while seq<len(inputs) or pending:
        limit = control.limit if control else cap
        while seq<len(inputs) and len(pending)<limit:
            lane = free.pop()
            remote = (rng.random()<control.x/100 if control else policy!="Remote-GET")
            task = asyncio.create_task(invoke(bus,kernel,policy,profiles[lane],cal,inputs[seq],remote))
            pending[task] = (seq,lane,limit,control.x if control else None)
            seq += 1
        peak = max(peak,len(pending))
        completed,_ = await asyncio.wait(pending,return_when=asyncio.FIRST_COMPLETED)
        for task in sorted(completed,key=lambda a:a.result()["end"]):
            i,lane,limit,x = pending.pop(task)
            free.append(lane)
            row = task.result()
            if control:
                control.record(row["end"],row["us"])
            if row["answer"]!=oracle[i]:
                raise ValueError((case,rep,policy,i,"wrong terminal value"))
            row.update(i=i,lane=lane,limit=limit,x=x)
            rows.append(row)
    stop = now()
    wall = (stop-start)/1e9
    rows.sort(key=lambda r:r["i"])
    if [r["i"] for r in rows]!=list(range(len(inputs))) or peak>cap:
        raise ValueError("missing or duplicate call")
    changes = sorted((t,delta) for r in rows for t,delta in ((r["start"],1),(r["end"],-1)))
    active = overlap = 0
    for _,delta in changes:
        active += delta
        overlap = max(overlap,active)
    if active or overlap>cap:
        raise ValueError("bad overlap")
    name = f"{case}-{cap}-{policy}-{slo}-{rep}"
    with gzip.open(OUT/"raw"/(name+".jsonl.gz"),"xt",compresslevel=2) as f:
        for r in rows:
            print(json.dumps(r,separators=(",",":")),file=f)
    events = []
    if control:
        for end,tail,win,x,rate in control.events:
            events.append(dict(name=name,elapsed_us=(end-start)/1000,tail_us=tail,window=win,
                               rpc_pct=x,completions_per_ms=rate))
    times = [r["us"] for r in rows]
    p50,p95,p99 = np.percentile(times,[50,95,99])
    metrics = dict(case=case,cap=cap,variant=policy,slo_us=slo,rep=rep,n=len(rows),errors=0,
                   throughput=len(rows)/wall,p50_us=p50,p95_us=p95,p99_us=p99,slo_met=int(p99<=slo),
                   issued_peak=peak,observed_peak=overlap,mean_active=sum(times)/1e6/wall,
                   storage=mean(r["storage"] for r in rows),pushes=sum(r["pushed"] for r in rows),
                   remote_gets=sum(r["remote_gets"] for r in rows),r_updates=len(events),
                   x_updates=sum(r["completions_per_ms"] is not None for r in events))
    record = dict(name=name,trace=digest(inputs),outputs=digest([r["answer"] for r in rows]),
                  seed=seed,start_ns=start,stop_ns=stop)
    return metrics,record,events


async def study(tag,mode):
    if ROOT.name!=tag or not tag.startswith("offload-") or not (ROOT/"source.json").is_file():
        raise SystemExit("use offload_cloud.py")
    n,reps = (128,1) if mode=="smoke" else (1024,5)
    kernel = ctypes.CDLL(str(ROOT/"jkv/t4_work.so")).t4_work
    kernel.restype = ctypes.c_uint32
    kernel.argtypes = [ctypes.c_uint32,ctypes.c_uint32]
    (OUT/"raw").mkdir()
    bus = Bus(10000)
    try:
        cal = await calibration(bus)
        design = dict(tag=tag,mode=mode,n=n,reps=reps,policies=POLICIES,caps=CAPS,seed=START,
                      D_ns=cal[0],I_ns=cal[1],injected_us=0,model=MODEL,
                      policy_defaults=CONFIG,ring=RING,bytes_per_key=100,depths=[2,4,8],
                      loops_per_hop={"read":0,"cpu":24000},heartbeat=False,warmup_calls=0,
                      paper_slo_us=200,study_slo_us=SLO,fast_ms=5,slow_ms=50)
        (OUT/"design.json").write_text(json.dumps(design,indent=2))
        metrics,arms,events = [],[],[]
        expected_results = {(i,d,loops):expected(i,d,loops) for i in range(RING)
                            for d in (2,4,8) for loops in (0,24000)}
        for rep in range(reps):
            for j,case in enumerate(("read","cpu")):
                seed = START+100*rep+j
                inputs = trace(case,seed,n)
                answers = [expected_results[request] for request in inputs]
                order = [(v,c,SLO) for c in CAPS for v in POLICIES]+[("Kayak-Loop",32,200)]
                random.Random(seed+90).shuffle(order)
                for policy,cap,slo in order:
                    result,record,updates = await arm(bus,kernel,cal,case,rep,policy,cap,inputs,answers,seed,slo)
                    metrics.append(result)
                    arms.append(record)
                    events.extend(updates)
                print(case,rep,len(arms),"verified",flush=True)
        for i in range(RING):
            r = await bus.call(Request.GET,key(i),channel="probe")
            if r.payload.value!=value(i) or r.payload.version!=1:
                raise ValueError("final state mismatch")
        if len(set(a["name"] for a in arms))!=2*reps*(len(CAPS)*len(POLICIES)+1):
            raise ValueError("incomplete experiment")
        if not any(t["completions_per_ms"] is not None for t in events):
            raise ValueError("no X updates")
        if any(r["pushes"] and (r["cap"]<32 or r["variant"]!="ASFP-Ready") for r in metrics):
            raise ValueError("unexpected pushback")
        table(OUT/"arms.csv",arms)
        table(OUT/"metrics.csv",metrics)
        table(OUT/"summary.csv",aggregate(metrics,["case","cap","variant","slo_us"]))
        table(OUT/"controls.csv",events)
        with (OUT/"raw.sha256").open("x") as f:
            for p in sorted((OUT/"raw").glob("*.gz")):
                print(hashlib.sha256(p.read_bytes()).hexdigest()," raw/"+p.name,file=f)
        report = dict(tag=tag,arms=len(arms),requests=len(arms)*n,errors=0,
                      compute_calls=sum(round((1-r["storage"])*n) for r in metrics),
                      peak=max(r["observed_peak"] for r in metrics),
                      x_updates=sum(r["x_updates"] for r in metrics),
                      r_updates=len(events),pushes=sum(r["pushes"] for r in metrics),
                      checked="terminal key, CPU checksum, pushback predicate, final values and versions")
        (OUT/"verified.json").write_text(json.dumps(report,indent=2))
        print(report,flush=True)
    finally:
        await bus.close()


if __name__=="__main__":
    with (OUT/"cache.log").open("x") as log:
        cache = subprocess.Popen(["./build/cache_server"],cwd=ROOT/"jkv",stdout=log,stderr=log)
        try:
            import time
            time.sleep(.4)
            if cache.poll() is not None:
                raise RuntimeError("cache not ready, check ports")
            asyncio.run(study(*sys.argv[1:]))
        finally:
            cache.terminate()
            cache.wait(timeout=10)
