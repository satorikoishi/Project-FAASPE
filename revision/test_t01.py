import ast
from unittest.mock import patch

import pytest

from observe import ObservedProfiler, RevalidatedProfiler, ReplayClient, execute
from arbiter import Arbiter
from ast_analyzer import Analyzer
from jkv_client import JKVClient
from jkv_pb2 import Request, Response


def step(p, actual, name="k-hop"):
    a = Arbiter()
    plan = p.choose(name, {"depth": 1}, a)
    p.record(name, plan.placement, actual, plan)
    return plan, p.details(name, plan, actual)


def test_unknown_default_and_native_first_exploration():
    p = ObservedProfiler()
    for _ in range(3):
        plan, ev = step(p, 1)
        assert plan.placement == "func" and plan.access_depth is None and not ev["exploration_start"]
    p = ObservedProfiler(explore_on_unknown=True, explore_samples=1, recheck_interval=4)
    a, ev = step(p, 1)
    assert a.placement == "native" and ev["exploration_start"] == "unknown"
    assert ev["posthoc_expected_us"] is None and ev["violation"] is None
    assert step(p, 2)[1]["exploration_completed"]
    assert step(p, 2)[1]["override_after"] == "compute"
    assert step(p, 3)[1]["recheck"]
    assert step(p, 1)[1]["override_after"] == "storage"


def test_default_sample_budget_and_last_incomplete_round():
    p = ObservedProfiler(explore_on_unknown=True, recheck_interval=100)
    events = [step(p, 1)[1] for _ in range(300)]
    assert [e["policy_index"] for e in events if e["exploration_start"]] == [1, 100, 200, 300]
    assert sum(e["exploration_completed"] for e in events) == 3
    assert sum(e["override"] for e in events) == 239
    assert p.functions["k-hop"].fallback_invocations == 239


def test_violation_boundary_eviction_and_scope():
    p = ObservedProfiler(violation_window=3, violation_limit=2)
    assert step(p, 1550)[1]["violation"] is False
    for latency in (1551, 1, 1, 1551):
        assert not step(p, latency)[1]["exploration_start"]
    assert not step(p, 2000, "second")[1]["exploration_start"]
    ev = step(p, 1551)[1]
    assert ev["window_violations"] == 2 and ev["exploration_start"] == "violation"
    assert not p.functions["k-hop"].recent_violations


def test_revalidated_supported_and_unknown():
    p = RevalidatedProfiler(explore_on_unknown=True, explore_samples=1, recheck_interval=2, violation_limit=1)
    assert step(p, 3)[0].placement == "func"
    assert step(p, 1000, "placement-trace")[1]["exploration_start"] == "violation"
    for _ in range(2):
        step(p, 1, "placement-trace")
    for _ in range(2):
        assert step(p, 1, "placement-trace")[1]["override"]
    assert step(p, 1, "placement-trace")[1]["recheck"]


def test_trigger_permission():
    client = ReplayClient.__new__(ReplayClient)
    with patch.object(JKVClient, "_send_request", return_value=Response(ok=True)):
        for effect in ("put", "external", "forced", "first"):
            client.begin(1, effect != "forced")
            if effect == "put":
                client.put("target", "v", 1)
            if effect == "external":
                client.side_effect()
            req = Request(reqtype=Request.GET)
            client._send_request(req)
            assert req.HasField("payload") == (effect == "first")
            second = Request(reqtype=Request.GET)
            client._send_request(second)
            assert not second.HasField("payload")


def test_trigger_stops_native_copy():
    client = ReplayClient.__new__(ReplayClient)
    client.begin(1, True)
    reply = Response(ok=True, key="T1", resptype=Response.FUNC)
    reply.payload.value = "1 1 200 1"
    with patch.object(JKVClient, "_send_request", return_value=reply) as call:
        assert execute(client, "1:t01-0/source", 1, "native")
        assert call.call_count == 1 and client.stats["storage_puts"] == 1


def test_ast_postorder():
    tree = ast.parse("def f(n):\n for i in range(n):\n  get(i)\n  put(i)\n get(n)")
    assert Analyzer().analyze_function(tree.body[0]).rpn == "1 1 + n * 1 +"


def test_paired_reference():
    from report import paired
    assert paired([1, 5], [3, 2], ["storage", "compute"]) == (8/3, 0)
    assert paired([0], [0], ["storage"]) == (None, 1)
    with pytest.raises(ValueError):
        paired([1], [], [])
