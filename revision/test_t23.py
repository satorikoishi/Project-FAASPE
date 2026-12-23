from unittest.mock import Mock

import pytest
from study import CONFIG, MODEL, inputs, freeze
from policies import (Strategy, registered, FULL, NO_V, DIRECT, ARBITER, DEPTH, JOINT,
                      PROFILER, SIZE, STATIC, TRIGGER, COMPUTE, STORAGE)

FROZEN = {"d": 4, "unknown": "func"}


def step(policy, arb, name, latency, depth=1, load=0):
    plan = policy.choose(name, {"depth": depth, "storage_load_us": load}, arb)
    policy.record(name, plan.placement, latency, plan=plan)
    return plan, policy.details(name, plan, latency)


@pytest.mark.parametrize("variant", [DEPTH, JOINT])
def test_depth_threshold(variant):
    arb = registered(MODEL, "list-traversal", ["x"], variant)
    p = Strategy(variant, CONFIG, FROZEN)
    for depth, side in [(3, "native"), (4, "func"), (16, "func")]:
        plan = p.choose("x", {"depth": depth, "storage_load_us": 5000}, arb)
        assert plan.placement == side
    assert p.choose("unsupported", {}, arb).placement == "func"
    assert (variant in TRIGGER) == (variant == JOINT)


@pytest.mark.parametrize("variant", [SIZE, DIRECT])
def test_no_model_no_feedback(variant):
    p = Strategy(variant, CONFIG, FROZEN)
    arb = Mock()
    assert p.choose("x", {}, arb).placement == "native"
    assert not arb.mock_calls and not p.functions
    assert (variant in TRIGGER) == (variant == SIZE)


@pytest.mark.parametrize("variant", [FULL, NO_V])
def test_only_window_activation_changes(variant):
    arb = registered(MODEL, "placement-trace", ["x"], variant)
    p = Strategy(variant, CONFIG, FROZEN)
    assert step(p, arb, "x", 1, 8, 2000)[0].placement == "native"
    for _ in range(5):
        plan, ev = step(p, arb, "x", 5000)
    assert ev["window_violations"] == 5 and ev["violation"]
    assert bool(ev["exploration_start"]) == (variant == FULL)
    events = [step(p, arb, "unknown", 100)[1] for _ in range(100)]
    assert events[0]["exploration_start"] == "unknown"
    assert events[19]["exploration_completed"]
    assert events[20]["override"] and events[-1]["recheck"]


def test_new_identity_has_no_history():
    arb = registered(MODEL, "placement-trace", ["a", "b"], FULL)
    p = Strategy(FULL, CONFIG, FROZEN)
    for _ in range(5):
        step(p, arb, "a", 2000)
    plan, ev = step(p, arb, "b", 100)
    assert ev["policy_index"] == 1 and not plan.fallback_active


def test_calibration_uses_only_its_input():
    rows = [dict(kind=kind, depth=d, variant=v, latency_us=t)
            for kind, d, c, s in [("known", 1, 2, 9), ("known", 2, 6, 3), ("graph", 1, 1, 3)]
            for v, t in [(COMPUTE, c), (STORAGE, s)]]
    assert freeze(rows) == {"d": 2, "unknown": "native", "score_us": 6}


@pytest.mark.parametrize("count", [1, 5, 20, 100])
def test_cold_schedule(count):
    _, _, schedule, warm = inputs(f"rare-{count}", "matrix")
    assert len(schedule) == 4*count and warm == 0
    assert [r[1] for r in schedule] == list(range(count))*4


def test_ablation_semantics():
    for variant in (STATIC, ARBITER, PROFILER):
        p = Strategy(variant, CONFIG, FROZEN)
        arb = registered(MODEL, "placement-trace", ["x"], variant)
        plan = p.choose("x", {"depth": 8}, arb)
        assert plan.fallback_active == (variant == PROFILER)
        assert (variant in TRIGGER) == (variant == ARBITER)
