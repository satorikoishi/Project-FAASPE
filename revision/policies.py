"""T2 actions over the T1 replay API. No trace, cache contents or Oracle access."""
from observe import ObservedProfiler, ReplayClient
from jkv_pb2 import Request
from arbiter import Arbiter, DEFAULT_PROFILES, PlacementLatencyModel
from profiler import InvocationPlan
from bench_util import strategy_placement
from refined import REFINED, LIGHT, Refined

COMPUTE = "Compute-Side"
STORAGE = "Storage-Side"
DIRECT = "Remote-GET-PUT"  # filesystem-safe spelling of Remote-GET/PUT
SIZE = "Size-Only"
DEPTH = "Depth-Threshold"
JOINT = "Depth+Size"
FULL = "FaaSPE"
NO_V = "FaaSPE-NoViolation"
STATIC = "Static-Only"
ARBITER = "Arbiter-Only"
PROFILER = "Profiler-Only"
PROXIES = {"Kayak-proxy": "kayak", "ASFP-proxy": "asfp"}
VARIANTS = [COMPUTE, STORAGE, DIRECT, SIZE, DEPTH, JOINT, STATIC, ARBITER, PROFILER,
            FULL, NO_V, *PROXIES]
TRIGGER = {SIZE, JOINT, ARBITER, FULL, NO_V, *REFINED, *LIGHT}
FEEDBACK = {PROFILER, FULL, NO_V, *REFINED, *LIGHT}


def make_policy(variant, cfg, frozen):
    return Refined(variant, cfg) if variant in REFINED + LIGHT else Strategy(variant, cfg, frozen)


class StudyClient(ReplayClient):
    direct = False

    def _send_request(self, req):
        if self.active and self.direct and req.reqtype != Request.PING:
            if req.reqtype not in (Request.GET, Request.PUT):
                raise RuntimeError("direct control forbids FUNC")
            req.client_id = "t23-direct"
        res = super()._send_request(req)
        if self.active and self.direct and res.client_id != "t23-direct":
            raise RuntimeError("missing bypass acknowledgement")
        return res


class Strategy(ObservedProfiler):
    def __init__(self, variant, cfg, frozen):
        if variant not in VARIANTS:
            raise ValueError(variant)
        super().__init__(enabled=variant in FEEDBACK,
                         violation_trigger_enabled=variant != NO_V,
                         violation_factor=cfg["gamma"], violation_slack_us=cfg["delta_us"],
                         violation_window=cfg["window"], violation_limit=cfg["limit"],
                         explore_samples=cfg["samples_per_side"], recheck_interval=cfg["recheck"],
                         explore_on_unknown=True)
        self.variant = variant
        self.frozen = frozen

    def choose(self, name, params, arbiter):
        v = self.variant
        if v in FEEDBACK or v in (STATIC, ARBITER):
            return super().choose(name, params, arbiter)
        if v in (DEPTH, JOINT):
            depth = arbiter.access_depth(name, params)
            if depth is None:
                return InvocationPlan(self.frozen["unknown"], arbiter_reason="unknown_calibrated")
            side = "func" if depth >= self.frozen["d"] else "native"
            return InvocationPlan(side, access_depth=depth, arbiter_reason="depth_threshold")
        if v in PROXIES:
            action = strategy_placement(PROXIES[v])
            return InvocationPlan("native" if action == "pushback" else action,
                                  reason=action if action == "pushback" else "normal",
                                  arbiter_reason=PROXIES[v])
        return InvocationPlan("func" if v == STORAGE else "native",
                              arbiter_reason="safe_get_only" if v == SIZE else "forced")

    def details(self, name, plan, actual):
        if not self.enabled:
            return {"window_updated": False, "policy_index": None, "override_after": None}
        return super().details(name, plan, actual)


def registered(model, workload, names, variant):
    # Use the registered expression for every independent identity. No RPN for graphs.
    profiles = {"__unused__": {"rpn": "1"}}
    if variant != PROFILER and workload in DEFAULT_PROFILES:
        profiles.update({name: DEFAULT_PROFILES[workload] for name in names})
    return Arbiter(profiles=profiles, latency_model=PlacementLatencyModel.from_dict(model))
