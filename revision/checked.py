"""CloudLab only. Blind replay with a separate requester and verified value digests."""
import ast
import base64
import csv
import gzip
import inspect
import json
import random
import sys
import textwrap
import zlib
from collections import defaultdict, deque
from contextlib import contextmanager
from multiprocessing import Process, Pipe
from statistics import median
from time import perf_counter_ns as clock

from run import ROOT, OUT, CONFIG, MODEL, session, digest, workload, StorageHeartbeatMonitor
from policies import (StudyClient, make_policy, COMPUTE, STORAGE, DIRECT, JOINT,
                      TRIGGER, FEEDBACK, NO_V, FULL, SIZE)
from refined import REUSE
from jkv_pb2 import Response
from arbiter import Arbiter, PlacementLatencyModel
from ast_analyzer import Analyzer
from observe import SIDE
from report import table

HIT, SIMPLE, FIXED, COST, GRAPH = "Hit", "Hit+Size", "Hit+Depth+Size", "CacheCost", "CacheFanout"
K_ONLY = "K-Only"
REFIT, LEARN, EARLY = "FaaSPE-Refit", "LearnedAD", "Early"
SENSITIVITY = {"Hit+Depth4+Size":4, "Hit+Depth6+Size":6}
LOCAL = (HIT,SIMPLE,FIXED,COST,GRAPH,EARLY,LEARN,*SENSITIVITY)
BASE = (COMPUTE,STORAGE,JOINT,FULL,NO_V,REUSE,HIT,SIMPLE,FIXED,COST)
# No thresholds are fit on evaluation traces.
DEPTHS = (1,2,3,4,5,6,7,8,16)
SIZES = (1024,16384,65536,131072,262144)
HIGH = 1 << 32
RAW = OUT/"raw"


class Client(StudyClient):
    checksum = True

    def _send_request(self, req):
        res = super()._send_request(req)
        if self.active and self.checksum:
            if res.resptype == Response.GET:
                self.crc = update(self.crc, res.payload.value)
            elif res.resptype == Response.FUNC:
                self.crc = res.payload.version
        return res


def update(crc,value):
    return zlib.crc32(value.encode()+b"\x00", crc)


# These are the actual local executors analyzed at registration.
def repeated(client, key, depth):
    for i in range(depth):
        _,_,ok = client.get(key)
        if not ok or client.last_get_trigger_used:
            return ok
    return True


def chain(client, key, depth):
    prefix = key.split("/")[0]+"/"
    for i in range(depth):
        link,_,ok = client.get(key)
        if not ok or client.last_get_trigger_used:
            return ok
        key = prefix+link
    return True


def graph(client,key,k):
    links,_,ok = client.get(key)
    if not ok or client.last_get_trigger_used:
        return ok
    if k==2:
        prefix = key.split("/")[0]+"/graph-"
        for neighbor in links.split():
            _,_,ok = client.get(prefix+neighbor)
            if not ok:
                return False
    return True


def copy(client,key,version):
    data,_,ok = client.get(key)
    if not ok or client.last_get_trigger_used:
        return ok
    return client.put(key.split("/")[0]+"/target",data,version)


def registration(fn):
    start = clock()
    node = ast.parse(textwrap.dedent(inspect.getsource(fn))).body[0]
    result = Analyzer().analyze_function(node)
    # The legacy analyzer sums branch bodies but omits side effects in predicates.
    for cond in (x for x in ast.walk(node) if isinstance(x,ast.If)):
        if any(isinstance(x,ast.Call) and getattr(x.func,"attr","") in ("get","put")
               for x in ast.walk(cond.test)):
            result.unsupported.append("storage access in conditional predicate")
    return dict(rpn=None if result.unsupported else result.rpn,
                unsupported=result.unsupported, analysis_us=(clock()-start)/1000)


def expected(fn,key,arg,data,checksum=True):
    if fn == graph:
        values = [data[key]]
        if arg==2:
            values.extend(data["graph-"+x] for x in data[key].split())
    elif fn == chain:
        values = []
        for _ in range(arg):
            key = data[key]
            values.append(key)
    else:
        values = [data[key]]*(1 if fn == copy else arg)
    if not checksum:
        return None,len(values),int(fn==copy)
    crc = 0
    for value in values:
        crc = update(crc,value)
    return crc,len(values),int(fn==copy)


def requester(pipe,n):
    for i in range(n):
        if pipe.recv() != i:
            raise RuntimeError("bad barrier")
        start = clock()
        pipe.send(i)
        result = pipe.recv()
        elapsed = (clock()-start)/1000
        pipe.send((result,elapsed))
    pipe.close()


@contextmanager
def barriers(n):
    parent,child = Pipe()
    p = Process(target=requester,args=(child,n))
    p.start()
    child.close()
    try:
        yield parent
    finally:
        parent.close()
        p.join(timeout=1)
        if p.is_alive():
            p.terminate()
            p.join()


def inputs(case,n,seed):
    rng = random.Random(seed)
    if case=="copy":
        return copy,{"source":base64.b64encode(rng.randbytes(1048576)).decode()},[("source",1)]*n,{"source"}
    if case=="chain":
        data = {f"list-{i}":f"list-{(i+1)%128}" for i in range(128)}
        trace = [(rng.choice(list(data)),rng.choice((1,2,4,6,8,16))) for _ in range(n)]
        return chain,data,trace,set(data)
    if case=="graph":
        _,_,snapshot = workload("khop-random",CONFIG)
        # Uniform draws from the complete projected set, no filtering by degree.
        keys = sorted(snapshot)
        trace = [(rng.choice(keys),rng.choice((1,2))) for _ in range(n)]
        needed = {key for key,k in trace}
        needed.update("graph-"+v for key,k in trace if k==2 for v in snapshot[key].split())
        data = {key:snapshot[key] for key in sorted(needed)}
        return graph,data,trace,set(data)
    data,hot,trace = {},set(),[]
    for i in range(n):
        if case=="switch":
            key,d,b = f"value-{i}",3,1024
            if (i*6//n)%2:
                hot.add(key)
        elif case=="sizes":
            d = rng.choice((1,2,3,4,6,8))
            b = 1024*rng.choice((4,12,24,32,48,80,96,112,160,192))
            key = f"value-{b}"
            hot.add(key)
        elif case=="mixed":
            d,b = rng.randint(1,8),1024
            key = f"value-{i}"
            if rng.random()<0.5:
                hot.add(key)
        else:
            raise ValueError(case)
        if key not in data:
            data[key] = chr(65+rng.randrange(26))*b
        trace.append((key,d))
    return repeated,data,trace,hot


def train(rows):
    """Minimize empirical median-cost sum, one vote per calibration cell."""
    cells = defaultdict(list)
    for r in rows:
        cells[r["depth"],r["size"],r["side"]].append(r["us"])
    def loss(d,b,storage):
        return median(cells[d,b,STORAGE if storage else COMPUTE])
    d0 = min(range(1,10),key=lambda t:sum(loss(d,1024,d>=t) for d in DEPTHS if d<=8))
    floors = {}
    for d in DEPTHS:
        candidates = (0,) + tuple(b+1 for b in SIZES[:-1]) + (HIGH,)
        floors[d] = min(candidates,key=lambda t:sum(loss(d,b,b>=t) for b in SIZES))
    refit = dict(linear_start_depth=MODEL["linear_start_depth"],
                 small_depth_cache_latency_us={d:loss(d,1024,False) for d in (1,2,3)},
                 storage_base_latency_us=median(loss(d,1024,True) for d in DEPTHS),
                 cache_object_size_latency_us=[dict(max_bytes=b,latency_us=loss(1,b,False)) for b in SIZES])
    return dict(d=d0,unknown="native",floors=floors,refit=refit)


def calibration(client,samples):
    start = clock()
    data = {b:"A"*b for b in SIZES}
    for b,value in data.items():
        if not client.put(f"1:t01-train/value-{b}",value,1):
            raise RuntimeError("training init")
    rows = []
    # One discarded warm traversal on each path, balanced randomized order.
    order = [(d,b,v) for d in DEPTHS for b in SIZES for v in (COMPUTE,STORAGE)]
    for i in range(-1,samples):
        random.Random(70211+i).shuffle(order)
        for d,b,v in order:
            key = f"1:t01-train/value-{b}"
            client.crc = 0
            client.begin(d,False)
            t = clock()
            ok = repeated(client,key,d) if v==COMPUTE else client.func("T1",f"{key} {d}")
            us = (clock()-t)/1000
            client.active = False
            if not ok or (client.checksum and client.crc!=expected(repeated,"key",d,{"key":data[b]})[0]):
                raise ValueError("training semantics")
            if i>=0:
                rows.append(dict(depth=d,size=b,side=v,us=us,rep=i))
    frozen = train(rows)
    frozen["wall_us"] = (clock()-start)/1000
    table(OUT/"calibration.csv",rows)
    (OUT/"frozen.json").write_text(json.dumps(frozen,indent=2))
    return frozen


def rule(v,depth,k,frozen):
    # Every tag authorizes a redirect on a miss. A hit uses only local facts.
    threshold, fanout = HIGH,0
    if v == SIMPLE:
        threshold = CONFIG["trigger_bytes"]
    elif v == FIXED or v in SENSITIVITY:
        cut = SENSITIVITY.get(v,frozen["d"])
        threshold = 0 if depth is not None and depth>=cut else CONFIG["trigger_bytes"]
    elif v in (COST,GRAPH,EARLY,LEARN):
        threshold = frozen["floors"].get(depth,CONFIG["trigger_bytes"])
        if v == GRAPH and depth is None and k==2:
            fanout = frozen["d"]
    elif v != HIT:
        raise ValueError(v)
    return f"route {threshold} {fanout}"


class DepthHistory:
    """Per-function history for the two-valued input of unsupported functions."""
    def __init__(self):
        self.counts = defaultdict(lambda:deque(maxlen=9))

    def predict(self,arg):
        samples = self.counts.get(arg)
        return median(samples) if samples else None

    def add(self,arg,meta,stats):
        visits = meta.get_count-int(meta.trigger_used)+stats["storage_gets"]
        visits += meta.put_count+stats["storage_puts"]
        self.counts[arg].append(visits)


def arm(client,case,spec,variant,rep,seed,serial,frozen):
    fn,data,trace,hot = spec
    prefix = f"1:t01-{serial:06d}/"
    client.clear()
    for k,v in data.items():
        if not client.put(prefix+k,v,1):
            raise RuntimeError("init failed")
    if len(hot)!=len(data):
        client.clear()
        for k in sorted(hot):
            if client.get(prefix+k)!=(data[k],1,True):
                raise ValueError("hot key mismatch")
    client.direct = variant==DIRECT
    reg = registration(fn)
    profile = {"f":{"rpn":reg["rpn"]}} if reg["rpn"] else {"unused":{"rpn":"1"}}
    model = frozen["refit"] if variant==REFIT else MODEL
    arb = Arbiter(profiles=profile,latency_model=PlacementLatencyModel.from_dict(model))
    history = DepthHistory() if variant==LEARN and not reg["rpn"] else None
    base = FULL if variant==REFIT else variant
    local = variant in LOCAL
    policy = None if local or variant==K_ONLY else make_policy(base,CONFIG,frozen)
    mon = StorageHeartbeatMonitor("","",enabled=True,manual=True)
    mon.attach_client(client)
    name = f"{case}-{rep}-{variant}"
    rows = []
    # Requester starts its clock only after the preceding observation is logged.
    with barriers(len(trace)) as pipe:
        start_wall = clock()
        for i,(item,arg) in enumerate(trace):
            if i%50==0 and not mon.sample_once(0):
                raise RuntimeError("heartbeat")
            arg = i+1 if fn==copy else arg
            pipe.send(i)
            if pipe.recv()!=i:
                raise RuntimeError("request index")
            start = clock()
            key = prefix+item
            params = {"k" if fn==graph else "depth":arg,"storage_load_us":mon.latest_load_us()}
            client.crc = 0 if client.checksum else None
            meta = client.begin(arg,local or base in TRIGGER)
            if variant==K_ONLY:
                # Strong input-only graph control. No neighbor inspection or redirect.
                side = "func" if arg==2 else "native"
                depth = None
            elif local:
                depth = None if variant in (HIT,SIMPLE) else arb.access_depth("f",params)
                if history is not None:
                    depth = history.predict(arg)
                client.safe_tag = rule(variant,depth,arg,frozen)
                side = ("func" if variant in (EARLY,LEARN) and depth is not None
                        and depth>=frozen["d"] else "native")
            else:
                client.safe_tag = "safe"
                plan = policy.choose("f",params,arb)
                side = plan.placement
            op = clock()
            ok = fn(client,key,arg) if side=="native" else client.func("T1",f"{key} {arg}")
            end = clock()
            client.active = False
            final = "func" if meta.trigger_used else side
            elapsed = (end-op)/1000
            if policy is not None:
                policy.record("f",final,elapsed,plan,params,meta,arb)
            if history is not None:
                history.add(arg,meta,client.stats)
            done = clock()
            pipe.send((ok,client.crc))
            received,rtt = pipe.recv()
            crc,gets,puts = expected(fn,item,arg,data,client.checksum)
            actual = (meta.get_count-int(meta.trigger_used)+client.stats["storage_gets"],
                      meta.put_count+client.stats["storage_puts"])
            if received!=(True,crc) or actual!=(gets,puts):
                raise ValueError((name,i,received,crc,actual,gets,puts))
            if variant in (COMPUTE,STORAGE,DIRECT) and (meta.trigger_used or
                    (final=="func")!=(variant==STORAGE)):
                raise ValueError("forced side changed")
            if variant==DIRECT and (meta.cache_hits or meta.cache_misses!=gets):
                raise ValueError("direct bypass")
            if local and item not in hot and side=="native" and not meta.trigger_used:
                raise ValueError("cache miss failed to route")
            if fn==repeated and variant==COMPUTE and meta.cache_misses!=int(item not in hot):
                raise ValueError("incorrect cache state")
            row = dict(i=i,key=item,arg=arg,crc=crc,gets=gets,puts=puts,side=SIDE[final],
                       initial=SIDE[side],redirect=bool(meta.trigger_used),hot=item in hot,
                       cache_hits=meta.cache_hits,cache_misses=meta.cache_misses,
                       ad=depth if policy is None else plan.access_depth,load_us=params["storage_load_us"],
                       controller=(done-start)/1000,exec_us=elapsed,client=rtt,
                       decision=(op-start)/1000,update=(done-end)/1000,
                       rounds=client.stats["serial_rounds"],wire=client.stats["request_bytes"]+client.stats["response_bytes"],
                       phase="normal" if policy is None else plan.reason)
            if base in FEEDBACK:
                row.update(policy.details("f",plan,elapsed))
            rows.append(row)
        wall = (clock()-start_wall)/1000
    client.direct = False
    client.clear()
    state = {}
    for k,val in data.items():
        if client.get(prefix+k)!=(val,1,True):
            raise ValueError("source mutated")
        state[k]=(val,1)
    if fn==copy:
        if client.get(prefix+"target")!=(data["source"],len(trace),True):
            raise ValueError("bad final copy")
        state["target"]=(data["source"],len(trace))
    with gzip.open(RAW/(name+".gz"),"xt",compresslevel=2) as out:
        for r in rows:
            print(json.dumps(r,separators=(",",":")),file=out)
    return dict(name=name,case=case,variant=variant,rep=rep,seed=seed,n=len(trace),
                wall_us=wall,trace=digest(trace),snapshot=digest([data,sorted(hot)]),final=digest(state),
                outputs=digest([r["crc"] for r in rows]) if client.checksum else None,**reg)


def design(mode):
    if mode=="learn":
        return ["switch","mixed","sizes","graph","chain","copy"],5,400
    if mode=="long":
        return ["mixed","switch","chain","graph","sizes"],5,1000
    return ["switch","mixed","sizes","graph","chain","copy"],*( (2,12) if mode=="smoke" else (6,240) )


def variants(case,mode="main"):
    if mode in ("lean","learn"):
        return [COMPUTE,STORAGE,JOINT,FULL,REFIT,NO_V,REUSE,FIXED,COST,LEARN,
                *([GRAPH,K_ONLY,EARLY] if case=="graph" else [])]
    if mode=="long":
        return [COMPUTE,STORAGE,JOINT,FULL,NO_V,REUSE,FIXED,COST,
                *([GRAPH,K_ONLY] if case=="graph" else SENSITIVITY)]
    return [*BASE,*([GRAPH] if case=="graph" else []),*([DIRECT] if case in ("chain","copy","graph") else [])]


def run(mode,tag):
    if ROOT.name!=tag or not tag.startswith("checked-") or not (ROOT/"source.json").exists():
        raise SystemExit("use cloudlab.py")
    cases,reps,n = design(mode)
    RAW.mkdir()
    base = {"smoke":5100,"main":31000,"long":77000,"lean":31000,"learn":93000}[mode]
    (OUT/"design.json").write_text(json.dumps(dict(mode=mode,tag=tag,seed_base=base,reps=reps,
        size=n,copy_n=4 if mode=="smoke" else 20,prewarm=0,model=MODEL,config=CONFIG,
        cases={c:variants(c,mode) for c in cases},clock="us, requester pipe, per-call ready barrier",
        injected_us=0,heartbeat_every=50,checksum=mode!="lean"),indent=2))
    with session(tag,CONFIG,"checked",client_type=Client,trigger=True) as client:
        client.checksum = mode!="lean"
        frozen = calibration(client,2 if mode=="smoke" else 11)
        print("frozen",frozen,flush=True)
        serial = 0
        for rep in range(reps):
            for j,case in enumerate(cases):
                seed = base+100*rep+j
                size = (4 if mode=="smoke" else 20) if case=="copy" else n
                spec = inputs(case,size,seed)
                order = variants(case,mode)
                random.Random(seed+90000).shuffle(order)
                check = None
                for v in order:
                    serial += 1
                    rec = arm(client,case,spec,v,rep,seed,serial,frozen)
                    sig = tuple(rec[k] for k in ("trace","snapshot","outputs","final","rpn"))
                    if sig!=check and check is not None:
                        raise ValueError("state or trace mismatch")
                    check = sig
                    with (OUT/"arms.jsonl").open("a") as f:
                        print(json.dumps(rec),file=f)
                print(rep,case,serial,"verified",flush=True)


if __name__=="__main__":
    run(*sys.argv[1:])
