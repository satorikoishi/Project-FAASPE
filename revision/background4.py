"""Open-loop background sender on node 0, independent of foreground completions.

The only shared channel is the cache's ordinary client ingress. Reply demultiplexing
is owned by the parent. A late sender skips missed slots instead of burst catch-up.
"""
import json
import sys
import time
import zmq

from transport4 import PUSH, Request, now


def slots(durations, rates):
    offset = 0
    for duration, rate in zip(durations, rates, strict=True):
        if rate:
            for i in range(round(duration*rate)):
                yield offset+round(i*1e9/rate), round(1e9/rate)
        offset += round(duration*1e9)


def send(spec):
    ctx = zmq.Context()
    tx = ctx.socket(zmq.PUSH)
    tx.setsockopt(zmq.SNDTIMEO, 5000)
    tx.connect(PUSH)
    req = Request(reqtype=Request.FUNC, key="T1")
    req.payload.value = f"{spec['key']} 8 {spec['loops']} {spec['seed']}"
    print("ready",flush=True)
    start = int(sys.stdin.readline())
    sent = skipped = 0
    for offset, interval in slots(spec["durations"], spec["rates"]):
        due = start+offset
        rest = due-now()
        if rest > 0:
            time.sleep(rest/1e9)  # pace arrivals only, never emulate execution
        stamp = now()
        if stamp >= due+interval:
            skipped += 1
            continue
        req.client_id = f"bg-{sent}-{stamp}"
        tx.send(req.SerializeToString())
        sent += 1
    tx.close(linger=5000)
    ctx.term()
    print(sent, skipped, flush=True)


if __name__ == "__main__":
    send(json.loads(sys.argv[1]))
