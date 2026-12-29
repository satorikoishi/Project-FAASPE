import asyncio
import pytest

from report4 import occupancy, foreground, load_run, matrix, validate
from transport4 import Bus, Response, timing, cpu_fields, reference, Request
from background4 import slots
from study4 import CFG, Lane, monitor, NO_HB
from study4 import MODEL, registered, FULL
from delta4 import CostModel, fit, DELTA, DISABLE_SIZE


@pytest.mark.parametrize("n",[1,4,16,32])
def test_measured_inflight(n):
    rows = [dict(start=1,end=8) for i in range(n)]+[dict(start=8,end=20)]
    assert occupancy(rows,2,10) == ((6*n+2)/8,n)
    assert occupancy(rows,20,22) == (0,0)


def test_pacing():
    assert list(slots([1,1,1],[1,2,1])) == [(0,10**9),(10**9,500000000),
                                             (1500000000,500000000),(2000000000,10**9)]


def test_timing_and_result_validation():
    r = Response()
    with pytest.raises(ValueError):
        timing(r)
    r.update_set.add(key="t4-timing",value="123 4000 7000 3")
    assert timing(r) == dict(arrival_ns=123,queue_us=4.,service_us=7.,queue_depth=3)
    sample = [str(reference(10,1)), "4000","2000","1","2","1000","4000"]
    assert cpu_fields(sample,10,1,25)["work_us"] == 4
    with pytest.raises(ValueError):
        cpu_fields(sample,10,1,100)
    with pytest.raises(ValueError):
        cpu_fields(sample,10,2,25)


def test_error_and_tail_denominator():
    r = foreground([dict(start=1,end=3001,error="",side="func",initial="native",trigger=True),
                    dict(start=1,end=6001,error="timeout")],.5)
    assert r["error_rate"] == .5 and r["timeouts"]==1 and r["throughput"]==2
    assert r["client_p99_us"] == 3 and r["storage_ratio"] == 1
    assert r["queue_p50_us"] is None


def test_heartbeat_off_and_real_only():
    a = dict(real_func=True,sent=0,variant=NO_HB)
    with pytest.raises(ValueError,match="PING"):
        list(load_run(a,[dict(channel="hb")]))
    with pytest.raises(ValueError,match="mode"):
        list(load_run(dict(a,real_func=False),[]))


def test_blind_and_gated_signal():
    from study4 import BLIND, GATE, LOCAL_ONLY, PING_ONLY, PAIR
    hb = monitor()
    hb._record_sample(0,300,True)
    hb._record_sample(0,500,True)
    lanes = [Lane(None,v,hb,(100,100)) for v in (FULL,BLIND,GATE)]
    assert [x.load_signal() for x in lanes] == [200.,0.,200.]
    lanes[-1].slow = (hb.sample_count(),900.)
    local = Lane(None,LOCAL_ONLY,hb,(100,100))
    probe = Lane(None,PING_ONLY,hb,(100,100))
    pair = Lane(None,PAIR,hb,(100,100))
    assert pair.load_signal()==0.
    hb.previous_load_us = 120.
    assert pair.load_signal()==120.
    assert local.load_signal()==0. and probe.load_signal()==200.
    local.slow = probe.slow = lanes[-1].slow
    assert local.load_signal()==900. and probe.load_signal()==200.
    assert lanes[-1].load_signal()==900.
    hb._record_sample(0,310,True)
    assert lanes[-1].load_signal()==10.
    a = dict(real_func=True,sent=0,variant=BLIND,case="deep-signal",start=0,stop=100,period_ns=10)
    with pytest.raises(ValueError,match="schedule"):
        list(load_run(a,[]))


def test_signal_pairing():
    from report4 import signal_effects
    values = [dict(rep=0,phase="high",variant=v,throughput=100,client_p95_us=60,client_p99_us=None)
              for v in ("FaaSPE-Blind","FaaSPE","Arbiter-Only","Compute-Side","Depth+Size")]
    values[1].update(throughput=120,client_p95_us=45)
    row = next(r for r in signal_effects(values) if r["variant"]=="FaaSPE" and r["baseline"]=="FaaSPE-Blind")
    assert row["goodput_gain_pct"]==pytest.approx(20) and row["p95_saved_pct"]==25
    assert row["p99_saved_pct"] is None


def test_reordered_response():
    class MockSocket:
        def __init__(self):
            self.mail = asyncio.Queue()
            self.sent = []
        async def send(self, raw):
            self.sent.append(Request.FromString(raw))
            if len(self.sent)==32:
                for m in reversed(self.sent):
                    self.mail.put_nowait(Response(client_id=m.client_id,key=m.key,ok=True).SerializeToString())
        async def recv(self):
            return await self.mail.get()
    async def exercise():
        b = Bus.__new__(Bus)
        b.tx = b.rx = MockSocket()
        b.seq = iter(range(32))
        b.timeout, b.pending, b.expired = 1, {}, set()
        b.reader = asyncio.create_task(b.read())
        replies = await asyncio.gather(*(b.call(Request.GET,str(i)) for i in range(32)))
        assert [r.key for r in replies] == list(map(str,range(32))) and not b.pending
        b.reader.cancel()
    asyncio.run(exercise())


@pytest.mark.parametrize("depth,costs,side", [
    (1,(0,0),"native"), (8,(50,50),"func"), (1,(2000,10),"func"), (8,(10,2000),"native")])
def test_cost_sign_and_absolute_predictions(depth,costs,side):
    p = {"depth":depth,"loops":42,"storage_load_us":30}
    base = registered(MODEL,"placement-trace",["t4"],FULL)
    model = CostModel(base,{("t4",42):costs})
    assert model.explain("t4",p).placement == side
    if costs[0]==costs[1]:
        assert side == base.explain("t4",p).placement
    for index,s in enumerate(("native","func")):
        expected = base.estimate_latency_us("t4",p,s,65536)+costs[index]
        assert model.estimate_latency_us("t4",p,s,65536)==expected
    for name,params in [("other",p),("t4",dict(p,loops=0))]:
        assert model.explain(name,params) == base.explain(name,params)
        assert model.estimate_latency_us(name,params,"func")==base.estimate_latency_us(name,params,"func")


def test_training_isolation_and_trigger_control():
    row = dict(split="calibration",seed=941,error="",function="t4",loops=42,work_us=3,side="func")
    c = dict(row,side="native",work_us=5)
    assert fit([row,c],1,941) == {("t4",42):(5,3)}
    for data in ([row],[row,dict(c,split="test")],[dict(row,seed=841),c]):
        with pytest.raises(ValueError):
            fit(data,1,941)
    assert Lane(None,DELTA,monitor(),(100,25)).trigger
    assert not Lane(None,DISABLE_SIZE,monitor(),(100,25)).trigger


def test_incomplete_matrix_and_wrong_side_fail_closed():
    with pytest.raises(ValueError,match="matrix"):
        matrix(dict(mode="contention",config=CFG),[])
    r = dict(channel="fg",start=1,end=3,error="",side="native",initial="native",trigger=False)
    with pytest.raises(ValueError,match="forced"):
        validate(dict(variant="Storage-Side"),[r])
    with pytest.raises(ValueError,match="without timing"):
        validate(dict(variant=FULL),[dict(r,side="func")])


def test_phase_boundary_assigns_latency_and_completion_separately():
    a = dict(real_func=True,sent=0,variant=NO_HB,start=0,rates=[1,2,1],duration=1,
             case="deep",rep=0,outstanding=1)
    rows = [dict(seq=0,channel="fg",start=900000000,end=1100000000,side="native",
                 initial="native",trigger=False,error="")]
    first, high, last = list(load_run(a,rows))
    assert first["n"]==1 and first["throughput"]==0 and first["client_p50_us"]==200000
    assert high["n"]==0 and high["throughput"]==1 and high["inflight_mean"]==.1
    assert last["error_rate"] is None and last["hb_p50_us"] is None
