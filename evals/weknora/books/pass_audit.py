"""Trace all currently read sentences to complete, pending or split second-pass inputs.

The count of failed requests may include nested failures. Each sentence is counted only
once in the leaf ledger. No text, labels, queries or model responses go into this report.
"""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from books import compile_book, knowledge
from contexts.session import protected, safe
from d2_discourse_plan import BASE, desk, key, sha, valid
from d2_ordered_units import split_plan
from d2_ordered_wiki import sources
from d2_scholar_trial import limited


def trace(a,b,inspect,check):
    """Disjoint leaf counts. A single sentence has one bounded fallback only."""
    valid(0<=a<b, "bounds")
    counts = Counter()
    missing = []

    def visit(i,j,*,retry=False,inside_failure=False):
        check()
        state = inspect(i,j,retry)
        valid(state in ("complete","pending","planned","truncated"),"unknown_answer")
        n = j-i
        counts[state+"_requests"] += 1
        if state=="complete":
            counts["complete"] += n
            counts["recovered"] += n if inside_failure else 0
        elif state=="pending" or retry:
            valid(state!="planned","retry_plan")
            unresolved = state=="truncated"
            counts["pending"] += n
            counts["blocked_single"] += int(unresolved)
            counts["after_failure"] += n if inside_failure else 0
            missing.append((i,j,"manual" if unresolved else "retry" if retry else "split" if inside_failure else "open"))
        elif n==1:
            valid(state=="truncated","single_plan")
            visit(i,j,retry=True,inside_failure=True)
        else:
            half = (i+j)//2
            inside = inside_failure or state=="truncated"
            visit(i,half,inside_failure=inside)
            visit(half,j,inside_failure=inside)
    visit(a,b)
    valid(counts["complete"]+counts["pending"]==b-a, "lost_sentence")
    return counts,missing


def uses_by_status(record):
    """An anomaly can be selected. Check every sentence against the draft's clause references."""
    expected = Counter(
        (p["parent"]["id"],e["unit"]["id"],p["role"],p["ref"]["id"])
        for e in record["entries"] for p in e["selected"]
    )
    observed = Counter(
        (c["id"],*use) for c in record["coverage"] for use in c["uses"]
    )
    valid(observed==expected and len({c["id"] for c in record["coverage"]})==len(record["coverage"]),
          "inconsistent_usage")
    result = Counter()
    affected = set()
    for c in record["coverage"]:
        marked = c["state"]=="原文异常"
        used = bool(c["uses"])
        valid(marked==(c["label"]=="原文异常") and
              (c["state"]=="有待核提案")==(used and not marked), "inconsistent_flag")
        result["selected" if used else "not_selected"] += 1
        if marked:
            result["flagged_selected" if used else "flagged_unselected"] += 1
            affected.update(u[0] for u in c["uses"])
    result["flagged_drafts"] = len(affected)
    return result


def analyze(book,part,queue,records,fetch,branch,check,*,interruptions=None):
    from catalog.services.research import book_compilation as bc, compilation_receipts as journal
    atlas = fetch(queue["atlas"])
    ledger = fetch(part["entry"]["ledger"])
    bound = journal.bound(fetch,ledger,part["entry"])
    packets = bc.oc.packets(book,book.plan(check,780),atlas,queue,ledger,queue["model"],
                            lambda h:bound(h,ledger["replies"][h]),check)
    existing = {r["source"]["input"]:r for r in records}
    valid(len(existing)==len(records),"duplicate_input")
    pending = set()
    progress = Counter()
    groups = {}
    for packet,rows in packets:
        root = part["summary"]["runs"][packet.run]["root"]
        local = groups.setdefault(root,Counter())

        def inspect(i,j,retry):
            request = bc.oc.retry_request if retry else bc.oc.request
            h = request(book,rows,i,j,queue["model"])[0]
            plan = split_plan(branch,h,i,j)
            failure = branch.get(key(["ordered-truncation",h]))
            rec = existing.pop(h,None)
            if rec is not None:
                valid(plan is None and failure is None and rec["source"]["initial"]==packet.handle
                      and (rec["start"],rec["stop"])==(i,j),"bad_binding")
                local.update(no_draft=int(not rec["entries"]),notes=int(bool(rec["check"])),
                             holds=len(rec["holds"]),drafts=len(rec["entries"]))
                local.update(uses_by_status(rec))
                if not rec["entries"]:
                    local.update(without_draft_lines=j-i,needs_check=int(bool(rec["holds"] or rec["check"])))
                    valid(all(not c["uses"] for c in rec["coverage"]), "phantom_citation")
                return "complete"
            valid(branch.get(h) is None, "recover_before_audit")
            if failure is not None:
                valid(failure==dict(request=h,issue="incomplete") and plan is None,"wrong_failure")
                return "truncated"
            return "planned" if plan else "pending"

        for start,stop in bc.oc.partition(book,rows,packet):
            data,missing = trace(start,stop,inspect,check)
            local.update(data)
            for a,b,reason in missing:
                local["next_"+reason] += 1
                if interruptions is not None and reason!="open":
                    # Retain the exact parent and half-open leaf; never infer these from a group count.
                    interruptions.append([part["ordinal"],root,packet.handle,a,b,reason])
                for i in range(a,b):
                    point = packet.run,i
                    valid(point not in pending,"overlap")
                    pending.add(point)

    expected = {(n,i) for n,run in enumerate(part["summary"]["runs"])
                for kind,_,a,b in run["gaps"] if kind=="second" for i in range(a,b)}
    valid(not existing and pending==expected,"different_gaps")
    for root,counts in groups.items():
        total = bc.select(part["summary"],root)["counts"]
        valid(counts["complete"]==total["second"] and counts["pending"]==total["need_second"]
              and counts["drafts"]==total["drafts"] and counts["notes"]==total.get("notes",0)
              and counts["holds"]==total.get("holds",0),"lost_coverage")
        progress.update(counts)
    return progress,{str(root):dict(counts) for root,counts in groups.items()}


def unused(records):
    """The same sentence can be context elsewhere. Count only its own focus interval."""
    result = {}
    for r in records:
        by_id = {ref["id"]:ref for ref in r["context"]}
        for line in r["coverage"]:
            if not line["uses"]:
                mid = line["id"]
                valid(mid not in result and mid in by_id, "ambiguous_unselected")
                result[mid] = by_id[mid]
    return result


def verify_unused(book,item,access,records,check,withdrawn):
    from catalog.services.retrieval.excerpt_readback import from_windows
    from readonly import g
    proofs = unused(records)
    counts = Counter(unselected=len(proofs))
    if not proofs:
        return counts,[]
    refs = knowledge.current_windows(book,item,proofs.values(),access,check)
    mapped = from_windows(book,proofs.values(),refs,generation=str(g.pk),withdrawn=withdrawn)
    valid(not from_windows(book,proofs.values(),refs,generation=str(g.pk),
                           withdrawn=set(withdrawn)|{item["rev"]}),"withdrawn_version")
    for mid,result in mapped.items():
        check()
        valid(result["segments"]==tuple(book.verify(proofs[mid])),"lost_characters")
        counts.update(rebound=1,cross_page=int(len(result["segments"])>1),
                      whitespace_restored=int(bool(result["source_spaces"])))
    return counts,sorted(proofs.keys()-mapped.keys())


def run(check,store,after):
    from catalog.services.research import book_compilation as bc, book_review, compilation_receipts, scan_dependencies
    import ordered_desk as ui
    watch,budget = limited(store,check)
    items,access,_,_,preview,edits,withdrawn,fresh = sources(watch)
    head,receipt = ui.compilation(ui.latest())
    review = desk.last(BASE/book_review.STATUS)
    layout = desk.last(BASE/scan_dependencies.STATUS)
    fetch = compile_book.fetcher(store)
    branch = compilation_receipts.Branch(store)
    valid(head["checkpoint"]==after==layout["source"] and review["checkpoint"]==layout["knowledge"]
          and preview==receipt["origin"]["preview"] and key(edits)==receipt["origin"]["edits"]
          and len(items)==58,"stale_inputs")
    active = set(book_review.active(head,review,fetch(review["checkpoint"])))
    def current():
        watch()
        fresh()
        valid(head==desk.last(BASE/bc.STATUS) and review==desk.last(BASE/book_review.STATUS)
              and layout==desk.last(BASE/scan_dependencies.STATUS),"moved")
    from catalog.services.research import reading_gaps
    totals, details, seen = Counter(), {}, set()
    gaps, unmatched, interruptions = {}, {}, []
    for n,item in enumerate(items,1):
        watch()
        ed = item["edition"]
        part = fetch(receipt["books"][ed])
        valid(part["ordinal"]==n and part["edition"]==ed,"wrong_order")
        if not part["summary"]["counts"]["first"]:
            valid(not part["entry"]["bindings"] and not part["summary"]["counts"]["drafts"],"orphan")
            continue
        current()
        book,records,queue,_ = knowledge.reopen(item,access,part,watch)
        data,groups = analyze(book,part,queue,records,fetch,branch,watch,interruptions=interruptions)
        draft_ids = {e["unit"]["id"] for r in records for e in r["entries"]}
        valid(not seen & draft_ids and len(draft_ids)==data["drafts"], "duplicate_claim")
        seen.update(draft_ids)
        if records:
            view = book_review.EditionReview(book,records,active,watch)
            gaps[ed] = [c["id"] for c in reading_gaps.cards(view,records,"",watch)]
            current()
            proof_counts,missing = verify_unused(book,item,access,records,watch,withdrawn)
            data.update(proof_counts)
            data.update(gap_cards=len(gaps[ed]),unmatched=len(missing))
            if missing:
                unmatched[ed] = missing
            del view
        totals.update(data)
        details[ed] = groups
        print("book",n,"read",data["complete"],"no draft",data["without_draft_lines"],
              "truncated",data["truncated_requests"],"open after",data["after_failure"],
              "unused",data["unselected"],"bound",data["rebound"],"review",data["gap_cards"],flush=True)
        del book,records,queue
        budget.measure(0,"pass-audit")
    current()
    shelf = receipt["counts"]
    valid(active==seen and totals["complete"]==shelf["second"] and totals["pending"]==shelf["need_second"]
          and len(active)==shelf["drafts"] and totals["notes"]==shelf["notes"]
          and totals["holds"]==shelf["holds"], "wrong_total")
    valid(totals["not_selected"]==totals["unselected"]==totals["rebound"]+totals["unmatched"]
          and totals["selected"]+totals["unselected"]==shelf["second"]
          and totals["flagged_selected"]+totals["flagged_unselected"]==shelf.get("anomaly",0)
          and totals["selected"]==shelf.get("cited",0)+totals["flagged_selected"],"lost_unused")
    valid(sum(b-a for _,_,_,a,b,_ in interruptions)==totals["after_failure"],"wrong_leaves")
    result = dict(source=after,knowledge=review["checkpoint"],layout=layout["checkpoint"],counts=dict(totals),
                  interruptions=interruptions,
                  gap_cards=gaps,unmatched=unmatched,desk=sha(Path(reading_gaps.__file__)),
                  by_edition=details,program=sha(Path(__file__)),publication=False,academic_acceptance=None)
    stamp = key(result)
    store.put(stamp,result)
    valid(fetch(stamp)==result,"lost_audit")
    current()
    print("audit",stamp,len(details),dict(totals),flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    args = cli.parse_args()
    safe(lambda:protected("pass-audit",False,lambda check,store:run(check,store,args.after)))
