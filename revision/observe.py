"""Opt-in T1 instrumentation. Legacy Benchmark and Profiler stay unchanged."""
import sys
from pathlib import Path
from time import perf_counter_ns as clock

import zmq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "faaspe/lib"))
from access_meta import reset_invocation_access_meta
from jkv_client import JKVClient
from jkv_pb2 import Request, Response
from profiler import Profiler, InvocationPlan

SIDE = {"native": "compute", "func": "storage"}
FORCED = {"local": "native", "remote": "func"}


class ObservedProfiler(Profiler):
    """Capture transitions at their source, including windows cleared by _start_explore."""
    def choose(self, function_name, params, arbiter):
        self.event = None
        self.expected = None
        self.window = None
        return super().choose(function_name, params, arbiter)

    def _start_explore(self, profile):
        self.window = tuple(profile.recent_violations)
        self.event = ("recheck" if profile.override_placement else
                      "violation" if self.window else "unknown")
        super()._start_explore(profile)

    def _posthoc_expected_us(self, *args):
        self.expected = super()._posthoc_expected_us(*args) or None
        return self.expected or 0.0  # legacy sentinel, kept out of JSON

    def details(self, name, plan, actual):
        state = self.functions[name]
        window = self.window if self.window is not None else state.recent_violations
        violation = None if not self.expected else (
            actual > self.expected * self.violation_factor + self.violation_slack_us)
        return dict(policy_index=state.invocations, posthoc_expected_us=self.expected,
                    violation=violation, window_updated=plan.reason == "normal" and violation is not None,
                    window_size=len(window), window_violations=sum(window),
                    exploration_start=self.event, recheck=self.event == "recheck",
                    exploration_completed=plan.reason == "explore" and not state.exploring,
                    override=plan.reason == "fallback", override_after=SIDE.get(state.override_placement))


class RevalidatedProfiler(ObservedProfiler):
    """Separate experimental variant. Count R override uses, including supported AD."""
    def _start_explore(self, profile):
        super()._start_explore(profile)
        profile.override_start = profile.fallback_invocations
        if self.event == "unknown":
            profile.explore_next = 1  # first sample follows the storage default

    def _should_recheck(self, profile, decision):
        return (self.recheck_interval > 0 and
                profile.fallback_invocations - profile.override_start >= self.recheck_interval)


class ReplayClient(JKVClient):
    safe_tag = "safe"
    """One outstanding RPC. A timeout invalidates the session, never retry a write."""
    def __init__(self, timeout):
        super().__init__("tcp://10.10.1.1:54103", "tcp://10.10.1.1:54104")
        self.recv_socket.setsockopt(zmq.RCVTIMEO, timeout)
        self.send_socket.setsockopt(zmq.SNDTIMEO, timeout)
        self.active = False
        self.safe = False

    def close(self):
        self.context.destroy(linger=0)

    def begin(self, argument, allow):
        self.active = True
        self.safe = allow
        self.argument = argument
        self.stats = dict(serial_rounds=0, request_bytes=0, response_bytes=0,
                          storage_gets=0, storage_puts=0, storage_bytes=0,
                          storage_service_ns=0, rpc_ns=0)
        return reset_invocation_access_meta()

    def side_effect(self):
        self.safe = False

    def _send_request(self, req):
        if not self.active or req.reqtype == Request.PING:
            return super()._send_request(req)
        if req.reqtype == Request.GET and self.safe:
            req.payload.value = self.safe_tag
            req.payload.version = self.argument
        authorized = self.safe
        self.side_effect()  # never redirect a later GET or a read following a PUT
        started = clock()
        response = super()._send_request(req)
        s = self.stats
        s["rpc_ns"] += clock() - started
        s["serial_rounds"] += 1
        s["request_bytes"] += req.ByteSize()
        s["response_bytes"] += response.ByteSize()
        if not response.ok:
            raise RuntimeError("JKV operation failed")
        if (response.resptype == Response.FUNC and req.reqtype == Request.FUNC
                and req.key == response.key == "NONE"):
            return response
        if response.resptype == Response.FUNC:
            if response.key != "T1" or (req.reqtype == Request.GET and not authorized):
                raise RuntimeError("unexpected redirection")
            gets, puts, size, ns = map(int, response.payload.value.split())
            s["storage_gets"] += gets
            s["storage_puts"] += puts
            s["storage_bytes"] += size
            s["storage_service_ns"] += ns
        return response


def execute(client, key, arg, placement):
    if placement == "func":
        return client.func("T1", f"{key} {arg}")
    value, _, ok = client.get(key)
    if client.last_get_trigger_used:
        return ok
    prefix, item = key.split("/")
    if item == "source":
        return client.put(prefix + "/target", value, arg)
    if item.startswith("list-"):
        for _ in range(1, arg):
            value, _, ok = client.get(prefix + "/" + value)
    elif item.startswith("graph-"):
        if arg == 2:
            for neighbor in value.split():
                client.get(prefix + "/graph-" + neighbor)
    else:
        for _ in range(1, arg):
            client.get(key)
    return ok


def invoke(client, name, key, arg, inputs, profiler, arbiter, monitor, strategy, log, fields,
           *, allow_trigger=True, use_load=True):
    start = clock()
    forced = strategy in FORCED
    meta = client.begin(arg, allow_trigger and not forced)
    load = monitor.latest_load_us() if use_load else 0.0
    params = dict(inputs, storage_load_us=load)
    decision = clock()
    if forced:
        plan = InvocationPlan(FORCED[strategy], arbiter_reason="forced")
    else:
        plan = profiler.choose(name, params, arbiter)
    op = clock()
    error = None
    timeout = False
    try:
        if plan.reason == "pushback":
            client.func("NONE", "")
        result = execute(client, key, arg, plan.placement)
        if not result:
            raise RuntimeError("false workload result")
    except Exception as exc:
        timeout = isinstance(exc, zmq.Again)
        error = repr(exc)
    end = clock()
    client.active = False
    final = "func" if meta.trigger_used else plan.placement
    actual = (end - op) / 1000
    if not forced and not error:
        profiler.record(name, final, actual, plan, params, meta, arbiter)
    done = clock()
    if log.is_enabled() or error:
        row = dict(fields, function_name=name, strategy=strategy, placement_params=params,
                   estimated_ad=plan.access_depth, initial_side=SIDE[plan.placement],
                   selected_side=SIDE[final] if not error else None,
                   reason=plan.arbiter_reason, fallback_phase=plan.reason,
                   compute_side_estimated_latency_us=plan.compute_latency_us,
                   storage_side_estimated_latency_us=plan.storage_latency_us,
                   decision_expected_us=plan.expected_us or None,
                   posthoc_expected_us=None, violation=None, window_size=None,
                   window_violations=None, override=False, recheck=False,
                   exploration_start=None, exploration_completed=False,
                   actual_execution_latency_us=actual, controller_us=(done-start)/1000,
                   client_e2e_us=None, expected_side=SIDE[final] if not forced and not error else None,
                   decision_us=(op-decision)/1000, profiler_update_us=(done-end)/1000,
                   queue_us=None, pure_compute_us=None, error=error, timeout=timeout,
                   **meta.as_dict(), **client.stats, **monitor.snapshot())
        if not forced and not error:
            row.update(profiler.details(name, plan, actual))
            if row["posthoc_expected_us"] is None:
                row["expected_side"] = None
        row["actual_gets"] = meta.get_count - int(meta.trigger_used) + client.stats["storage_gets"]
        row["actual_puts"] = meta.put_count + client.stats["storage_puts"]
        row["logical_bytes"] = meta.total_object_size + client.stats["storage_bytes"]
        row["executor_other_us"] = actual - client.stats["rpc_ns"] / 1000
        if meta.trigger_used:
            row["cache_state"] = "hit"
            row["cache_hits"] += 1
        if meta.max_object_size < 0:
            row["max_object_size"] = None
        if error and not log.is_enabled():
            log.enabled = True
        log.write(row)
    if error:
        raise RuntimeError(error)
    return actual, bool(meta.trigger_used), result
