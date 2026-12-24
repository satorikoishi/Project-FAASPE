"""Offline, paired per-repetition analysis. Positive savings favor Combined."""
from statistics import median
from plot23 import read, save, plt, np
from report import table
from policies import FULL, NO_V, JOINT
from refined import COMBINED, REFINED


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
    strategies = [v for v in (JOINT,FULL,NO_V,*REFINED) if (cases[0],v,"0") in index]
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
    save(fig,out/"figures","profiler","CloudLab · median across runs · lower is better. *Injected 0/2 ms." if "load" in cases else "CloudLab · held-out inputs · median across runs · lower is better.")
