"""Read-only paired academic checks on live, authorized reading bindings.

The historical control never invokes a model. A formatting-only arm has its own
input IDs. Reuse the original allowance sample, not any held-out search questions.
"""
from collections import Counter
import json
from pathlib import Path
from unittest.mock import patch

from d2_discourse_plan import key, sha, valid
from maintenance import reading_allowance as trial

FORMAT = "explicit-format-1"
RULE = "\n请输出单行紧凑 JSON。仅移除字符串外的空格和换行，保留所有字段、原有字句和所有不同判断。"
COSTS = "a29e56cee285419d9c1118291f939260929165a1bb55da7a248c8d1a52fe2306"
REGISTERED = "c75278af52222b9b7862911101c415b95cd1d82f246933d0e464e0e7ead4f13f"


def request(oc, book, rows, packet, a, b, model):
    uid, prompt, body, shape, limit = oc.request(book, rows, a, b, model)
    valid(packet.start <= a < b <= packet.stop and limit == 770, "wrong_interval")
    return oc.cr.rv.call(book, model, [FORMAT, uid, packet.receipt], prompt + RULE, body, shape, limit)


def bind(oc, book, rows, packet, a, b, model, new, answer):
    """Isolated single-writer process only, with the actual response and request IDs."""
    valid(new == request(oc, book, rows, packet, a, b, model), "changed_format")

    def only(volume, lines, start, stop, identity):
        valid(volume is book and lines is rows and (a, b, model) == (start, stop, identity),
              "different_input")
        return new

    with patch.object(oc, "request", only):
        record = oc.bind(book, rows, packet, a, b, model, answer)
    valid(record["source"]["input"] == new[0] and record["source"]["response"] == key(answer),
          "wrong_binding")
    return record


def history(check, store):
    """Rebind old replies. Counterfactual omissions exist only in memory and never in the store."""
    from catalog.services.retrieval import ordered_compilation as oc
    from catalog.services.research import compilation_receipts as receipts, reading_comparison
    from books.held_roles import classify
    from catalog.services.research import repeat_review
    stats, reasons, roles, defects = Counter(), Counter(), Counter(), Counter()
    branch = receipts.Branch(store)

    def visit(book, rows, packet, a, b, level, timing, complete, recovered, records):
        check()
        if not complete:
            stats["clipped"] += 1
            return
        valid(level != "retry" and timing["model"] == trial.MODEL, "changed_baseline")
        req = oc.request(book, rows, a, b, trial.MODEL)
        raw = branch.get(req[0])
        row, = (r for r in records if r["source"]["input"] == req[0])
        valid(key(raw) == row["source"]["response"], "changed_answer")
        packed = json.dumps(raw["reply"], ensure_ascii=False, separators=(",", ":"))
        restored = dict(raw, reply=json.loads(packed))
        valid(restored == raw and oc.bind(book, rows, packet, a, b, trial.MODEL, restored) == row,
              "lossy_format")
        valid(not reading_comparison.compare(book, [row], [row], check, resolve=branch.get)["differences"], "false_positive")
        entries = row["entries"]
        stats.update(complete=1, sentences=b-a, proposed=len(raw["reply"]["判断"]),
                     bound=len(entries), held=len(row["holds"]), generated=timing["generated"])
        reasons.update(code for _, code in row["holds"])
        for pos, reason in row["holds"]:
            proposed = raw["reply"]["判断"][pos]
            if reason == "missing_basis":
                for field, label in (("依据","no_support"),("问题","no_question"),("释义","no_statement")):
                    if not proposed[field] or not str(proposed[field]).strip():
                        defects[label] += 1
            elif reason == "same_clause":
                _, parts = oc.clauses.sections(book, rows[a:b])
                groups = classify(proposed, oc.FUNCTIONS, parts)
                valid(groups, "undetected_repeat")
                if all(v[0] == "repeat_in_field" for v in groups.values()):
                    defects["one_role"] += 1
                    try:
                        proposal = repeat_review.review(book,row,packet,rows,trial.MODEL,raw,pos)
                    except ValueError as exc:
                        valid(str(exc) in ("duplicate_proposal","missing_basis"), "unverified_repeat")
                        defects[str(exc)] += 1
                    else:
                        defects.update(review_only=1, redundant_codes=len(proposal["edits"]))
                else:
                    defects["many_roles"] += 1
                    defects["direct_conflict"] += any(v[0] == "support_opposition" for v in groups.values())
        counts = Counter((p["ref"]["id"],p["role"]) for e in entries for p in e["selected"])
        roles.update(role for (_,role), n in counts.items() for _ in range(n))
        stats.update(uses=sum(counts.values()), distinct=len(counts),
                     shared=sum(1 for n in counts.values() if n > 1))
        for e in entries:
            # Choose only losses invisible to an excerpt-role set, never based on a question.
            if any(counts[p["ref"]["id"],p["role"]] == 1 for p in e["selected"]):
                continue
            stats["vulnerable"] += 1
            if row["holds"]:
                # A rejected duplicate can replace a removed judgment. Count it separately.
                stats["ambiguous_control"] += 1
                continue
            pos = e["unit"]["position"]
            old = raw["reply"]["判断"]
            altered = dict(raw, reply=dict(raw["reply"], 判断=old[:pos]+old[pos+1:]))
            changed = oc.bind(book, rows, packet, a, b, trial.MODEL, altered)
            valid(trial.describe([changed])["uses"] == trial.describe([row])["uses"], "visible_loss")
            delta = reading_comparison.compare(book, [row], [changed], check)
            valid(delta["differences"]["judgments"] == dict(absent=1, added=0), "undetected_loss")
            stats["loss_controls"] += 1

    _, result, current = trial.sizes.run(check, store, COSTS, visit=visit, follow=True)
    valid(stats["proposed"] == stats["bound"] + stats["held"]
          and stats["complete"] + stats["clipped"] == result["total"]["requests"]
          and stats["sentences"] == result["total"]["saved_sentences"], "unaccounted")
    current()
    print("self checks", dict(stats), "rejections", dict(reasons), "uses", dict(roles), flush=True)
    print("held detail", dict(defects), flush=True)
    return stats


def prepare(check, store):
    from catalog.services.research import reading_comparison
    from catalog.services.retrieval import ordered_compilation as oc
    from catalog.services.research.compilation_receipts import Branch
    original, live, current = trial.prepare(check, store, COSTS, follow=True)
    valid(key(original) == REGISTERED and store.get(REGISTERED) == original, "different_cases")
    cases = []
    for case in original["cases"]:
        check()
        book, rows, packet, a, b, prior = live[case["original"]]
        req = request(oc, book, rows, packet, a, b, trial.MODEL)
        valid(req[0] not in (case["candidate"], case["original"])
              and oc.request(book, rows, a, b, trial.MODEL)[0] == case["original"]
              and trial.describe(prior) == case["baseline"], "case_drift")
        audit = reading_comparison.compare(book, prior, prior, check, resolve=Branch(store).get)
        valid(not audit["differences"] and audit["sentences"] == b-a, "baseline_drift")
        cases.append(dict(original=case["original"], allowance=case["candidate"], compact=req[0]))
    current()
    plan = dict(parent=REGISTERED, cases=cases, version=FORMAT, model=trial.MODEL, limit=770,
                code=[sha(Path(path)) for path in (__file__, reading_comparison.__file__)],
                publication=False, academic_acceptance=None)
    return plan, live, current


def results(check, store, plan, live, current, *, generate=False):
    """Revalidate both arms. No trial result is a source for another request."""
    from catalog.services.research import reading_comparison
    from catalog.services.research.compilation_receipts import Branch
    from catalog.services.retrieval import ordered_compilation as oc
    from resource_cycle import inactive
    from d2_voice_cycle import resident
    from contexts import preflight, session

    watch, budget = trial.limited(store, check)
    pause = trial.shelf_session.scheduled_pause

    def scope():
        watch()
        current()
        reason = pause()
        if reason or not preflight.continuity():
            raise InterruptedError(reason or "continuity")

    def admit(calls):
        preflight.before_stream(calls, watch, pause, preflight.continuity, inactive, resident, trial.MODEL)

    scope()
    if generate:
        permit()
        admit(1)
    reader = trial.Reader(watch, store, int(generate))
    reader.chapter_budget = trial.shelf_session.BatchBudget(budget, session.pressure_level, scope, admit)
    outcomes = []
    counts = Counter()
    try:
        for case in plan["cases"]:
            scope()
            book, rows, packet, a, b, prior = live[case["original"]]
            args = (oc, book, rows, packet, a, b)
            for arm in ("allowance", "compact"):
                req = (trial.proposal(*args) if arm == "allowance" else request(*args, trial.MODEL))
                valid(req[0] == case[arm], "case_changed")
                # The allowance runner alone owns its original generation schedule.
                writing = generate and arm == "compact"
                if writing:
                    permit()
                answer, usage = trial.examine(reader, store, scope, req, writing)
                if usage is None:
                    counts[arm + "_pending"] += 1
                    continue
                result = None
                if answer is not None:
                    row = (trial.validate_answer(*args, req, answer) if arm == "allowance"
                           else bind(*args, trial.MODEL, req, answer))
                    result = reading_comparison.compare(book, prior, [row], watch, resolve=Branch(store).get)
                    counts[arm + "_bound"] += 1
                    counts[arm + "_different"] += int(bool(result["differences"]))
                else:
                    counts[arm + "_incomplete"] += 1
                if usage["cost"] is None:
                    counts[arm + "_unmetered"] += 1
                else:
                    counts[arm + "_ms"] += usage["cost"]["ms"]
                    counts[arm + "_tokens"] += usage["cost"]["tokens"]
                outcomes.append(dict(original=case["original"], arm=arm, usage=usage, result=result))
    finally:
        reader.finish()
    scope()
    valid(reader.calls <= 4 * int(generate) and
          all(sum(counts[arm + suffix] for suffix in ("_bound", "_pending", "_incomplete"))
              == len(plan["cases"]) for arm in ("compact", "allowance")), "missing_case")
    return dict(plan=key(plan), cases=outcomes, counts=dict(counts), publication=False,
                academic_acceptance=None, net_savings=None), reader.calls


def permit():
    from maintenance import stl_schedule as schedule, trial_window
    state = json.loads(schedule.raw(schedule.JOB / "progress.json"))
    if (state["phase"] != "finished" or state.get("hold") or state["code"] != schedule.code_id()
            or not (schedule.BROKER / "queue.sock").is_socket()):
        raise InterruptedError("scheduled_work_first")
    schedule.validate_progress(dict(state, phase="read"))
    schedule.sealed(state, trial_window)


def run(check, store, registration=None, *, generate=False):
    valid(registration or not generate, "unregistered")
    plan, live, current = prepare(check, store)
    stamp = key(plan)
    current()
    if not registration:
        store.put(stamp, plan)
        valid(store.get(stamp) == plan, "lost_plan")
        current()
        print("plan", stamp, "ranges", len(plan["cases"]), flush=True)
        return stamp
    valid(registration == stamp and store.get(stamp) == plan, "different_registration")
    report, calls = results(check, store, plan, live, current, generate=generate)
    uid = key(report)
    current()
    store.put(uid, report)
    valid(store.get(uid) == report, "lost_report")
    current()
    print("checked", uid, "new_calls", calls, report["counts"], flush=True)
    return uid


def main():
    from argparse import ArgumentParser
    import fcntl
    from contexts import session, preflight
    from maintenance import stl_schedule as schedule

    parser = ArgumentParser()
    parser.add_argument("--plan")
    parser.add_argument("--generate", action="store_true")
    parser.add_argument("--history", action="store_true")
    args = parser.parse_args()
    if (args.generate and not args.plan) or (args.history and (args.generate or args.plan)):
        parser.error("choose history, registration, or one registered comparison")
    schedule.safe_dir(schedule.BROKER)
    with (schedule.BROKER / "book-session.lock").open("rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.generate:
                permit()
        except (BlockingIOError, InterruptedError):
            raise SystemExit(42)
        preflight.main(args.generate)
        task = history if args.history else lambda check, store: run(
            check, store, args.plan, generate=args.generate)
        session.safe(lambda: session.protected("reading-format", args.generate, task))


if __name__ == "__main__":
    main()
