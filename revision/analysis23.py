"""Build T2/T3 CSVs and figures from immutable logs. Pass a fresh output directory."""
import csv
import gzip
import hashlib
import json
from collections import defaultdict
from pathlib import Path
import sys
from statistics import mean, median

from metrics23 import (aggregate, classify, diagnostics, episodes, oracle, same_input,
                       stats, summarize_events)
from policies import (COMPUTE, STORAGE, FULL, NO_V, FEEDBACK, DIRECT, TRIGGER)
from report import table
from run import digest

# Explicit compact projection. The complete per-request record stays in raw/.
FIELDS = ("run request_id case repetition strategy identity identity_index input_key argument object_size_bytes "
          "injected_us trace_index supported estimated_ad initial_side selected_side expected_side "
          "trigger_used actual_gets actual_puts actual_execution_latency_us client_e2e_us decision_us "
          "profiler_update_us posthoc_expected_us violation window_updated window_size window_violations "
          "window_at_limit exploration_start exploration_completed recheck "
          "explore_cause fallback_phase override c_us s_us best_us regret_us initial_regret_us "
          "error_initial error_final error_5pct excluded").split()


def read_arm(root, a):
    with gzip.open(root/"raw"/(a["run"]+".jsonl.gz"), "rt") as f:
        rows = list(map(json.loads, f))
    warm = int(a["warmup"])
    n = int(a["n"])
    if len(rows) != n+warm:
        raise ValueError("incomplete log " + a["run"])
    if a["case"].startswith("rare-") and warm:
        raise ValueError("rare functions cannot inherit a warmup")
    for seq, r in enumerate(rows):
        if (r["request_id"] != f"{a['run']}-{seq}" or r["run"] != a["run"] or
                r["strategy"] != a["variant"] or r["case"] != a["case"] or
                r["repetition"] != int(a["rep"]) or r["error"] or r["timeout"] or
                r["phase"] != ("warmup" if seq < warm else "measure") or
                r["trace_index"] != (seq if seq < warm else seq-warm) or
                r["client_e2e_us"] < r["actual_execution_latency_us"] or
                r["actual_execution_latency_us"] <= 0):
            raise ValueError("corrupt invocation " + r["request_id"])
        if r["strategy"] == DIRECT and (r["cache_hits"] or r["storage_gets"] or
                                        r["cache_misses"] != r["actual_gets"] or r["storage_puts"]):
            raise ValueError("remote bypass violation")
        if r["strategy"] not in TRIGGER and r["trigger_used"]:
            raise ValueError("unauthorized redirect")
        if r["strategy"] == NO_V and r["exploration_start"] == "violation":
            raise ValueError("violation ablation failed")
        if a["case"].startswith("rare-") and r["strategy"] in FEEDBACK:
            if r["policy_index"] != 1 + r["identity_index"]:
                raise ValueError("history leaked across identities")
        if not r["supported"] and r["estimated_ad"] is not None:
            raise ValueError("unsupported RPN was assigned a depth")
    measured = rows[warm:]
    schedule = [(r["identity"], r["identity_index"], r["input_key"],
                 1 if a["case"] == "copy" else r["argument"], r["injected_us"]) for r in measured]
    if digest(schedule) != a["trace"]:
        raise ValueError("trace signature mismatch " + a["run"])
    if a["case"] == "copy" and any(r["argument"] != i+1 for i, r in enumerate(rows)):
        raise ValueError("copy version mismatch")
    return rows[:warm], measured


def check_arms(manifest, records):
    expected = {(c, rep, v) for c in manifest["cases"] for rep in range(manifest["repetitions"])
                for v in manifest["variants"]}
    index = {}
    checks = {}
    for a in records:
        case, rep, v = a["case"], int(a["rep"]), a["variant"]
        key = case, rep, v
        if key in index:
            raise ValueError("duplicate arm")
        index[key] = a
        hashes = tuple(a[k] for k in ("trace", "snapshot", "final", "output", "n", "warmup"))
        if hashes != checks.setdefault(case, hashes):
            raise ValueError("run signatures differ for "+case)
    if set(index) != expected:
        raise ValueError("missing/extra arms")
    return index


def reference_for(case, index, root, reps):
    sets = []
    for variant in (COMPUTE, STORAGE):
        sets.append([read_arm(root, index[case, i, variant])[1] for i in range(reps)])
    return oracle(*sets)


def diagnose(output, meta, rows):
    subsets = {"all": rows,
               "normal": [r for r in rows if r["window_updated"]],
               "recheck": [r for r in rows if r["explore_cause"] == "recheck"],
               "unsupported": [r for r in rows if not r["supported"]],
               "redirect": [r for r in rows if r["trigger_used"]]}
    for scope, subset in subsets.items():
        for tol in (0, 5):
            output.append(dict(meta, scope=scope, **diagnostics(subset, tol)))


def compare(full, control, meta):
    a, b = stats(full), stats(control)
    chosen = [(x, y) for x, y in zip(full, control, strict=True)
              if x["explore_cause"] == "violation"]
    # Positive savings favor full. The aligned exploration delta is descriptive,
    # not a causal attribution for the remainder of a stateful trajectory.
    result = dict(meta, violation_explore_n=len(chosen),
                  violation_explore_delta_us=sum(x["actual_execution_latency_us"] -
                                                 y["actual_execution_latency_us"] for x, y in chosen))
    for k in ("execution_total_us", "client_total_us", "executor_p95_us", "executor_p99_us",
              "client_p99_us", "npl", "regret_us", "exploration_overhead_us"):
        result["full_"+k] = a[k]
        result["off_"+k] = b[k]
        result["saved_"+k] = b[k]-a[k]
    return result


def support_breakdown(runs):
    """Equal weight to each regular case. Report rare functions and copy separately."""
    groups = defaultdict(list)
    for row in runs:
        if row["case"] != "copy" and not row["case"].startswith("rare-"):
            groups[row["supported"], row["rep"], row["variant"]].append(row)
    fields = ("npl", "accuracy", "strategy_us", "redirect_rate", "mean_regret_us",
              "exploration_sample_ratio", "fallback_trigger_rate", "observed_over_reference")
    return [dict(supported=s, rep=rep, variant=v, cases=len(rows), n=sum(r["n"] for r in rows),
                 **{"macro_"+k: mean(r[k] for r in rows) for k in fields})
            for (s, rep, v), rows in groups.items()]


def process(root, out):
    manifest = json.loads((root/"study.json").read_text())
    cfg = manifest["config"]
    reps = manifest["repetitions"]
    with (root/"arms.csv").open() as f:
        records = list(csv.DictReader(f))
    index = check_arms(manifest, records)
    out.mkdir(parents=True, exist_ok=False)
    with (out/"raw.sha256").open("x") as checksums:
        for path in sorted((root/"raw").glob("*.jsonl.gz")):
            print(hashlib.sha256(path.read_bytes()).hexdigest(), " raw/"+path.name, file=checksums)
    runs, diagnosis, differences, transitions, low, event_rates = [], [], [], [], [], []
    phases = []
    cache_phases = []
    with gzip.open(out/"requests.csv.gz", "xt", compresslevel=3, newline="") as f:
        extra = ["feedback_bucket","feedback_action","bucket_index","gain_us"] if "limits" in manifest else []
        writer = csv.DictWriter(f, FIELDS+extra, extrasaction="ignore")
        writer.writeheader()
        for case in manifest["cases"]:
            reference = reference_for(case, index, root, reps)
            for rep in range(reps):
                paired_runs = {}
                for variant in manifest["variants"]:
                    a = index[case, rep, variant]
                    warm, rows = read_arm(root, a)
                    if len(rows) != len(reference):
                        raise ValueError("incomplete trace")
                    for row in rows:
                        ref = reference.get(same_input(row))
                        if ref is None:
                            raise ValueError("unmatched reference " + row["request_id"])
                        classify(row, ref, cfg)
                    events = episodes(warm + rows)
                    writer.writerows(rows)
                    meta = dict(case=case, rep=rep, variant=variant, run=a["run"],
                                supported=int(rows[0]["supported"]))
                    if variant in FEEDBACK:
                        diagnose(diagnosis, meta, rows)
                        transitions.extend(dict(meta, **e) for e in events)
                        for cause in ("violation", "unknown", "recheck"):
                            selected = [e for e in events if e["cause"] == cause]
                            event_rates.append(dict(meta, cause=cause, starts=len(selected),
                                                    **summarize_events(selected)))
                    if variant in (FULL, NO_V):
                        paired_runs[variant] = rows
                    if case.startswith("rare-"):
                        by_id = defaultdict(list)
                        for r in rows:
                            by_id[r["identity"]].append(r)
                        if len(by_id) != int(a["identities"]):
                            raise ValueError("wrong identity count")
                        for uid, sub in by_id.items():
                            if len(sub) != int(case.split("-")[1]):
                                raise ValueError("wrong cold trace length")
                            first = sub[0]
                            low.append(dict(meta, identity=uid, calls=len(sub),
                                            first_depth=first["argument"],
                                            first_executor_us=first["actual_execution_latency_us"],
                                            first_client_us=first["client_e2e_us"],
                                            total_executor_us=sum(x["actual_execution_latency_us"] for x in sub),
                                            total_client_us=sum(x["client_e2e_us"] for x in sub),
                                            npl=stats(sub)["npl"]))
                    if extra:
                        for action in ("guard_rejected","load_expired","sample_cap","no_clear_winner","miss_guard"):
                            meta[action] = sum(r.get("feedback_action")==action for r in rows)
                    if case == "cache-switch":
                        for i,label in enumerate(("cold1","hot","cold2")):
                            part = rows[i*len(rows)//3:(i+1)*len(rows)//3]
                            cache_phases.append(dict(rep=rep,variant=variant,phase=label,**stats(part)))
                    runs.append(dict(meta, warmup=len(warm),
                                     warmup_starts=sum(bool(r["exploration_start"]) for r in warm),
                                     warmup_exploration=sum(r["fallback_phase"] == "explore" for r in warm),
                                     **stats(rows), **summarize_events(events)))
                    if case == "load":
                        for delay in sorted(set(r["injected_us"] for r in rows)):
                            phases.append(dict(rep=rep, variant=variant, injected_us=delay,
                                               **stats([r for r in rows if r["injected_us"] == delay])))
                differences.append(compare(paired_runs[FULL], paired_runs[NO_V], dict(case=case, rep=rep)))
    # Keep diagnostics and clocks for individual trials before aggregation.
    for stem, values, group in [
        ("metrics", runs, ["case", "variant", "supported"]),
        ("support", support_breakdown(runs), ["supported", "variant"]),
        ("load", phases, ["injected_us", "variant"]),
        ("cache_phases", cache_phases, ["phase", "variant"]),
        ("diagnosis", diagnosis, ["case", "variant", "scope", "tolerance_pct", "supported"]),
        ("benefit", differences, ["case"]),
        ("recovery", event_rates, ["case", "variant", "cause", "supported"])]:
        if not values:
            continue
        table(out/(stem+".csv"), values)
        table(out/(stem+"_summary.csv"), aggregate(values, group))
    if transitions:
        table(out/"episodes.csv", transitions)
    if low:
        table(out/"low_frequency.csv", low)
        # Median across independent functions within a run, then across runs.
        grouped = defaultdict(list)
        for item in low:
            grouped[item["case"], item["rep"], item["variant"]].append(item)
        per_run = []
        for (case, rep, variant), values in grouped.items():
            per_run.append(dict(case=case, rep=rep, variant=variant, identities=len(values),
                                **{k: median(x[k] for x in values) for k in
                                   ("first_executor_us", "first_client_us", "total_executor_us",
                                    "total_client_us", "npl")}))
        table(out/"low_frequency_runs.csv", per_run)
        table(out/"low_frequency_summary.csv", aggregate(per_run, ["case", "variant"]))
    verified = dict(arms=len(runs), measured=sum(r["n"] for r in runs),
                    warmup=sum(int(a["warmup"]) for a in records),
                    forced_replays_per_side=reps, cases=len(manifest["cases"]),
                    policies=len(manifest["variants"]), signature_checks="pass")
    (out/"verified.json").write_text(json.dumps(verified, indent=2))
    print(verified, flush=True)


if __name__ == "__main__":
    root, out = map(Path, sys.argv[1:])
    process(root, out)
    if "limits" in json.loads((root/"study.json").read_text()):
        from plot_refined import render
    else:
        from plot23 import render
    render(out)
