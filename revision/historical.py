"""Reconstruct auditable Fig. 6a columns and Table V counters, never infer missing medians."""
import argparse
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from report import table

RESULTS = Path(__file__).resolve().parents[1] / "faaspe/results"
APPS = ["auth", "calc-avg", "user-follow", "file-replicator", "k-hop", "list-traversal"]
# PDF text operands only. See cloudlab.check() for the extractor and audit.md for provenance.
LABELS = {"file-replicator": ["33", "40"], "k-hop": ["78", "80"]}
EXPERIMENTS = ["placement-trace-depth-size-mixed-20260621", "dynamic-storage-load-20260620",
               "khop-trace-faaspe-explore-20260620", "khop-trace-stable-20260621"]


def rows(path):
    with path.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def historical(out, archive=None):
    out.mkdir(parents=True, exist_ok=False)
    columns = []
    for app in APPS:
        source = f"{app}-remote/{app}.csv"
        original = rows(RESULTS / source)
        alias = "local" if app in ("auth", "calc-avg", "list-traversal") else "remote"
        for variant in (alias, "kayak", "asfp", "anna", "pocket"):
            external = variant in ("anna", "pocket")
            label = ""
            if external:
                path = f"real-app/{app}/exec_latency.csv"
                values = rows(archive / path) if archive and (archive / path).is_file() else []
                selected = [(i, r) for i, r in enumerate(values, 2) if variant in r["ARGS"]]
                if selected and selected[0][1].get("TIME_UNIT") != "ms":
                    raise ValueError(f"Confirm TIME_UNIT for {path}")
                if app in LABELS:
                    label = LABELS[app][int(variant == "pocket")]
            else:
                path = source
                selected = [(i, r) for i, r in enumerate(original, 2)
                            if r["access"] == "hot" and r["strategy"] == variant
                            and (app != "list-traversal" or r["name"] == "2")]
            value = selected[0][1]["MEDIAN" if external else "median"] if selected else None
            if value and label and str(int(float(value))) != label:
                raise ValueError(f"PDF and CSV disagree for {app} {variant}")
            if variant == alias:
                base = float(value)
            columns.append(dict(app=app, variant=variant, source=path,
                                line=selected[0][0] if selected else None, matches=len(selected),
                                median_ms=value, pdf_label_ms=label,
                                reduction_pct=100*(1-base/float(value)) if value and variant != alias else None,
                                status={"pocket":"reported simulation", "anna":"reported deployment"}.get(
                                    variant, "archived proxy")))
    table(out / "fig6a_sources.csv", columns)
    fig, (ax, notes) = plt.subplots(1, 2, figsize=(7.16, 2.9), gridspec_kw={"width_ratios":[3, 1.23]})
    fig.subplots_adjust(left=.075, right=.985, bottom=.29, top=.79, wspace=.14)
    for offset, (variant, color) in enumerate(zip(("Fixed side", "Kayak proxy", "ASFP proxy"),
                                                ("#21556d", "#d98531", "#78afa1"))):
        ax.bar([i+(offset-1)*.25 for i in range(6)],
               [float(r["median_ms"]) for r in columns[offset::5]], width=.23, label=variant, color=color)
    ax.set_xticks(range(6), ["Auth", "Calc-avg", "User-follow", "File copy", "K-hop", "List (2)"],
                  fontsize=8, rotation=24, ha="right")
    ax.tick_params(axis="y", labelsize=8)
    ax.set_ylabel("Hot median (ms)", fontsize=9)
    ax.legend(loc="lower center", bbox_to_anchor=(.5, 1.01), ncol=3, fontsize=7, frameon=False)
    ax.spines["right"].set_visible(False)
    ax.spines["top"].set_visible(False)
    notes.axis("off")
    labels = []
    for y, (app, values) in zip((.90, .34), LABELS.items()):
        labels.append(notes.text(.03, y, app.capitalize(), fontweight="bold", fontsize=9))
        for j, (system, value) in enumerate(zip(("Cloudburst", "Pocket (sim.)"), values)):
            labels.append(notes.text(.03, y-.17*(j+1), f"{system}    {value} ms", fontsize=8))
    notes.set_title("PDF labels only", fontsize=9, loc="left", pad=12)
    fig.text(.5, .035, "Historical proxies. External labels are truncated. Raw external medians are not inferred.",
             ha="center", fontsize=7)
    fig.canvas.draw()
    boxes = [label.get_window_extent() for label in labels]
    if any(a.overlaps(b) for i, a in enumerate(boxes) for b in boxes[:i]):
        raise ValueError("overlapping annotations")
    fig.savefig(out / "fig6a_audit.pdf")
    fig.savefig(out / "fig6a_audit.png", dpi=180)
    plt.close(fig)
    counters = []
    for exp in EXPERIMENTS:
        path, = (RESULTS / "revision" / exp).glob("*oracle_metrics.csv")
        for r in rows(path):
            if r["variant"] not in ("faaspe","local","remote","static-only","arbiter-only","runtime-only"):
                continue
            counters.append(dict(source=exp, variant=r["variant"], n=r["num_op"],
                                 completed=r["profiler_fallback_count"],
                                 completed_pct=100*int(r["profiler_fallback_count"])/int(r["num_op"]),
                                 match_pct=100*float(r["placement_correct_rate"]),
                                 legacy_regret=r["normalized_regret"], oracle_s=r["oracle_total_time_s"]))
    table(out / "table_v_audit.csv", counters)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    historical(args.out, args.archive)
