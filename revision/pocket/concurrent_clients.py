"""Independent native clients. A shared clock on the compute node measures API overlap."""
import ctypes as ct
import multiprocessing as mp
from pathlib import Path
import random
from time import perf_counter_ns as clock


def check(rc):
    if rc!=0:
        raise ValueError(f"Pocket returned {rc}")


def connect():
    p = ct.CDLL("./bridge.so")
    check(p.start())
    return p


def lane(width, rank, barrier, n, channel):
    client = connect()
    records = []
    def request(op,j,size,owner):
        key = f"/bench/w{width}r{owner}a{j}".encode()
        val = random.Random(key).randbytes(size)
        buf = ct.create_string_buffer(size)
        barrier.wait(15)
        start = clock()
        if op=="put":
            rc = client.put(key,val,size)
        else:
            rc = client.get(key,buf,size)
        stop = clock()
        check(rc)
        if op=="get" and val!=buf.raw:
            raise ValueError(f"cross-read failed {key}")
        records.append(dict(lanes=width,lane=rank,op=op,i=j,size=size,
                            start_ns=start,stop_ns=stop,owner=owner))
    for op in ["put","get"]:
        for j in range(n):
            request(op,j,1048576 if j==0 else 1024,rank if op=="put" else (rank+1)%width)
    channel.send(records)
    channel.close()


def exercise(width,n):
    ctx = mp.get_context("spawn")
    barrier = ctx.Barrier(width)
    pipes = [ctx.Pipe(duplex=False) for _ in range(width)]
    workers = [ctx.Process(target=lane,args=(width,i,barrier,n,pipes[i][1])) for i in range(width)]
    rows = []
    try:
        for p,(recv,send) in zip(workers,pipes):
            p.start()
            send.close()
        for p,(recv,_) in zip(workers,pipes):
            if not recv.poll(50):
                raise RuntimeError("client timeout")
            rows.extend(recv.recv())
            recv.close()
            p.join(5)
            if p.exitcode!=0:
                raise RuntimeError("client failed")
    finally:
        for p in workers:
            if p.pid and p.is_alive():
                p.terminate()
                p.join(3)
    if len(rows)!=2*width*n:
        raise ValueError("incomplete matrix")
    result = dict(lanes=width,puts=width*n,verified_gets=width*n)
    for op in ["put","get"]:
        active = peak = 0
        for _,delta in sorted((r[ts],d) for r in rows if r["op"]==op
                              for ts,d in (("start_ns",1),("stop_ns",-1))):
            active += delta
            peak = max(peak,active)
        result["peak_"+op] = peak
    return result,rows
