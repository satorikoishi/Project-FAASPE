"""Deterministic counterexamples are test data only. No benchmark files are emitted."""
import pytest
from metrics23 import classify, diagnostics, episodes, oracle, aggregate
from report import paired

CFG = {"gamma": 1.5, "delta_us": 200, "limit": 5}


def example(actual, compute, storage, side="compute", expected=1000, initial="compute"):
    v = actual > 1.5*expected + 200 if expected else None
    r = dict(actual_execution_latency_us=actual, posthoc_expected_us=expected, violation=v,
             initial_side=initial, expected_side=side, selected_side=side, window_updated=False)
    return classify(r, (compute, storage), CFG)


def test_slow_but_still_best():
    before = example(1000, 1000, 3000)
    after = example(1900, 1900, 3000)
    d = diagnostics([before, after])
    assert d["tn"] == d["fp"] == 1 and d["precision"] == 0 and d["recall"] is None


def test_other_side_improves_without_violation():
    before = example(1000, 1000, 1800)
    after = example(1000, 1000, 600)
    d = diagnostics([before, after])
    assert d["tn"] == d["fn"] == 1 and d["recall"] == 0
    assert d["p_error_given_no_violation"] == .5 and d["regret_no_violation_us"] == 200


def test_diagnostics_and_denominators():
    rows = [example(2000, 2000, 1000), example(2000, 2000, 3000),
            example(1400, 1400, 1000), example(1700, 1700, 1700),
            example(123, 123, 124, expected=None)]
    d = diagnostics(rows)
    assert [d[k] for k in ("tp", "fp", "fn", "tn")] == [1]*4
    assert d["precision"] == d["recall"] == .5 and d["coverage"] == .8
    assert d["regret_violation_us"] == 500
    assert d["regret_no_violation_us"] == 200
    assert diagnostics([])["coverage"] is None
    assert diagnostics([example(105, 105, 100)], 5)["errors"] == 0
    assert diagnostics([example(106, 106, 100)], 5)["errors"] == 1
    assert paired([1, 5], [3, 2], ["storage", "compute"]) == (8/3, 0)


def test_trigger_final_side_and_exclusions():
    row = example(2000, 4000, 2000, side="storage")
    assert row["error_initial"] and not row["error_final"]
    assert row["initial_regret_us"] == 2000 and row["regret_us"] == 0
    assert classify(row, None, CFG)["excluded"] == "missing_oracle"
    row["expected_side"] = "compute"
    assert classify(row, (4000, 2000), CFG)["excluded"] == "expected_side_mismatch"
    row["violation"] = False
    with pytest.raises(ValueError):
        classify(row, (4000, 2000), CFG)


def ref(side, latency, key="graph-7", k=1, load=0):
    return dict(case="khop", identity=0, identity_index=0, trace_index=0, input_key=key,
                argument=k, object_size_bytes=12, injected_us=load, selected_side=side,
                trigger_used=False, error=None, timeout=False, actual_execution_latency_us=latency)


def test_oracle_pairs_by_key_k_and_load_and_median():
    c = [[ref("compute", v)] for v in (10, 1000, 11)]
    s = [[ref("storage", v)] for v in (9, 8, 7)]
    assert list(oracle(c, s).values()) == [(11, 8)]
    for attr in ({"key": "graph-9"}, {"k": 2}, {"load": 2000}):
        with pytest.raises(ValueError):
            oracle(c, [[ref("storage", 8, **attr)]] + s[1:])
    with pytest.raises(ValueError):
        oracle(c, s[:-1])


def test_interleaved_episodes_do_not_cross_input_buckets():
    def row(i, bucket, start, done=False):
        return dict(identity=0, identity_index=i, feedback_bucket=bucket,
                    phase="measure", fallback_phase="explore", exploration_start=start,
                    selected_side="compute", error_final=False,
                    exploration_completed=done, override_after="compute" if done else None)
    rows = [row(0,"k1","unknown"), row(1,"k2","unknown"),
            row(2,"k1",None,True), row(3,"k2",None), row(4,"k2",None,True)]
    a,b = episodes(rows)
    assert a["identity"]=="0/k1" and a["samples"]==2 and a["completed"]
    assert b["identity"]=="0/k2" and b["samples"]==3 and b["completed"]


def test_episodes_and_censoring():
    def row(i, phase, event, side, done=False):
        return dict(identity=0, identity_index=i, phase="measure", fallback_phase=phase,
                    exploration_start=event, selected_side=side, error_final=side != "storage",
                    exploration_completed=done, override_after="storage" if done else None)
    rows = [row(0, "normal", "violation", "compute"), row(1, "explore", None, "compute"),
            row(2, "explore", None, "storage", True), row(3, "fallback", None, "storage"),
            row(4, "explore", "recheck", "compute")]
    a, b = episodes(rows)
    assert a["switched"] and a["recovery_requests"] == 3 and a["samples"] == 2
    assert b["switched"] is None and b["recovery_requests"] is None
    assert rows[-1]["explore_cause"] == "recheck"


def test_aggregate_is_run_level_and_na_safe():
    group, = aggregate([dict(case="x", rep=i, metric=v) for i, v in enumerate((1, 3, None))], ["case"])
    assert group["metric"] == 2 and group["metric_iqr"] == 1 and group["metric_valid_runs"] == 2


def test_one_trigger_many_samples_and_warmup():
    from metrics23 import stats
    def invocation(i):
        r = example(2000, 2000, 1000)
        r.update(identity=0, identity_index=i, phase="measure", client_e2e_us=2010,
                 exploration_start="violation" if i == 0 else None, exploration_completed=i == 2,
                 fallback_phase="normal" if i == 0 else "explore", override_after=None,
                 trigger_used=False, decision_us=2, profiler_update_us=1, actual_gets=1,
                 actual_puts=0, override=False, recheck=False)
        return r
    rows = [invocation(i) for i in range(3)]
    assert len(episodes(rows)) == 1
    s = stats(rows)
    assert s["fallback_trigger_rate"] == 1/3 and s["exploration_sample_ratio"] == 2/3
    assert s["exploration_overhead_us"] == 2000 and s["explore_actual_us"] == 4000
    rows[0]["phase"] = "warmup"
    assert not episodes(rows)
    assert rows[1]["explore_cause"] == "violation"
    assert stats(rows[1:])["fallback_trigger_rate"] == 0


def test_arm_matrix_rejects_changed_outputs_and_missing_controls():
    from analysis23 import check_arms
    manifest = dict(cases=["a"], repetitions=1, variants=["A", "B"])
    first = dict(case="a", rep=0, variant="A", trace="t", snapshot="s", final="f",
                 output="o", n=2, warmup=0)
    other = dict(first, variant="B")
    assert len(check_arms(manifest, [first, other])) == 2
    for bad in ([], [first], [first, first], [first, dict(other, output="wrong")],
                [first, dict(other, final="wrong")], [first, dict(other, snapshot="wrong")]):
        with pytest.raises(ValueError):
            check_arms(manifest, bad)
