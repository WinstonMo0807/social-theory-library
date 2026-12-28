"""Reconcile a completed prefix of the private reading loop. Never start inference.

The model log has no job key. Count a row only when the entire serialized
start/admission/outcome sequence and the wall-clock interval agree. Preserve
the cost of attempts before a pause even if the later verification made no calls.
"""
from argparse import ArgumentParser
from collections import Counter
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import stat

from books import reading_loop as loop
from contexts import preflight, session
from d2_discourse_plan import BASE, ROOT, desk, key, sha, valid

ORDERED = {"first": "ordered-role", "second": "ordered-units"}


def number(n):
    return type(n) is int and 0 <= n < 2**53


def scan(path, check, consume):
    desk.verify_directory(path.parent)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        before = os.fstat(f.fileno())
        valid(stat.S_ISREG(before.st_mode) and before.st_uid == os.getuid()
              and not before.st_mode & 0o077, "unsafe_log")
        for i in range(1_000_000):
            if i % 256 == 0:
                check()
            line = f.readline(65537)
            if not line:
                break
            valid(len(line) <= 65536 and line.endswith(b"\n"), "partial_log")
            row = json.loads(line)
            valid(isinstance(row, dict), "bad_event")
            consume(row)
        else:
            raise ValueError("log_too_large")
        after = path.lstat()
        valid(os.path.samestat(before, after) and before.st_size == after.st_size
              and before.st_mtime_ns == after.st_mtime_ns, "changed_log")


def windows(pointers, start, end, fetch, check):
    """Require a contiguous progression through the original plans and control receipts."""
    previous, plan_id, pending, result = None, start, [], []
    for row in pointers:
        check()
        record = fetch(row["checkpoint"])
        loop.check_private(record)
        state = record["state"]
        stage = state["stage"]
        valid(record["previous"] == previous and record["start"] == start and number(row["at"])
              and state["rounds"] == len(result) + int(stage == "ready")
              and (stage == "ready" or state["plan"] == plan_id), "journal_chain")
        previous = row["checkpoint"]
        pending.append((row["at"], state))
        if stage != "ready":
            continue
        stages = [s["stage"] for _, s in pending]
        n = len(stages) - 4
        valid(n > 0 and stages == ["reading"]*n + ["control","audit","plan","ready"]
              and all(x[0] <= y[0] for x,y in zip(pending, pending[1:]))
              and (not result or result[-1]["end"] <= pending[0][0]), "journal_order")
        plan = fetch(plan_id)
        proof = fetch(state["control"])
        uid = proof["completion"]
        done = fetch(uid)
        intent = fetch(done["session"])
        loop.check_private(intent)
        loop.check_private(done)
        valid(intent["plan"] == plan_id and intent["batches"] == pending[n-1][1]["batches"]
              and all(s["completion"] == uid for _,s in pending[n:n+3])
              and all(s["control"] == state["control"] for _,s in pending[n+1:])
              and done["projections"] == 1 and number(done["calls"])
              and all(number(done[k]) for k in ("project_ms","total_ms"))
              and done["project_ms"] <= done["total_ms"] and number(proof["elapsed_ms"])
              and loop.heads(fetch(state["plan"])) == loop.heads(done), "receipt_chain")
        delta = loop.control_delta(fetch, plan, uid, done, proof)
        target = plan["order"][0]
        kind = target["stage"]
        valid(kind in ORDERED and (kind == "first" or not delta["first"])
              and all(s["book"] == target["book"] and s["root"] == target["root"]
                      for s in done["steps"]), "mixed_round")
        if kind == "first" and delta["second"]:
            kind = "mixed"
        result.append(dict(initial=delta["first"], reread=delta["second"], first=pending[0][0], end=row["at"], control_at=pending[n][0],
                           plan=plan_id, kind=kind, edition=target["book"], attempts=n,
                           completion=uid, session=done["session"], calls=done["calls"],
                           disposition=done["disposition"], progress=delta["first"]+delta["second"], drafts=delta["drafts"],
                           project_ms=done["project_ms"], total_ms=done["total_ms"],
                           verify_ms=proof["elapsed_ms"]))
        plan_id, pending = state["plan"], []
        if previous == end:
            return result
    raise ValueError("unverified_endpoint")


def readings(jobs, models, kind, model, window):
    """Job times have one-second precision; model completion times are fractional."""
    valid(kind in ORDERED or kind == "mixed", "stage")
    allowed = set(ORDERED.values()) if kind == "mixed" else {ORDERED[kind]}
    starts, stops, events = [], [], []
    for at, j in jobs:
        name, status = j["job"], j["status"]
        if name in ORDERED.values():
            valid(name in allowed, "mixed_jobs")
            events.append((at,j))
        elif name == "shelf-session":
            if status == "started":
                valid(j["plan"] == window["plan"], "other_plan")
                starts.append(j["key"])
            elif status == "finished":
                stops.append((j["key"],j["receipt"]))
            elif status in ("ready","paused"):
                valid(starts and j["key"] == starts[-1] and j["stage"] == "before_stream", "other_session")
                events.append((at,j))
    valid(len(starts) == window["attempts"] and starts[-1] == window["session"]
          and stops == [(starts[-1],window["completion"])] and len(events)%3 == 0, "session_count")
    result = Counter()
    phases = []
    last = window["first"]
    for i in range(0, len(events), 3):
        (begin, a), (gate, b), (end, c) = events[i:i+3]
        valid(a["job"] == c["job"] and a["job"] in allowed and a["status"] == "started"
              and a["key"] == c["key"] and b["job"] == "shelf-session"
              and window["first"] <= begin <= gate <= end <= window["control_at"], "orphan_request")
        if b["status"] == "paused":
            valid(c["status"] == "paused", "bad_pause")
            result["not_sent"] += 1
            continue
        valid(b["status"] == "ready" and type(b["cold"]) is bool
              and result["requests"] < len(models), "missing_inference")
        m = models[result["requests"]]
        at = m["at"]
        valid(m["model"] == model and type(at) in (int, float) and math.isfinite(at)
              and all(number(m.get(k)) for k in ("ms","generated","prompt"))
              and max(gate,last)-.001 <= at-m["ms"]/1000 < gate+1.001
              # Saving/validating the response follows model completion. The
              # second-resolution save stamp may cross one clock boundary.
              and end-1 < at < end+1, "mismatched_inference")
        last = at
        valid((c["status"] == "saved" and m["complete"] is True and m["stop"] == "stop")
              or (c["status"] == "failed" and m["complete"] is False and m["stop"] == "length"),
              "unclassified_outcome")
        phase = "first" if a["job"] == ORDERED["first"] else "second"
        phases.append(phase)
        result[phase+"_requests"] += 1
        result[phase+"_ms"] += m["ms"]
        result[phase+"_tokens"] += m["prompt"]+m["generated"]
        result[phase+"_clipped"] += int(not m["complete"])
        result.update(requests=1, cold=int(b["cold"]), prompt=m["prompt"],
                      generated=m["generated"], model_ms=m["ms"])
        if not m["complete"]:
            result.update(clipped=1, clipped_ms=m["ms"], clipped_tokens=m["prompt"]+m["generated"])
        if b["key"] == window["session"]:
            result["in_final"] += 1
        else:
            result["prior_calls"] += 1
    if kind == "mixed":
        valid(phases == sorted(phases) and set(phases)==set(ORDERED), "mixed_order")
    valid(len(models) == result["requests"] and result["in_final"] == window["calls"]
          and (window["disposition"] == "advanced" or
               window["disposition"] == "recovered" and result["in_final"] == 0), "wrong_total")
    return result


def summarize(rows, jobs, models, model, check):
    output = {}
    tally = Counter()
    fingerprints = []
    for w in rows:
        check()
        local = [(t,j) for t,j in jobs if w["first"] <= t <= w["control_at"]]
        timings = [m for m in models if w["first"] <= m["at"] < w["control_at"]+1]
        per = readings(local, timings, w["kind"], model, w)
        memory = [v for t,v in local if v["job"] == "chapter-budget"
                  and v.get("stage") in ("before","stream","saved")]
        valid(sum(v["stage"]=="saved" for v in memory)==per["requests"]
              and all(number(v["memory"]) and v["memory"] and number(v["swap"])
                      and v["status"] == "sample" and v["pressure"] == "normal" for v in memory),
              "unaligned_samples")
        per.update(rounds=1, samples=len(memory), recovered=int(w["disposition"]=="recovered"),
                   elapsed_s=w["end"]-w["first"])
        for k in ("initial","reread","progress","drafts","total_ms","project_ms","verify_ms"):
            per[k] = w[k]
        name = w["kind"]
        block = output.setdefault(name, dict(counts=Counter(), peak=0, low_swap=None, high_swap=None))
        block["counts"].update(per)
        if memory:
            block["peak"] = max(block["peak"], max(x["memory"] for x in memory))
            for field,op in (("low_swap",min),("high_swap",max)):
                value = op(x["swap"] for x in memory)
                block[field] = value if block[field] is None else op(block[field], value)
        tally.update(per)
        fingerprints.append(key([w,local,timings]))
    valid(tally["requests"] == len(models)
          and sum(x["job"]=="shelf-session" and x["status"]=="ready" for _,x in jobs)==len(models),
          "unassigned_model_event")
    return dict(phases=output, counts=tally, editions=len({w["edition"] for w in rows}),
                span_s=rows[-1]["end"]-rows[0]["first"], inputs=key(fingerprints))


def inputs(check, store, start, end):
    valid(all(re.fullmatch("[0-9a-f]{64}",h) for h in (start,end)), "wrong_id")
    pointers = []
    scan(BASE/f"reading-loop-{start}.jsonl", check, pointers.append)
    rows = windows(pointers,start,end,loop.compile_book.fetcher(store),check)
    first, until = rows[0]["first"], rows[-1]["end"]+1
    jobs, models = [], []

    def job(row):
        if row["job"] in (*ORDERED.values(), "shelf-session","chapter-budget"):
            stamp = datetime.fromisoformat(row["at"])
            valid(stamp.tzinfo is not None, "untimed_event")
            at = stamp.timestamp()
            if first <= at < until and (row["job"]!="chapter-budget" or
                                        row.get("stage") in ("before","stream","saved")):
                jobs.append((at,row))

    def timing(row):
        valid(type(row.get("at")) in (int,float) and math.isfinite(row["at"]), "untimed_model")
        if first <= row["at"] < until:
            models.append(row)
    scan(BASE/"artifacts/jobs.jsonl",check,job)
    scan(ROOT/"model.jsonl",check,timing)
    return rows,jobs,models


def run(check,store,start,end):
    rows,jobs,models = inputs(check,store,start,end)
    report = summarize(rows,jobs,models,loop.compile_book.MODEL,check)
    report.update(start=start, end=end, code=sha(Path(__file__)), publication=False,
                  academic_acceptance=None, cost_scope="journal_and_observed_model_intervals")
    check()
    stamp = key(report)
    store.put(stamp,report)
    valid(store.get(stamp) == report, "missing_report")
    print("costs",stamp,json.dumps(report,sort_keys=True))


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--plan",required=True)
    parser.add_argument("--ready",required=True)
    args = parser.parse_args()
    preflight.main(False)
    session.safe(lambda: session.protected("reading-costs",False,
        lambda check,store: run(check,store,args.plan,args.ready)))
