"""Aggregate receipts without queries, credentials, book IDs or private text."""
from collections import Counter
import json
from math import ceil
from pathlib import Path
from statistics import median
import sys


def measure(folder):
    def events(name):
        return [json.loads(s) for s in (folder/name).read_text().splitlines()]
    stages=events("steps.jsonl")
    samples=events("resource.jsonl")
    levels=Counter(s.split("\t")[1] for s in (folder/"sampled-levels.tsv").read_text().splitlines())
    def records(name):
        return [s for s in samples if s["phase"]==name]
    def rss(row):
        return sum(s["rss"] or 0 for s in row["services"])
    def mib(amount):
        return round(amount/1048576,1)
    def typical(phase,key):
        points=[s["metrics"][key] for s in records(phase) if s["metrics"][key] is not None]
        return round(median(points),2) if points else None
    def difference(key):
        if not records("A_after"):
            return None
        return mib(typical("B",key)-(typical("A_before",key)+typical("A_after",key))/2)
    start=samples[0]["metrics"]["swap"]
    seen=[s["metrics"]["swap"] for s in samples]
    # A completed Vue navigation also uses "verified", with no upload packet.
    batches=[s for s in stages if s["stage"]=="verified" and "packet" in s and s["packet"]<20][:20]
    costs=sorted(s["ms"] for s in batches)
    info=dict(scenario=folder.name,levels=levels,
        complete_brackets=all(len(records(k))==6 for k in ("A_before","B","A_after")),
        idle_rss_mib=mib(median(map(rss,records("B")))) if records("B") else None,
        observed_peak_mib=mib(max(map(rss,samples))),
        host_delta_mib=difference("memory"),swap_delta_mib=mib(seen[-1]-start),max_swap_delta_mib=mib(max(seen)-start),
        cpu=[typical(k,"cpu") for k in ("A_before","B","A_after")],
        gpu=[typical(k,"gpu") for k in ("A_before","B","A_after")],
        original_restored=any(s["stage"]=="shutdown" and s["inactive"] for s in stages))
    if costs:
        info.update(batches=len(costs),p50_ms=round(median(costs),1),p95_ms=costs[ceil(.95*len(costs))-1],
            seconds=round(batches[-1]["at"]-batches[0]["at"]+batches[0]["ms"]/1000,2))
    return info


if __name__=="__main__":
    for folder in sorted(Path(sys.argv[1]).iterdir()):
        if folder.is_dir() and (folder/"resource.jsonl").is_file():
            print(json.dumps(measure(folder)))
