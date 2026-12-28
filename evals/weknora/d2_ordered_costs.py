"""Foreground reading with host counters at verified boundaries. No persistent sampler."""
from argparse import ArgumentParser
from pathlib import Path
from time import monotonic, time_ns
from unittest.mock import patch

import d2_ordered_read as reading
from d2_exam import freeze


def execute(check, store, args):
    from resource_cycle import host
    previous = {}
    points = []
    before = monotonic()
    def observe(label):
        nonlocal previous
        check()
        previous = host.sample(previous)
        row = {k:previous.get(k) for k in ("at","cpu","gpu","pressure","memory","swap",
                                         "capacity","disk_read_bps","disk_write_bps")}
        points.append(dict(stage=label, seconds=round(monotonic()-before,2), **row))
        check()
        if row["pressure"] not in ("normal","warning"):
            raise InterruptedError("pressure")
    write = reading.publish_progress
    def measured(store, reports, current, state):
        stamp = write(store, reports, current, state)
        observe(state)
        return stamp
    done = False
    path=reading.BASE/("ordered-host-"+str(time_ns())+".json")
    try:
        observe("before")
        with patch.object(reading,"publish_progress",measured):
            reading.run(check,store,args)
        observe("returned")
        done=True
    finally:
        data=dict(complete=done, after=args.after, shelf=args.shelf, batches=args.batches, points=points,
                  code=reading.sha(Path(__file__)), host=reading.sha(Path(host.__file__)))
        print("host",path.name,freeze(path,data),len(points),done,flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("--after",required=True)
    parser.add_argument("--batches",required=True,type=int,choices=range(1,25))
    args=parser.parse_args()
    args.shelf,args.books,args.resume=reading.SHELF,reading.PILOT,False
    reading.safe(lambda:reading.guarded("ordered-recovery",lambda check,store:execute(check,store,args)))
