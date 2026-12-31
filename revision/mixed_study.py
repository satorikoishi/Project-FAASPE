"""Mixed-depth CPU experiments, executed exclusively by the CloudLab controller."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import ctypes
import gzip
import hashlib
import json
import random
import re
import shutil
import csv
from statistics import median
import subprocess
import sys
import time

from mixed_policy import Router, SIDES, DEPTHS, WORK, VARIANTS, CONFIRM, THRESHOLDS
from offload_study import START
from transport4 import Bus, Request, Response, now, reference
from run import ROOT, OUT, digest, MODEL, CONFIG
from report import table
from access_meta import InvocationAccessMeta, JKVAccessMeta

CAL_ROOTS = (0, 8, 16, 24)
SIZE = 256
MODES = ("mixed-smoke","mixed-main","mixed-holdout","mixed-confirm","mixed-thresholds")


def schedule(mode):
    if mode not in MODES:
        raise ValueError(mode)
    if mode in ("mixed-confirm","mixed-thresholds"):
        arms = CONFIRM if mode=="mixed-confirm" else THRESHOLDS
        for rep in range(7):
            seed = (270301 if mode=="mixed-confirm" else 413911)+rep*173
            specs = [(case,v) for case in ("explicit","header","shift") for v in arms
                     if case!="explicit" or v not in ("History","Pending","NoHistory")]
            random.Random(seed+997).shuffle(specs)
            for case,v in specs:
                yield dict(name=f"{case}-total-32-{v}-{rep}",rep=rep,seed=seed,
                           case=case,budget="total",cap=32,variant=v,n=1536)
        return
    small, new = mode=="mixed-smoke", mode=="mixed-holdout"
    base = 93811 if new else 63101
    for rep in range(1 if small else 5):
        specs = []
        seed = base+rep*173
        for cap in (1,4,16,32):
            for case in (("shift",) if new else ("explicit","header")):
                for v in VARIANTS:
                    if case=="explicit" and v in ("Pending","History"):
                        continue  # identical decisions to Joint and Cost
                    specs.append((case,"total",cap,v,96 if small else 512))
                if not new:
                    for v in ("Lane","Shared"):
                        specs.append((case,"lane",cap,v,(8 if small else 64)*cap))
        random.Random(seed+997).shuffle(specs)
        for case,budget,cap,v,n in specs:
            yield dict(name=f"{case}-{budget}-{cap}-{v}-{rep}",rep=rep,seed=seed,
                       case=case,budget=budget,cap=cap,variant=v,n=n)


def dataset(mode):
    # Training lists occupy keys 0..31. No test traversal can enter these keys.
    lengths = list(DEPTHS)*64
    random.Random({"mixed-holdout":51857,"mixed-confirm":75361,
                   "mixed-thresholds":110789}.get(mode,347)).shuffle(lengths)
    for i,d in zip(CAL_ROOTS,DEPTHS):
        lengths[i] = d
    return lengths


def inputs(spec,lengths):
    rng = random.Random(spec["seed"])
    data = []
    for i in range(spec["n"]):
        if spec["case"]=="shift":
            root = rng.randrange(32,248)
            heavy = rng.random() < (.2 if i<spec["n"]//2 else .8)
        else:
            root = rng.randrange(32,64)
            heavy = rng.random()<.5
        # The known-depth treatment alone supplies a numeric argument.
        data.append((root,lengths[root] if spec["case"]=="explicit" else None,WORK[int(heavy)]))
    return data


def key(i):
    return f"ring-{i%SIZE:04d}"


def payload(i,lengths):
    return (key(i+1)+str(lengths[i])).ljust(100,".")


def answer(root,d,loops):
    x = START
    for j in range(1,d+1):
        x = reference(loops,x^((root+j)%SIZE))
    return (key(root+d),x,d)


async def snapshot(bus,lengths,init):
    for i in range(SIZE):
        v = payload(i,lengths)
        if init:
            await bus.call(Request.PUT,key(i),v,1,channel="init")
        for channel in ("probe","fg"):
            r = await bus.call(Request.GET,key(i),channel=channel)
            # A probe bypasses CacheServer and carries the shard CPU sample,
            # while a cache hit carries explicit hit metadata and no shard timer.
            hit = r.access_meta.cache_hit_known and r.access_meta.cache_hit and not r.update_set
            direct = len(r.update_set)==1 and r.update_set[0].version>0 and not r.access_meta.cache_hit
            if (r.payload.value!=v or r.payload.version!=1 or r.resptype!=Response.GET
                    or not (direct if channel=="probe" else hit)):
                raise ValueError(("cache/store snapshot",i,channel,r.access_meta))
    return digest([payload(i,lengths) for i in range(SIZE)])


async def execute(bus,kernel,worker,item,side):
    root,depth,loops = item
    k,x = key(root),START
    meta = InvocationAccessMeta()
    if side=="func":
        action = "scan" if depth is None else "walk"
        r = await bus.call(Request.FUNC,action,f"{k} {depth or 8} {loops} {x} 1 0")
        fields = r.payload.value.split()
        if r.resptype!=Response.FUNC or len(fields)!=9 or fields[0]!="done" or r.update_set:
            raise ValueError("unexpected server response")
        return (fields[1],int(fields[2]),int(fields[3])),meta
    if side!="native":
        raise ValueError("side")
    n = 0
    while depth is None or n<depth:
        r = await bus.call(Request.GET,k,channel="fg")
        v = r.payload.value
        if (r.resptype!=Response.GET or len(v)!=100 or r.payload.version!=1
                or not r.access_meta.cache_hit_known or not r.access_meta.cache_hit):
            raise ValueError("hot GET or version")
        if depth is None:
            depth = int(v[9])
            if depth not in DEPTHS:
                raise ValueError("length")
        meta.add_jkv_meta(JKVAccessMeta(op="get",object_size=len(v),cache_hit=True))
        k = v[:9]
        seed = x^int(k[5:])
        # Avoid blocking the event loop, with just one compute worker.
        x = await asyncio.get_running_loop().run_in_executor(worker,kernel,loops,seed) if loops else kernel(0,seed)
        n += 1
    return (k,x,n),meta


def freeze(rows):
    costs = {}
    for d in DEPTHS:
        for loops in WORK:
            costs[d,loops] = {}
            for side in SIDES:
                subset = [r for r in rows if (r["depth"],r["loops"],r["side"])==(d,loops,side)]
                idle,service = [median(r["wall_ns"]/(1000*r["batch"]) for r in subset if r["batch"]==b)
                                for b in (1,8)]
                costs[d,loops][side] = (idle,service)
    def loss(t):
        return sum(s["native" if d<t else "func"][0] for (d,_),s in costs.items())
    return costs,min((*DEPTHS,9),key=loss)


async def calibrate(bus,kernel,worker):
    rows = []
    trials = [(k,d,l,b,s) for k,d in zip(CAL_ROOTS,DEPTHS) for l in WORK
              for b in (1,8) for s in SIDES]
    for rep in range(-1,7):
        random.Random(910+rep).shuffle(trials)
        for k,d,l,b,s in trials:
            target = answer(k,d,l)
            start = now()
            results = await asyncio.gather(*(execute(bus,kernel,worker,(k,d,l),s) for _ in range(b)))
            wall = now()-start
            if any(a!=target for a,_ in results):
                raise ValueError("calibration response")
            if rep>=0:
                rows.append(dict(rep=rep,root=k,depth=d,loops=l,batch=b,side=s,wall_ns=wall))
    table(OUT/"calibration.csv",rows)
    return freeze(rows)


async def arm(bus,kernel,worker,spec,items,costs,threshold):
    cap = spec["cap"]
    router = Router(spec["variant"],cap,spec["case"]!="explicit",costs,threshold)
    seq = iter(enumerate(items))
    occupancy = dict.fromkeys(SIDES,0)
    rows = []
    async def lane(j):
        quota = len(items)//cap if spec["budget"]=="lane" else len(items)
        for _ in range(quota):
            job = next(seq,None)
            if job is None:
                break
            i,item = job
            root,d,l = item
            active = tuple(occupancy.values())
            debt = tuple(router.load.values())
            begin = now()
            ticket = router.issue(j,root,d,l)
            occupancy[ticket.side] += 1
            sent = now()
            result,meta = await execute(bus,kernel,worker,item,ticket.side)
            received = now()
            update = router.finish(j,root,ticket,result[2],(received-sent)/1000,meta)
            occupancy[ticket.side] -= 1
            end = now()
            rows.append(dict(i=i,lane=j,root=root,depth=d,loops=l,side=ticket.side,
                             active=active,debt=debt,charge=ticket.charge,completion=len(rows),
                             predicted=ticket.predicted_depth,reason=ticket.reason,update=update,
                             result=result,hits=meta.cache_hits,start=begin,sent=sent,received=received,end=end))
    first = now()
    await asyncio.gather(*(lane(j) for j in range(cap)))
    last = now()
    if any(router.pending.values()) or any(any(p.pending.values()) for p in router.profiles):
        raise ValueError("unfinished samples")
    rows.sort(key=lambda r:r["i"])
    return rows,dict(spec,first=first,last=last,trace=digest(items))


def frozen_costs(path):
    with path.open() as f:
        rows = [{k:v if k=="side" else int(v) for k,v in r.items()} for r in csv.DictReader(f)]
    if (len(rows)!=224 or {(r["rep"],r["root"],r["depth"],r["loops"],r["batch"],r["side"])
                           for r in rows} != {(i,k,d,l,b,s) for i in range(7)
                            for k,d in zip(CAL_ROOTS,DEPTHS) for l in WORK for b in (1,8) for s in SIDES}
            or any(r["wall_ns"]<=0 for r in rows)):
        raise ValueError("incomplete calibration")
    return freeze(rows)


def checkpoint(dst,rep,block):
    tmp = dst/f"block-{rep}.tmp"
    with tmp.open("x") as f:
        json.dump(block,f)
    tmp.rename(dst/f"block-{rep}.json")


def restore(old,dest,mode):
    """Resume at a paired round boundary. Never mutate the earlier directory."""
    recovered = []
    for rep in range(1+max(x["rep"] for x in schedule(mode))):
        path = old/f"block-{rep}.json"
        if not path.exists():
            break
        block = json.loads(path.read_text())
        expected = [s for s in schedule(mode) if s["rep"]==rep]
        if not expected or len(block)!=len(expected):
            raise ValueError("invalid checkpoint length")
        for spec,row in zip(expected,block,strict=True):
            if not all(row[k]==v for k,v in spec.items()):
                raise ValueError("wrong checkpoint")
            name = spec["name"]+".jsonl.gz"
            src = old/"raw"/name
            if hashlib.sha256(src.read_bytes()).hexdigest()!=row["sha256"]:
                raise ValueError("changed checkpoint raw data")
            shutil.copyfile(src,dest/"raw"/name)
        checkpoint(dest,rep,block)
        recovered.extend(block)
    return recovered


async def study(tag,mode,resume=None):
    if not tag.startswith("offload-") or ROOT.name!=tag or not (ROOT/"source.json").is_file():
        raise SystemExit("use offload_cloud.py on CloudLab")
    (OUT/"raw").mkdir()
    if resume:
        if mode!="mixed-resume" or not re.fullmatch("offload-[0-9a-f]{12}",resume):
            raise ValueError("invalid checkpoint")
        old = ROOT.parent/resume/"output"
        prior = json.loads((old/"design.json").read_text())
        mode = prior["mode"]
        def hashes(path):
            return {p:h for p,h in json.loads((path/"source.json").read_text())["sha256"].items()
                    if p.startswith(("jkv/","faaspe/lib/","revision/")) and p!="revision/mixed_report.py"}
        if (prior["tag"]!=resume or mode not in MODES or hashes(old)!=hashes(OUT)
                or prior["calibration_sha256"]!=hashlib.sha256((old/"calibration.csv").read_bytes()).hexdigest()):
            raise ValueError("checkpoint source or calibration changed")
    lengths = dataset(mode)
    kernel = ctypes.CDLL(str(ROOT/"jkv/t4_work.so")).t4_work
    kernel.restype = ctypes.c_uint32
    kernel.argtypes = [ctypes.c_uint32,ctypes.c_uint32]
    bus = Bus(10000)
    try:
        with ThreadPoolExecutor(max_workers=1) as worker:
            before = await snapshot(bus,lengths,True)
            arms = []
            if resume:
                if prior["snapshot"]!=before:
                    raise ValueError("checkpoint data mismatch")
                shutil.copyfile(old/"calibration.csv",OUT/"calibration.csv")
                costs,threshold = frozen_costs(OUT/"calibration.csv")
                elapsed = prior["calibration_ns"]
                arms = restore(old,OUT,mode)
            else:
                start = now()
                costs,threshold = await calibrate(bus,kernel,worker)
                elapsed = now()-start
            design = dict(tag=tag,mode=mode,measurement="CloudLab",injected_us=0,
                          recovered_arms=len(arms),resume=resume,
                          calibration_sha256=hashlib.sha256((OUT/"calibration.csv").read_bytes()).hexdigest(),
                          model=MODEL,policy_defaults=CONFIG,threshold=threshold,calibration_ns=elapsed,
                          snapshot=before,work=WORK,calibration_roots=CAL_ROOTS,worker_threads=1,
                          calibration_batches=[1,8],calibration_warmup=1,calibration_reps=7,
                          capacity=64,heartbeat=False,cache="hot",bytes_per_value=100)
            (OUT/"design.json").write_text(json.dumps(design,indent=2))
            print("threshold",threshold,"calibration_ms",elapsed/1e6,flush=True)
            specs = list(schedule(mode))
            block = []
            for spec in specs[len(arms):]:
                items = inputs(spec,lengths)
                rows,record = await arm(bus,kernel,worker,spec,items,costs,threshold)
                for i,(x,(root,_,loops)) in enumerate(zip(rows,items,strict=True)):
                    if x["i"]!=i or x["result"]!=answer(root,lengths[root],loops):
                        raise ValueError(("output",spec,i))
                path = OUT/"raw"/(spec["name"]+".jsonl.gz")
                with gzip.open(path,"xt",compresslevel=2) as f:
                    for x in rows:
                        print(json.dumps(x,separators=(",",":")),file=f)
                record.update(sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                              answers=digest([x["result"] for x in rows]))
                arms.append(record)
                block.append(record)
                if len(arms)==len(specs) or specs[len(arms)]["rep"]!=spec["rep"]:
                    checkpoint(OUT,spec["rep"],block)
                    block = []
                if len(arms)%20==0:
                    print(len(arms),spec["name"],"verified",flush=True)
            if before!=await snapshot(bus,lengths,False):
                raise ValueError("changed snapshot")
            table(OUT/"arms.csv",arms)
            report = dict(tag=tag,mode=mode,arms=len(arms),requests=sum(r["n"] for r in arms),
                          errors=0,snapshot=before,checked="terminal key, CPU, visits, cache and store versions")
            (OUT/"verified.json").write_text(json.dumps(report,indent=2))
            print(report,flush=True)
    finally:
        await bus.close()


if __name__=="__main__":
    with (OUT/"cache.log").open("x") as log:
        cache = subprocess.Popen(["./build/cache_server"],cwd=ROOT/"jkv",stdout=log,stderr=log)
        try:
            time.sleep(.5)
            if cache.poll() is not None:
                raise RuntimeError("cache startup")
            asyncio.run(study(*sys.argv[1:]))
        finally:
            cache.terminate()
            cache.wait(timeout=10)
