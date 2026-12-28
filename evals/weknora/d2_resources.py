"""Read-only Mac receipt aggregation. A/B/A cannot establish post-migration cost."""
from collections import Counter
import json
from statistics import median

SERVICES={"pg","redis","vector","model","reader","api","web"}
METRICS=("memory","swap","cpu","gpu","disk_read_bps","disk_write_bps","disk_free")


def measure(rows):
    if len(rows)<6:
        raise ValueError("short window")
    phase=rows[0]["phase"]
    times=[r.get("at",r.get("timestamp")) for r in rows]
    if any(b<=a for a,b in zip(times,times[1:])):
        raise ValueError("nonmonotonic samples")
    rss=[]
    for row in rows:
        jobs=row["services"]
        if (row["phase"]!=phase or len(jobs)!=len(SERVICES) or {s["name"] for s in jobs}!=SERVICES
            or any(s["state"]!=("ready" if phase=="B" else "stopped") for s in jobs)):
            raise ValueError("mixed service state")
        if phase=="B" and all(s["rss"] is not None for s in jobs):
            rss.append(sum(s["rss"] for s in jobs))
    sample={}
    for name in METRICS:
        observed=[r["metrics"][name] for r in rows if r["metrics"][name] is not None]
        sample[name]=dict(count=len(observed),median=median(observed) if observed else None)
    a,b=(rows[k]["metrics"].get("swap") for k in (0,-1))
    return dict(phase=phase,seconds=times[-1]-times[0],n=len(rows),metrics=sample,
                swap_delta=b-a if a is not None and b is not None else None,
                pressure=dict(Counter(r["metrics"]["pressure"] for r in rows)),
                tracked_main_process_rss=median(rss) if len(rss)==len(rows) else None)


def summarize(rows):
    idle=[r for r in rows if r["phase"] in ("A_before","B","A_after")]
    groups={}
    for row in idle:
        groups.setdefault(row["phase"],[]).append(row)
    counts=Counter(v["phase"] for v in idle)
    expected=[phase for phase in ("A_before","B","A_after") for _ in range(counts[phase])]
    times=[r.get("at",r.get("timestamp")) for r in idle]
    if ([r["phase"] for r in idle]!=expected or not counts["A_before"] or
            any(b<=a for a,b in zip(times,times[1:]))):
        raise ValueError("not one cycle")
    windows={k:measure(v) for k,v in groups.items()}
    result=dict(windows=windows,coexistence=None,migration_net=None)
    if len(windows)==3:
        diff={}
        for k in METRICS:
            a,b,c=[windows[w]["metrics"][k]["median"] for w in ("A_before","B","A_after")]
            if None not in (a,b,c):
                diff[k]=dict(vs_before=b-a,vs_after=b-c,baseline_drift=c-a)
        result["coexistence"]=diff
    return result


if __name__=="__main__":
    import sys
    with open(sys.argv[1],encoding="utf8") as f:
        print(json.dumps(summarize([json.loads(line) for line in f])))
