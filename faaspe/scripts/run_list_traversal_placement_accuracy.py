#!/usr/bin/env python3
import argparse
import csv
import sys
from datetime import datetime
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent))

import runner


FUNC_NAME = "list-traversal"
DEPTHS = (1, 2, 4, 8)
STRATEGY_TO_SIDE = {
    "local": "compute",
    "remote": "storage",
}
SUMMARY_FIELDS = [
    "case_id",
    "rep",
    "oracle_side",
    "oracle_latency",
    "faaspe_selected_side",
    "placement_correct",
    "faaspe_latency",
    "normalized_latency",
]


def read_latest_csv_row(path):
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise RuntimeError(f"no rows in {path}")
    return rows[-1]


def side_from_counts(row):
    native_count = int(row.get("native_count") or 0)
    func_count = int(row.get("func_count") or 0)
    if native_count >= func_count:
        return "compute"
    return "storage"


def run_one(args, output_dir, depth, rep, label, strategy, invocation_log_enabled=False):
    case_id = f"depth{depth}-hot"
    run_id = f"{case_id}__{label}__rep{rep}"
    local_suffix = f"-{run_id}"
    container_result_dir = f"/usr/src/app/results/{run_id}"
    results_root = (runner.FAASPE_DIR / "results").resolve()
    extra = {
        "ACCESS": "hot",
        "DEPTH": depth,
        "FAASPE_RESULT_DIR": container_result_dir,
        "FAASPE_RANDOM_SEED": args.seed + rep * 1000 + depth,
        "_local_dir": str(output_dir.relative_to(results_root)),
        "_local_suffix": local_suffix,
        "_container_result_dir": container_result_dir,
    }
    if strategy == "faaspe":
        extra.update(
            {
                "FAASPE_PROFILER_ENABLED": "1",
                "FAASPE_FALLBACK_ENABLED": "1",
            }
        )
    if invocation_log_enabled:
        extra.update(
            {
                "FAASPE_INVOCATION_LOG_ENABLED": "1",
                "FAASPE_INVOCATION_LOG_PATH": f"{container_result_dir}/invocations.jsonl",
                "_fetch_invocations": True,
            }
        )

    print(f"running {run_id}")
    runner.remote_run(FUNC_NAME, args.num_operations, strategy, **extra)
    return {
        "csv": output_dir / f"{FUNC_NAME}{local_suffix}.csv",
        "jsonl": output_dir / f"{FUNC_NAME}{local_suffix}.jsonl",
    }


def summarize_case(case_id, rep, artifacts):
    local_row = read_latest_csv_row(artifacts["local"]["csv"])
    remote_row = read_latest_csv_row(artifacts["remote"]["csv"])
    faaspe_latency_row = read_latest_csv_row(artifacts["faaspe_latency"]["csv"])
    local_latency_us = float(local_row["median"]) * 1000.0
    remote_latency_us = float(remote_row["median"]) * 1000.0

    if local_latency_us <= remote_latency_us:
        oracle_side = STRATEGY_TO_SIDE["local"]
        oracle_latency = local_latency_us
    else:
        oracle_side = STRATEGY_TO_SIDE["remote"]
        oracle_latency = remote_latency_us

    faaspe_selected_side = side_from_counts(faaspe_latency_row)
    faaspe_latency = float(faaspe_latency_row["median"]) * 1000.0

    return {
        "case_id": case_id,
        "rep": rep,
        "oracle_side": oracle_side,
        "oracle_latency": oracle_latency,
        "faaspe_selected_side": faaspe_selected_side,
        "placement_correct": int(faaspe_selected_side == oracle_side),
        "faaspe_latency": faaspe_latency,
        "normalized_latency": faaspe_latency / oracle_latency if oracle_latency else 0.0,
    }


def write_summary(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=SUMMARY_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(
        description="Run CloudLab list-traversal placement-accuracy experiment from this PC."
    )
    parser.add_argument("--num-operations", type=int, default=1000)
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--seed", type=int, default=20260612)
    parser.add_argument("--output-dir", default="")
    parser.add_argument("--skip-build", action="store_true")
    args = parser.parse_args()

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    results_root = runner.FAASPE_DIR / "results"
    output_dir = Path(args.output_dir) if args.output_dir else results_root / f"placement-accuracy-list-traversal-{stamp}"
    if not output_dir.is_absolute():
        output_dir = results_root / output_dir
    output_dir = output_dir.resolve()
    try:
        output_dir.relative_to(results_root.resolve())
    except ValueError as exc:
        raise SystemExit(f"--output-dir must be inside {results_root}") from exc
    output_dir.mkdir(parents=True, exist_ok=True)

    if not args.skip_build:
        servers = [node.conn_addr() for node in runner.read_nodes()]
        runner.update_build(servers, FUNC_NAME)

    summary_rows = []
    for rep in range(args.repetitions):
        for depth in DEPTHS:
            case_id = f"depth{depth}-hot"
            artifacts = {
                "local": run_one(args, output_dir, depth, rep, "local", "local"),
                "remote": run_one(args, output_dir, depth, rep, "remote", "remote"),
                "faaspe_latency": run_one(
                    args,
                    output_dir,
                    depth,
                    rep,
                    "faaspe-latency",
                    "faaspe",
                    invocation_log_enabled=False,
                ),
                "faaspe_log": run_one(
                    args,
                    output_dir,
                    depth,
                    rep,
                    "faaspe-log",
                    "faaspe",
                    invocation_log_enabled=True,
                ),
            }
            summary_rows.append(summarize_case(case_id, rep, artifacts))
            write_summary(output_dir / "placement_accuracy.csv", summary_rows)

    print(f"wrote {output_dir / 'placement_accuracy.csv'}")


if __name__ == "__main__":
    main()
