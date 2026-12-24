"""Offline metrics for T2/T3. No import from this module in policy or replay code."""
from collections import defaultdict
from statistics import mean, median
import numpy as np

from report import paired


def ratio(num, den):
    return num / den if den else None


def average(values):
    values = list(values)
    return mean(values) if values else None


def same_input(r):
    return (r["case"], r["identity"], r["identity_index"], r["trace_index"],
            r["input_key"], r["argument"], r["object_size_bytes"], r["injected_us"])


def oracle(compute, storage):
    """Each argument contains multiple full forced traces in the same order."""
    if not compute or len(compute) != len(storage) or len(compute) < 2:
        raise ValueError("at least two matched replicates required")
    result = {}
    for group in zip(*(compute + storage), strict=True):
        key = same_input(group[0])
        if key in result or any(same_input(r) != key for r in group):
            raise ValueError("ambiguous or mismatched input")
        for i, r in enumerate(group):
            side = "compute" if i < len(compute) else "storage"
            if r["selected_side"] != side or r["trigger_used"] or r["error"] or r["timeout"]:
                raise ValueError("invalid forced reference")
        lat = [r["actual_execution_latency_us"] for r in group]
        result[key] = median(lat[:len(compute)]), median(lat[len(compute):])
    return result


def classify(r, reference, cfg):
    """Ties have zero regret. Threshold and violation refer to the same execution."""
    excluded = None
    exp = r["posthoc_expected_us"]
    actual = r["actual_execution_latency_us"]
    v = None if exp is None or exp <= 0 else actual > cfg["gamma"]*exp + cfg["delta_us"]
    if r["violation"] != v:
        raise ValueError("logged violation disagrees with Eq. 6")
    if reference is None:
        excluded = "missing_oracle"
    elif v is None:
        excluded = "missing_expected"
    elif r["expected_side"] != r["selected_side"]:
        excluded = "expected_side_mismatch"
    c, s = reference if reference is not None else (None, None)
    costs = {"compute": c, "storage": s}
    final = costs[r["selected_side"]]
    initial = costs[r["initial_side"]]
    best = min(c, s) if reference is not None else None
    r.update(c_us=c, s_us=s, best_us=best, excluded=excluded,
             regret_us=final-best if best is not None else None,
             initial_regret_us=initial-best if best is not None else None,
             error_final=final > best if best is not None else None,
             error_initial=initial > best if best is not None else None,
             error_5pct=final > best*1.05 if best is not None else None,
             window_at_limit=bool(r["window_updated"] and r["window_violations"] >= cfg["limit"]))
    return r


def diagnostics(rows, tolerance=0):
    key = "error_final" if tolerance == 0 else "error_5pct"
    valid = [r for r in rows if not r["excluded"]]
    yes = [r for r in valid if r["violation"]]
    no = [r for r in valid if not r["violation"]]
    tp = sum(r[key] for r in yes)
    fn = sum(r[key] for r in no)
    return dict(tolerance_pct=tolerance, n=len(rows), evaluated=len(valid),
                coverage=ratio(len(valid), len(rows)),
                missing_expected=sum(r["excluded"] == "missing_expected" for r in rows),
                missing_oracle=sum(r["excluded"] == "missing_oracle" for r in rows),
                side_mismatch=sum(r["excluded"] == "expected_side_mismatch" for r in rows),
                violations=len(yes), errors=tp+fn, tp=tp, fp=len(yes)-tp, fn=fn, tn=len(no)-fn,
                violation_rate=ratio(len(yes), len(valid)), error_rate=ratio(tp+fn, len(valid)),
                precision=ratio(tp, len(yes)), recall=ratio(tp, tp+fn),
                p_error_given_violation=ratio(tp, len(yes)), p_error_given_no_violation=ratio(fn, len(no)),
                regret_violation_us=average(r["regret_us"] for r in yes),
                regret_no_violation_us=average(r["regret_us"] for r in no))


def episodes(rows):
    """Include warmup for phase attribution. Report follow-up only for measured starts."""
    current = {}
    previous = {}
    events = []
    for r in rows:
        uid = (r["identity"], r.get("feedback_bucket"))
        if r.get("feedback_action") == "load_expired":
            current.pop(uid, None)
        event = r["exploration_start"]
        if event:
            before = r["selected_side"] if event == "violation" else previous.get(uid)
            item = dict(identity=r["identity"] if uid[1] is None else f"{uid[0]}/{uid[1]}",
                        cause=event, start=r["identity_index"], phase=r["phase"],
                        before=before, installed=None, samples=0, completed=False,
                        first_post_side=None, switched=None, recovery_requests=None)
            current[uid] = item
            if r["phase"] == "measure":
                events.append(item)
        active = current.get(uid)
        exploring = r["fallback_phase"] == "explore"
        r["explore_cause"] = active["cause"] if active and exploring else None
        if exploring:
            if not active:
                raise ValueError("exploration without observed start")
            active["samples"] += 1
            if r["exploration_completed"]:
                active.update(completed=True, installed=r["override_after"])
        elif active and active["completed"]:
            if active["first_post_side"] is None:
                active["first_post_side"] = r["selected_side"]
                if active["before"] is not None:
                    active["switched"] = active["before"] != active["first_post_side"]
            if (active["phase"] == r["phase"] == "measure" and r["error_final"] is False
                    and active["recovery_requests"] is None):
                active["recovery_requests"] = r["identity_index"]-active["start"]
        previous[uid] = r["selected_side"]
    return events


def summarize_events(events):
    known = [e["switched"] for e in events if e["switched"] is not None]
    recovered = [e["recovery_requests"] for e in events if e["recovery_requests"] is not None]
    return dict(followups=len(known), switch_rate=average(known), recovered=len(recovered),
                recovery_median_requests=median(recovered) if recovered else None,
                no_observed_recovery=len(events)-len(recovered))


def stats(rows):
    n = len(rows)
    lat = [r["actual_execution_latency_us"] for r in rows]
    client = [r["client_e2e_us"] for r in rows]
    compute = [r["c_us"] for r in rows]
    storage = [r["s_us"] for r in rows]
    npl, acc = paired(compute, storage, [r["selected_side"] for r in rows])
    initial_npl, initial_acc = paired(compute, storage, [r["initial_side"] for r in rows])
    explore = [r for r in rows if r["fallback_phase"] == "explore"]
    redirects = [r for r in rows if r["trigger_used"]]
    evaluable = [r for r in rows if r["violation"] is not None]
    result = dict(n=n, npl=npl, accuracy=acc, initial_npl=initial_npl, initial_accuracy=initial_acc,
                  execution_total_us=sum(lat), client_total_us=sum(client),
                  observed_over_reference=ratio(sum(lat), sum(r["best_us"] for r in rows)),
                  decision_us=mean(r["decision_us"] for r in rows),
                  profiler_update_us=mean(r["profiler_update_us"] for r in rows),
                  strategy_us=mean(r["decision_us"] + r["profiler_update_us"] for r in rows),
                  gets_mean=mean(r["actual_gets"] for r in rows),
                  puts_mean=mean(r["actual_puts"] for r in rows),
                  errors=sum(r["error_final"] for r in rows), errors_5pct=sum(r["error_5pct"] for r in rows),
                  regret_us=sum(r["regret_us"] for r in rows),
                  mean_regret_us=mean(r["regret_us"] for r in rows),
                  evaluated=len(evaluable), violations=sum(r["violation"] for r in evaluable),
                  window_hits=sum(r["window_at_limit"] for r in rows),
                  redirects=len(redirects), redirect_rate=len(redirects)/n,
                  redirect_actual_us=sum(r["actual_execution_latency_us"] for r in redirects),
                  storage_rate=sum(r["selected_side"] == "storage" for r in rows)/n,
                  explore_actual_us=sum(r["actual_execution_latency_us"] for r in explore),
                  exploration_overhead_us=sum(r["regret_us"] for r in explore),
                  exploration_samples=len(explore), exploration_sample_ratio=len(explore)/n,
                  overrides=sum(r["override"] for r in rows),
                  completed=sum(r["exploration_completed"] for r in rows),
                  fallback_starts=sum(bool(r["exploration_start"]) for r in rows),
                  rechecks=sum(r["recheck"] for r in rows),
                  violation_starts=sum(r["exploration_start"] == "violation" for r in rows),
                  unknown_starts=sum(r["exploration_start"] == "unknown" for r in rows))
    result.update(fallback_trigger_rate=result["fallback_starts"]/n,
                  override_rate=result["overrides"]/n,
                  violation_trigger_rate=result["violation_starts"]/n)
    for prefix, values in (("executor", lat), ("client", client)):
        for pct, value in zip((50, 95, 99), np.percentile(values, [50, 95, 99])):
            result[f"{prefix}_p{pct}_us"] = float(value)
    return result


def aggregate(rows, keys, ignore=()):
    """One vote per replicate. Missing rates do not become zeros."""
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[k] for k in keys)].append(row)
    result = []
    for group, sample in sorted(groups.items()):
        record = dict(zip(keys, group), runs=len(sample))
        for k in sample[0]:
            if k in keys or k in ignore or k in ("run", "rep"):
                continue
            vals = [s[k] for s in sample if s[k] is not None]
            record[k] = float(median(vals)) if vals else None
            record[k+"_iqr"] = float(np.subtract(*np.percentile(vals, [75, 25]))) if vals else None
            if len(vals) != len(sample):
                record[k+"_valid_runs"] = len(vals)
        result.append(record)
    # Stable header even for completely missing ratios in some groups.
    columns = dict.fromkeys(k for r in result for k in r)
    return [dict(columns, **r) for r in result]
