"""Single-owner event-loop policies. No access to the dataset or future requests."""
from collections import OrderedDict
from dataclasses import dataclass

from policies import FULL, make_policy, registered
from run import CONFIG, MODEL

DEPTHS = (1, 2, 4, 8)
WORK = (0, 100000)
SIDES = ("native", "func")
VARIANTS = ("Compute", "Storage", "Lane", "Shared", "Depth", "Count",
            "Cost", "History", "Pending", "Joint")
CONFIRM = ("Storage","Twin","Depth","Lane","Shared","History","Pending","Joint","Guarded")
THRESHOLDS = ("Storage","D2","D4","D8","Compute","Count","Guarded","NoHistory")
RULES = ("Depth","D2","D4","D8")


@dataclass
class Ticket:
    side: str
    reason: str
    predicted_depth: int = 0
    charge: float = 0
    plan: object = None
    generation: object = None
    params: object = None


class Profile:
    """Original Profiler with explicit plans and reservations for overlapping calls.

    Only a completion issued in the current generation can train its comparison.
    Once E samples on each side are reserved, intervening requests follow Arbiter.
    For one request at a time there are no pending samples or late completions.
    """
    def __init__(self, hidden):
        self.arb = registered(MODEL, "unknown" if hidden else "placement-trace", ["mix"], FULL)
        self.policy = make_policy(FULL, CONFIG, {})
        self.pending = dict.fromkeys(SIDES, 0)

    def issue(self, depth):
        params = {} if depth is None else {"depth": depth}
        plan = self.policy.choose("mix", params, self.arb)
        state = self.policy.functions["mix"]
        side = plan.placement
        if plan.reason == "explore":
            available = [s for s in SIDES if len(state.explore_latencies[s])+self.pending[s]
                         < self.policy.explore_samples]
            if not available:
                return Ticket(self.arb.decide("mix",params), "waiting")
            if side not in available:
                side = available[0]
                plan.placement = side
                plan.expected_us = self.arb.estimate_latency_us("mix", params, side) or 0.
            self.pending[side] += 1
        return Ticket(side, plan.reason, plan=plan, generation=state.explore_latencies, params=params)

    def finish(self, ticket, latency, meta):
        if ticket.reason == "waiting":
            return "waiting"
        state = self.policy.functions["mix"]
        if ticket.generation is not state.explore_latencies:
            if ticket.reason == "explore":
                raise RuntimeError("unaccounted exploration sample")
            return "late"
        if ticket.reason == "explore":
            self.pending[ticket.side] -= 1
        self.policy.record("mix",ticket.side,latency,ticket.plan,ticket.params,meta,self.arb)
        return "installed" if ticket.reason == "explore" and not state.exploring else "recorded"


class Router:
    def __init__(self, variant, cap, hidden, costs, threshold):
        if variant not in VARIANTS+CONFIRM+THRESHOLDS:
            raise ValueError(variant)
        self.variant = variant
        self.profiles = [Profile(hidden) for _ in range(
            cap if variant=="Lane" else int(variant=="Shared"))]
        self.costs = costs
        self.threshold = int(variant[1:]) if variant in ("D2","D4","D8") else threshold
        self.visits = OrderedDict()
        self.load = dict.fromkeys(SIDES,0.)
        self.pending = dict.fromkeys(SIDES,0)
        self.tie = 0

    def profile(self, lane):
        return self.profiles[lane if self.variant=="Lane" else 0]

    def issue(self,lane,root,depth,loops):
        v = self.variant
        if self.profiles:
            return self.profile(lane).issue(depth)
        if v in ("Compute","Storage","Twin"):
            return Ticket("native" if v=="Compute" else "func","fixed")
        if v=="Count":
            if self.pending["native"]==self.pending["func"]:
                side = SIDES[self.tie]
                self.tie ^= 1
            else:
                side = min(self.pending,key=self.pending.get)
            self.pending[side] += 1
            return Ticket(side,"count")
        if depth is None and v in ("History","Joint","Guarded")+RULES:
            depth = self.visits.get(root)
            reason = "history" if depth else "cold"
        else:
            reason = "input" if depth else "unknown"
        # Fixed prior for unknown length. The real length never enters this method.
        predicted = depth or 4
        if v in RULES:
            return Ticket("native" if predicted<self.threshold else "func",reason,predicted)
        costs = self.costs[predicted,loops]
        backlog = v in ("Pending","Joint","Guarded","NoHistory")
        c,s = (costs[k][0]+(self.load[k] if backlog else 0) for k in SIDES)
        side = "native" if c<=s else "func"
        # Limit extra work caused by queue balancing. No observed test latency
        # or queue state at the other host is available to the controller.
        if v in ("Guarded","NoHistory") and costs[side][0]>2*min(costs[k][0] for k in SIDES):
            side = min(SIDES,key=lambda k:costs[k][0])
        charge = costs[side][1] if backlog else 0
        self.load[side] += charge
        self.pending[side] += 1
        return Ticket(side,reason,predicted,charge)

    def finish(self,lane,root,ticket,visits,latency,meta):
        if self.profiles:
            return self.profile(lane).finish(ticket,latency,meta)
        if self.variant in ("History","Joint","Guarded")+RULES and ticket.reason in ("history","cold"):
            self.visits[root] = visits
            self.visits.move_to_end(root)
            if len(self.visits)>64:
                self.visits.popitem(last=False)
        if self.variant not in ("Compute","Storage","Twin")+RULES:
            side = ticket.side
            self.pending[side] -= 1
            self.load[side] = self.load[side]-ticket.charge if self.pending[side] else 0.
        return "done"
