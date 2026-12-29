"""Replot T4 summaries on CloudLab. Refuse to overwrite an earlier set of figures."""
import csv
import logging
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
import numpy as np

logging.getLogger("fontTools").setLevel(logging.WARNING)
C,S,F,H,D = "Compute-Side","Storage-Side","FaaSPE","FaaSPE-NoHeartbeat","Depth+Size"
colors = {C:"#445461",S:"#b93a67",F:"#00736b",H:"#b34b11",D:"#3058b0"}


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def num(r,k):
    return float(r[k]) if r[k] else np.nan


def save(fig,folder,name,caption):
    fig.text(.025,.015,caption,fontsize=7,color="#38464b")
    for ext in ("png","pdf"):
        fig.savefig(folder/(name+"."+ext),dpi=175)
    plt.close(fig)


def scaling(rows, folder):
    data = {(r["variant"],int(r["outstanding"]),r["phase"]):r for r in rows if r["case"]=="dynamic"}
    counts = [1,4,16,32]
    if not all((v,n,phase) in data for v in colors for n in counts for phase in ("idle","high")):
        return
    fig, axes = plt.subplots(2,3,figsize=(7.16,4.35))
    fig.subplots_adjust(top=.78,left=.10,right=.98,bottom=.15,hspace=.52,wspace=.45)
    for j,(key,title,factor) in enumerate([("throughput","Goodput (req/s)",1),
                                           ("client_p95_us","Client p95 (ms)",.001),
                                           ("storage_ratio","Storage share",1)]):
        for i,phase in enumerate(("idle","high")):
            ax = axes[i,j]
            for v,color in colors.items():
                y = [num(data[v,n,phase],key)*factor for n in counts]
                ax.plot(range(4),y,label=v,color=color,marker="o",markersize=3,lw=1.35,
                        ls="--" if v in (H,S) else "-")
            ax.set_xticks(range(4),counts)
            ax.grid(axis="y",alpha=.22)
            if j==2:
                ax.set_ylim(-.05,1.05)
                ax.yaxis.set_major_formatter(PercentFormatter(1))
            if not i:
                ax.set_title(title,fontsize=8)
            if not j:
                ax.set_ylabel("No background" if not i else "High load")
            if i:
                ax.set_xlabel("Outstanding requests")
    fig.legend(*axes[0,0].get_legend_handles_labels(),loc="upper center",ncol=3,frameon=False)
    save(fig,folder,"concurrency","Dynamic Input, one shard. Run medians. Rates count successful completions within each phase.")


def switching(rows,folder):
    fig,axes = plt.subplots(2,2,figsize=(7.16,4.15),sharex=True)
    fig.subplots_adjust(left=.11,right=.97,top=.84,bottom=.16,hspace=.22,wspace=.33)
    data = {(r["variant"],int(r["bin"])):r for r in rows if r["case"]=="deep" and r["outstanding"]=="4"}
    if not all((v,i) in data for v in (F,H) for i in range(30)):
        plt.close(fig)
        return
    dt = num(data[F,1],"seconds")
    x = (np.arange(30)+.5)*dt
    for ax,key,title in zip(axes.flat,("queue_us","heartbeat_us","latency_us","storage_ratio"),
                            ("Background queue (ms)","Heartbeat RTT (ms)","Client latency (ms)","Storage share")):
        ax.axvspan(10*dt,20*dt,color="#f3e5d2")
        ax.grid(axis="y",alpha=.2)
        for v in (F,H):
            y = np.array([num(data[v,i],key) for i in range(30)])
            if np.isfinite(y).any():
                ax.plot(x,y if key=="storage_ratio" else y/1000,label=v,color=colors[v],lw=1.3,
                        ls="--" if v==H else "-",marker=".",ms=3)
        if key=="storage_ratio":
            ax.set_ylim(-.05,1.05)
            ax.yaxis.set_major_formatter(PercentFormatter(1))
        ax.set_ylabel(title)
        ax.set_xlim(0,30*dt)
    for ax in axes[-1]:
        ax.set_xlabel("Elapsed time (s)")
    fig.legend(*axes[0,0].get_legend_handles_labels(),loc="upper center",ncol=2,frameon=False)
    rates = "/".join(str(int(num(data[F,k],"target"))) for k in (0,10,20))
    save(fig,folder,"switching",f"Deep reads, 4 outstanding. Target {rates} FUNC/s. Shaded interval is high load. Gaps indicate no sample.")


def heterogeneous(rows,folder):
    groups = ["equal","slow-storage","slow-compute"]
    labels = ["Equal","Storage limited","Compute limited"]
    data = {(r["group"],int(r["depth"]),int(r["loops"]),r["variant"]):r
            for r in rows if r["size"]=="1024"}
    work = sorted({k[2] for k in data})
    depths = sorted({k[1] for k in data})
    if len(work)!=2 or len(depths)<3:
        return
    variants = [v for v in ("Arbiter-Only","Arbiter-Delta",F,"FaaSPE-Delta")
                if any(k[3]==v for k in data)]
    fig,axes = plt.subplots(2,3,figsize=(7.16,3.6),sharex=True,sharey=True)
    fig.subplots_adjust(left=.18,right=.98,top=.83,bottom=.18,wspace=.07,hspace=.23)
    for i,w in enumerate(work):
        for j,group in enumerate(groups):
            ax = axes[i,j]
            matrix = np.array([[num(data[group,d,w,v],"error_5pct") for d in depths] for v in variants])
            ax.imshow(matrix,vmin=0,vmax=1,cmap="Blues",aspect="auto")
            for (r,c),value in np.ndenumerate(matrix):
                ax.text(c,r,f"{value:.0%}" if np.isfinite(value) else "NA",fontsize=6.5,
                        ha="center",va="center",color="white" if value>.55 else "#132b41")
            ax.tick_params(length=0)
            ax.set_xticks(range(len(depths)),depths)
            ax.set_yticks(range(len(variants)),variants,fontsize=7)
            if not i:
                ax.set_title(labels[j],fontsize=8)
            if not j:
                ax.set_ylabel(["Light","Heavy"][i])
            if i:
                ax.set_xlabel("Access depth")
    fig.suptitle("Placement error with 5% tolerance",fontsize=10)
    save(fig,folder,"heterogeneity","1 KiB, one outstanding request. Median error vs. forced-side references. Darker cells indicate more errors.")


def feedback(out):
    folder = out/"figures"
    folder.mkdir()
    rows = read(out/"load_summary.csv")
    fig,axs = plt.subplots(1,2,figsize=(10,4))
    for ax,case in zip(axs,["deep-0.5","deep-1.5"]):
        for v in ("Depth+Size","FaaSPE","FaaSPE-NoViolation","AdaptiveOverride","Combined"):
            stage = {r["phase"]:float(r["client_p95_us"])/1000
                     for r in rows if r["case"]==case and r["variant"]==v}
            ax.plot(["25/s","260/s","25/s "],[stage[k] for k in ("low1","high","low2")],
                    marker="o",label=v)
        ax.set_yscale("log")
        ax.set_title(case.split("-")[1]+" s / stage")
        ax.set_ylabel("Client p95 (ms)")
    fig.legend(*axs[0].get_legend_handles_labels(),loc="lower center",ncol=5,fontsize=9)
    fig.tight_layout(rect=(0,.1,1,1))
    for ext in ("png","pdf"):
        fig.savefig(folder/("feedback."+ext),dpi=180)
    plt.close(fig)


def signal(out):
    folder = out/"figures"
    folder.mkdir()
    rows = read(out/"load_summary.csv")
    fig,axes = plt.subplots(1,3,figsize=(11,4))
    stages = ["idle","low1","high","low2"]
    for ax,k,label in zip(axes,["throughput","client_p95_us","storage_ratio"],
                          ["Goodput (req/s)","Client p95 (ms)","Storage share"]):
        for v in sorted({r["variant"] for r in rows}):
            data = {r["phase"]:num(r,k) for r in rows if r["variant"]==v}
            ax.plot(range(4),[data[p]/(1000 if k=="client_p95_us" else 1) for p in stages],
                    marker=".",lw=1.3,label=v)
        if k=="client_p95_us":
            ax.set_yscale("log")
        ax.set_xticks(range(4),["Idle","Low 1","High","Low 2"])
        ax.set_ylabel(label)
    fig.legend(*axes[0].get_legend_handles_labels(),loc="upper center",ncol=5,fontsize=9)
    fig.tight_layout(rect=(0,.06,1,.87))
    save(fig,folder,"signal","Four lanes, eight hot reads. Idle is a separate trial. All policies probe every 50 ms. Medians of five runs.")


def render(out):
    plt.rcParams.update({"font.size":8,"pdf.fonttype":42,"axes.spines.right":False,"axes.spines.top":False})
    folder = out/"figures"
    folder.mkdir()
    if (out/"load_summary.csv").exists():
        scaling(read(out/"load_summary.csv"),folder)
        switching(read(out/"timeline_summary.csv"),folder)
    if (out/"cpu_summary.csv").exists():
        heterogeneous(read(out/"cpu_summary.csv"),folder)


if __name__ == "__main__":
    render(Path(sys.argv[1]))
