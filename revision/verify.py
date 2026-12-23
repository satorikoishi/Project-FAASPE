"""Offline integrity checks over completed T1 results. Never opens a J-KV connection."""
import csv
import json
from collections import Counter
from pathlib import Path
import sys


def verify(root):
    with (root / "runs.csv").open() as f:
        runs = list(csv.DictReader(f))
    ids = set()
    groups = {}
    total = measured = 0
    manifest = json.loads((root / "manifest.json").read_text())
    cfg = manifest["config"]
    if manifest["mode"] == "full":
        assert len(runs) == 19 + 12 * cfg["repetitions"]
    for row in runs:
        case, variant = row["case"], row["variant"]
        n, warm = int(row["n"]), int(row["warmup"])
        total += n + warm
        measured += n
        hashes = tuple(row[k + "_sha256"] for k in ("snapshot", "trace", "output", "final"))
        assert groups.setdefault(case, hashes) == hashes
        if variant == "nolog":
            continue
        path = root / (row["run"] + ".jsonl")
        with path.open() as f:
            records = list(map(json.loads, f))
        assert len(records) == n + warm
        for i, r in enumerate(records):
            assert r["request_id"] not in ids
            ids.add(r["request_id"])
            assert r["run"] == row["run"] and not r["error"] and not r["timeout"]
            assert r["phase"] == ("warmup" if i < warm else "measure")
            assert r["trace_index"] == (i if i < warm else i - warm)
            assert r["serial_rounds"] >= 1 and r["client_e2e_us"] >= r["actual_execution_latency_us"]
            if variant in ("local", "remote"):
                assert not r["trigger_used"]
                assert r["initial_side"] == r["selected_side"] == ("compute" if variant == "local" else "storage")
            else:
                assert r["policy_index"] == (1 + i - warm if variant == "cold" and i >= warm else i + 1)
                exp = r["posthoc_expected_us"]
                assert r["violation"] == (None if exp is None else
                    r["actual_execution_latency_us"] > cfg["gamma"] * exp + cfg["delta_us"])
            if case.startswith("khop"):
                assert r["estimated_ad"] is None
                if r["input_bucket"]["k"] == 1:
                    assert r["actual_gets"] == 1
            if case == "copy":
                assert r["actual_puts"] == r["actual_gets"] == 1
                assert r["logical_bytes"] == 2 * 1398104
        if case.startswith("khop") and variant == "faaspe":
            for k in (1, 2):
                freq = Counter(r["actual_gets"] for r in records if r["input_bucket"]["k"] == k)
                if freq:
                    print(case, "k", k, "GET count -> frequency", sorted(freq.items()))
        if case == "copy":
            sample = records[warm]
            print(case, variant, {k: sample[k] for k in ("serial_rounds", "request_bytes",
                  "response_bytes", "trigger_used", "selected_side", "logical_bytes")})
    print("verified", len(runs), "arms", total, "requests", measured, "measured", len(ids), "unique logged")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
