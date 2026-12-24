"""Offline, paired per-repetition analysis. Positive savings favor Combined."""
from statistics import median
from plot23 import read, save, plt, np
from report import table
from policies import FULL, NO_V, JOINT
from refined import COMBINED, REFINED, LIGHT, BUDGET
from metrics23 import aggregate


def render(out):
    rows = read(out/"metrics.csv")
    cases = list(dict.fromkeys(r["case"] for r in rows))
    index = {(r["case"], r["variant"], r["rep"]): r for r in rows}
    pairs = []
    for row in rows:
        c,v,i = (row[k] for k in ("case","variant","rep"))
        if v not in (FULL, NO_V, JOINT):
            continue
        target = index[c,COMBINED,i]
        pairs.append(dict(case=c,baseline=v,rep=i,**{
            k:float(row[k])-float(target[k]) for k in
            ("client_total_us","execution_total_us","client_p95_us","client_p99_us","npl")}))
    table(out/"paired_savings.csv",pairs)
    strategies = [v for v in (JOINT,FULL,NO_V,*REFINED,*LIGHT) if (cases[0],v,"0") in index]
    comparisons = []
    for c in cases:
        for v in strategies:
            for baseline in (JOINT,FULL,NO_V,COMBINED,BUDGET):
                if v == baseline or baseline not in strategies:
                    continue
                for r in rows:
                    if r["case"]==c and r["variant"]==v:
                        b = index[c,baseline,r["rep"]]
                        comparisons.append(dict(case=c,variant=v,baseline=baseline,rep=r["rep"],
                            client_saved_pct=100*(1-float(r["client_total_us"])/float(b["client_total_us"])),
                            win=int(float(r["client_total_us"])<float(b["client_total_us"])),
                            **{k:float(b[k])-float(r[k]) for k in
                               ("client_total_us","execution_total_us","client_p95_us","strategy_us","npl")}))
    table(out/"comparisons.csv",comparisons)
    groups = aggregate(comparisons,["case","variant","baseline"],ignore=("win",))
    for group in groups:
        group["wins"] = sum(r["win"] for r in comparisons if all(r[k]==group[k] for k in ("case","variant","baseline")))
    table(out/"comparisons_summary.csv",groups)
    fig,axes = plt.subplots(1,2,figsize=(11,5.2))
    for ax,k,title in zip(axes,["npl","client_total_us"],["Placement NPL","Client time / Depth+Size"]):
        matrix = []
        for v in strategies:
            values = []
            for case in cases:
                samples = [float(r[k]) / (float(index[case,JOINT,r["rep"]][k]) if k!="npl" else 1)
                           for r in rows if r["case"]==case and r["variant"]==v]
                values.append(median(samples))
            matrix.append(values)
        ax.imshow(matrix,cmap="RdBu_r",vmin=.4,vmax=1.6,aspect="auto")
        for ij,val in np.ndenumerate(matrix):
            ax.text(ij[1],ij[0],f"{val:.2f}",ha="center",va="center",
                    fontsize=8,color="white" if abs(val-1)>.38 else "black")
        ax.set_xticks(range(len(cases)),[c if c!="load" else "load*" for c in cases],rotation=45,ha="right")
        ax.set_yticks(range(len(strategies)),strategies)
        ax.set_title(title)
    fig.tight_layout(rect=(0,.06,1,1))
    (out/"figures").mkdir(exist_ok=True)
    note = "CloudLab · median across runs · lower is better."
    save(fig,out/"figures","profiler",note+(" *Injected 0/2 ms." if "load" in cases else ""))
    if (out/"cache_phases_summary.csv").exists():
        phases = read(out/"cache_phases_summary.csv")
        fig, axes = plt.subplots(1, 2, figsize=(10,4))
        for v in strategies:
            phase = {r["phase"]:r for r in phases if r["variant"]==v}
            for ax,k,factor in zip(axes,["storage_rate","client_total_us"],[100,.001]):
                ax.plot(["Cold 1","Hot","Cold 2"],[float(phase[p][k])*factor for p in ("cold1","hot","cold2")],
                        label=v,marker="o")
        axes[0].set_ylabel("Storage placement (%)")
        axes[1].set_ylabel("Client total (ms / 80 requests)")
        fig.legend(*axes[0].get_legend_handles_labels(),ncol=3,loc="lower center",fontsize=8)
        fig.tight_layout(rect=(0,.17,1,1))
        save(fig,out/"figures","cache-switch","CloudLab · first GET of distinct keys · five-run medians")
