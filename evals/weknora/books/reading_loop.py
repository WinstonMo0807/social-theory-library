"""Finite, foreground handoff between the existing reader, control replay and shelf planner.

One archive writer and one live guard across the whole invocation. No service, timer, retry
on pressure, or changes to a previously registered job. Only hashes cross stage boundaries.
"""
from argparse import ArgumentParser, Namespace
import gc
from pathlib import Path
import re

from books import compile_book, pass_audit, reading_round, shelf_session, shelf_step, verify_session
from contexts import preflight, session
from d2_discourse_plan import BASE, desk, key, sha, valid

VERSION = "foreground-reading-1"
HEADS = ("source","knowledge","layout")


PREVIOUS_DRIVER = "b9e8b6c6fa739c2650cc6c2d45a33f1b91094a43554858002a28b5471e7ee768"
PREVIOUS_SESSION = "17e34958fa4a08492403fae344760e85bf9d5c0f3d9b2a2a84f3db510e119a95"
PREVIOUS_PREFLIGHT = "e4233876059f1a2d7a89b3706fb45f2682781c2b184b2a3b0dd0aecbe51f0b79"


def session_programs(previous=False):
    # A paired upgrade. All other program and verifier dependencies must still match.
    code = shelf_session.programs()
    return [PREVIOUS_SESSION, *code[1:]] if previous else code


def driver_signature(driver):
    previous = driver == PREVIOUS_DRIVER
    admission = PREVIOUS_PREFLIGHT if previous else sha(Path(preflight.__file__))
    return key([VERSION,session_programs(previous),driver,sha(Path(reading_round.__file__)),
                sha(Path(verify_session.__file__)),admission,sha(Path(session.__file__))])


def fingerprint():
    return driver_signature(sha(Path(__file__)))


def heads(row):
    return tuple(row[k] for k in HEADS)


def current_heads():
    from catalog.services.research import book_compilation, book_review, scan_dependencies
    return tuple(desk.last(BASE/m.STATUS)["checkpoint"] for m in (book_compilation,book_review,scan_dependencies))


class Output:
    """Observe an existing command's final archive write. Never parse stdout or keep its bodies."""
    def __init__(self,store):
        self.store = store
        self.last = None

    def __getattr__(self,name):
        return getattr(self.store,name)

    def put(self,handle,value):
        self.store.put(handle,value)
        self.last = handle


def invoke(check,store,fn,args):
    check()
    output = Output(store)
    fn(check,output,args)
    check()
    valid(output.last is not None,"missing_output")
    return output.last


def validate_plan(plan):
    valid(plan["priority"]=="continuous" and plan["counts"]["books"]==58 and
          plan["published"] is False and plan["academic_acceptance"] is None and
          not plan["resume"] and plan["selection"]==sha(Path(reading_round.__file__)) and
          plan["program"]==sha(Path(shelf_step.__file__)),"wrong_plan")
    ids = [r["book"] for r in plan["order"]]
    blocked = set(plan["blocked"])
    valid(len(set(ids))==len(ids) and not set(ids)&blocked and
          all(type(n) is int and 1<=n<=58 for n in [*ids,*blocked]) and
          len(ids)+len(blocked)==plan["counts"]["open_books"],"lost_edition")
    if not ids:
        valid(bool(blocked)==bool(plan["counts"]["need_first"]+plan["counts"]["need_second"]),
              "misstated_coverage")


def keeps_priority(plan, target, extra):
    """Bound progress by finishing this group before any other pilot edition advances."""
    from fractions import Fraction
    def rank(book, gain=0):
        rows = [r for r in plan["groups"] if r["book"] == book]
        return (Fraction(sum(r["first"] + r["second"] for r in rows) + gain,
                         2 * sum(r["lines"] for r in rows)), book)
    ceiling = rank(target["book"], extra)
    return all(ceiling < rank(r["book"]) for r in plan["order"][1:]
               if r["book"] in reading_round.PILOT)


def second_batches(plan, limit):
    """Only an already started numbered group, never a repair, new group or change of priority."""
    if limit == 1:
        return 1
    target = plan["order"][0]
    if (target.get("reason") != "numbered" or target.get("stage") != "second"
            or target.get("repair") or target["book"] not in reading_round.PILOT
            or not target.get("second") or target["need_first"] or target["need_second"] <= 0
            or any((book, root) == (target["book"], target["root"])
                   for book, root, _ in plan["manual"])):
        return 1
    return limit if keeps_priority(plan, target, target["need_second"]) else 1


def pending_second(queue, part, target):
    """Find the exact unanswered sentence offsets, preserving the parent receipt identity."""
    group, = [g for g in part["summary"]["groups"] if g["root"] == target["root"]]
    counts = group["counts"]
    valid(part["ordinal"] == target["book"] and group["id"] == target["group"]
          and group["stage"] in ("second", "review") and not counts["need_first"]
          and counts["lines"] == counts["first"] == target["lines"], "foreign_second_group")
    waiting = set()
    for index in group["runs"]:
        run = part["summary"]["runs"][index]
        valid(run["root"] == target["root"], "other_run")
        for stage, j, start, stop in run["gaps"]:
            packets = queue["runs"][index]["packets"]
            valid(stage == "second" and type(j) is int and 0 <= j < len(packets), "bad_gap_parent")
            parent = packets[j]
            valid(type(start) is type(stop) is int and parent["start"] <= start < stop <= parent["stop"],
                  "bad_second_gap")
            offsets = {(parent["input"], i) for i in range(start, stop)}
            valid(waiting.isdisjoint(offsets), "overlapping_gaps")
            waiting.update(offsets)
    valid((group["stage"] == "second") == bool(waiting)
          and len(waiting) == counts["need_second"] == counts["lines"] - counts["second"],
          "unaccounted_sentences")
    return waiting, counts


def verify_second_steps(fetch, plan, steps, batches, disposition):
    """Audit every lease before the independent, all-originals replay of the combined result."""
    target = plan["order"][0]
    valid(steps and second_batches(plan, batches) == batches
          and disposition in ("advanced", "unchanged"), "wrong_second_plan")
    before = fetch(steps[0]["before"])
    queue = fetch(before["queue"])
    waiting, counts = pending_second(queue, before, target)
    valid(len(waiting) == target["need_second"] and counts["second"] == target["second"]
          and fetch(plan["source"])["books"][before["edition"]] == steps[0]["before"],
          "wrong_second_start")
    for number, step in enumerate(steps, 1):
        after = fetch(step["after"])
        old, new = before["entry"], after["entry"]
        valid(waiting and step["first_only"] is False and type(step["calls"]) is int and 0 < step["calls"] <= 4
              and all(before[k] == after[k] for k in ("edition", "ordinal", "queue", "legacy"))
              and all(old[k] == new[k] for k in ("snapshot", "ledger")), "changed_first_pass")
        left, totals = pending_second(queue, after, target)
        previous, current = (set(map(tuple, entry["bindings"])) for entry in (old, new))
        valid(len(previous) == len(old["bindings"]) and len(current) == len(new["bindings"])
              and previous <= current and left <= waiting, "lost_binding")
        added = current - previous
        private_before, private_after = (set(e.get("private", ())) for e in (old, new))
        valid(private_before <= private_after
              and private_after - private_before <= {r[3] for r in added}, "changed_namespace")
        gain = set()
        for parent, a, b, _, _, _ in added:
            valid(type(a) is type(b) is int and 0 <= a < b and b - a <= len(waiting),
                  "bad_second_range")
            offsets = {(parent, i) for i in range(a, b)}
            valid(offsets <= waiting and not gain & offsets, "overlap_or_wrong_group")
            gain.update(offsets)
        stopped = disposition == "unchanged" and number == len(steps)
        valid(gain == waiting - left and (not gain) == stopped
              and (not stopped or step["before"] == step["after"])
              and all(step[k] == totals[k] for k in ("first", "second", "drafts"))
              and counts["drafts"] <= totals["drafts"], "wrong_second_delta")
        before, waiting, counts = after, left, totals
    valid(len(steps) == batches or not waiting or disposition == "unchanged", "missing_lease")


def first_batches(plan,fetch,check,limit):
    """Join only complete first-reading batches when even finishing the group cannot change priority."""
    target = plan["order"][0]
    n = target["book"]
    if (limit==1 or target.get("reason")!="numbered" or target.get("stage")!="first"
            or target.get("second") or target.get("repair") or n not in reading_round.PILOT):
        return 1

    if not keeps_priority(plan, target, target["need_first"]):
        return 1
    for ed,uid in fetch(plan["source"])["books"].items():
        check()
        part = fetch(uid)
        if part["ordinal"]!=n:
            continue
        group, = [g for g in part["summary"]["groups"] if g["root"]==target["root"]]
        valid(part["edition"]==ed and group["id"]==target["group"]
              and group["counts"]["need_first"]==target["need_first"],"foreign_group")
        packets = shelf_session.first_packets
        if packets.eligible(part,group) or packets.continuation(part,group):
            return max(1,min(limit,group["counts"]["packets"]//4))
        return 1
    raise ValueError("missing_edition")


def verify_first_steps(fetch,steps):
    """Prove that each intermediate ledger extends the preceding one by the next four inputs."""
    first = fetch(steps[0]["before"])
    root = steps[0]["root"]
    queue = fetch(first["queue"])
    ledger = fetch(first["entry"]["ledger"])
    for step in steps:
        before,after = fetch(step["before"]),fetch(step["after"])
        group, = [g for g in before["summary"]["groups"] if g["root"]==root]
        next_four = list(shelf_session.first_packets.unfinished(queue,group,ledger))
        expected = {p["input"] for _,_,p in next_four}
        gain = sum(p["stop"]-p["start"] for _,_,p in next_four)
        new = fetch(after["entry"]["ledger"])
        valid(len(expected)==4 and gain>0 and group["stage"]=="first"
              and step["first_only"] is True and step["calls"]==4
              and before["ordinal"]==after["ordinal"]==step["book"]
              and all(before[k]==after[k]==first[k] for k in ("edition","queue","legacy"))
              and all(before["entry"][k]==after["entry"][k] for k in ("snapshot","bindings","graph"))
              and ledger["replies"].items()<=new["replies"].items()
              and new["replies"].keys()-ledger["replies"].keys()==expected
              and step["first"]==group["counts"]["first"]+gain
              and step["second"]==group["counts"]["second"]==0 and step["drafts"]==0,
              "different_batch")
        latest, = [g for g in after["summary"]["groups"] if g["root"]==root]
        valid(group["id"]==latest["id"] and all(latest["counts"][k]==step[k]
              for k in ("first","second","drafts")),"different_group_progress")
        ledger = new


def validate_completion(fetch,plan_id,plan,receipt,batches,*,previous=False):
    result = fetch(receipt)
    intent = fetch(result["session"])
    valid(intent==dict(version="shelf-session-2",plan=plan_id,books=1,batches=batches,
                       program=session_programs(previous),fast=bool(batches),
                       publication=False,academic_acceptance=None),"different_reader")
    check_private(result)
    steps = result["steps"]
    target = plan["order"][0]
    valid(type(batches) is int and 0<=batches<=3 and len(steps)<=max(1,batches)
          and all((s["book"],s["root"])==(target["book"],target["root"])
                  and type(s["calls"]) is int and 0<=s["calls"]<=4 for s in steps),"wrong_group")
    if batches>1 and result["disposition"]!="recovered":
        valid(all(a["after"]==b["before"] for a,b in zip(steps,steps[1:])), "broken_sequence")
        if target["stage"] == "second":
            verify_second_steps(fetch,plan,steps,batches,result["disposition"])
        else:
            valid(len(steps)==batches and target["stage"]=="first" and target["reason"]=="numbered"
                  and not target.get("repair") and not target["second"],"broken_sequence")
            verify_first_steps(fetch,steps)
    moved = result["source"]!=plan["source"]
    calls = result["calls"]
    disposition = result["disposition"]
    valid(type(calls) is int and 0<=calls<=4*batches and calls==sum(s["calls"] for s in steps)
          and result["projections"]==int(moved) and (moved or heads(plan)==heads(result))
          and (not moved or steps) and (
              (disposition=="recovered" and moved and not calls and len(steps)==1) or
              (disposition=="verified" and not batches and not moved and not calls) or
              (disposition=="advanced" and batches and moved) or
              (disposition=="unchanged" and batches)),"bad_completion")
    return result


def check_private(record):
    valid(record["publication"] is False and record["academic_acceptance"] is None,"not_private")


def control_delta(fetch,plan,receipt,result,control):
    check_private(control)
    valid(control["completion"]==receipt and control["source"]==result["source"]
          and control["program"]==sha(Path(verify_session.__file__))
          and control["books"]==1 and control["control_calls"]==0,"unverified_result")
    old,new = [fetch(h["source"]) for h in (plan,result)]
    valid(old["origin"]==new["origin"] and old["books"].keys()==new["books"].keys()
          and len(new["books"])==58 and old["counts"]["lines"]==new["counts"]["lines"],
          "different_collection")
    changes = [ed for ed,k in old["books"].items() if new["books"][ed]!=k]
    valid(len(changes)==result["projections"],"foreign_progress")
    if changes:
        ed = changes[0]
        first,last = result["steps"][0],result["steps"][-1]
        valid(old["books"][ed]==first["before"] and new["books"][ed]==last["after"] and
              fetch(last["after"])["ordinal"]==last["book"],"different_step")
    delta = {k:new["counts"].get(k,0)-old["counts"].get(k,0)
             for k in ("first","second","drafts","holds","notes")}
    valid(delta==control["delta"] and min(delta["first"],delta["second"])>=0,"wrong_delta")
    return delta


def cold(check):
    from resource_cycle import inactive
    from d2_voice_cycle import resident
    gc.collect()
    preflight.reserve(session.Probe(),shelf_session.reading_pause,preflight.continuity,
                      lambda watch:inactive() and resident(watch)==[],heavy=True,watch=check)


class Journal:
    """The subordinate programs remain the sole authors of their own receipts and heads."""
    def __init__(self,store,start):
        valid(isinstance(start,str) and re.fullmatch("[0-9a-f]{64}",start),"bad_plan_id")
        self.name = "reading-loop-"+start+".jsonl"
        self.store,self.start,self.program = store,start,fingerprint()
        self.fetch = compile_book.fetcher(store)
        self.pointer = desk.last(BASE/self.name)
        if self.pointer:
            row = self.fetch(self.pointer["checkpoint"])
            valid(row["start"]==start,"different_run")
            check_private(row)
            self.state = row["state"]
            if row["program"]!=self.program:
                # Only a completed, independently verified round of the immediately preceding
                # version is transferable. An interrupted older run needs its original driver.
                valid(row["program"]==driver_signature(PREVIOUS_DRIVER) and self.state["stage"]=="ready"
                      and self.state["rounds"]>0,"different_run")
                plan = self.fetch(self.state["plan"])
                control = self.fetch(self.state["control"])
                receipt = control["completion"]
                intent = self.fetch(self.fetch(receipt)["session"])
                prior = self.fetch(intent["plan"])
                validate_plan(prior)
                validate_plan(plan)
                result = validate_completion(self.fetch,intent["plan"],prior,receipt,intent["batches"],previous=True)
                control_delta(self.fetch,prior,receipt,result,control)
                valid(heads(plan)==heads(result)==current_heads()
                      and result["disposition"]!="unchanged","different_boundary")
        else:
            self.state = dict(stage="ready",plan=start,rounds=0)

    def save(self,**state):
        valid(self.program==fingerprint() and self.pointer==desk.last(BASE/self.name),"changed_run")
        record = dict(start=self.start,program=self.program,state=state,previous=self.pointer.get("checkpoint"),
                      publication=False,academic_acceptance=None)
        stamp = key(record)
        self.store.put(stamp,record)
        valid(self.fetch(stamp)==record,"lost_checkpoint")
        desk.append(BASE,self.name,dict(checkpoint=stamp))
        self.pointer = desk.last(BASE/self.name)
        valid(self.pointer.get("checkpoint")==stamp,"changed_pointer")
        self.state = state
        print("checkpoint",state["stage"],stamp,flush=True)

def inspect(check,store,plan):
    """Check permission, revisions and interruption ordering without starting inference."""
    base,items,access,receipt,current = shelf_step.prepare(
        check,store,Namespace(after=plan["source"],resume=None))
    chosen = reading_round.focus(base,items,access,receipt,compile_book.fetcher(store),current,check,plan["audit"])
    current()
    valid(plan==chosen,"changed_queue")


def drive(check,store,journal,sessions,*,completion=None,first_limit=1,second_limit=1):
    valid(type(sessions) is int and 0<=sessions<=8
          and type(first_limit) is int and 1<=first_limit<=3
          and type(second_limit) is int and 1<=second_limit<=3,"batch_limit")
    fetch = journal.fetch
    issued = verified = calls = 0
    while True:
        check()
        state = journal.state
        stage,plan_id,rounds = state["stage"],state["plan"],state["rounds"]
        plan = fetch(plan_id)
        validate_plan(plan)
        if completion:
            # Only bridge an interruption after the original driver wrote a completion.
            valid(stage=="reading" and not sessions,"unexpected_completion")
            result = validate_completion(fetch,plan_id,plan,completion,state["batches"])
            valid(current_heads()==heads(result),"moved")
            journal.save(**dict(state,stage="control",completion=completion))
            completion = None
            continue
        if stage in {"ready","reading","attention"}:
            valid(current_heads()==heads(plan),"reconcile_before_resume")
            if stage=="attention":
                reason = "inspect_stalled_group"
                break
            if stage=="ready" and (issued>=sessions or not plan["order"]):
                if not verified:
                    inspect(check,store,plan)
                reason = ("batch_limit" if sessions else "inspected") if plan["order"] else (
                    "manual_pending" if plan["blocked"] else "text_exhausted")
                break
            # A process stopped mid-read must reconcile cached answers with zero new requests.
            batches = 0
            if stage=="ready":
                batches = first_batches(plan,fetch,check,min(first_limit,sessions-issued))
                if batches == 1:
                    batches = second_batches(plan,min(second_limit,sessions-issued))
                cold(check)
                issued += batches
            journal.save(stage="reading",plan=plan_id,rounds=rounds,batches=batches)
            uid = invoke(check,store,shelf_session.run,Namespace(plan=plan_id,books=1,batches=batches))
            result = validate_completion(fetch,plan_id,plan,uid,batches)
            valid(current_heads()==heads(result),"different_heads")
            journal.save(stage="control",plan=plan_id,rounds=rounds,batches=batches,completion=uid)
            continue
        valid(stage in {"control","audit","plan"},"unknown_stage")
        uid = state["completion"]
        result = validate_completion(fetch,plan_id,plan,uid,state["batches"])
        valid(current_heads()==heads(result),"different_heads")
        if stage=="control":
            handle = invoke(check,store,verify_session.run,uid)
            control_delta(fetch,plan,uid,result,fetch(handle))
            journal.save(**dict(state,stage="audit",control=handle))
            continue
        delta = control_delta(fetch,plan,uid,result,fetch(state["control"]))
        source = result["source"]
        if result["projections"]:
            if stage=="audit":
                gc.collect()
                audit = invoke(check,store,pass_audit.run,source)
                journal.save(**dict(state,stage="plan",audit=audit))
                continue
            audit = fetch(state["audit"])
            check_private(audit)
            valid(heads(audit)==heads(result) and audit["program"]==sha(Path(pass_audit.__file__)),
                  "foreign_audit")
            next_id = invoke(check,store,reading_round.run,Namespace(after=source,audit=state["audit"]))
            following = fetch(next_id)
            validate_plan(following)
            valid(heads(following)==heads(result) and following["audit"]==state["audit"],"bad_replan")
        else:
            next_id = plan_id
        check()
        valid(current_heads()==heads(result),"moved")
        stalled = (result["disposition"]=="unchanged" or
                   (result["disposition"]!="verified" and delta["first"]+delta["second"]==0))
        journal.save(stage="attention" if stalled else "ready",plan=next_id,
                     rounds=rounds+int(result["projections"]),control=state["control"])
        verified += 1
        calls += result["calls"]
        print("controlled",state["control"],delta,flush=True)

    check()
    valid(current_heads()==heads(plan),"moved")
    next_row = plan["order"][0] if plan["order"] else None
    report = dict(reason=reason,source=plan["source"],plan=plan_id,rounds=rounds,issued=issued,
                  verified=verified,receipt_calls=calls,waiting=len(plan["order"]),
                  manual=sum(n for _,_,n in plan["manual"]),blocked=len(plan["blocked"]),
                  next_group=[next_row["book"],next_row["root"]] if next_row else None,
                  program=journal.program,last=journal.pointer.get("checkpoint"),
                  publication=False,academic_acceptance=None)
    stamp = key(report)
    store.put(stamp,report)
    valid(fetch(stamp)==report,"lost_report")
    print("loop",stamp,report,flush=True)
    return report


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--plan",required=True,help="Initial continuous plan. Reuse this ID to resume.")
    cli.add_argument("--sessions",type=int,choices=range(9),default=0,
                     help="At most this many new one-book batches. Default: verify/recover only.")
    cli.add_argument("--completion",help="Finished session if interrupted before control checkpoint.")
    cli.add_argument("--first-limit",type=int,choices=(1,2,3),default=1,
                     help="At most this many serial first-reading batches before projecting the shelf.")
    cli.add_argument("--second-limit",type=int,choices=(1,2,3),default=1,
                     help="At most this many serial second-reading batches in the same numbered group.")
    args = cli.parse_args()
    session.safe(lambda:session.protected("reading-loop",bool(args.sessions),
        lambda check,store:drive(check,store,Journal(store,args.plan),args.sessions,
                                 completion=args.completion,first_limit=args.first_limit,second_limit=args.second_limit)))
