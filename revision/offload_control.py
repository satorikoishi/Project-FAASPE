"""Kayak-style, bounded closed-loop adaptation on a non-DPDK transport."""
import math
from collections import deque


class Control:
    # Paper time scales, with a window actuator and reflected fraction steps
    # adapted from the published client. Time is monotonic ns, tail is us.
    def __init__(self, cap, slo_us, start):
        if cap < 1 or slo_us <= 0:
            raise ValueError("invalid window or latency target")
        self.cap, self.slo = cap, slo_us
        self.window = float(min(16,cap))
        self.x, self.prev_x, self.prev_rate = 100., 50.5, 0.
        self.last_r = self.last_x = start
        self.samples = deque(maxlen=100)
        self.received = 0
        self.events = []

    @property
    def limit(self):
        return min(self.cap,max(1,math.floor(self.window)))

    def record(self, end, us):
        self.received += 1
        self.samples.append(us)
        if end-self.last_r < 5_000_000:
            return
        # Exact nearest-rank p99 of up to 100 completions.
        tail = sorted(self.samples)[math.ceil(.99*len(self.samples))-1]
        self.last_r = end
        # The original window gain is 3e-6 per nominal cycle at 2.4 GHz.
        new = self.window + .0072*(self.slo-tail)
        self.window = min(self.cap, new if new>2 else max(2.,self.window/2))
        rate = None
        if end-self.last_x >= 50_000_000:
            rate = self.received*1e6/(end-self.last_x)  # completions/ms
            dx = self.x-self.prev_x
            grad = 2*(rate-self.prev_rate)/dx if dx else 0.
            step = math.copysign(5 if abs(grad)>20 else max(1.,abs(grad)),grad or -1)
            self.prev_rate,self.prev_x = rate,self.x
            self.x += step if 0<=self.x+step<=100 else -step
            self.last_x, self.received = end,0
        self.events.append((end,tail,self.limit,self.x,rate))
