"""Audit controller state during each phase of the deep-read heartbeat comparison.

Run on node 0 with the contention output directory as the single argument.
"""
import csv
import gzip
import json
from pathlib import Path
from statistics import median
import sys


def inspect(root):
    arms = map(json.loads, (root/"arms.jsonl").read_text().splitlines())
    for a in arms:
        if not (a["kind"] == "load" and a["case"] == "deep" and a["outstanding"] == 4
                and len(a["rates"]) == 3 and a["variant"] in ("FaaSPE", "FaaSPE-NoHeartbeat")):
            continue
        with gzip.open(root/"raw"/(a["name"]+".jsonl.gz"),"rt") as f:
            records = [r for r in map(json.loads,f) if r["channel"] == "fg"]
        duration = round(a["duration"]*1e9)
        for i, name in enumerate(("low1","high","low2")):
            rows = [r for r in records if (r["start"]-a["start"])//duration == i]
            yield dict(run=a["name"], rep=a["rep"], variant=a["variant"], phase=name,
                       n=len(rows), storage=sum(r["side"]=="func" for r in rows),
                       normal=sum(r["policy_phase"]=="normal" for r in rows),
                       exploration=sum(r["policy_phase"]=="explore" for r in rows),
                       override=sum(r["policy_phase"]=="fallback" for r in rows),
                       median_load_us=median(r["load_us"] for r in rows) if rows else None)


if __name__ == "__main__":
    data = list(inspect(Path(sys.argv[1])))
    if not data:
        raise SystemExit("no deep-read contention arms with 4 outstanding")
    writer = csv.DictWriter(sys.stdout,fieldnames=data[0],lineterminator="\n")
    writer.writeheader()
    writer.writerows(data)
