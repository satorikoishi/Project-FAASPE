"""Read-only CloudLab replay of every policy decision and result before aggregation."""
from collections import defaultdict, Counter
import csv
import gzip
import hashlib
import json
from pathlib import Path
from statistics import mean
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from mixed_study import (dataset, inputs, schedule, payload, SIZE, Router,
                         answer, frozen_costs, InvocationAccessMeta, SIDES, digest)
from metrics23 import aggregate
from report import table


def check(rows, spec, arm, lengths, costs, threshold):
    cap = spec["cap"]
    items = inputs(spec,lengths)
    if (any(str(v)!=arm[k] for k,v in spec.items()) or digest(items)!=arm["trace"]
            or digest([r["result"] for r in rows])!=arm["answers"] or len(rows)!=len(items)):
        raise ValueError("manifest, trace or results changed")
    first,last = int(arm["first"]),int(arm["last"])
    counts = Counter()
    events = []
    for i,(r,item) in enumerate(zip(rows,items,strict=True)):
        root,depth,loops = item
        if (r["i"]!=i or item!=(r["root"],r["depth"],r["loops"])
                or not 0<=r["lane"]<cap or r["side"] not in SIDES):
            raise ValueError("request or lane")
        if (tuple(r["result"])!=answer(root,lengths[root],loops)
                or r["hits"]!=(lengths[root] if r["side"]=="native" else 0)):
            raise ValueError("CPU, terminal key, hits or visits")
        if not first<=r["start"]<=r["sent"]<r["received"]<=r["end"]<=last:
            raise ValueError("clock")
        counts[r["lane"]] += 1
        events.extend([(r["start"],1,i),(r["end"],0,i)])
    if spec["budget"]=="lane" and any(counts[j]!=len(rows)//cap for j in range(cap)):
        raise ValueError("uneven lane budget")
    router = Router(spec["variant"],cap,spec["case"]!="explicit",costs,threshold)
    book = {}
    peak = complete = issued = 0
    active = dict.fromkeys(SIDES,0)
    for _,begin,i in sorted(events):
        x = rows[i]
        lane,root,side = x["lane"],x["root"],x["side"]
        if begin:
            if (i!=issued or lane in book or x["active"]!=list(active.values())
                    or x["debt"]!=list(router.load.values())):
                raise ValueError("decision order or in-flight state")
            t = router.issue(lane,root,x["depth"],x["loops"])
            if ((t.side,t.reason,t.predicted_depth,t.charge)
                    !=(side,x["reason"],x["predicted"],x["charge"])):
                raise ValueError("non-reproducible policy decision")
            issued += 1
            active[side] += 1
            book[lane] = t
            peak = max(peak,len(book))
        else:
            elapsed = (x["received"]-x["sent"])/1000
            n = x["hits"]
            meta = InvocationAccessMeta(get_count=n,cache_hits=n,max_object_size=100 if n else -1)
            result = router.finish(lane,root,book.pop(lane),x["result"][2],elapsed,meta)
            if x["completion"]!=complete or result!=x["update"]:
                raise ValueError("feedback order or episode")
            active[side] -= 1
            complete += 1
    if complete!=len(rows) or book or any(active.values()) or peak!=cap:
        raise ValueError("in-flight peak or incomplete responses")
    return peak,(last-first)/1000


def latencies(rows):
    us = [(r["end"]-r["start"])/1000 for r in rows]
    p50,p95,p99 = np.percentile(us,[50,95,99])
    return dict(n=len(rows),storage=mean(r["side"]=="func" for r in rows),
                p50_us=p50,p95_us=p95,p99_us=p99,sum_us=sum(us),
                exploration=mean(r["reason"]=="explore" for r in rows),
                history=mean(r["reason"]=="history" for r in rows))


def metrics(rows,peak,wall):
    record = latencies(rows)
    ctr = Counter(x["lane"] for x in rows)
    return dict(record,peak=peak,mean_active=record["sum_us"]/wall,
                throughput=1e6*len(rows)/wall,wall_us=wall,
                choose_us=mean((x["sent"]-x["start"])/1000 for x in rows),
                update_us=mean((x["end"]-x["received"])/1000 for x in rows),
                waiting=mean(r["reason"]=="waiting" for r in rows),
                override=mean(r["reason"]=="fallback" for r in rows),
                late=mean(r["update"]=="late" for r in rows),
                installed=sum(r["update"]=="installed" for r in rows),
                cold=mean(r["reason"]=="cold" for r in rows),
                min_calls=min(ctr.values()),max_calls=max(ctr.values()))


KEYS = ["case","budget","cap","variant"]


def pairs(runs):
    out = []
    groups = defaultdict(dict)
    for r in runs:
        groups[r["case"],r["budget"],r["cap"],r["rep"]][r["variant"]] = r
    for (case,budget,cap,rep),group in groups.items():
        for v in ("Shared","Joint","Pending","History","Guarded","Twin"):
            if v not in group:
                continue
            for b,base in group.items():
                if b==v or (v=="Shared" and b!="Lane") or (v=="Twin" and b!="Storage"):
                    continue
                a = group[v]
                out.append(dict(case=case,budget=budget,cap=cap,rep=rep,variant=v,baseline=b,
                                throughput_pct=100*(a["throughput"]/base["throughput"]-1),
                                p95_saving_pct=100*(1-a["p95_us"]/base["p95_us"]),
                                p99_saving_pct=100*(1-a["p99_us"]/base["p99_us"]),
                                time_saving_pct=100*(1-a["sum_us"]/base["sum_us"])))
    keys = KEYS+["baseline"]
    summary = aggregate(out,keys)
    for row in summary:
        subset = [r for r in out if all(r[k]==row[k] for k in keys)]
        row["throughput_wins"] = sum(r["throughput_pct"]>0 for r in subset)
        row["p99_wins"] = sum(r["p99_saving_pct"]>0 for r in subset)
        row["both_wins"] = sum(r["throughput_pct"]>0 and r["p99_saving_pct"]>0 for r in subset)
    return out,summary


def plot(dest,summary):
    data = {(r["case"],r["variant"],r["cap"]):r for r in summary if r["budget"]=="total"}
    cases = sorted(set(k[0] for k in data))
    names = {"explicit":"Known length","header":"Length in first value","shift":"New keys and CPU mix"}
    fig,axs = plt.subplots(len(cases),2,squeeze=False,figsize=(9,2.8*len(cases)+1.25))
    for row,case in enumerate(cases):
        for ax,k,title,scale in zip(axs[row],("throughput","p99_us"),("Requests / s","p99 (ms)"),(1,.001)):
            for v in ("Compute","Storage","Lane","Shared","Depth","Count","Cost","Joint"):
                y = [data[case,v,c][k]*scale for c in (1,4,16,32)]
                ax.plot(range(4),y,label=v,marker="o",ms=4,lw=2.4 if v=="Joint" else 1.2)
            ax.set_xticks(range(4),[1,4,16,32])
            ax.set_title(names[case]+" · "+title,fontsize=11)
            if k=="p99_us":
                ax.set_yscale("log")
            ax.grid(alpha=.22)
            if row==len(cases)-1:
                ax.set_xlabel("Outstanding cap")
    fig.legend(*axs[0,0].get_legend_handles_labels(),ncol=4,loc="upper center",frameon=False)
    fig.tight_layout(rect=(0,.02,1,1-.65/fig.get_figheight()))
    for ext in ("pdf","png"):
        fig.savefig(dest/("mixed."+ext),dpi=150,bbox_inches="tight")
    plt.close(fig)


def confirm_plot(dest,raw,thresholds=False):
    """Show every paired round, including the duplicate storage control."""
    comparisons = [("Twin","Storage"),("Shared","Lane"),("Joint","Storage"),
                   ("Guarded","Storage"),("Guarded","Joint"),("Guarded","Depth")]
    if thresholds:
        comparisons = [("Guarded",v) for v in ("Storage","D2","D4","D8","Compute","Count")]
    cases = ("explicit","header","shift")
    fig,axes = plt.subplots(3,2,figsize=(9.2,7.6),sharex="col")
    for i,(case,label) in enumerate(zip(cases,("Known length","Header length","Less reuse + CPU shift"))):
        for j,(key,title) in enumerate((("throughput_pct","Throughput gain (%)"),
                                        ("p99_saving_pct","p99 reduction (%)"))):
            ax = axes[i,j]
            ax.axvline(0,color="#758190",lw=.9)
            for k,(v,b) in enumerate(comparisons):
                vals = [r[key] for r in raw if (r["case"],r["variant"],r["baseline"])==(case,v,b)]
                lo,mid,hi = np.percentile(vals,[25,50,75])
                color = "#657288" if k==0 else "#176986"
                ax.scatter(vals,np.linspace(k-.13,k+.13,len(vals)),c=color,s=10,alpha=.55)
                ax.plot([lo,hi],[k,k],lw=3,c=color)
                ax.scatter([mid],[k],marker="D",s=22,color="#ab3f17",zorder=3)
            ax.set_yticks(range(len(comparisons)),[v+" vs "+b if j==0 else "" for v,b in comparisons])
            ax.invert_yaxis()
            ax.tick_params(labelsize=8)
            ax.grid(axis="x",alpha=.2)
            if i==0:
                ax.set_title(title)
            if j==0:
                ax.set_ylabel(label,fontsize=9)
    fig.tight_layout(rect=(0,.05,1,.99))
    fig.text(.5,.02,"Cap 32. Dots show seven paired rounds, lines the IQR and diamonds the median. Positive favors the first policy.",
             ha="center",fontsize=9)
    for ext in ("pdf","png"):
        fig.savefig(dest/("confirm."+ext),dpi=150,bbox_inches="tight")
    plt.close(fig)


def analyze(root,dest):
    design = json.loads((root/"design.json").read_text())
    initial = json.loads((root/"verified.json").read_text())
    mode = design["mode"]
    lengths = dataset(mode)
    snapshot = digest([payload(i,lengths) for i in range(SIZE)])
    if (initial["tag"]!=design["tag"] or initial["tag"]!=Path.cwd().name
            or initial["errors"] or initial["mode"]!=mode or design["injected_us"]
            or snapshot!=design["snapshot"] or snapshot!=initial["snapshot"]):
        raise ValueError("run identity or state")
    path = root/"calibration.csv"
    costs,threshold = frozen_costs(path)
    if (threshold!=design["threshold"] or
            hashlib.sha256(path.read_bytes()).hexdigest()!=design["calibration_sha256"]):
        raise ValueError("frozen calibration")
    with (root/"arms.csv").open() as f:
        manifest = list(csv.DictReader(f))
    specs = list(schedule(mode))
    if {x.name for x in (root/"raw").glob("*.gz")}!={s["name"]+".jsonl.gz" for s in specs}:
        raise ValueError("raw file roster")
    runs,subsets = [],[]
    signatures = defaultdict(set)
    for spec,arm in zip(specs,manifest,strict=True):
        path = root/"raw"/(spec["name"]+".jsonl.gz")
        if hashlib.sha256(path.read_bytes()).hexdigest()!=arm["sha256"]:
            raise ValueError("damaged raw log")
        with gzip.open(path,"rt") as f:
            rows = list(map(json.loads,f))
        peak,wall = check(rows,spec,arm,lengths,costs,threshold)
        signatures[spec["case"],spec["rep"],spec["n"]].add((arm["trace"],arm["answers"]))
        identity = {k:spec[k] for k in KEYS+["rep"]}
        runs.append(dict(identity,**metrics(rows,peak,wall)))
        if spec["budget"]=="total":
            for label,part in (("first",rows[:len(rows)//2]),("second",rows[len(rows)//2:]),
                               ("cpu",[x for x in rows if x["loops"]]),
                               ("read",[x for x in rows if not x["loops"]])):
                if part:
                    subsets.append(dict(identity,subset=label,**latencies(part)))
    if (len(runs)!=initial["arms"] or sum(r["n"] for r in runs)!=initial["requests"]
            or any(len(s)!=1 for s in signatures.values())):
        raise ValueError("mismatched comparisons")
    dest.mkdir()
    table(dest/"frozen.csv",[dict(depth=d,loops=l,side=s,idle_us=idle,service_us=service)
          for (d,l),cost in costs.items() for s,(idle,service) in cost.items()])
    summary = aggregate(runs,KEYS)
    table(dest/"metrics.csv",runs)
    table(dest/"summary.csv",summary)
    table(dest/"subsets.csv",subsets)
    table(dest/"subsets_summary.csv",aggregate(subsets,KEYS+["subset"]))
    raw,paired = pairs(runs)
    table(dest/"paired.csv",raw)
    table(dest/"paired_summary.csv",paired)
    if mode in ("mixed-confirm","mixed-thresholds"):
        confirm_plot(dest,raw,mode=="mixed-thresholds")
    elif mode!="mixed-smoke":
        plot(dest,summary)
    report = dict(tag=initial["tag"],mode=mode,arms=len(runs),requests=initial["requests"],
                  threshold=threshold,recovered=design["recovered_arms"],
                  checks="hashes, calibration, trace, results, overlap, all decisions and feedback in order")
    (dest/"checked.json").write_text(json.dumps(report,indent=2))
    print(report,flush=True)


if __name__=="__main__":
    analyze(Path("output"),Path(sys.argv[1]))
