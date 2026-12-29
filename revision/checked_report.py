"""Analyze only complete checked batches. No cross-seed oracle or fitted test thresholds."""
import sys
import json
import gzip
import hashlib
from itertools import product
from collections import defaultdict
from pathlib import Path
from statistics import median,mean
import numpy as np
from checked import (COMPUTE, STORAGE, FULL, NO_V, REUSE, DIRECT, FIXED, COST, GRAPH,
                     JOINT, SIMPLE, LEARN, REFIT, K_ONLY)
from metrics23 import aggregate, diagnostics
from report import paired, table


def index(root,design):
    entries = [json.loads(line) for line in (root/"arms.jsonl").read_text().splitlines()]
    result = {(e["case"],e["rep"],e["variant"]):e for e in entries}
    expected = {(c,i,v) for c,vs in design["cases"].items()
                for i in range(design["reps"]) for v in vs}
    if len(entries)!=len(result) or set(result)!=expected:
        raise ValueError("incomplete or duplicate batch")
    for (case,rep,v),e in result.items():
        if (e["n"] != design["copy_n" if case=="copy" else "size"] or
                e["seed"]!=design["seed_base"]+100*rep+list(design["cases"]).index(case) or
                bool(e["outputs"])!=design.get("checksum",True)):
            raise ValueError("wrong trace or verification mode")
    return result


def stats(rows):
    result = dict(n=len(rows),storage=mean(x["side"]=="storage" for x in rows),
                  redirect=mean(x["redirect"] for x in rows),
                  rounds=mean(x["rounds"] for x in rows),bytes=mean(x["wire"] for x in rows),
                  starts=sum(bool(x.get("exploration_start")) for x in rows),
                  explore=mean(x["phase"]=="explore" for x in rows),
                  override=mean(x["phase"]=="fallback" for x in rows))
    for key in ("client","controller","exec_us","decision","update"):
        values = [x[key] for x in rows]
        result[key+"_sum"] = sum(values)
        for p,val in zip((50,95,99),np.percentile(values,[50,95,99])):
            result[f"{key}_p{p}"] = float(val)
    return result


def savings(summary):
    rows = []
    grouped = defaultdict(dict)
    for r in summary:
        grouped[r["case"],r["rep"]][r["variant"]] = r
    for (c,i),arms in grouped.items():
        for v,b in product(arms,arms):
            if v==b:
                continue
            row = dict(case=c,rep=i,variant=v,baseline=b)
            for key in ("client_sum","client_p95","controller_sum","wall_us"):
                row[key] = 100*(1-arms[v][key]/arms[b][key])
            rows.append(row)
    reduced = aggregate(rows,["case","variant","baseline"])
    rng = np.random.default_rng(102413)
    for row in reduced:
        values = [r["client_sum"] for r in rows if all(row[k]==r[k] for k in ("case","variant","baseline"))]
        draws = rng.choice(values,size=(5000,len(values)))
        lo,hi = np.percentile(np.median(draws,axis=1),[2.5,97.5])
        row.update(wins=sum(v>0 for v in values),lo=lo,hi=hi)
    return rows,reduced


def analyze(root,out):
    design = json.loads((root/"design.json").read_text())
    arms = index(root,design)
    out.mkdir()
    metrics,diagnosis,phases,checks,prefixes = [],[],[],[],[]
    for c,vs in design["cases"].items():
        for rep in range(design["reps"]):
            group = [arms[c,rep,v] for v in vs]
            if len({tuple(a[k] for k in ("trace","seed","n","outputs","snapshot","final","rpn")) for a in group})!=1:
                raise ValueError("mismatched arm")
            data = {}
            for a in group:
                path = root/"raw"/(a["name"]+".gz")
                checks.append(hashlib.sha256(path.read_bytes()).hexdigest()+"  raw/"+path.name)
                with gzip.open(path,"rt") as f:
                    data[a["variant"]] = rows = list(map(json.loads,f))
                if len(rows)!=a["n"] or any(r["i"]!=i or not r["client"]>=r["controller"]>=r["exec_us"]>0
                                             for i,r in enumerate(rows)):
                    raise ValueError("invalid request or clock")
            for items in zip(*data.values(),strict=True):
                if len({tuple(r[k] for k in ("key","arg","crc","hot","gets","puts")) for r in items})!=1:
                    raise ValueError("workload or output mismatch")
            for v,rows in data.items():
                for x,left,right in zip(rows,data[COMPUTE],data[STORAGE],strict=True):
                    a,b = left["exec_us"],right["exec_us"]
                    cost = a if x["side"]=="compute" else b
                    x.update(error_final=cost>min(a,b),error_5pct=cost>1.05*min(a,b),
                             regret_us=cost-min(a,b),excluded=None if x.get("violation") is not None else "missing_expected")
                npl,accuracy = paired([r["exec_us"] for r in data[COMPUTE]],
                                      [r["exec_us"] for r in data[STORAGE]],[r["side"] for r in rows])
                info = dict(case=c,rep=rep,variant=v)
                for length in (1,5,20,100):
                    if len(rows)>=length:
                        prefix = rows[:length]
                        charge = sum(r["client"] for r in prefix)
                        prefixes.append(dict(info,calls=length,client_us=charge,
                                             analysis_us=arms[c,rep,v]["analysis_us"],
                                             storage=mean(r["side"]=="storage" for r in prefix),
                                             exploring=mean(r["phase"]=="explore" for r in prefix)))
                metrics.append(dict(info,wall_us=arms[c,rep,v]["wall_us"],npl=npl,accuracy=accuracy,
                                    error5=mean(x["error_5pct"] for x in rows),
                                    regret=sum(x["regret_us"] for x in rows),**stats(rows)))
                if v==DIRECT:
                    # The reference compute path is cached and cannot price a bypass.
                    metrics[-1].update(npl=None,accuracy=None,error5=None,regret=None)
                if v in (FULL,NO_V,REUSE,REFIT):
                    for scope,part in (("all",rows),("window",[r for r in rows if r["window_updated"]]),
                                       ("no_miss",[r for r in rows if r.get("cache_misses")==0])):
                        for tol in (0,5):
                            if part:
                                diagnosis.append(dict(info,scope=scope,**diagnostics(part,tol)))
                if c=="switch":
                    for i in range(6):
                        part = rows[(i*len(rows)+5)//6:((i+1)*len(rows)+5)//6]
                        if not all(r["hot"]==bool(i%2) for r in part):
                            raise ValueError("cache regime mismatch")
                        phases.append(dict(info,segment=i,**stats(part)))
    (out/"raw.sha256").write_text("\n".join(checks)+"\n")
    individual,summary = savings(metrics)
    table(out/"savings.csv",individual)
    table(out/"savings_summary.csv",summary)
    for name,rows,keys in [("metrics",metrics,[]),("violations",diagnosis,["scope","tolerance_pct"]),
                          ("cache",phases,["segment"]),("prefix",prefixes,["calls"])]:
        table(out/(name+".csv"),rows)
        table(out/(name+"_summary.csv"),aggregate(rows,["case","variant"]+keys))
    check = dict(tag=design["tag"],mode=design["mode"],arms=len(arms),
                 requests=sum(a["n"] for a in arms.values()),
                 validated="inputs, visits, final values and versions, clocks",
                 ordered_value_crc=design.get("checksum",True))
    (out/"verified.json").write_text(json.dumps(check,indent=2))
    print(check,flush=True)
    if design["mode"]!="smoke":
        plot(summary,out)


def plot(summary,out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    cases = list(dict.fromkeys(r["case"] for r in summary))
    fig,axes = plt.subplots(1,2,figsize=(10,4.5),sharey=True)
    for ax,b in zip(axes,(FULL,FIXED)):
        included = [v for v in (REUSE,JOINT,SIMPLE,COST,GRAPH,K_ONLY,REFIT,LEARN)
                    if any(r["variant"]==v for r in summary)]
        for j,v in enumerate(included):
            sub = [r for r in summary if r["baseline"]==b and r["variant"]==v]
            xs = np.array([r["client_sum"] for r in sub])
            ys = [cases.index(r["case"])+.12*(j-(len(included)-1)/2) for r in sub]
            ax.errorbar(xs,ys,xerr=[xs-[r["lo"] for r in sub],[r["hi"] for r in sub]-xs],
                        fmt="o",capsize=2,ms=4,label=v)
        ax.axvline(0,ls=":",color=".3")
        ax.set_yticks(range(len(cases)),cases)
        ax.set_title("Relative to "+b)
        ax.set_xlabel("Client time saved (%)")
    fig.legend(*axes[0].get_legend_handles_labels(),loc="lower center",ncol=4)
    fig.tight_layout(rect=(0,.14,1,1))
    for ext in ("pdf","png"):
        fig.savefig(out/("savings."+ext),dpi=170)
    plt.close(fig)


if __name__=="__main__":
    analyze(*map(Path,sys.argv[1:]))
