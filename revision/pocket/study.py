"""Run only on the client node. The C++ bridge calls PocketDispatcher directly."""
import base64
from collections import defaultdict
import csv
import ctypes as ct
import hashlib
import json
from pathlib import Path
import random
import statistics
import sys
from time import perf_counter_ns as clock
from concurrent_clients import check, connect, exercise

OUT = Path("output")


def table(name,rows):
    with (OUT/name).open("x",newline="") as f:
        writer = csv.DictWriter(f,fieldnames=rows[0],lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def matches(a,b):
    if a!=b:
        raise ValueError("readback mismatch")


def raw_reads(client,rows,rep,size,n,warm):
    puts = []
    for i in range(-warm,n):
        key = f"/bench/b{size}r{rep}x{i+warm}".encode()
        value = random.Random(key).randbytes(size)
        start = clock()
        rc = client.put(key,value,size)
        end = clock()
        check(rc)
        puts.append((key,i,value))
        rows.append(dict(rep=rep,case="put"+str(size),i=i,gets=0,puts=1,bytes=size,us=(end-start)/1000))
    buf = ct.create_string_buffer(size)
    for key,i,value in puts:
        ct.memset(buf,0,size)
        start = clock()
        rc = client.get(key,buf,size)
        end = clock()
        check(rc)
        matches(buf.raw,value)
        rows.append(dict(rep=rep,case="get"+str(size),i=i,gets=1,puts=0,bytes=size,us=(end-start)/1000))


def copy(client,rows,rep,n):
    value = base64.b64encode(random.Random(31005+100*rep).randbytes(1<<20))
    size = len(value)
    buf = ct.create_string_buffer(size)
    src = b"/bench/source%d"%rep
    check(client.put(src,value,size))
    for i in range(n):
        key = f"/bench/dst{rep}x{i}".encode()
        ct.memset(buf,0,size)
        start = clock()
        check(client.get(src,buf,size))
        check(client.put(key,buf,size))
        end = clock()
        matches(buf.raw,value)
        ct.memset(buf,0,size)
        check(client.get(key,buf,size))
        matches(buf.raw,value)
        rows.append(dict(rep=rep,case="copy",i=i,gets=1,puts=1,bytes=2*size,us=(end-start)/1000))
    return hashlib.sha256(value).hexdigest()


def graph_data(client):
    edges = defaultdict(list)
    for line in Path("facebook.txt").read_text().splitlines():
        a,b = line.split()
        edges[a].append(b)
    # Match checked.py's directed source projection. Use one space for empty adjacency.
    data = {"graph-"+k:(" ".join(x for x in v if x in edges) or " ").encode()
            for k,v in edges.items()}
    for key,val in data.items():
        check(client.put(b"/bench/"+key.encode(),val,len(val)))
    return data


def graph(client,rows,data,rep,n):
    keys = sorted(data)
    sizes = {k:len(v) for k,v in data.items()}
    def read(k):
        size = sizes[k]
        buf = ct.create_string_buffer(size)
        check(client.get(b"/bench/"+k.encode(),buf,size))
        return buf.raw
    rng = random.Random(31003+100*rep)
    trace = [(rng.choice(keys),rng.choice((1,2))) for _ in range(n)]
    for i,(root,k) in enumerate(trace):
        start = clock()
        links = read(root)
        values = [links]
        if k==2:
            values.extend(read("graph-"+v) for v in links.decode().split())
        end = clock()
        expected = [data[root]]
        if k==2:
            expected.extend(data["graph-"+v] for v in data[root].decode().split())
        matches(values,expected)
        rows.append(dict(rep=rep,case="graph",i=i,gets=len(values),puts=0,
                         bytes=sum(map(len,values)),us=(end-start)/1000))
    return hashlib.sha256(json.dumps(trace,sort_keys=True).encode()).hexdigest()


def report(rows,reps):
    arms = []
    summary = []
    for case in sorted({r["case"] for r in rows}):
        series = []
        for r in range(reps):
            samples = [x["us"] for x in rows if x["rep"]==r and x["case"]==case and x["i"]>=0]
            series.append(statistics.median(samples))
            arms.append(dict(rep=r,case=case,n=len(samples),p50_us=series[-1],
                             mean_us=statistics.mean(samples),total_us=sum(samples)))
        summary.append(dict(case=case,rounds=reps,n_per_round=len(samples),
                            median_p50_us=statistics.median(series),min_p50_us=min(series),max_p50_us=max(series)))
    table("raw.csv",rows)
    table("arms.csv",arms)
    table("summary.csv",summary)
    print((OUT/"summary.csv").read_text())


def run(mode):
    full = mode=="full"
    client = connect()
    check(client.directory(b"/bench"))
    rows,traces,sources = [],[],[]
    reps = 6 if full else 1
    data = graph_data(client)
    for rep in range(reps):
        raw_reads(client,rows,rep,1024,500 if full else 4,50 if full else 1)
        raw_reads(client,rows,rep,1048576,50 if full else 3,5 if full else 1)
        sources.append(copy(client,rows,rep,20 if full else 2))
        traces.append(graph(client,rows,data,rep,240 if full else 12))
        print("verified serial",rep)
    report(rows,reps)
    workers,events = [],[]
    for width in (1,4,16,32):
        result,history = exercise(width,64 if full else 6)
        print(result)
        workers.append(result)
        events.extend(history)
    table("concurrent.csv",workers)
    table("events.csv",events)
    verified = dict(mode=mode,rounds=reps,graph_trace_sha256=traces,copy_source_sha256=sources,
                    graph_entries=len(data),serial_measured=sum(x["i"]>=0 for x in rows),
                    serial_including_warmup=len(rows),concurrent_calls=len(events),
                    raw_sha256=hashlib.sha256((OUT/"raw.csv").read_bytes()).hexdigest(),
                    event_sha256=hashlib.sha256((OUT/"events.csv").read_bytes()).hexdigest())
    (OUT/"verified.json").write_text(json.dumps(verified,indent=2))


if __name__=="__main__":
    if not Path.cwd().name.startswith("pocket-"):
        raise SystemExit("use pocket_cloud.py")
    run(sys.argv[1])
