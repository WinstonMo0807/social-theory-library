"""Join the two private reading ledgers to completed local calls. Never estimate missing token counts."""
from collections import defaultdict,Counter
from datetime import datetime
import json
from pathlib import Path

from d2_discourse_plan import guarded,key,safe,sha,valid,MODEL
from d2_work import BASE,desk
from d2_scholar_trial import limited


def timestamp(event):
    return datetime.fromisoformat(event["at"]).timestamp()


def costs(events,model,expected):
    """Match every attempt, including guard pauses before a later save of the same input."""
    outstanding = {}
    seen = set()
    intervals = []
    for entry in events:
        handle = entry["key"]
        if handle not in expected:
            continue
        job,status,_ = expected[handle]
        valid(entry["job"]==job,"wrong_job")
        if entry["status"]=="started":
            valid(not outstanding and handle not in seen,"repeated_or_overlapping")
            outstanding[handle] = timestamp(entry)
        else:
            paused = entry["status"]=="paused" and entry.get("error")=="InterruptedError"
            valid(handle in outstanding and (paused or
                  (status in ("saved","failed") and entry["status"]==status)),"unmatched_completion")
            if not paused:
                if status=="failed":
                    valid(entry["error"]=="ValueError","unrelated_failure")
                seen.add(handle)
            intervals.append((outstanding.pop(handle),timestamp(entry)+1,handle,paused))
    required = {h for h,(_,s,_) in expected.items() if s!="pending"}
    valid(intervals and not outstanding and seen==required,"missing_run")
    selected = [v for v in model if intervals[0][0]<=v["at"]<intervals[-1][1]]
    valid(len(intervals)==len(selected),"nonisolated_run")
    totals = defaultdict(Counter)
    details = []
    for (start,stop,handle,paused),call in zip(intervals,selected,strict=True):
        job,status,ceiling = expected[handle]
        valid(start<=call["at"]<stop and call["model"]==MODEL and
              type(call["ms"]) is int and call["ms"]>=0,"ambiguous_interval")
        if paused:
            # This model log writes only elapsed time when the pressure guard fires.
            # Never turn missing counters into zero tokens, a truncation or a result.
            valid(call["complete"] is False and
                  all(call.get(k) is None for k in ("prompt","generated","stop")),"ambiguous_pause")
            totals[job].update(paused=1,paused_ms=call["ms"],unknown_tokens=1)
            details.append([handle,"paused",key(call)])
            continue
        done = status=="saved"
        valid(call["complete"] is done and
              all(type(call[k]) is int and call[k]>=0 for k in ("prompt","generated"))
              and call["stop"]==("stop" if done else "length")
              and (call["generated"]<=ceiling if done else call["generated"]==ceiling),
              "ambiguous_meter")
        totals[job].update(calls=1,prompt=call["prompt"],generated=call["generated"],ms=call["ms"],
                           length=int(not done))
        details.append([handle,key(call)])
    return dict(totals),key(details)


def run(check,store):
    from catalog.services.research import context_retry as retry
    rr = retry.rr
    watch,_ = limited(store,check)
    def read(module):
        h = desk.last(BASE/module.STATUS)
        data = store.get(h["checkpoint"])
        valid(data and key(data)==h["checkpoint"] and data["counts"]==h["counts"] and
              (module is retry or not data["counts"].get("pending")) and
              data["version"]==module.VERSION and data["model"]==MODEL,"incomplete_run")
        return h,data
    first,original = read(rr)
    extra,report = read(retry)
    valid(report["original"]==first["checkpoint"] and original["books"].keys()==report["books"].keys(),
          "wrong_source")
    expected = {}
    for edition,rows in original["books"].items():
        valid({u for u,r in rows.items() if r["state"]=="incomplete"}==report["books"][edition].keys(),
              "missing_recovery")
        for uid,row in rows.items():
            for module,receipt in ((rr,row),(retry,report["books"][edition].get(uid))):
                if not receipt:
                    continue
                watch()
                handle = receipt["input"]
                valid(handle not in expected and receipt["state"] in ("incomplete","compared","pending"),"bad_receipt")
                if module is retry:
                    valid(receipt["first"]==row["input"] and receipt["failure_of_first"]==row["failure"],
                          "changed_recovery")
                status = {"compared":"saved","incomplete":"failed","pending":"pending"}[receipt["state"]]
                if status=="pending":
                    valid(module is retry and store.get(handle) is None and
                          store.get(key(retry.failure(handle))) is None,"unreconciled_result")
                elif status=="saved":
                    valid(key(store.get(handle))==receipt["response"],"wrong_result")
                else:
                    valid(store.get(handle) is None and
                          store.get(receipt["failure"])==dict(version=module.VERSION,input=handle,issue="incomplete"),
                          "wrong_failure")
                # Original single-sentence retries may already have the larger ceiling.
                expected[handle] = (module.VERSION,status,retry.LIMIT if module is retry else
                                    (770 if status=="failed" else 1200))
    def rows(path):
        valid(path.is_file() and not path.is_symlink() and not path.stat().st_mode & 0o077,"unsafe_ledger")
        with path.open() as f:
            for i,line in enumerate(f):
                if not i%2000:
                    watch()
                yield json.loads(line)
    totals,calls = costs(rows(BASE/"artifacts"/"jobs.jsonl"),rows(BASE/"discourse-1"/"model.jsonl"),expected)
    pending = sum(s=="pending" for _,s,_ in expected.values())
    valid(pending==report["counts"].get("pending",0),"wrong_pending")
    valid(first==desk.last(BASE/rr.STATUS) and extra==desk.last(BASE/retry.STATUS),"stale")
    body = dict(first=first["checkpoint"],extra=extra["checkpoint"],totals=totals,pending=pending,
                calls=calls,code=sha(Path(__file__)))
    rid = key(body)
    store.put(rid,body)
    valid(store.get(rid)==body,"lost_receipt")
    print("meter",rid,totals,"pending",pending,flush=True)


if __name__=="__main__":
    safe(lambda:guarded("context-meter",run))
