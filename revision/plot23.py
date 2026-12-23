"""Replot T2/T3 from derived CSVs without rerunning a workload."""
import csv
import logging
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
from matplotlib.colors import LogNorm
import numpy as np

from policies import FULL, NO_V, JOINT, DEPTH, SIZE, COMPUTE, STORAGE, DIRECT

PALETTE = {FULL: "#00665c", NO_V: "#c34d22", JOINT: "#335aa5", DEPTH: "#8364a0",
           SIZE: "#ba861a", COMPUTE: "#515961", STORAGE: "#c33e72", DIRECT: "#6b7b3e"}
DYNAMIC = ["dynamic", "load", "khop-random", "khop-stable"]
LABELS = ["Input", "Load*", "K random", "K stable"]


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def number(row, col):
    return float(row[col]) if row[col] else np.nan


def save(fig, folder, name, note):
    fig.text(.02, .015, note, fontsize=7, color="#40474c")
    for ext in ("pdf", "png"):
        fig.savefig(folder / f"{name}.{ext}", dpi=180)
    plt.close(fig)


def render(out):
    logging.getLogger("fontTools").setLevel(logging.WARNING)
    data = {(r["case"], r["variant"]): r for r in read(out/"metrics_summary.csv")}
    if not all((c, FULL) in data for c in DYNAMIC):
        return  # smoke has no full dynamic panel
    folder = out/"figures"
    folder.mkdir(exist_ok=False)
    plt.rcParams.update({"font.size": 8, "axes.spines.top": False, "axes.spines.right": False,
                         "axes.axisbelow": True, "pdf.fonttype": 42})
    runs = data["dynamic", FULL]["runs"]
    note = f"CloudLab, 1 shard. Medians across {runs} runs. *Injected 0/2 ms storage delay."
    fig, axes = plt.subplots(1, 2, figsize=(7.16, 3.05), sharey=True)
    fig.subplots_adjust(left=.19, right=.98, bottom=.23, top=.89, wspace=.10)
    variants = (COMPUTE, STORAGE, SIZE, DEPTH, JOINT, NO_V, FULL)
    maximum = max(number(r, "npl") for (c,v), r in data.items()
                  if c.startswith(("size-", "depth-")) and v in variants)
    norm = LogNorm(1, max(1.01, maximum))
    for ax, kind, scale, unit in zip(axes, ("depth", "size"), (1, 1024), ("Access depth", "Object size (KiB)")):
        cases = sorted({c for c, _ in data if c.startswith(kind+"-")}, key=lambda v:int(v.split("-")[1]))
        scores = np.array([[number(data[c,v], "npl") for c in cases] for v in variants])
        ax.imshow(scores, aspect="auto", cmap="Blues", norm=norm)
        for (y, x), value in np.ndenumerate(scores):
            ax.text(x, y, f"{value:.2f}", va="center", ha="center", fontsize=7,
                    color="white" if norm(value) > .6 else "#152838")
        ax.set_yticks(range(len(variants)), variants, fontsize=7)
        ax.tick_params(length=0)
        ax.set_xticks(range(len(cases)), [str(int(c.split("-")[1])//scale) for c in cases])
        ax.set_xlabel(unit)
    fig.suptitle("Normalized placement loss (NPL)", fontsize=9)
    save(fig, folder, "sweeps", f"One J-KV shard. Median NPL over {runs} runs. Darker cells indicate higher loss on a common log scale.")
    fig, (left,right) = plt.subplots(1, 2, figsize=(7.16, 3.08))
    fig.subplots_adjust(left=.085, right=.98, bottom=.21, top=.75, wspace=.34)
    x = np.arange(4)
    for i, v in enumerate((DIRECT, COMPUTE, STORAGE, JOINT, NO_V, FULL)):
        pos = x+(i-2.5)*.135
        left.bar(pos, [number(data[c,v],"executor_p50_us")/1000 for c in DYNAMIC],
                 .13, color=PALETTE[v], label=v if v != DIRECT else "Remote-GET/PUT")
        if v != DIRECT:
            right.bar(pos, [number(data[c,v],"npl") for c in DYNAMIC], .13, color=PALETTE[v])
    for ax, label in zip((left,right), ("Executor p50 (ms)", "Placement loss (NPL)")):
        ax.set_xticks(x, LABELS, fontsize=7)
        ax.grid(axis="y", alpha=.24)
        ax.set_ylabel(label)
    fig.legend(*left.get_legend_handles_labels(), loc="upper center", ncol=3, frameon=False)
    save(fig, folder, "dynamic", note + " Remote bypass shown for latency only.")
    diag = {r["case"]: r for r in read(out/"diagnosis_summary.csv")
            if r["variant"] == FULL and r["scope"] == "all" and r["tolerance_pct"] == "0"}
    benefit = {r["case"]:r for r in read(out/"benefit_summary.csv")}
    fig, (left,right) = plt.subplots(1, 2, figsize=(7.16, 3.06))
    fig.subplots_adjust(left=.095, right=.98, bottom=.28, top=.78, wspace=.42)
    for i, (col, label, color) in enumerate([("precision", "Precision", "#00665c"),
                                            ("recall", "Recall", "#335aa5"),
                                            ("p_error_given_no_violation", "P(error | no violation)", "#c34d22")]):
        for j, case in enumerate(DYNAMIC):
            val = number(diag[case], col)
            pos = j+(i-1)*.24
            if np.isnan(val):
                left.text(pos, .025, "NA", rotation=90, ha="center", fontsize=6)
            elif diag[case].get(col+"_valid_runs"):
                valid = diag[case][col+"_valid_runs"]
                left.text(pos, val+.025, f"{valid}/{runs}", ha="center", fontsize=6)
            left.bar(pos, val, .22, label=label if j == 0 else None, color=color)
    left.set_ylim(0, 1.18)
    left.yaxis.set_major_formatter(PercentFormatter(1))
    left.set_ylabel("FaaSPE diagnostics")
    savings = [number(benefit[c],"saved_execution_total_us")/1000 for c in DYNAMIC]
    right.bar(x, savings, .6, color=["#00665c" if v >= 0 else "#c34d22" for v in savings])
    right.axhline(0, color="black", lw=.7)
    right.set_ylabel("NoViolation minus full (ms/run)")
    for ax in (left,right):
        ax.set_xticks(x, LABELS, fontsize=7)
        ax.grid(axis="y", alpha=.24)
    fig.legend(*left.get_legend_handles_labels(), loc="upper center", ncol=3, frameon=False)
    left.set_xticklabels([f"{name}\n{number(diag[c], 'coverage'):.0%}" for name,c in zip(LABELS, DYNAMIC)])
    save(fig, folder, "profiler", note + " Positive savings favor full.\n"
         "Percentages under labels show diagnostic coverage. Fractions mark metrics defined in only a subset of runs.")
    cold = {(r["case"],r["variant"]): r for r in read(out/"low_frequency_summary.csv")}
    fig, axes = plt.subplots(1, 2, figsize=(7.16, 3.05))
    fig.subplots_adjust(left=.10, right=.98, bottom=.23, top=.74, wspace=.36)
    for ax, col, label in zip(axes, ("first_executor_us", "total_executor_us"),
                               ("First invocation (ms)", "Cumulative latency (ms, log)")):
        for v in (COMPUTE, STORAGE, JOINT, NO_V, FULL):
            y = [number(cold[f"rare-{n}",v], col)/1000 for n in (1,5,20,100)]
            ax.plot(x, y, color=PALETTE[v], marker="o", ms=3.5, lw=1.25, label=v)
        ax.set_xticks(x, ["1","5","20","100"])
        ax.set_xlabel("Calls per function")
        ax.set_ylabel(label)
        ax.grid(axis="y", alpha=.24)
    axes[1].set_yscale("log")
    fig.legend(*axes[0].get_legend_handles_labels(), loc="upper center", ncol=5, frameon=False, fontsize=7)
    save(fig, folder, "rare", f"Measured with fresh identities, hot data, zero warmup. Median across identities then {runs} runs.")


if __name__ == "__main__":
    render(Path(sys.argv[1]))
