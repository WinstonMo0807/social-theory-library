"""Summarize existing Operations samples during each serial trial, without starting a collector."""
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import median
from time import time_ns

from d2_route_questions import ROOT, KINDS, BASE, freeze, desk, valid, safe
from d2_work import TrialGuard
from resource_cycle import host


def costs():
    with TrialGuard(BASE, "route-costs") as monitor:
        def check():
            monitor.check()
            if desk.request(BASE)!="release":
                raise InterruptedError("held")
        check()
        samples=host.read_state().get("samples",[])
        report={}
        for k in KINDS:
            check()
            folder=ROOT/k
            desk.verify_directory(folder)
            valid((folder/"results.json").is_file(),"not_finished")
            lines=(folder/"sampled-levels.tsv").read_text().splitlines()
            records=[(int(datetime.fromisoformat(at).timestamp()),level) for at,level,tag in
                     (v.split() for v in lines) if tag=="route-matrix"]
            spans=[]
            for t,_ in records:
                if not spans or t-spans[-1][1]>5:
                    spans.append([t,t])
                else:
                    valid(t>=spans[-1][1],"clock")
                    spans[-1][1]=t
            # Never attribute the interval between an interrupted run and a
            # later resume to retrieval. Retain individual sampling spans.
            subset=sorted((s for s in samples if any(a<=s["at"]<=b for a,b in spans)),
                          key=lambda s:s["at"])
            point=dict(duration=sum(b-a for a,b in spans),levels=dict(Counter(v for t,v in records)),
                       samples=len(subset),spans=spans)
            for metric in ("cpu","gpu","memory","swap","disk_read_bps","disk_write_bps"):
                values=[v[metric] for v in subset if type(v.get(metric)) in (int,float)]
                if values:
                    point[metric]=dict(n=len(values),median=median(values),peak=max(values),
                                       delta=values[-1]-values[0] if len(spans)==1 and len(values)>1 else None)
            print(k,point,flush=True)
            report[k]=point
        check()
        path=BASE/("reading-costs-"+str(time_ns())+".json")
        print(path.name,freeze(path,report))


if __name__=="__main__":
    safe(costs)
