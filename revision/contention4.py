"""Real mixed traffic over the original cache and a single J-KV shard."""
import asyncio
import itertools
import json
import random
import sys
from study4 import (CFG, N, SEED, NO_HB, Lane, save, workload, CONFIG, digest, initialize,
                    monitor, ping, COMPUTE, STORAGE, JOINT, FULL)
from transport4 import Request, Response, now, timing, reference, cpu_fields

POLICIES = [COMPUTE, STORAGE, JOINT, FULL, NO_HB]
BG = "1:t04-bg/value-1024"
PROBE = "1:t04-probe/value-1024"


async def wait_until(target):
    await asyncio.sleep(max(0,(target-now())/N))


async def trial(bus, case, trace, v, count, rates, duration, rep, index, fixed=False):
    mon = monitor()
    mon.enabled = v != NO_HB
    lanes = [Lane(bus, v, mon, (100,100)) for _ in range(count)]
    loops = CFG["background_iterations"]
    rows, completed = [], set()
    def consume(r, end):
        _, seq, start = r.client_id.split("-")
        if seq in completed or not r.ok or r.resptype != Response.FUNC:
            raise ValueError("invalid background reply")
        completed.add(seq)
        info = r.payload.value.split()
        if list(map(int,info[:3])) != [8,0,8192]:
            raise ValueError("background did not execute its reads")
        rows.append(dict(channel="bg", seq=int(seq), start=int(start), end=end, error="",
                         **cpu_fields(info[4:], loops, SEED, 100), **timing(r)))
    bus.background = consume
    if mon.enabled:
        for i in range(3):
            if (await ping(bus,mon,i))["error"]:
                raise RuntimeError("baseline ping failed")
    spec = dict(key=BG, loops=loops, seed=SEED, rates=rates, durations=[duration]*len(rates))
    process = None
    if any(rates):
        process = await asyncio.create_subprocess_exec(sys.executable, "revision/background4.py",
                  json.dumps(spec), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        if await process.stdout.readline() != b"ready\n":
            raise RuntimeError("background startup failed")
    seq = itertools.count()
    start = now()+30_000_000
    stop = start+round(duration*N)*len(rates)
    if process:
        process.stdin.write(f"{start}\n".encode())
        await process.stdin.drain()

    async def foreground(lane, rank):
        await wait_until(start)
        while now() < stop:
            i = next(seq)
            row = await lane.invoke(i,*trace[i%len(trace)])
            rows.append(dict(row,lane=rank))

    async def heartbeat():
        if fixed:
            # Independent deadlines prevent a slow reply from reducing probe traffic.
            async def scheduled(i,deadline):
                await wait_until(deadline)
                result = await ping(bus,mon,i)
                rows.append(dict(result,scheduled=deadline))
            await asyncio.gather(*(scheduled(i,due) for i,due in
                                  enumerate(range(start,stop,CFG["heartbeat_ms"]*1_000_000))))
            return
        await wait_until(start)
        while mon.enabled and now()<stop:
            rows.append(await ping(bus, mon, len(rows)))
            await asyncio.sleep(CFG["heartbeat_ms"]/1000)

    async def probe(op):
        key = PROBE if op=="get" else f"1:t04-probe-{index}/value-1024"
        await wait_until(start)
        version = 0
        while now()<stop:
            version += 1
            ts = now()
            item = dict(channel=op, start=ts, error="")
            try:
                r = await bus.call(Request.GET if op=="get" else Request.PUT, key,
                                   "" if op=="get" else "a"*1024, version, "probe")
                item.update(timing(r))
                if op=="get" and (len(r.payload.value)!=1024 or r.payload.version!=1):
                    raise ValueError("unexpected probe result")
            except (RuntimeError, asyncio.TimeoutError) as e:
                item["error"] = type(e).__name__
            rows.append(dict(item,end=now()))
            await wait_until(start+round(N*version/CFG["probe_hz"]))
    try:
        await asyncio.gather(heartbeat(), probe("get"), probe("put"),
                             *(foreground(lane,i) for i,lane in enumerate(lanes)))
        sent = skipped = 0
        if process:
            sent, skipped = map(int,(await process.stdout.readline()).split())
            if await process.wait():
                raise RuntimeError("background sender failed")
            deadline = now()+CFG["timeout_ms"]*1_000_000
            while len(completed)<sent and now()<deadline:
                if bus.reader.done():
                    bus.reader.result()
                await asyncio.sleep(.005)
            if completed != {str(i) for i in range(sent)}:
                raise RuntimeError("background acknowledgements incomplete")
        if bus.reader.done():
            bus.reader.result()
        name = f"{case}-{v}-{count}-{rep}-"+("switch" if any(rates) else "idle")
        save(dict(name=name, kind="load", case=case, variant=v, outstanding=count, rep=rep,
                  rates=rates, duration=duration, start=start, stop=stop, sent=sent,
                  skipped=skipped, trace=digest(trace), real_func=True,
                  **({"period_ns":CFG["heartbeat_ms"]*1_000_000} if fixed else {})),rows)
    finally:
        bus.background = None
        if process and process.returncode is None:
            process.terminate()
            await process.wait()


async def run(bus, mode):
    smoke = mode=="smoke"
    duration = .25 if smoke else CFG["phase_seconds"]
    reference(CFG["background_iterations"], SEED)
    _, pairs, data = workload("dynamic", CONFIG)
    prefix = "1:t04-trace/"
    for key, value in data.items():
        await initialize(bus,prefix+key,len(value))
    for key in (PROBE, BG):
        await initialize(bus,key,1024)
    traces = {"shallow":[(prefix+"value-1024",1,1024)],
              "deep":[(prefix+"value-1024",8,1024)],
              "dynamic":[(prefix+k,d,len(data[k])) for k,d in pairs]}
    index = 0
    if mode in ("signal","gate"):
        from study4 import BLIND, GATE, PING_ONLY, LOCAL_ONLY, PAIR
        from refined import REUSE
        from policies import NO_V, ARBITER
        for rep in range(CFG["repetitions"]):
            variants = [COMPUTE,STORAGE,JOINT,FULL,BLIND,NO_V,REUSE,ARBITER,GATE]
            if mode=="gate":
                variants = [COMPUTE,JOINT,FULL,BLIND,NO_V,REUSE,ARBITER,GATE,PING_ONLY,LOCAL_ONLY,PAIR]
            order = [(v,rates) for v in variants for rates in ([0],CFG["rates"])]
            random.Random((25710 if mode=="signal" else 78120)+rep).shuffle(order)
            for v,rates in order:
                index += 1
                await trial(bus,"deep-signal",traces["deep"],v,4,rates,duration,rep,index,fixed=True)
            print(mode,rep,index,flush=True)
        return
    if mode=="feedback":
        from refined import COMBINED, ADAPT
        from policies import NO_V
        for rep in range(CFG["pilot_repetitions"]):
            order = [(v,t) for v in (JOINT,FULL,NO_V,ADAPT,COMBINED) for t in (0.5,1.5)]
            random.Random(SEED+rep).shuffle(order)
            for v,t in order:
                index += 1
                await trial(bus,"deep-"+str(t),traces["deep"],v,4,CFG["rates"],t,rep,index)
            print("feedback", rep, index, flush=True)
        return
    for rep in range(1 if smoke else CFG["repetitions"]):
        for case, trace in traces.items():
            if smoke and case=="shallow":
                continue
            for count in CFG["outstanding"]:
                if smoke and count!=4 and case!="deep":
                    continue
                variants = (POLICIES if not smoke or count==4 else [FULL])
                order = [(v,rates) for v in variants for rates in [[0],CFG["rates"]]]
                random.Random(SEED+rep+count).shuffle(order)
                for v,rates in order:
                    index += 1
                    await trial(bus,case,trace,v,count,rates,duration,rep,index)
                print("load",case,count,rep,"completed",index,flush=True)
