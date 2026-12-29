"""Only consume measured T4 logs. Never merge injected-load or earlier batches."""
from collections import defaultdict
import csv
import gzip
import hashlib
from itertools import product
import json
from pathlib import Path
from statistics import median, mean
import sys
import numpy as np
from report import table
from metrics23 import aggregate


def export_events(root, target):
    """Stream the five channels and calibration separately tagged into a fresh file."""
    columns = ("arm kind rep variant channel stage seq lane start end latency_us error depth size loops "
               "initial side trigger policy_phase load_us decision_us expected_us estimated_c_us "
               "estimated_s_us executor_us arrival_ns queue_us queue_depth service_us work_us "
               "thread_us cpu_max period_us throttles throttled_us checksum calibrated").split()
    with gzip.open(target, "xt", newline="", compresslevel=2) as f:
        writer = csv.DictWriter(f, columns, extrasaction="ignore")
        writer.writeheader()
        for a in map(json.loads,(root/"arms.jsonl").read_text().splitlines()):
            with gzip.open(root/"raw"/(a["name"]+".jsonl.gz"),"rt") as raw:
                for r in map(json.loads,raw):
                    if a["kind"]=="load":
                        idx = int((r["start"]-a["start"])//round(a["duration"]*1e9))
                        phases = ["idle"] if len(a["rates"])==1 else ["low1","high","low2"]
                        stage = phases[idx] if 0<=idx<len(phases) else "drain"
                    elif a["kind"]=="cal":
                        stage = "calibration"
                    elif r["channel"]=="hb":
                        stage = "monitor"
                    else:
                        stage = "warmup" if r["seq"]<0 else "measure"
                    writer.writerow(dict(r,arm=a["name"],kind=a["kind"],rep=a.get("rep"),
                                         variant=a.get("variant"),stage=stage,
                                         latency_us=(r["end"]-r["start"])/1000))


def quantiles(out, prefix, values):
    values = list(values)
    for p in (50, 95, 99):
        out[f"{prefix}_p{p}_us"] = float(np.percentile(values, p)) if values else None


def foreground(rows, seconds):
    ok = [r for r in rows if not r["error"]]
    result = dict(n=len(rows), success=len(ok), errors=len(rows)-len(ok),
                  timeouts=sum(r["error"]=="timeout" for r in rows),
                  error_rate=1-len(ok)/len(rows) if rows else None,
                  throughput=len(ok)/seconds, storage_ratio=None, initial_storage=None, redirects=None)
    if ok:
        result.update(storage_ratio=mean(r["side"]=="func" for r in ok),
                      initial_storage=mean(r["initial"]=="func" for r in ok),
                      redirects=mean(r["trigger"] for r in ok))
    quantiles(result, "client", ((r["end"]-r["start"])/1000 for r in ok))
    for k in ("executor", "queue", "service"):
        quantiles(result, k, (r[k+"_us"] for r in ok if k+"_us" in r))
    return result


def cpu_run(a, rows):
    measured = [r for r in rows if r["channel"]=="fg" and r["seq"]>=0]
    if [r["seq"] for r in measured] != list(range(a["n"])):
        raise ValueError("missing CPU observation")
    ok = [r for r in measured if not r["error"]]
    result = foreground(measured, (measured[-1]["end"]-measured[0]["start"])/1e9)
    result.update(compute_pct=a["quotas"][0],storage_pct=a["quotas"][1])
    for key in ("work", "thread"):
        quantiles(result, key, (r[key+"_us"] for r in ok))
    result.update(throttled_us=sum(r["throttled_us"] for r in ok),
                  throttles=sum(r["throttles"] for r in ok))
    return dict(**{k:a[k] for k in ("group","depth","size","loops","rep","variant")}, **result)


def cpu_comparison(runs):
    pairs = defaultdict(dict)
    keys = ("group","depth","size","loops","rep")
    for r in runs:
        pairs[tuple(r[k] for k in keys)][r["variant"]] = r
    for values in pairs.values():
        c, s = values["Compute-Side"], values["Storage-Side"]
        if c["errors"] or s["errors"]:
            raise ValueError("failed forced controls")
        x, y = c["executor_p50_us"], s["executor_p50_us"]
        for r in values.values():
            f, g = r["storage_ratio"], r["initial_storage"]
            r.update(compute_ref_us=x, storage_ref_us=y,
                     initial_error_5pct=None if g is None else (1-g)*(x>1.05*y)+g*(y>1.05*x),
                     npl=None if f is None else ((1-f)*x+f*y)/min(x,y),
                     regret_us=None if f is None else (1-f)*x+f*y-min(x,y),
                     error_5pct=None if f is None else (1-f)*(x>1.05*y)+f*(y>1.05*x))
    return list(keys[:-1])+["variant"]


def occupancy(rows, left, right):
    """Time integral and peak of actual overlapping half-open request intervals."""
    changes = []
    area = 0
    for r in rows:
        a, b = max(left,r["start"]), min(right,r["end"])
        if a < b:
            area += b-a
            changes.extend(((a,1),(b,-1)))
    active = peak = 0
    for _, delta in sorted(changes):
        active += delta
        peak = max(peak, active)
    return area/(right-left), peak


def load_run(a, rows):
    if not a["real_func"]:
        raise ValueError("invalid traffic mode")
    all_fg = [r for r in rows if r["channel"]=="fg"]
    if sorted(r["seq"] for r in all_fg) != list(range(len(all_fg))):
        raise ValueError("foreground sequence mismatch")
    if sum(r["channel"]=="bg" for r in rows) != a["sent"]:
        raise ValueError("background count mismatch")
    if a["variant"]=="FaaSPE-NoHeartbeat" and any(r["channel"]=="hb" for r in rows):
        raise ValueError("heartbeat ablation sent PING")
    if a.get("case")=="deep-signal":
        expected = list(range(a["start"],a["stop"],a["period_ns"]))
        pings = [r for r in rows if r["channel"]=="hb"]
        if sorted(r["scheduled"] for r in pings)!=expected or any(r["error"] for r in pings):
            raise ValueError("unmatched PING schedule")
        if a["variant"]=="FaaSPE-Blind" and any(r["load_us"] for r in all_fg):
            raise ValueError("blind policy observed heartbeat")
    duration = a["duration"]
    labels = ["idle"] if len(a["rates"])==1 else ["low1","high","low2"]
    for i, rate in enumerate(a["rates"]):
        left = a["start"] + i*round(duration*1e9)
        right = left + round(duration*1e9)
        phase = [r for r in rows if left <= r["start"] < right]
        fg = [r for r in phase if r["channel"]=="fg"]
        avg, peak = occupancy(all_fg,left,right)
        if peak > a["outstanding"]:
            raise ValueError("invalid concurrency")
        values = foreground(fg,duration)
        if a["case"]=="deep-signal":
            quantiles(values,"hb_lag",((r["start"]-r["scheduled"])/1000
                                       for r in rows if r["channel"]=="hb" and left<=r["scheduled"]<right))
        if a["case"].startswith("deep-"):
            values.update(expirations=sum(r.get("feedback_action")=="load_expired" for r in fg),
                          override=sum(r["policy_phase"]=="fallback" for r in fg),
                          exploring=sum(r["policy_phase"]=="explore" for r in fg))
        values["throughput"] = sum(left<=r["end"]<right and not r["error"] for r in all_fg)/duration
        values.update(inflight_mean=avg, inflight_peak=peak, fg_arrivals=len(fg)/duration,
                      target_bg=rate, fg_func_n=sum(r["side"]=="func" for r in fg))
        for ch in ("bg","hb","get","put"):
            stream = [r for r in phase if r["channel"]==ch]
            good = [r for r in stream if not r["error"]]
            values[ch+"_n"] = len(stream)
            values[ch+"_errors"] = len(stream)-len(good)
            quantiles(values,ch,((r["end"]-r["start"])/1000 for r in good))
            quantiles(values,ch+"_queue",(r["queue_us"] for r in good))
            if ch=="bg":
                times = sorted(r["arrival_ns"] for r in good)
                values["bg_shard_arrivals"] = ((len(times)-1)*1e9/(times[-1]-times[0])
                                               if len(times)>1 and times[-1]>times[0] else None)
                values["bg_issued"] = len(stream)/duration
                values["bg_completed"] = sum(r["channel"]=="bg" and left<=r["end"]<right
                                             and not r["error"] for r in rows)/duration
        yield dict(case=a["case"],variant=a["variant"],outstanding=a["outstanding"],
                   rep=a["rep"],phase=labels[i],**values)


def timeline(a, rows):
    if len(a["rates"])!=3:
        return
    buckets = defaultdict(list)
    width = round(a["duration"]*1e9/10)
    for r in rows:
        i = (r["start"]-a["start"])//width
        if 0 <= i < 30:
            buckets[i,r["channel"]].append(r)
    for i in range(30):
        fg = [r for r in buckets[i,"fg"] if not r["error"]]
        hb = [r for r in buckets[i,"hb"] if not r["error"]]
        bg = buckets[i,"bg"]
        def mid(xs):
            values = list(xs)
            return median(values) if values else None
        yield dict(case=a["case"],variant=a["variant"],outstanding=a["outstanding"],rep=a["rep"],
                   bin=i, seconds=i*width/1e9, target=a["rates"][i//10], issued=len(bg)*1e9/width,
                   n=len(fg),storage_ratio=mean(r["side"]=="func" for r in fg) if fg else None,
                   heartbeat_us=mid((r["end"]-r["start"])/1000 for r in hb),
                   queue_us=mid(r["queue_us"] for r in bg),
                   fg_queue_us=mid(r["queue_us"] for r in fg if "queue_us" in r),
                   latency_us=mid((r["end"]-r["start"])/1000 for r in fg))


def validate(a,rows):
    for r in rows:
        if r["end"] < r["start"]:
            raise ValueError("reversed timestamps")
        if r["channel"]!="fg" or r["error"]:
            continue
        if r["side"]=="func" and "queue_us" not in r:
            raise ValueError("FUNC without timing")
        if a["variant"] in ("Compute-Side","Storage-Side"):
            if r["side"] != ("native" if a["variant"]=="Compute-Side" else "func") or r["trigger"]:
                raise ValueError("forced side changed")
        if r["trigger"] and (r["initial"]!="native" or r["side"]!="func" or
                            a["variant"]=="FaaSPE-Delta-NoTrigger"):
            raise ValueError("invalid trigger")


def matrix(design, arms):
    """Reject a partial, duplicated or incompatible experiment before producing plots."""
    cfg, mode = design["config"], design["mode"]
    delta = design.get("correction")=="delta"
    smoke = mode=="smoke"
    expected = set()
    if mode in ("signal","gate"):
        variants = ["Compute-Side","Storage-Side","Depth+Size","FaaSPE","FaaSPE-Blind",
                    "FaaSPE-NoViolation","Reuse","Arbiter-Only","Arbiter-Gate"]
        if mode=="gate":
            variants.remove("Storage-Side")
            variants.extend(["Arbiter-Ping","Arbiter-Local","Arbiter-2Ping"])
        for rep,v,kind in product(range(cfg["repetitions"]),variants,["switch","idle"]):
            expected.add(f"deep-signal-{v}-4-{rep}-{kind}")
        for arm in arms:
            idle = arm["name"].endswith("-idle")
            if (arm["rates"]!=([0] if idle else cfg["rates"]) or arm["duration"]!=cfg["phase_seconds"]
                or arm["period_ns"]!=cfg["heartbeat_ms"]*1_000_000 or arm["outstanding"]!=4):
                raise ValueError("signal experiment config changed")
    elif mode != "contention":
        variants = ["Compute-Side","Storage-Side","Arbiter-Only","FaaSPE"]
        if delta:
            variants += ["Arbiter-Delta","FaaSPE-Delta","FaaSPE-Delta-NoTrigger"]
        reps = 1 if smoke else cfg["pilot_repetitions" if mode=="pilot" else "repetitions"]
        points = [(d,1024,w) for d,w in product(cfg["depths"],cfg["iterations"])]
        points.append((1,262144,cfg["iterations"][-1]))
        if mode=="feedback":
            if not delta:
                raise ValueError("missing feedback calibration")
            variants = ["Compute-Side","Storage-Side","FaaSPE","FaaSPE-Delta","Combined","Combined-Delta"]
            points = [(1,1024,1200000),(5,1024,1200000),(1,262144,1200000)]
            reps = cfg["pilot_repetitions"]
            for t,rep,v in product((0.5,1.5),range(reps),
                    ["Depth+Size","FaaSPE","FaaSPE-NoViolation","AdaptiveOverride","Combined"]):
                expected.add(f"deep-{t}-{v}-4-{rep}-switch")
        if smoke:
            points = [(d,1024,w) for d,w in zip((1,8),cfg["iterations"])]
        for group in ("equal","slow-compute","slow-storage"):
            if delta:
                expected.add("cal-"+group)
            for (d,size,w),rep,v in product(points,range(reps),variants):
                expected.add(f"{group}-{d}-{size}-{w}-{rep}-{v}")
    if mode in ("full","contention","smoke"):
        variants = ["Compute-Side","Storage-Side","Depth+Size","FaaSPE","FaaSPE-NoHeartbeat"]
        for case,n,rep,v,kind in product(["shallow","deep","dynamic"],cfg["outstanding"],
                range(1 if smoke else cfg["repetitions"]),variants,["switch","idle"]):
            if smoke and (case=="shallow" or (n!=4 and (case!="deep" or v!="FaaSPE"))):
                continue
            expected.add(f"{case}-{v}-{n}-{rep}-{kind}")
    if len(arms)!=len(expected) or {a["name"] for a in arms}!=expected:
        raise ValueError("incomplete or duplicate T4 matrix")


def report(root, dest):
    design = json.loads((root/"design.json").read_text())
    if design["injected_us"] != 0 or design["measurement"] != "real-func":
        raise ValueError("T4 expects real requests only")
    dest.mkdir()
    arms = list(map(json.loads,(root/"arms.jsonl").read_text().splitlines()))
    matrix(design,arms)
    cpu, load, bins, signatures = [], [], [], {}
    trials = []
    with (dest/"raw.sha256").open("x") as checksums:
        for a in arms:
            p = root/"raw"/(a["name"]+".jsonl.gz")
            print(hashlib.sha256(p.read_bytes()).hexdigest(), " raw/"+p.name, file=checksums)
            with gzip.open(p, "rt") as f:
                rows = list(map(json.loads,f))
            if len(rows) != a["records"]:
                raise ValueError("incomplete log")
            if a["kind"] == "cal":
                if len(rows)!=2*len(design["config"]["iterations"])*design["config"]["calibration_n"]:
                    raise ValueError("incomplete calibration")
                if any(r["split"]!="calibration" or r["seed"]==design["config"]["seed"] for r in rows):
                    raise ValueError("calibration overlaps evaluation")
                continue
            validate(a,rows)
            if a["kind"] == "cpu":
                cpu.append(cpu_run(a,rows))
                good = [r for r in rows if r["channel"]=="fg" and r["seq"]>=0 and not r["error"]]
                for r in good:
                    key = r["loops"]
                    if r["checksum"]!=signatures.setdefault(key,r["checksum"]):
                        raise ValueError("inconsistent CPU output")
                cpu[-1]["coverage"] = (mean(r.get("calibrated",False) for r in good)
                                       if good and "Delta" in a["variant"] else None)
            else:
                if a["trace"] != signatures.setdefault(a["case"],a["trace"]):
                    raise ValueError("trace changed")
                load.extend(load_run(a,rows))
                bins.extend(timeline(a,rows))
                fg = [r for r in rows if r["channel"]=="fg"]
                end = max(a["stop"],max(r["end"] for r in fg))
                duration = (end-a["start"])/1e9
                avg,peak = occupancy(fg,a["start"],end)
                trials.append(dict(name=a["name"],outstanding=a["outstanding"],sent=a["sent"],
                                   skipped=a["skipped"],seconds=duration,inflight_mean=avg,inflight_peak=peak,
                                   **foreground(fg,duration)))
    if cpu:
        keys = cpu_comparison(cpu)
        table(dest/"cpu.csv",cpu)
        table(dest/"cpu_summary.csv",aggregate(cpu,keys))
    if load:
        table(dest/"trials.csv",trials)
        table(dest/"timeline.csv",bins)
        table(dest/"timeline_summary.csv",aggregate(bins,["case","variant","outstanding","bin"]))
        table(dest/"load.csv",load)
        table(dest/"load_summary.csv",aggregate(load,["case","variant","outstanding","phase"]))
        if design["mode"] in ("signal","gate"):
            matched = signal_effects(load)
            table(dest/"paired.csv",matched)
            table(dest/"paired_summary.csv",aggregate(matched,["phase","variant","baseline"]))
    verified = dict(arms=len(arms),events=sum(a["records"] for a in arms),tag=design["tag"],
                    mode=design["mode"],injected_us=0,fg=sum(r["n"] for r in cpu+trials),
                    errors=sum(r["errors"] for r in cpu+trials),background=sum(a["sent"] for a in trials),
                    timeouts=sum(r["timeouts"] for r in cpu+trials),
                    bg_skipped=sum(a["skipped"] for a in trials),
                    peak_reached=sum(r["inflight_peak"]==r["outstanding"] for r in trials),
                    contention_arms=len(trials),cpu_arms=len(cpu))
    (dest/"verified.json").write_text(json.dumps(verified,indent=2))
    print(verified,flush=True)


def signal_effects(load):
    data = {(r["rep"],r["phase"],r["variant"]):r for r in load}
    result = []
    for (rep,phase,v),r in data.items():
        for b in ("FaaSPE-Blind","FaaSPE","Arbiter-Only","Compute-Side","Depth+Size",
                  "Arbiter-Ping","Arbiter-Local","Reuse","FaaSPE-NoViolation"):
            if v==b or (rep,phase,b) not in data:
                continue
            reference = data[rep,phase,b]
            def percent(k,sign):
                x,y = r[k], reference[k]
                return 100*sign*(x/y-1) if x is not None and y else None
            result.append(dict(rep=rep,phase=phase,variant=v,baseline=b,
                               goodput_gain_pct=percent("throughput",1),
                               p95_saved_pct=percent("client_p95_us",-1),
                               p99_saved_pct=percent("client_p99_us",-1)))
    return result


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("root",type=Path)
    parser.add_argument("dest",type=Path)
    parser.add_argument("--events",action="store_true")
    args = parser.parse_args()
    root, dest = args.root, args.dest
    report(root,dest)
    if args.events:
        export_events(root,dest/"events.csv.gz")
    mode = json.loads((root/"design.json").read_text())["mode"]
    if mode in ("signal","gate"):
        from plot4 import signal as render
    elif mode=="feedback":
        from plot4 import feedback as render
    else:
        from plot4 import render
    render(dest)
