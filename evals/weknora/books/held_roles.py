"""Classify structural holds without silently discarding a second role or lifting an academic hold."""
from collections import Counter, defaultdict
from pathlib import Path

from books.compile_book import fetcher
from books.knowledge import reopen
from contexts.session import protected, safe
from d2_discourse_plan import key, sha, valid
from d2_ordered_wiki import sources


def classify(item, functions, parts):
    assignments = defaultdict(list)
    for name, role in functions.items():
        for token in item[name]:
            valid(token in parts, "bad_clause")
            assignments[token].append(role)
    conflicts = {}
    for token, roles in assignments.items():
        if len(roles) == 1:
            continue
        distinct = set(roles)
        if len(distinct) == 1:
            kind = "repeat_in_field"
        elif "supports" in distinct and "opposes" in distinct:
            kind = "support_opposition"
        else:
            kind = "multiple_functions"
        conflicts[token] = [kind, sorted(roles)]
    return conflicts


def overlaps(view, known):
    """Compare only fully identical source sets and exact strings. No equivalence is inferred."""
    grouped = defaultdict(list)
    fresh = []
    for uid,entry in view.entries.items():
        refs = tuple(sorted((p["role"],p["ref"]["id"]) for p in entry["selected"]))
        grouped[refs].append(entry["unit"])
        if uid not in known:
            fresh.append(entry["unit"])
    all_stats = Counter()
    extra = Counter(drafts=len(fresh))
    for units in grouped.values():
        if len(units)<2:
            continue
        whole = Counter(groups=1,readings=len(units))
        for name in ("question","statement","scope","kind","stance","suggested_voice"):
            size = len({u[name] for u in units})
            whole[name+"_distinct"] = size
            whole[name+"_mixed"] = int(size>1)
        whole["unique"] = len({(u["question"],u["statement"],u["scope"],u["kind"],
                                u["stance"],u["suggested_voice"]) for u in units})
        all_stats.update(whole)
        if any(u["id"] not in known for u in units):
            extra.update(whole)
    return all_stats, extra

def run(check, store):
    from catalog.services.research import book_compilation as bc, compilation_receipts as journal
    from catalog.services.research import repeat_review as repair
    import ordered_desk as ui
    import repeat_desk
    from catalog.services.research import book_review
    from d2_discourse_plan import BASE,desk
    previous = ui.artifact("5c1ef4904fbd4e5d2bbbee31cf11b708a2b236d37ce6bc15d04b54f968529901")
    assessed, repair_stats, affected, not_selected = {}, Counter(), set(), set()
    items, access, _, _, preview, events, off, current = sources(check)
    source, receipt = ui.compilation(ui.latest())
    valid(receipt["origin"]["edits"] == key(events) and preview == receipt["origin"]["preview"]
          and len(items) == 58, "stale")
    head = desk.last(BASE/book_review.STATUS)
    visible = book_review.active(source,head,ui.artifact(head["checkpoint"]))
    earlier = ui.artifact(previous["scope"])
    valid(earlier["origin"]==receipt["origin"] and earlier["books"].keys()==receipt["books"].keys(),
          "different_inventory")
    baseline = ui.artifact("c72eab8e3e7b8d4bbca33d7a9918e244ab4c66c8ebf1aebd831fa821bc3eccae")
    known = baseline["result"]["units"]
    valid(known.items() <= ui.artifact(head["checkpoint"])["result"]["units"].items(), "lost_interpretations")
    shared,added = Counter(),Counter()
    catalogue, counts, reasons = defaultdict(list), Counter(), Counter()
    fetch = fetcher(store)
    totals, roles, proposals, labels = Counter(), Counter(), {}, Counter()
    oc = bc.oc
    for item in items:
        check()
        data = ui.artifact(receipt["books"][item["edition"]])
        old = ui.artifact(earlier["books"][item["edition"]])
        valid({b[-1] for b in old["entry"]["bindings"]} <= {b[-1] for b in data["entry"]["bindings"]},
              "lost_packet")
        if not data["entry"]["bindings"]:
            valid(not data["summary"]["counts"].get("holds"), "unbound_holds")
            continue
        current()
        book, records, queue, _ = reopen(item, access, data, check)
        view = book_review.EditionReview(book,records,visible,check)
        same, extra = overlaps(view,known)
        shared.update(same)
        added.update(extra)
        ledger = fetch(data["entry"]["ledger"])
        bound = journal.bound(fetch, ledger, data["entry"])
        packets = oc.packets(book, book.plan(check,780), fetch(queue["atlas"]), queue, ledger,
                             queue["model"], lambda k:bound(k,ledger["replies"][k]), check)
        by_initial = defaultdict(list)
        for rec in records:
            valid(rec["id"] not in off, "withdrawn")
            totals.update(reason for _, reason in rec["holds"])
            if rec["holds"] or rec["check"]:
                valid(all(e["unit"]["id"] in view.entries for e in rec["entries"]) and
                      not off.intersection(p["id"] for p in rec["context"]), "hidden_packet")
                by_initial[rec["source"]["initial"]].append(rec)
        for packet, rows in packets:
            for rec in by_initial.pop(packet.handle, []):
                a, b, src = rec["start"], rec["stop"], rec["source"]
                req = oc.retry_request if src.get("retry_of") else oc.request
                answer = bound(src["input"], src["response"])
                valid(oc.bind(book,rows,packet,a,b,queue["model"],answer) == rec, "changed_record")
                raw = oc.cr.rv.reply(req(book,rows,a,b,queue["model"]),queue["model"],answer)
                _, parts = oc.clauses.sections(book,rows[a:b])
                block = repeat_desk.pending_card(book,rec,raw,rows[a:b],parts,"")
                catalogue[item["edition"]].append(block["id"])
                counts.update(cards=1,notes=int(bool(rec["check"])),held=len(rec["holds"]),
                              shared_note=int(bool(rec["check"] and rec["holds"])),
                              original_sentences=b-a)
                for pos, reason in rec["holds"]:
                    reasons[repeat_desk.reason(raw["判断"][pos],reason)] += 1
                    if reason != "same_clause":
                        continue
                    identity = key([rec["id"],pos])
                    conflicts = classify(raw["判断"][pos],oc.FUNCTIONS,parts)
                    valid(conflicts and identity not in proposals, "missing_hold")
                    choices = []
                    for token, (kind, assigned) in conflicts.items():
                        _, ref, parent = parts[token]
                        book.verify(parent)
                        book.verify(ref)
                        roles["+".join(assigned)] += 1
                        labels[kind] += 1
                        choices.append([kind, assigned, ref["id"], parent["id"]])
                    proposals[identity] = [rec["id"], pos, choices]
                    if all(choice[0] == "repeat_in_field" for choice in choices):
                        try:
                            check_row = repair.review(book, rec, packet, rows, queue["model"], answer, pos)
                        except ValueError as exc:
                            valid(str(exc) in {"duplicate_proposal","missing_basis","text","fields","category"},
                                  "unsafe_repair")
                            repair_stats[str(exc)] += 1
                        else:
                            assessed[identity] = check_row
                            affected.update(p for _,_,p in check_row["evidence"])
                            not_selected.update(row["id"] for row in rec["coverage"] if not row["uses"])
                            repair_stats.update(eligible_for_review=1, repeats=len(check_row["edits"]),
                                                refs=len(check_row["evidence"]),
                                                revisit=int(bool(check_row["revisit"])))
        valid(not by_initial, "missing_record")
        del book, records, view
    current()
    valid(sum(totals.values()) == source["counts"]["holds"] and len(proposals) == totals["same_clause"]
          and ui.compilation(ui.latest())[0] == source, "incomplete")
    valid(all(proposals.get(u)==row for u,row in previous["proposals"].items())
          and all(assessed.get(u)==row for u,row in previous["reviewed"].items())
          and all(n<=totals[r] for r,n in previous["holds"].items()), "old_choices_changed")
    valid(counts["notes"]==source["counts"]["notes"] and counts["held"]==source["counts"]["holds"]
          and desk.last(BASE/book_review.STATUS)==head, "missing_notes")
    repair_stats.update(unique_parents=len(affected), previously_unselected=len(affected & not_selected))
    obj = dict(scope=source["checkpoint"],source=source["checkpoint"],knowledge=head["checkpoint"],
               by_edition=dict(catalogue),counts=dict(counts),reasons=dict(reasons),
               shared=dict(shared),added=dict(added),baseline=key(baseline),
               desk=sha(Path(repeat_desk.__file__)),holds=dict(totals),roles=dict(roles),classes=dict(labels),
               original=key(previous), reviewed=assessed, repair=dict(repair_stats), binding=sha(Path(repair.__file__)),
               proposals=proposals, program=sha(Path(__file__)), academic_acceptance=None)
    uid = key(obj)
    store.put(uid,obj)
    valid(store.get(uid) == obj, "lost")
    print("same selections and roles",dict(shared),"with additions",dict(added))
    print(uid, dict(totals), dict(reasons),dict(counts),dict(labels),dict(repair_stats))


if __name__ == "__main__":
    safe(lambda:protected("held-roles", False, run))
