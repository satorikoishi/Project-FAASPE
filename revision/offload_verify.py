"""CloudLab post-run verification. Does not start services or change source logs."""
import csv
import gzip
import hashlib
import json
import math
import random
from collections import defaultdict
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from offload_control import Control
from offload_study import CAPS,POLICIES,START,SLO,expected,trace,check_push
from metrics23 import aggregate
from run import digest
from report import table


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def compare(actual, predicted):
    for key, value in predicted.items():
        if isinstance(value,str):
            valid = actual[key] == value
        else:
            valid = math.isclose(float(actual[key]),value,rel_tol=1e-10,abs_tol=1e-10)
        if not valid:
            raise ValueError(f"mismatch in {key}: {actual[key]} != {value}")


def counters(a,r,rows,events):
    """Recompute completed call overlap and replay the recorded controller."""
    cap, slo = int(r["cap"]), int(r["slo_us"])
    times = [x["us"] for x in rows]
    p50,p95,p99 = np.percentile(times,[50,95,99])
    peak = active = 0
    for _,delta in sorted((t,d) for x in rows for t,d in ((x["start"],1),(x["end"],-1))):
        active += delta
        peak = max(peak,active)
    if not 0<peak<=int(r["issued_peak"])<=cap:
        raise ValueError("incorrect concurrency")
    if r["variant"]=="Kayak-Loop":
        ordered = sorted(rows,key=lambda x:x["end"])
        if "start_ns" in a:
            start = int(a["start_ns"])
        elif events:
            # First matrix archived relative times only. Infer its time origin
            # from the first recorded feedback event.
            offsets = [round(float(e["elapsed_us"])*1000) for e in events]
            ends = {x["end"] for x in rows}
            earliest = min(x["start"] for x in rows)
            origins = [end-offsets[0] for end in ends if end-offsets[0]<=earliest]
            choices = [o for o in origins if all(o+dt in ends for dt in offsets)]
            if len(choices)!=1:
                raise ValueError("ambiguous feedback origin")
            start = choices[0]
        else:
            start = min(x["start"] for x in rows)
        control = Control(cap,slo,start)
        for x in ordered:
            control.record(x["end"],x["us"])
        for saved,(end,tail,win,pct,rate) in zip(events,control.events,strict=True):
            compare(saved,dict(elapsed_us=(end-start)/1000,tail_us=tail,window=win,rpc_pct=pct,
                               completions_per_ms="" if rate is None else rate))
    elif events:
        raise ValueError("unexpected controller feedback")
    metrics = dict(n=len(rows),errors=0,p50_us=p50,p95_us=p95,p99_us=p99,
                   slo_met=int(p99<=slo),observed_peak=peak,
                   storage=sum(x["storage"] for x in rows)/len(rows),
                   pushes=sum(x["pushed"] for x in rows),
                   remote_gets=sum(x["remote_gets"] for x in rows),
                   r_updates=len(events),x_updates=sum(bool(e["completions_per_ms"]) for e in events))
    if "stop_ns" in a:
        wall = (int(a["stop_ns"])-int(a["start_ns"]))/1e9
        metrics.update(throughput=len(rows)/wall,mean_active=sum(times)/1e6/wall)
    compare(r,metrics)
    return dict(name=a["name"],**metrics)


def verify(root,dest):
    design = json.loads((root/"design.json").read_text())
    if design["tag"]!=Path.cwd().name or design["injected_us"]!=0:
        raise ValueError("incorrect run or injected workload")
    arms,results = read(root/"arms.csv"),read(root/"metrics.csv")
    expected_names = {f"{case}-{cap}-{v}-{slo}-{rep}" for case in ("read","cpu")
                      for cap,v,slo in [(c,p,SLO) for c in CAPS for p in POLICIES]+[(32,"Kayak-Loop",200)]
                      for rep in range(design["reps"])}
    if len(arms)!=len(expected_names) or {a["name"] for a in arms}!=expected_names:
        raise ValueError("arm mismatch")
    checks = (root/"raw.sha256").read_text().splitlines()
    if {line.split()[1] for line in checks}!={f"raw/{name}.jsonl.gz" for name in expected_names}:
        raise ValueError("manifest mismatch")
    totals,cache,events = [],{},defaultdict(list)
    for event in read(root/"controls.csv"):
        if event["name"] not in expected_names:
            raise ValueError("unknown controller arm")
        events[event["name"]].append(event)
    for a,r in zip(arms,results,strict=True):
        case,cap,v,slo,rep = [r[k] for k in ("case","cap","variant","slo_us","rep")]
        if a["name"]!=f"{case}-{cap}-{v}-{slo}-{rep}":
            raise ValueError("unmatched metrics")
        seed = START+100*int(rep)+int(case=="cpu")
        inputs = trace(case,seed,design["n"])
        rng = random.Random(seed+1701)
        if seed!=int(a["seed"]) or digest(inputs)!=a["trace"]:
            raise ValueError("unmatched trace")
        path = root/"raw"/(a["name"]+".jsonl.gz")
        if hashlib.sha256(path.read_bytes()).hexdigest()+"  raw/"+path.name not in checks:
            raise ValueError("corrupted file")
        with gzip.open(path,"rt") as f:
            rows = list(map(json.loads,f))
        if len(rows)!=design["n"] or digest([x["answer"] for x in rows])!=a["outputs"]:
            raise ValueError("missing responses")
        for i,(x,inp) in enumerate(zip(rows,inputs,strict=True)):
            if i!=x["i"] or inp!=(x["index"],x["depth"],x["loops"]):
                raise ValueError("different inputs")
            if inp not in cache:
                cache[inp] = expected(*inp)
            if tuple(x["answer"])!=cache[inp] or x["us"]!=(x["end"]-x["start"])/1000:
                raise ValueError("result mismatch")
            if not 1<=x["limit"]<=int(cap) or x["storage"]!=(x["initial"] and not x["pushed"]):
                raise ValueError("placement mismatch")
            if v=="Storage" and not x["storage"] or v=="Remote-GET" and x["storage"]:
                raise ValueError("forced side changed")
            if v=="Kayak-Loop" and (not 0<=x["x"]<=100 or x["initial"]!=(rng.random()<x["x"]/100)):
                raise ValueError("invalid RPC fraction or decision")
            if v=="ASFP-Ready" and not x["initial"]:
                raise ValueError("missing ASFP invocation")
            gets = 0 if x["storage"] or v=="FaaSPE-Hot" else inp[1]-x["visits"]
            if x["remote_gets"]!=gets:
                raise ValueError("incorrect remote read count")
            if x["pushed"]:
                if v!="ASFP-Ready" or not x["initial"] or x["remote_gets"]+x["visits"]!=inp[1]:
                    raise ValueError("invalid pushback")
                check_push([x[k] for k in ("visits","cpu_ns","old","fresh","prior_ns","dispatch_ns")],
                           design["D_ns"],design["I_ns"],x["depth"])
        totals.append(counters(a,r,rows,events[a["name"]]))
    keys = ["case","cap","variant","slo_us"]
    numeric = [{k:(v if k in ("case","variant") else float(v)) for k,v in r.items()} for r in results]
    for saved,derived in zip(read(root/"summary.csv"),aggregate(numeric,keys),strict=True):
        compare(saved,derived)
    dest.mkdir()
    table(dest/"checks.csv",totals)
    report = dict(tag=design["tag"],arms=len(totals),requests=sum(x["n"] for x in totals),
                  pushes=sum(x["pushes"] for x in totals),wall_boundaries=all("start_ns" in a for a in arms),
                  validated="raw hashes, matched trace, CPU, terminal key, route, pushback, percentiles, overlap, feedback and summaries")
    compare(json.loads((root/"verified.json").read_text()),dict(
        requests=report["requests"],arms=len(arms),errors=0,pushes=report["pushes"],
        peak=max(t["observed_peak"] for t in totals),r_updates=sum(t["r_updates"] for t in totals),
        x_updates=sum(t["x_updates"] for t in totals),
        compute_calls=sum(round((1-t["storage"])*t["n"]) for t in totals)))
    (dest/"checked.json").write_text(json.dumps(report,indent=2))
    print(report,flush=True)
    data = {(r["case"],r["variant"],int(r["cap"])):r for r in read(root/"summary.csv")
            if int(r["slo_us"])==SLO}
    fig,axes = plt.subplots(2,3,figsize=(10,6.25))
    for i,case in enumerate(("read","cpu")):
        for ax,k,title,scale in zip(axes[i],("throughput","p99_us","storage"),
                                   ("Throughput (req/s)","p99 (ms)","Storage share (%)"),(1,.001,100)):
            for v in POLICIES:
                vals = [float(data[case,v,c][k])*scale for c in CAPS]
                ax.plot(range(len(CAPS)),vals,marker="o",markersize=3,label=v)
            ax.set_xticks(range(len(CAPS)),CAPS)
            ax.grid(alpha=.2)
            if k=="p99_us":
                ax.set_yscale("log")
            if i==0:
                ax.set_title(title)
            else:
                ax.set_xlabel("Outstanding cap")
        axes[i,0].set_ylabel(["Dependent reads","Reads and CPU"][i])
    fig.legend(*axes[0,0].get_legend_handles_labels(),loc="upper center",ncol=3,frameon=False)
    fig.tight_layout(rect=(0,.06,1,.89))
    fig.text(.5,.025,"J-KV adaptations. Kayak uses a variable window up to the cap. Only FaaSPE-Hot uses cached reads.",
             ha="center",fontsize=9)
    for ext in ("pdf","png"):
        fig.savefig(dest/("offload."+ext),dpi=155)
    plt.close(fig)


if __name__=="__main__":
    verify(Path("output"),Path(sys.argv[1]))
