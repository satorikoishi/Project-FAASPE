"""Offline only. Pair identical requests before computing the two forced-side reference."""
import csv
import json
from pathlib import Path
import sys
import numpy as np


def paired(compute, storage, choices):
    if not len(compute) == len(storage) == len(choices):
        raise ValueError("unmatched reference")
    cost = best = correct = 0
    for c, s, side in zip(compute, storage, choices):
        selected = {"compute": c, "storage": s}[side]
        cost += selected
        best += min(c, s)
        correct += selected == min(c, s)
    return cost / best if best else None, correct / len(choices) if choices else None


def read(out, row):
    with (out / (row["run"] + ".jsonl")).open() as f:
        records = [r for r in map(json.loads, f) if r["phase"] == "measure"]
    if len(records) != int(row["n"]) or any(r["error"] or r["trace_index"] != i for i, r in enumerate(records)):
        raise ValueError("invalid log")
    return records


def table(path, rows):
    with path.open("x", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def summarize(out):
    with (out / "runs.csv").open() as f:
        rows = list(csv.DictReader(f))
    metrics, overhead = [], []
    for case, rep in sorted(set((r["case"], r["rep"]) for r in rows)):
        arms = {r["variant"]: r for r in rows if r["case"] == case and r["rep"] == rep}
        logs = {v: read(out, r) for v, r in arms.items() if v != "nolog"}
        reference = logs["local"]
        for variant, records in logs.items():
            for r, ref in zip(records, reference, strict=True):
                if any(r[k] != ref[k] for k in ("input_key", "trace_index", "input_bucket", "object_size_bytes")):
                    raise ValueError("trace mismatch")
            latency = lambda v: [r["actual_execution_latency_us"] for r in logs[v]]
            loss, acc = paired(latency("local"), latency("remote"), [r["selected_side"] for r in records])
            metrics.append(dict(run=arms[variant]["run"], case=case, rep=rep, variant=variant,
                                paired_npl=loss, accuracy=acc))
        if "nolog" in arms:
            cost = lambda v: float(arms[v]["wall_us_per_op"])
            overhead.append(dict(case=case, rep=rep, buffered_us=cost("faaspe"), off_us=cost("nolog"),
                                 difference_us=cost("faaspe")-cost("nolog")))
    table(out / "paired.csv", metrics)
    if overhead:
        table(out / "logging.csv", overhead)
    summary = []
    for case, variant in sorted(set((r["case"], r["variant"]) for r in rows)):
        result = dict(case=case, variant=variant)
        for source, keys in [(rows, ["executor_p50_us", "client_p50_us", "wall_us_per_op"]),
                              (metrics, ["paired_npl", "accuracy"])]:
            for k in keys:
                values = [float(r[k]) for r in source if r["case"] == case and r["variant"] == variant and r[k] is not None]
                result[k] = np.median(values) if values else None
                result[k + "_iqr"] = np.subtract(*np.percentile(values, [75, 25])) if values else None
        summary.append(result)
    table(out / "summary.csv", summary)


if __name__ == "__main__":
    summarize(Path(sys.argv[1]))
