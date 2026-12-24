import pytest

from refined import ADAPT, BUCKET, GUARD, COMBINED, RECHECK, Refined, context
from study import CONFIG, MODEL, design, inputs
from policies import registered


def make(v, name="placement-trace"):
    return (Refined(v, dict(CONFIG, samples_per_side=1, recheck=2, limit=2)),
            registered(MODEL, name, ["x"], v))


def send(p, a, depth=1, cost=800, load=0, redirect=False):
    params = dict(depth=depth, storage_load_us=load)
    plan = p.choose("x", params, a)
    p.record("x", "func" if redirect else plan.placement, cost, plan, params)
    return plan, p.details("x", plan, cost)


def test_bucket_only_visible_features():
    p, a = make(BUCKET)
    send(p,a)
    assert send(p,a)[1]["exploration_start"] == "violation"
    assert send(p,a,8)[0].reason == "normal"
    assert send(p,a)[0].reason == "explore"
    assert context(None,None) == "unknown"
    assert context(None,1) != context(None,2)
    assert context(100,None) == context(8,None)


def test_guard_and_ambiguous_pair():
    p,a = make(GUARD)
    send(p,a)
    assert send(p,a)[1]["feedback_action"] == "guard_rejected"
    for i in range(2):
        _, info = send(p,a,cost=2400)
    assert info["exploration_start"] == "violation"
    send(p,a,cost=800)
    assert send(p,a,cost=830)[1]["feedback_action"] == "no_clear_winner"
    assert send(p,a)[0].reason == "normal"


@pytest.mark.parametrize("v",[ADAPT, RECHECK, COMBINED])
def test_uses_since_install(v):
    p,a = make(v)
    for cost in (2400,2400,2000,1000):
        send(p,a,cost=cost)
    assert [send(p,a)[0].reason for i in range(3)] == ["fallback","fallback","explore"]


def test_load_and_cap():
    p,a = make(ADAPT)
    for cost in (2400,2400,2000,1000):
        send(p,a,cost=cost)
    plan, info = send(p,a,load=2000)
    assert info["feedback_action"]=="load_expired" and plan.reason=="normal"
    p,a = make(COMBINED,"k-hop")
    for i in range(3):
        _,info = send(p,a,redirect=True)
    assert info["feedback_action"]=="sample_cap" and not info["exploration_completed"]


@pytest.mark.parametrize("mode",["profiler","holdout","confirm","cache"])
def test_frozen_trace(mode):
    for case in design(mode)[0]:
        spec = inputs(case,mode)
        assert spec == inputs(case,mode)
        _,data,schedule,warm = spec
        assert all(key in data for uid,i,key,d,t in schedule)
        assert not warm or mode=="profiler"


def test_cpu_cost_floor():
    from study4 import trigger_floor
    model = registered(MODEL,"placement-trace",["x"],COMBINED).latency_model
    assert trigger_floor(model, 1, 0, (3000,3000)) == 131072
    assert trigger_floor(model, 1, 15000, None) is None
    assert trigger_floor(model, 1, 0, (3000,17000)) is None
    assert trigger_floor(model, 1, 2000, None) > 262144


@pytest.mark.parametrize("workload",["placement-trace","k-hop"])
def test_reuse_equivalence(workload):
    from refined import REUSE
    from access_meta import InvocationAccessMeta
    p,a = make(COMBINED,workload)
    q,b = make(REUSE,workload)
    for d,load,latency in ([(1,0,2500),(8,0,2000),(1,0,2500),(8,3000,1000)]*12):
        params = dict(depth=d,k=1,storage_load_us=load)
        meta = InvocationAccessMeta()
        left,right = p.choose("x",params,a),q.choose("x",params,b)
        assert left==right
        for obj,arb,plan in ((p,a,left),(q,b,right)):
            obj.record("x",plan.placement,latency,plan,params,meta,arb)
        assert p.details("x",left,latency)==q.details("x",right,latency)


def test_selective_uses_only_completed_misses():
    from refined import SELECTIVE
    from access_meta import InvocationAccessMeta
    p,a = make(SELECTIVE)
    for i,miss in enumerate([0,0,1,1]):
        params = dict(depth=3)
        plan = p.choose("x",params,a)
        assert plan.reason=="normal"
        p.record("x","native",3000,plan,params,InvocationAccessMeta(cache_misses=miss),a)
        assert (p.event=="violation")== (i==3)
    assert p.choose("x",params,a).reason=="explore"
