"""Opt-in T4 cost adjustment. No reference measurements or current object size as inputs."""
from dataclasses import replace
from statistics import median

DELTA = "FaaSPE-Delta"
MODEL_DELTA = "Arbiter-Delta"
DISABLE_SIZE = "FaaSPE-Delta-NoTrigger"
ADJUSTED = (DELTA, MODEL_DELTA, DISABLE_SIZE)


def fit(rows, count, training_seed):
    """One independent calibration set per CPU configuration."""
    groups = {}
    for r in rows:
        if r["split"] != "calibration" or r["seed"] != training_seed or r["error"]:
            raise ValueError("unusable training sample")
        pair = groups.setdefault((r["function"], r["loops"]), {"native": [], "func": []})
        pair[r["side"]].append(r["work_us"])
    result = {}
    for key, pair in groups.items():
        if any(len(v) != count for v in pair.values()):
            raise ValueError("unbalanced calibration")
        result[key] = median(pair["native"]), median(pair["func"])
    return result


class CostModel:
    """Wrap registered RPN decisions and the Profiler's post-execution estimator."""
    def __init__(self, arbiter, training):
        self.base = arbiter
        self.training = training

    def get(self, name, params):
        return self.training.get((name, params.get("loops")))

    def access_depth(self, name, params):
        return self.base.access_depth(name, params)

    def explain(self, name, params):
        plan = self.base.explain(name, params)
        costs = self.get(name, params)
        if costs is None or plan.access_depth is None:
            return plan
        c, s = costs
        # Compare the difference directly, preserving tie behavior at zero.
        side = "native" if plan.compute_latency_us <= plan.storage_latency_us+(s-c) else "func"
        return replace(plan, placement=side, reason="compute_delta",
                       compute_latency_us=plan.compute_latency_us+c,
                       storage_latency_us=plan.storage_latency_us+s)

    def estimate_latency_us(self, name, params, placement, observed_object_size=None):
        original = self.base.estimate_latency_us(name, params, placement, observed_object_size)
        costs = self.get(name, params)
        if original is None or costs is None or self.base.access_depth(name,params) is None:
            return original
        return original + costs[0 if placement=="native" else 1]
