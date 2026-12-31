from collections import Counter
from mixed_policy import Profile, Router, SIDES, DEPTHS, WORK
from mixed_study import dataset, schedule, inputs, answer
from access_meta import InvocationAccessMeta
from run import CONFIG


def costs():
    return {(d,l):{"native":(2*d,1.5*d),"func":(6,2)} for d in DEPTHS for l in WORK}


def test_reserved_samples_and_reverse_arrivals():
    p = Profile(True)
    tickets = [p.issue(None) for _ in range(32)]
    n = CONFIG["samples_per_side"]
    samples = [t for t in tickets if t.reason=="explore"]
    assert Counter(t.side for t in samples)==dict.fromkeys(SIDES,n)
    assert sum(t.reason=="waiting" for t in tickets)==32-2*n
    for t in reversed(tickets):
        p.finish(t,2 if t.side=="func" else 5,None)
    assert p.policy.functions["mix"].override_placement=="func"
    assert p.issue(None).reason=="fallback"
    assert not any(p.pending.values())


def test_normal_completion_cannot_become_sample():
    p = Profile(False)
    earlier = p.issue(2)
    for _ in range(CONFIG["limit"]):
        t = p.issue(2)
        p.finish(t,1e9,None)
    assert p.policy.functions["mix"].exploring
    assert p.finish(earlier,1e9,None)=="late"
    assert not any(p.policy.functions["mix"].explore_latencies.values())


def test_single_lane():
    for d in (None,1,8):
        routers = [Router(v,1,d is None,costs(),4) for v in ("Lane","Shared")]
        for i in range(222):
            tickets = [r.issue(0,36,d,0) for r in routers]
            assert len({(t.side,t.reason) for t in tickets})==1
            assert tickets[0].reason!="waiting"
            for r,t in zip(routers,tickets):
                r.finish(0,36,t,d or 1,3000+i,InvocationAccessMeta())


def test_no_incomplete_history_or_unbounded_growth():
    r = Router("Joint",2,True,costs(),4)
    first = r.issue(0,100,None,0)
    second = r.issue(1,100,None,0)
    assert first.reason==second.reason=="cold"
    assert first.side=="func" and second.side=="native"
    r.finish(1,100,second,1,1,None)
    r.finish(0,100,first,1,1,None)
    assert r.load==dict.fromkeys(SIDES,0.)
    again = r.issue(0,100,None,0)
    assert again.reason=="history" and again.predicted_depth==1
    r.finish(0,100,again,1,1,None)
    for k in range(101,165):
        r.finish(0,k,r.issue(0,k,None,0),8,1,None)
    assert 100 not in r.visits and len(r.visits)==64


def test_known_history_ablation_and_count_ties():
    for a,b in (("Joint","Pending"),("History","Cost")):
        ra,rb = [Router(v,4,False,costs(),4) for v in (a,b)]
        for i,d in enumerate(DEPTHS):
            assert ra.issue(i,31,d,0)==rb.issue(i,31,d,0)
    r = Router("Count",1,True,costs(),4)
    for side in SIDES*2:
        t = r.issue(0,41,None,0)
        assert t.side==side
        r.finish(0,41,t,1,1,None)


def test_schedule_and_hidden_inputs():
    for mode in ("mixed-smoke","mixed-main","mixed-holdout"):
        specs = list(schedule(mode))
        assert len(set(s["name"] for s in specs))==len(specs)
        lengths = dataset(mode)
        for s in specs:
            if s["rep"] or s["variant"]!="Shared":
                continue
            for k,d,l in inputs(s,lengths):
                assert k>=32 and k+lengths[k]<256 and lengths[k] in DEPTHS
                assert d==(lengths[k] if s["case"]=="explicit" else None)
    assert answer(32,1,0)==("ring-0033",841^33,1)


def test_round_recovery(tmp_path):
    import hashlib
    import pytest
    from mixed_study import checkpoint, restore
    old, new, bad = [tmp_path/n for n in ("old","new","bad")]
    for d in (old,new,bad):
        (d/"raw").mkdir(parents=True)
    records = []
    for spec in schedule("mixed-main"):
        if spec["rep"]!=0:
            break
        payload = spec["name"].encode()
        (old/"raw"/(spec["name"]+".jsonl.gz")).write_bytes(payload)
        records.append(dict(spec,sha256=hashlib.sha256(payload).hexdigest()))
    checkpoint(old,0,records)
    (old/"block-1.tmp").write_text("partial")
    assert restore(old,new,"mixed-main")==records
    assert not (new/"block-1.json").exists()
    (old/"raw"/(records[0]["name"]+".jsonl.gz")).write_bytes(b"")
    with pytest.raises(ValueError, match="changed checkpoint"):
        restore(old,bad,"mixed-main")


def test_guard_and_identical_control():
    for v,expected in (("Joint","native"),("Guarded","func")):
        r = Router(v,32,False,costs(),4)
        r.load["func"] = 50
        assert r.issue(0,37,8,0).side==expected
        assert r.issue(1,37,2,0).side=="native"
    for d in (None,1,8):
        a,b = [Router(v,32,not d,costs(),4) for v in ("Storage","Twin")]
        assert a.issue(0,37,d,0)==b.issue(0,37,d,0)
    assert len(list(schedule("mixed-confirm")))==175


def test_threshold_family_is_complete_and_no_history_is_blind():
    from mixed_policy import THRESHOLDS
    for i,v in enumerate(THRESHOLDS[:5]):
        r = Router(v,32,False,costs(),2)
        assert [r.issue(j,32,d,0).side for j,d in enumerate(DEPTHS)]==["native"]*i+["func"]*(4-i)
    for v in ("NoHistory","D2","D4","D8","Guarded"):
        r = Router(v,1,True,costs(),2)
        t = r.issue(0,97,None,0)
        r.finish(0,97,t,1,12,None)
        assert r.issue(0,97,None,0).predicted_depth==(4 if v=="NoHistory" else 1)
    assert len(list(schedule("mixed-thresholds")))==161
