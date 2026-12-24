"""One owner per ZeroMQ socket. Many in-flight requests, matched by a unique id."""
import asyncio
import itertools
import socket
import time
from functools import lru_cache
import zmq.asyncio

import observe  # installs the project's faaspe/lib path
from jkv_pb2 import Request, Response

now = time.perf_counter_ns
PUSH = "tcp://10.10.1.1:54103"
PULL = "tcp://10.10.1.1:54104"


@lru_cache(None)
def reference(loops, seed):
    x = seed
    for _ in range(loops):
        x = ((x*1664525+1013904223) ^ (x >> 13)) & 0xffffffff
    return x


def work(loops, seed):
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as sock:
        sock.settimeout(10)
        sock.connect("jkv/t4.sock")
        sock.send(f"{loops} {seed}".encode())
        return sock.recv(512).decode().split()


def cpu_fields(parts, loops, seed, percent):
    checksum, wall, cpu, throttles, throttled, quota, period = parts
    if int(checksum) != reference(loops, seed):
        raise ValueError("wrong CPU output")
    if (100 if quota == "max" else 100*int(quota)/int(period)) != percent:
        raise ValueError("wrong CPU quota")
    return dict(checksum=int(checksum), work_us=int(wall)/1000, thread_us=int(cpu)/1000,
                throttles=int(throttles), throttled_us=int(throttled), cpu_max=quota,
                period_us=int(period))


def timing(r):
    if len(r.update_set) != 1 or r.update_set[0].key != "t4-timing":
        raise ValueError("missing shard timing")
    arrival, queue, service, depth = map(int, r.update_set[0].value.split())
    if min(arrival, queue, service, depth) < 0:
        raise ValueError("invalid shard timing")
    return dict(arrival_ns=arrival, queue_us=queue/1000, service_us=service/1000, queue_depth=depth)


class Bus:
    def __init__(self, timeout_ms):
        ctx = zmq.asyncio.Context.instance()
        self.tx, self.rx = ctx.socket(zmq.PUSH), ctx.socket(zmq.PULL)
        self.tx.connect(PUSH)
        self.rx.connect(PULL)
        self.seq = itertools.count()
        self.pending = {}
        self.expired = set()
        self.timeout = timeout_ms/1000
        self.background = None
        self.reader = asyncio.create_task(self.read())

    async def read(self):
        while True:
            r = Response.FromString(await self.rx.recv())
            name = r.client_id
            if name.startswith("bg-"):
                self.background(r, now())
            elif name in self.expired:
                self.expired.remove(name)
            else:
                fut = self.pending.pop(name)
                if not fut.done():
                    fut.set_result(r)

    async def call(self, kind, key, value="", version=0, channel="fg"):
        if self.reader.done():
            self.reader.result()
        name = f"{channel}-{next(self.seq)}"
        req = Request(reqtype=kind, key=key, client_id=name)
        if value or version:
            req.payload.value, req.payload.version = value, version
        fut = self.pending[name] = asyncio.get_running_loop().create_future()
        try:
            await self.tx.send(req.SerializeToString())
            r = await asyncio.wait_for(fut, self.timeout)
        except asyncio.TimeoutError:
            self.expired.add(name)
            raise
        finally:
            self.pending.pop(name, None)
        if not r.ok:
            raise RuntimeError(f"{name} operation failed")
        if r.key != key and not (kind == Request.GET and r.key == "T1" and r.resptype == Response.FUNC):
            raise ValueError("response mismatch")
        return r

    async def close(self):
        self.reader.cancel()
        try:
            await self.reader
        except asyncio.CancelledError:
            pass
        finally:
            self.tx.close(0)
            self.rx.close(0)
