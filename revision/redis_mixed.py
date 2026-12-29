"""Bounded traversal on standalone Redis. Called only inside the CloudLab adapter."""
import ast
import hashlib
import inspect
import json
import random
from statistics import median
from time import perf_counter_ns as now
from arbiter import Arbiter, PlacementLatencyModel
from profiler import Profiler
from ast_analyzer import Analyzer
from redis_study import OUT, key, checked, table

VARIANTS = ("Client","Lua","Depth2","Lookup","Arbiter","Profiler")


class Reader:
    def __init__(self,call):
        self.call = call

    def get(self,k):
        return self.call(b"GET",k)


def walk(reader,k,depth):
    for _ in range(depth):
        k = reader.get(k)
    return k


def register(c,s):
    result = Analyzer().analyze_function(ast.parse(inspect.getsource(walk)).body[0])
    if result.unsupported or result.rpn!="1 depth *":
        raise ValueError("unsafe specialization")
    arb = Arbiter(profiles={"walk":{"rpn":result.rpn}},
                  latency_model=PlacementLatencyModel.default(c,s))
    # Exhaust the declared argument domain, never use the test trace.
    lookup = {d:arb.decide("walk",{"depth":d})=="func" for d in range(1,17)}
    return result.rpn,arb,lookup


def inputs(case,seed):
    rng = random.Random(seed)
    choices = [1,2,4,8,16] if case=="uniform" else [1]*16+[2,4,8,16]
    return [(rng.randrange(1000),rng.choice(choices)) for _ in range(600)]


def run(call,script):
    reader = Reader(call)
    def execute(src,d,lua):
        if lua:
            return call(b"EVALSHA",script,b"1",src,str(d).encode())
        return walk(reader,src,d)

    start = now()
    samples = {False:[],True:[]}
    for i in range(111):
        src = key(i)
        for lua in ([True,False] if i%2 else [False,True]):
            t = now()
            value = execute(src,1,lua)
            elapsed = (now()-t)/1000
            checked(value,key(i+1))
            if i>=10:
                samples[lua].append(elapsed)
    c,s = median(samples[False]), median(samples[True])
    calibrated = now()
    rpn,arb,lookup = register(c,s)
    registered = now()
    (OUT/"frozen.json").write_text(json.dumps(dict(rpn=rpn,lookup=lookup,c=c,s=s,
        calibration_us=(calibrated-start)/1000,registration_us=(registered-calibrated)/1000,
        client_us=samples[False],lua_us=samples[True]),indent=2))
    arms,raw = [],[]
    for rep in range(5):
        for j,case in enumerate(("uniform","shallow")):
            seed = 42000+100*rep+j
            trace = inputs(case,seed)
            order = list(VARIANTS)
            random.Random(50000+seed).shuffle(order)
            paired = {}
            for variant in order:
                profile = Profiler(recheck_interval=100,explore_on_unknown=True)
                rows = []
                for i,(idx,d) in enumerate(trace):
                    src = key(idx)
                    t = now()
                    if variant=="Profiler":
                        params = {"depth":d}
                        plan = profile.choose("walk",params,arb)
                        lua = plan.placement=="func"
                    elif variant=="Arbiter":
                        lua = arb.decide("walk",{"depth":d})=="func"
                    elif variant=="Lookup":
                        lua = lookup[d]
                    elif variant=="Depth2":
                        lua = d>=2
                    else:
                        lua = variant=="Lua"
                    op = now()
                    value = execute(src,d,lua)
                    end = now()
                    if variant=="Profiler":
                        profile.record("walk",plan.placement,(end-op)/1000,plan,params,None,arb)
                    done = now()
                    checked(value,key(idx+d))
                    if variant=="Arbiter" and lua!=lookup[d]:
                        raise ValueError("lookup mismatch")
                    rows.append(dict(case=case,rep=rep,seed=seed,variant=variant,i=i,idx=idx,d=d,
                                     lua=int(lua),us=(done-t)/1000,exec_us=(end-op)/1000,
                                     explore=int(variant=="Profiler" and plan.reason=="explore")))
                raw.extend(rows)
                times = sorted(r["us"] for r in rows)
                paired[variant] = dict(case=case,rep=rep,seed=seed,variant=variant,n=len(rows),
                     lua=sum(r["lua"] for r in rows),explore=sum(r["explore"] for r in rows),
                     p50=median(times),p95=times[569],total=sum(times),
                     exec_total=sum(r["exec_us"] for r in rows))
            for v,r in paired.items():
                for b in ("Client","Lua","Depth2","Profiler"):
                    r["saved_"+b] = 100*(1-r["total"]/paired[b]["total"])
                arms.append(r)
    for i in range(1000):
        checked(reader.get(key(i)),key(i+1))
    table("raw.csv",raw)
    table("arms.csv",arms)
    summary = []
    for case in ("uniform","shallow"):
        for v in VARIANTS:
            group = [r for r in arms if r["case"]==case and r["variant"]==v]
            if len(group)!=5 or any(r["n"]!=600 for r in group):
                raise ValueError("incomplete")
            row = dict(case=case,variant=v)
            for k in ("lua","explore","p50","p95","total","exec_total","saved_Client",
                      "saved_Lua","saved_Depth2","saved_Profiler"):
                row[k] = median(r[k] for r in group)
            row["wins_Lua"] = sum(r["saved_Lua"]>0 for r in group)
            summary.append(row)
    table("summary.csv",summary)
    (OUT/"verified.json").write_text(json.dumps(dict(arms=len(arms),measurements=len(raw),
        final_ring=1000,validation="terminal key each call, final ring, Arbiter/Lookup agreement",
        raw_sha256=hashlib.sha256((OUT/"raw.csv").read_bytes()).hexdigest()),indent=2))
    print("verified",len(raw),flush=True)
