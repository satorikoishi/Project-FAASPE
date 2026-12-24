"""Optional feedback ablations. One sequential Profiler per lane, like ObservedProfiler."""
from collections import Counter, deque
from statistics import median

from observe import ObservedProfiler

RECHECK = "Revalidated"
BUCKET = "Bucketed"
GUARD = "Guarded"
ADAPT = "AdaptiveOverride"
COMBINED = "Combined"
REFINED = (RECHECK, BUCKET, GUARD, ADAPT, COMBINED)
# Fixed before collecting any data. Margins are hypotheses, not fitted effects.
LIMITS = dict(abs_us=100, relative=0.10, load_change_us=500, max_depth=8, max_k=2)


def context(depth, k):
    if depth is not None:
        return "d"+str(min(LIMITS["max_depth"], max(0, int(depth))))
    if isinstance(k, int) and k > 0:
        return "k"+str(min(LIMITS["max_k"], k))
    return "unknown"


def margin(cost):
    return LIMITS["abs_us"] + LIMITS["relative"] * cost


class Refined(ObservedProfiler):
    def __init__(self, variant, cfg):
        if variant not in REFINED:
            raise ValueError(variant)
        super().__init__(enabled=True, explore_on_unknown=True, violation_factor=cfg["gamma"],
                         violation_slack_us=cfg["delta_us"], violation_window=cfg["window"],
                         violation_limit=cfg["limit"], explore_samples=cfg["samples_per_side"],
                         recheck_interval=cfg["recheck"])
        self.variant = variant
        self.bucketed = variant in (BUCKET, COMBINED)
        self.guard = variant in (GUARD, COMBINED)
        self.adapt = variant in (ADAPT, COMBINED)
        self.count = Counter()

    def _profile(self, name):
        return super()._profile(self.key)

    def choose(self, name, params, arbiter):
        self.count[name] += 1
        self.load = params.get("storage_load_us", 0)
        bucket = context(arbiter.access_depth(name, params), params.get("k")) if self.bucketed else "all"
        self.key = (name, bucket)
        self.action = None
        self.gain = None
        p = self._profile(name)
        if not hasattr(p, "normal_costs"):
            p.normal_costs = deque(maxlen=self.violation_window)
            p.last_side = None
            p.load_anchor = self.load
            p.uses_at_install = 0
        # Discard stale comparisons, even during sampling. Only invalidate an
        # installed side on a load change large enough to reverse its advantage.
        if self.adapt and (p.override_placement or p.exploring):
            if abs(self.load-p.load_anchor) >= max(LIMITS["load_change_us"], getattr(p, "gap", 0)):
                p.exploring = False
                p.override_placement = ""
                p.normal_costs.clear()
                p.recent_violations.clear()
                self.action = "load_expired"
        return super().choose(name, params, arbiter)

    def _should_recheck(self, p, decision):
        if self.adapt or self.variant == RECHECK:
            return self.recheck_interval > 0 and p.fallback_invocations-p.uses_at_install >= self.recheck_interval
        return super()._should_recheck(p, decision)

    def record(self, function_name, placement, latency_us, plan=None, params=None,
               access_meta=None, arbiter=None):
        plan = plan or self.last_plan()
        p = self._profile(function_name)
        if self.guard and plan.reason == "normal":
            # A redirected GET is not evidence about executing the initial side.
            if p.last_side != placement or plan.placement != placement:
                p.normal_costs.clear()
                p.recent_violations.clear()
            p.last_side = placement
            if plan.placement == placement:
                p.normal_costs.append(latency_us)
            self.other = plan.storage_latency_us if placement == "native" else plan.compute_latency_us
        super().record(function_name, placement, latency_us, plan, params, access_meta, arbiter)
        if self.guard and plan.placement != placement and plan.reason == "normal":
            p.recent_violations.clear()

    def _start_explore(self, p):
        if self.guard and p.recent_violations and not p.override_placement:
            if self.other is not None and p.normal_costs:
                self.gain = median(p.normal_costs)-self.other
            if (len(p.normal_costs) < self.violation_limit or self.gain is None or
                    self.gain <= margin(self.other)):
                self.action = "guard_rejected"
                return
        super()._start_explore(p)
        p.normal_costs.clear()
        p.load_anchor = self.load
        p.gap = 0

    def _finish_explore_if_ready(self, p):
        a, b = p.explore_latencies.values()
        if min(len(a), len(b)) < self.explore_samples:
            if (self.guard or self.adapt) and len(a)+len(b) >= 3*self.explore_samples:
                p.override_placement = ""
                p.exploring = False
                self.action = "sample_cap"
            return
        x, y = median(a), median(b)
        super()._finish_explore_if_ready(p)
        p.uses_at_install = p.fallback_invocations
        p.gap = abs(x-y)
        if self.guard and p.gap <= margin(min(x,y)):
            # Known AD returns to the model. Unknown AD has no model: keep the
            # empirical winner until R rather than immediately probing forever.
            if self.last_plan().access_depth is not None:
                p.override_placement = ""
                self.action = "no_clear_winner"

    def details(self, name, plan, actual):
        info = super().details(self.key, plan, actual)
        info.update(feedback_bucket=self.key[1], feedback_action=self.action,
                    gain_us=self.gain, bucket_index=info["policy_index"], policy_index=self.count[name])
        if self.action == "sample_cap":
            info["exploration_completed"] = False
        if plan.reason == "normal" and self.guard and not self.functions[self.key].normal_costs:
            info["window_updated"] = False
        return info
