"""Replay continuous readings against current, authorized source material, never against a caption."""
from collections import Counter
from itertools import groupby

from ..academic_reading import digest, ensure, leaf_states
from . import continuous_reading as cr, continuous_notes as cn


def assignments(book, plan, atlas, saved, model, get, check):
    run = saved["run"]
    ensure(book.snapshot == saved["snapshot"] == atlas["snapshot"] == plan["snapshot"] and
           saved["atlas"] == digest(atlas) and digest(plan) == atlas["plan"] and run in atlas["runs"],
           "changed_edition")
    rows = list(cr.lines(book,plan,run,check))
    ensure(digest([vars(r) for r in rows]) == saved["route"], "different_sentences")
    groups = list(cr.packets(book,rows))
    pairs, keys = [], []
    for a,b in groups:
        check()
        handle = cr.request(book,rows,a,b,model)[0]
        pairs.extend(cr.bind(book,rows,a,b,model,get(handle)))
        keys.append(handle)
    roles = dict(pairs)
    ensure(keys == saved["requests"] and len(keys) == len(set(keys)) and
           len(roles) == len(rows) and list(roles) == [r.proof["id"] for r in rows], "missing_packet")
    return rows, roles


def replay(book, rows, roles, model, saved, receipt, fetch, check, *, compiler=cn):
    ensure(saved["requests"] == receipt["roles"], "wrong_protocol")
    entries, cursor = [], 0
    for a,b,handle,stamp,result in receipt["entries"]:
        check()
        ensure(type(a) is type(b) is int and a == cursor and a < b <= len(rows), "wrong_range")
        raw = fetch(handle,stamp)
        ensure(digest(raw) == stamp and raw["input"] == handle, "changed_answer")
        record = compiler.bind(book,saved["run"],rows,a,b,model,roles,raw)
        ensure(digest(record) == result, "different_proposal")
        entries.append(record)
        cursor = b
    ensure(cursor == len(rows), "incomplete")
    notes = cn.project(book,entries)
    ensure(digest(notes.dependency_map()) == receipt["graph"], "changed_notes")
    return entries, notes


def ledger(book, plan, run, rows, roles, previous, leaves, check):
    """Fold only a fully replayed role pass into the legacy visited count. No inferred progress."""
    ensure(previous["snapshot"] == book.snapshot and
           list(roles) == [r.proof["id"] for r in rows] and all(v in cr.LABELS for v in roles.values()),
           "missing_role")
    counts = cr.reconcile(book,plan,run,rows,check)
    visited = dict(previous["visited"])
    before = previous["counts"]
    ensure(len(visited) == len(previous["visited"]) == before["visited"] == before["blocked"] and
           not before["partial"] and not before["eligible"] and
           all(plan["parts"][i]["proof"] == k for i,k in visited.items()), "different_coverage")
    summary = Counter(before)
    for i,num in counts.items():
        if not num or i in visited:
            continue
        visited[i] = plan["parts"][i]["proof"]
        summary.update(visited=1,blocked=1,touched=num,unread=-1)
    ensure(summary["visited"] + summary["unread"] + summary["blank"] == len(plan["parts"])
           and summary["unread"] >= 0, "window_count")
    states = {i:dict(status="待补读",proof=k) for i,k in visited.items()}
    tally = Counter()
    for j, (_, state) in enumerate(leaf_states(leaves,plan,states)):
        if not j % 1024:
            check()
        tally[state] += 1
    ensure(sum(tally.values()) == sum(previous["leaves"].values()), "leaf_count")
    return dict(snapshot=book.snapshot, counts=dict(summary), leaves=dict(tally),
                visited=[[i,visited[i]] for i in sorted(visited)])


def risks(rows, roles):
    """Keep the count of affected sentences distinct from the longest uninterrupted run."""
    result = Counter()
    for row in rows:
        result.update(row.flags)
        result.update("cue_"+s for s in row.signals)
        if "quoted_before" in row.flags and roles[row.proof["id"]] not in {"引述","访谈"}:
            result["check_quote_scope"] += 1
    result["longest_carry"] = max((len(list(g)) for (stream, carry),g in groupby(
        rows, key=lambda r: (r.stream, "quoted_before" in r.flags)) if carry),default=0)
    return result
