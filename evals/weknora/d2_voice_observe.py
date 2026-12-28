"""Short-lived local observer for an existing foreground reading. Starts no jobs or models."""
from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
from statistics import median
import time

from resource_cycle import host, wk
from compilation_status import request, verify_directory, model_rss
from pressure_guard import TrialGuard


BASE = wk.ROOT/"d2-20261225"


def resident():
    connection = HTTPConnection("127.0.0.1", 11434, timeout=2)
    try:
        connection.request("GET", "/api/ps")
        response = connection.getresponse()
        if response.status != 200:
            raise InterruptedError("model status unavailable")
        models = json.loads(response.read(65536))["models"]
        return [dict(model=m["digest"],size=m["size"],device=m.get("size_vram")) for m in models]
    finally:
        connection.close()


def summary(rows):
    groups={}
    for state in ("absent","resident"):
        points=[r for r in rows if ("resident" if r["models"] else "absent")==state]
        if not points:
            continue
        stats=dict(n=len(points),pressure=dict(Counter(p["pressure"] for p in points)))
        for name in ("cpu","gpu","memory","swap","disk_read_bps","disk_write_bps"):
            values=[p[name] for p in points if p.get(name) is not None]
            if values:
                stats[name]=[min(values),median(values),max(values)]
        children=[sum(r["rss"]["workers"]) for r in points if isinstance(r.get("rss"),dict)
                  and r["rss"]["workers"]]
        if children:
            stats["worker_rss"]=[len(children),min(children),median(children),max(children)]
        groups[state]=stats
    return groups


def observe(samples):
    os.umask(0o077)
    verify_directory(BASE)
    path=BASE/("voice-observe-"+str(time.time_ns())+".jsonl")
    code=sha256(Path(__file__).read_bytes()).hexdigest()
    prior={}
    rows=[]
    with TrialGuard(BASE,"voice-observe") as guard, path.open("x") as stream:
        print(path.name,flush=True)
        for i in range(samples):
            if i:
                time.sleep(4)
            guard.check()
            if request(BASE)!="release":
                raise InterruptedError("operator hold")
            current=host.sample(prior)
            guard.check()
            table=host.command("/bin/ps","-axo","pid=,ppid=,rss=,comm=").decode(errors="replace")
            row=dict(host.public_metrics(current),at=current["at"],models=resident(),rss=model_rss(table),code=code)
            rows.append(row)
            print(json.dumps(row,sort_keys=True),file=stream,flush=True)
            prior=current
    print(summary(rows))


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("--samples",type=int,choices=range(1,121),required=True)
    try:
        observe(parser.parse_args().samples)
    except InterruptedError:
        raise SystemExit(42)
