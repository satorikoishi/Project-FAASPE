"""Verify archived client records against checked-main. Analysis executes on CloudLab."""
import base64
from collections import defaultdict
import csv
import hashlib
import io
import json
from pathlib import Path
import random
from statistics import median
import subprocess
import sys
import tarfile
import uuid


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()


def verify():
    import numpy as np
    record = json.loads(Path("verified.json").read_text())
    if not __debug__ or record["mode"]!="full":
        raise ValueError("require full records and active checks")
    for file,key in [("raw.csv","raw_sha256"),("events.csv","event_sha256")]:
        payload = Path(file).read_bytes().replace(b"\r\n",b"\n")
        assert hashlib.sha256(payload).hexdigest()==record[key]
    graph = defaultdict(list)
    for line in Path("facebook.txt").read_text().splitlines():
        a,b = line.split()
        graph[a].append(b)
    snapshot = {"graph-"+k:" ".join(x for x in v if x in graph) for k,v in graph.items()}
    refs = {(a["case"],a["rep"]):a for a in map(json.loads,Path("arms.jsonl").read_text().splitlines())
            if a["variant"]=="Compute-Side"}
    rows = list(csv.DictReader(Path("raw.csv").read_text().splitlines()))
    serial = {(r["rep"],r["case"],r["i"]):r for r in rows}
    assert len(rows)==len(serial)==8820
    assert all(float(r["us"])>0 for r in rows)
    assert sum(int(r["i"])>=0 for r in rows)==8160
    splits = []
    for rep in range(6):
        copy = refs["copy",rep]
        val = base64.b64encode(random.Random(copy["seed"]).randbytes(1<<20))
        assert digest([{"source":val.decode()},["source"]])==copy["snapshot"]
        assert hashlib.sha256(val).hexdigest()==record["copy_source_sha256"][rep]
        for i in range(20):
            r = serial[str(rep),"copy",str(i)]
            assert (int(r["bytes"]),r["gets"],r["puts"])==(2*len(val),"1","1")
        ref = refs["graph",rep]
        rng = random.Random(ref["seed"])
        keys = sorted(snapshot)
        trace = [(rng.choice(keys),rng.choice((1,2))) for _ in range(240)]
        assert digest(trace)==ref["trace"]==record["graph_trace_sha256"][rep]
        groups = defaultdict(list)
        for i,(key,k) in enumerate(trace):
            row = serial[str(rep),"graph",str(i)]
            values = [snapshot[key]]
            if k==2:
                values.extend(snapshot["graph-"+x] for x in snapshot[key].split())
            assert len(values)==int(row["gets"])
            assert int(row["bytes"])==sum(max(1,len(v)) for v in values)
            groups[k].append(float(row["us"]))
        for k,times in sorted(groups.items()):
            splits.append(dict(rep=rep,k=k,n=len(times),p50_us=median(times),
                               p95_us=float(np.percentile(times,95))))
    events = list(csv.DictReader(Path("events.csv").read_text().splitlines()))
    assert len(events)==6784
    peaks = []
    for width in [1,4,16,32]:
        for op in ("get","put"):
            active = peak = 0
            selected = [r for r in events if int(r["lanes"])==width and r["op"]==op]
            assert len(selected)==width*64
            assert {(int(r["lane"]),int(r["i"])) for r in selected}=={
                (l,i) for l in range(width) for i in range(64)}
            for r in selected:
                assert int(r["owner"])==(int(r["lane"])+(op=="get"))%width
                assert int(r["start_ns"])<int(r["stop_ns"])
            for _,step in sorted((int(r[t]),delta) for r in selected
                                 for t,delta in (("start_ns",1),("stop_ns",-1))):
                active += step
                peak = max(peak,active)
            assert 0<peak<=width
            peaks.append(dict(lanes=width,op=op,peak=peak))
    summary = [{"k":k,"n":sum(s["n"] for s in splits if s["k"]==k),
                "median_p50_us":median(s["p50_us"] for s in splits if s["k"]==k),
                "median_p95_us":median(s["p95_us"] for s in splits if s["k"]==k)} for k in (1,2)]
    print(json.dumps(dict(graph_trace_matches=6,copy_source_matches=6,
                          graph_summary=summary,graph_rounds=splits,overlap=peaks),indent=2))


def launch(data):
    from cloudlab import ssh
    from param_parser import read_nodes
    base = "projects/pocket-audit-"+uuid.uuid4().hex[:12]
    bundle = io.BytesIO()
    with tarfile.open(fileobj=bundle,mode="w:gz") as tar:
        for name in ("raw.csv","verified.json","events.csv"):
            tar.add(data/name,arcname=name)
        tar.add("faaspe/functions/k-hop/facebook_combined.txt",arcname="facebook.txt")
        tar.add("revision/evidence/checked-daa1c3e82f15/arms.jsonl",arcname="arms.jsonl")
        tar.add(__file__,arcname="verify.py")
    node = list(read_nodes())[0].conn_addr()
    cmd = (f"set -e; umask 077; mkdir {base}; cd {base}; tar xzf -; "
           "~/t01-env/bin/python verify.py")
    result = subprocess.run(ssh(node,cmd),input=bundle.getvalue(),check=True,capture_output=True)
    out = Path("revision/runs")/Path(base).name
    out.mkdir(parents=True)
    (out/"audit.json").write_bytes(result.stdout)
    print(out)
    print(result.stdout.decode())


if __name__=="__main__":
    if Path(__file__).name=="verify.py" and Path.cwd().name.startswith("pocket-audit-"):
        verify()
    else:
        launch(Path(sys.argv[1] if len(sys.argv)>1 else "revision/evidence/pocket-bec3dabfa787"))
