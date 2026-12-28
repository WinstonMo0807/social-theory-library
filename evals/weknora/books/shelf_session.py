"""Several short, serial leases. No pending answer is observable as a completed reading.

Every batch goes through the existing single-edition reader, including local cooldown,
authorization and immutable answer binding. The final replay can also run without a model.
"""
from argparse import ArgumentParser, Namespace
from collections import Counter
from pathlib import Path
from time import monotonic

from books import compile_book, first_packets, layout_impact, reading_priority, shelf_step
from contexts.session import protected, safe
from d2_discourse_plan import BASE, desk, key, sha, valid
from d2_scholar_trial import limited


def schedule(rows, batches, replay, advance, check, remaining):
    """Round robin over a frozen prefix. Repair interrupted work before any inference."""
    valid(type(batches) is int and 0 <= batches <= 8 and 1 <= len(rows) <= 8
          and len({r["book"] for r in rows}) == len(rows), "session_limits")
    queue = []
    recovered = False
    for row in rows:
        check()
        if replay(row):
            recovered = True
        if remaining(row):
            queue.append(row)
    check()
    if recovered:
        return "recovered"
    if not batches:
        return "verified"
    for _ in range(batches):
        if not queue:
            break
        row = queue.pop(0)
        check()
        before = remaining(row)
        advance(row)
        check()
        after = remaining(row)
        valid(0 <= after <= before, "regression")
        if before == after:
            # Even a truncation is saved, but a stalled group cannot start another lease.
            return "unchanged"
        if after:
            queue.append(row)
    return "advanced"


def combine(receipt, selected, staged, fetch, check):
    """Rebuild the unchanged, private book-compilation format from the live baseline."""
    roots = {r["book"]:r["root"] for r in selected}
    valid(len(roots) == len(selected) and roots.keys()==staged.keys(), "selection_changed")
    books = dict(receipt["books"])
    totals, before = Counter(), Counter()
    seen = set()
    for ed, prior in receipt["books"].items():
        check()
        old = fetch(prior)
        n = old["ordinal"]
        valid(old["edition"]==ed and n not in seen, "duplicate_book")
        seen.add(n)
        before.update(old["summary"]["counts"])
        if n not in staged:
            totals.update(old["summary"]["counts"])
            continue
        part = fetch(staged[n])
        valid(all(old[k]==part[k] for k in ("edition","ordinal","queue","legacy"))
              and part["entry"]["snapshot"]==old["entry"]["snapshot"], "different_edition")
        old_replies = fetch(old["entry"]["ledger"])["replies"]
        replies = fetch(part["entry"]["ledger"])["replies"]
        valid(old_replies.items() <= replies.items() and
              {tuple(b) for b in old["entry"]["bindings"]} <=
              {tuple(b) for b in part["entry"]["bindings"]}, "lost_receipts")
        root = roots[n]
        matches = 0
        for a,b in zip(old["summary"]["groups"],part["summary"]["groups"],strict=True):
            if a["root"]!=root:
                valid(a==b,"different_group")
                continue
            matches += 1
            first,last = a["counts"],b["counts"]
            valid(a["id"]==b["id"] and b["root"]==root and first["lines"]==last["lines"]
                  and all(first[k]<=last[k] for k in ("first","second","drafts"))
                  and last["lines"]==last["need_first"]+last["first"]
                  and last["first"]==last["need_second"]+last["second"], "coverage")
        valid(matches==1,"missing_group")
        books[ed] = staged[n]
        totals.update(part["summary"]["counts"])
    valid(seen == set(range(1,len(books)+1)) and roots.keys() <= seen
          and dict(before)==receipt["counts"] and totals["lines"]==before["lines"]
          and totals["lines"]==totals["need_first"]+totals["need_second"]+totals["second"]
          and receipt["state"]=="private_compilation", "shelf_drift")
    return dict(receipt,books=books,counts=dict(totals))


def scheduled_pause(channel=None, *, reading=False):
    """Read-only hint from the local broker. Never acquire a second lease or override a gate."""
    import json
    import os
    import socket
    from time import time

    root = Path.home()/".local/share/winston-scheduler"
    if channel is None:
        if not root.exists():
            return None  # On other hosts the existing HTTP and memory guards still apply.
        channel = root/"queue.sock"
    try:
        if channel.is_symlink() or not channel.is_socket() or channel.stat().st_uid != os.getuid():
            return "scheduler_unavailable"
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
            client.settimeout(2)
            client.connect(str(channel))
            client.sendall(b'{"op":"status"}\n')
            with client.makefile("rb") as stream:
                data = stream.readline(262145)
        if len(data)>262144 or not data.endswith(b"\n"):
            return "scheduler_unavailable"
        report = json.loads(data)
        if not isinstance(report,dict) or type(report.get("time")) is not int or abs(time()-report["time"])>10:
            return "scheduler_unavailable"
        if not accepts_mode(report, reading):
            return "scheduler_paused"
        apps = report.get("apps")
        if not isinstance(apps,dict) or not apps:
            return "scheduler_unavailable"
        if apps.get("site") is not True:
            return "site_health_pending"
        if not isinstance(apps.get("wx"),list) or not apps["wx"] or not all(v is True for v in apps["wx"]):
            return "foreground_health_pending"
        return None
    except (OSError,ValueError,RecursionError):
        return "scheduler_unavailable"


def accepts_mode(report, reading):
    """A timed library preference is for book requests, never a lease or a blanket release."""
    if report.get("mode") == "auto":
        return True
    until = report.get("until")
    return (reading and report.get("mode") == "library" and report.get("protocol") == 21
            and report.get("target") == "" and type(until) is int
            and 0 < until - report["time"] <= 720*60
            and report.get("storageError") is False and report.get("registryError") is False
            and report.get("archiveUnknown") is False)


def reading_pause():
    return scheduled_pause(reading=True)


def require_ready(store, uid):
    reason = reading_pause()
    if reason:
        store.event("shelf-session",uid,"paused",stage="before_model",reason=reason)
        print("deferred before inference",reason,flush=True)
        raise InterruptedError(reason)


class BatchBudget:
    """Share the original host budget without restarting its swap baseline."""
    def __init__(self, parent, pressure, ready=None, admit=None):
        self.admit = admit
        self.parent, self.pressure = parent, pressure
        self.ready = ready
        self.calls = 0

    def before_request(self, calls):
        valid(calls==self.calls and self.calls < 4, "batch_size")
        if self.ready is not None:
            self.ready()
        self.parent.before_request(calls)
        if self.pressure()!=1:
            raise InterruptedError("not_idle")

    def monitor(self, client, calls, check):
        # Reader increments its own call counter before opening the response stream.
        valid(calls==self.calls+1 and calls<=4, "unexpected_stream")
        from contextlib import contextmanager
        if self.admit is not None:
            self.admit(calls)
        observed = self.parent.monitor(client,calls,check)
        parent = self.parent

        class Progress:
            """The HTTP read timeout resets on keepalives. They are not model output."""
            @contextmanager
            def stream(self, *args, **kwargs):
                self.last = monotonic()
                with observed.stream(*args, **kwargs) as stream:
                    self.response = stream
                    yield self

            def raise_for_status(self):
                return self.response.raise_for_status()

            def iter_lines(self):
                for line in self.response.iter_lines():
                    now = monotonic()
                    if line.strip():
                        self.last = now
                        yield line
                    else:
                        check()
                        if now - self.last >= 90:
                            parent.stopped = True
                            parent.store.event("chapter-budget",parent.key,"paused",stage="stream",
                                               calls=calls,reason="model_keepalive_only",
                                               seconds=int(now-self.last))
                            raise InterruptedError("model_keepalive_only")

        return Progress()

    def after_receipt(self, calls):
        self.calls += 1
        valid(calls==self.calls and self.calls<=4, "batch_receipt")
        self.parent.after_receipt(calls)


def programs():
    return [sha(Path(p)) for p in (__file__,compile_book.__file__,shelf_step.__file__,first_packets.__file__,
                                   reading_priority.__file__,reading_priority.pass_audit.__file__)]


def run(check,store,args):
    from catalog.services.research import book_compilation as bc, book_review, scan_dependencies
    from d2_voice_cycle import resident
    from pressure_guard import mac_level
    from resource_cycle import inactive
    import ordered_desk as ui

    start = monotonic()
    watch,budget = limited(store,check)
    fetch = compile_book.fetcher(store)
    requested = fetch(args.plan)
    plan,items,access,receipt,current = shelf_step.prepare(
        watch,store,Namespace(after=requested["source"],resume=requested["resume"]))
    if requested.get("priority")=="numbered":
        from books import body_priority
        plan = body_priority.focus(plan,items,access,receipt,fetch,current,watch)
    elif requested.get("priority")=="continuous":
        from books import reading_round
        plan = reading_round.focus(plan,items,access,receipt,fetch,current,watch,requested["audit"])
    elif "priority" in requested:
        plan = reading_priority.focus(plan,items,receipt,fetch,requested["audit"])
    valid(requested==plan and key(plan)==args.plan and plan["source"]==key(receipt)
          and len(items)==len(receipt["books"])==58 and 1<=args.books<=len(plan["order"]),
          "different_plan")
    selected = plan["order"][:args.books]
    initial = {r["book"]:receipt["books"][items[r["book"]-1]["edition"]] for r in selected}
    staged = dict(initial)
    code = programs()
    fast = bool(args.batches) and not getattr(args,"reference",False)
    intent = dict(version="shelf-session-2",plan=args.plan,books=args.books,batches=args.batches,
                  program=code,fast=fast,publication=False,academic_acceptance=None)
    uid = key(intent)
    current()
    store.put(uid,intent)
    store.event("shelf-session",uid,"started",plan=args.plan,books=args.books,batches=args.batches)
    print("session",uid,[(r["book"],r["root"]) for r in selected],flush=True)
    steps, previews = [], []

    def admit(calls):
        from contexts.preflight import before_stream, continuity
        try:
            rooms = before_stream(calls,watch,reading_pause,continuity,inactive,resident,compile_book.MODEL)
        except Exception as exc:
            reason = str(exc) if isinstance(exc,InterruptedError) else "unavailable"
            store.event("shelf-session",uid,"paused",stage="before_stream",calls=calls-1,reason=reason)
            raise InterruptedError(reason) from None
        store.event("shelf-session",uid,"ready",stage="before_stream",calls=calls-1,
                    cold=bool(rooms),minimum_mib=min(rooms,default=None))

    def remaining(row):
        group = bc.select(fetch(staged[row["book"]])["summary"],row["root"])
        valid(group["id"]==row["group"], "different_root")
        c = group["counts"]
        if "repair" in row:
            n = row["book"]
            count = reading_priority.recovered(fetch(initial[n]),fetch(staged[n]),row["repair"])
            return len(reading_priority.points(row["repair"]))-count
        return c["lines"]-c["second"] + c["need_first"]

    def read(row,generate,final=False):
        n, root = row["book"], row["root"]
        item = items[n-1]
        before = initial[n] if final else staged[n]
        part = fetch(before)
        valid(part["ordinal"]==n and item["edition"]==part["edition"], "wrong_selection")
        current()
        if generate and (mac_level()!=1 or not inactive() or resident(watch) or mac_level()!=1):
            raise InterruptedError("not_idle")
        if generate:
            require_ready(store,uid)
        local = BatchBudget(budget,mac_level,ready=lambda:require_ready(store,uid),admit=admit)
        then = monotonic()
        group = bc.select(part["summary"],root)
        # No source or model result is cached between editions. Only an empty
        # initial probe can avoid reopening the entire edition. Recovery and final verification use the full reader.
        first_only = fast and generate and not row.get("repair") and (
            first_packets.eligible(part,group) or first_packets.continuation(part,group))
        if first_only:
            updated = first_packets.stage(store,watch,local,current,item,access,part,root)
        elif fast and not generate and not final and first_packets.pristine(store,part,root,current,watch):
            previews.append(dict(book=n,root=root,ms=round(1000*(monotonic()-then))))
            print("no prior answers",n,root,flush=True)
            return False
        else:
            updated = compile_book.extend(store,watch,local,current,item,access,part,root,int(generate),
                                          repair=row.get("repair") if generate else None)
        current()
        stamp = key(updated)
        store.put(stamp,updated)
        valid(fetch(stamp)==updated and (generate or not local.calls),"unsaved")
        if final:
            valid(stamp==staged[n],"different_cold_replay")
            return False
        staged[n] = stamp
        if generate or stamp!=before:
            counts = bc.select(updated["summary"],root)["counts"]
            progress = dict(book=n,root=root,before=before,after=stamp,calls=local.calls,first_only=first_only,
                            first=counts["first"],second=counts["second"],drafts=counts["drafts"],
                            elapsed_ms=round(1000*(monotonic()-then)))
            steps.append(progress)
            store.event("shelf-session",uid,"staged",**progress)
            print("staged",n,root,{k:v for k,v in progress.items() if k not in ("after","before")},flush=True)
        return stamp!=before

    result = schedule(selected,args.batches,lambda r:read(r,False),lambda r:read(r,True),current,remaining)
    # Regenerate the combined result from the last visible heads, without any session-local state.
    for row in selected:
        if "repair" in row:
            valid(remaining(row)>=0, "outside_recovery")
        if staged[row["book"]]!=initial[row["book"]]:
            read(row,False,final=True)
    current()
    updated = combine(receipt,selected,staged,fetch,watch)
    stamp = key(updated)
    store.put(stamp,updated)
    if plan.get("priority")=="continuous":
        valid(plan["selection"]==sha(Path(reading_round.__file__)), "planner_changed")
    valid(fetch(stamp)==updated and code==programs() and plan["program"]==code[2]
          and receipt["origin"]["code"]==bc.signature(), "program_changed")
    current()
    changed = stamp!=plan["source"]
    project_start = monotonic()
    if changed:
        # Consumers will reject stale dependent heads if interrupted after this single append.
        desk.append(BASE,bc.STATUS,dict(state=updated["state"],counts=updated["counts"],checkpoint=stamp))
        store.event("shelf-session",uid,"replaying",source=stamp)
        print("replaying",stamp,updated["counts"],flush=True)
        layout_impact.run(check,store,reconcile=True)
    watch()
    head, latest = ui.compilation(ui.latest())
    report = desk.last(BASE/book_review.STATUS)
    layout = desk.last(BASE/scan_dependencies.STATUS)
    book_review.active(head,report,fetch(report["checkpoint"]))
    controls = fetch(layout["checkpoint"])
    valid(latest==updated and head["checkpoint"]==stamp==controls["source"]==layout["source"]
          and controls["knowledge"]==layout["knowledge"]==report["checkpoint"]
          and controls["code"]==layout_impact.programs() and controls["publication"] is False,
          "out_of_sync")
    completion = dict(session=uid,steps=steps,previews=previews,disposition=result,source=stamp,
                      calls=sum(s["calls"] for s in steps),
                      knowledge=report["checkpoint"],layout=layout["checkpoint"],projections=int(changed),
                      project_ms=round(1000*(monotonic()-project_start)),total_ms=round(1000*(monotonic()-start)),
                      publication=False,academic_acceptance=None)
    watch()
    output = key(completion)
    store.put(output,completion)
    valid(fetch(output)==completion,"lost_session")
    store.event("shelf-session",uid,"finished",receipt=output)
    print("finished",output,{k:v for k,v in completion.items() if k not in ("steps","previews")},flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--plan",required=True,help="Current verified shelf_step plan")
    cli.add_argument("--books",type=int,choices=range(1,9),default=1)
    cli.add_argument("--reference",action="store_true",help="Use the original full reader at every stage")
    cli.add_argument("--batches",type=int,choices=range(9),default=0,help="Total four-call leases, across all books")
    args = cli.parse_args()
    safe(lambda:protected("shelf-session",bool(args.batches),lambda check,store:run(check,store,args)))
