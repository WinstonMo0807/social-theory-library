"""Aggregate overlap of sealed results with verified reading intervals. Never a ranking input."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

from books import compile_book, knowledge
from contexts.batch_guard import BatchGuard
from scholar import paired_review as review
from scholar.edition_trial import StrictProbe, key, locked, session, sha, valid

VERSION = "reading-intersection-2"
ARMS = ("A", "B", "C", "D", "D2")
LAYERS = ("first", "second", "cited")


def layers(first, second, cited):
    """Half-open, per edition/file/revision/physical page. Count overlapping uses only once."""
    from scholar import exit_coverage as cv
    masks = {name: cv.intervals(refs, proofs=True)
             for name, refs in zip(LAYERS, (first, second, cited), strict=True)}
    for parent, child in zip(LAYERS, LAYERS[1:]):
        valid(not cv.subtract(masks[child], masks[parent]), "outside_reading")
    return masks


def coverage(areas, masks):
    """Starting a book, showing a nearby context or selecting a whole window earns no credit."""
    from scholar import exit_coverage as cv
    counts = Counter(points=cv.length(areas), questions=1)
    previous = counts["points"]
    for name in LAYERS:
        size = counts["points"] - cv.length(cv.subtract(areas, masks[name]))
        valid(0 <= size <= previous, "inconsistent_layers")
        counts[name] = previous = size
        counts[name + "_questions"] = int(size > 0)
    return counts


def compare(refs, initial, shortlist, final, masks):
    from scholar import exit_coverage as cv
    valid(len(final)==len(set(final))<=20 and (set(initial)|set(shortlist)|set(final))<=refs.keys(),
          "invalid_rank")
    def area(ids):
        return cv.intervals(refs[uid] for uid in set(ids))

    start, middle, end = map(area, (initial, shortlist, final))
    lost = cv.subtract(start, end)
    # The shortlist can have a tail that never ran through the ranker. Test final coverage first.
    early = cv.subtract(lost, middle)
    late = cv.subtract(lost, early)
    kept = cv.subtract(start, lost)
    added = cv.subtract(end, start)
    result = {stage: coverage(mask, masks) for stage, mask in
              (("initial", start), ("early", early), ("late", late),
               ("kept", kept), ("added", added), ("final", end))}
    for name in ("points", *LAYERS):
        valid(result["initial"][name] == sum(result[k][name] for k in ("early","late","kept"))
              and result["final"][name] == result["kept"][name]+result["added"][name],
              "unbalanced_stages")
    return result


def indexed_quotes(refs):
    """Index by the first physical page only. Each whole quote must fit in a single verified hit."""
    from scholar import exit_coverage as cv
    by_page = defaultdict(dict)
    for ref in refs:
        mask = cv.intervals([ref], proofs=True)
        by_page[min(mask)][ref["id"]] = mask
    return by_page


def whole_quotes(refs, ranked, by_page):
    from scholar import exit_coverage as cv
    found = set()
    for doc in ranked:
        area = cv.intervals([refs[doc]])
        for page in area:
            for pid, quote in by_page.get(page, {}).items():
                if pid not in found and not cv.subtract(quote, area):
                    found.add(pid)
    return Counter(whole_excerpts=len(found),whole_questions=int(bool(found)))


def aggregate(rows, traces, labels, masks, check, by_page):
    valid(rows.keys()==traces.keys()==labels.keys(), "missing_question")
    totals = defaultdict(lambda: defaultdict(lambda: defaultdict(Counter)))
    for qid, row in rows.items():
        check()
        label = labels[qid]
        variant = label["parent"] is not None
        control = label["category"]=="缺证核查"
        valid(control == (not label["catalogue_hypotheses"]) and not (variant and control)
              and row["arms"].keys()==traces[qid].keys()==set(ARMS), "different_study")
        if variant:
            parent = labels[label["parent"]]
            valid(parent["parent"] is None and set(parent["catalogue_hypotheses"])==
                  set(label["catalogue_hypotheses"]), "different_parent")
        group = "variant" if variant else "control" if control else "base"
        for arm in ARMS:
            counts = compare(row["refs"], *traces[qid][arm], row["arms"][arm], masks)
            counts["final"].update(whole_quotes(row["refs"],row["arms"][arm],by_page))
            valid(counts["final"]["whole_questions"]<=counts["final"]["cited_questions"],"partial_only")
            for stage, bucket in counts.items():
                totals[group][arm][stage].update(bucket)
                totals["all"][arm][stage].update(bucket)
    return totals


def checked_sources(groups, eligible, entries, allows):
    """Reconcile whole groups, including limits and objections, with the Mac reader's actual index."""
    wanted = {uid: [[s["ref"]["id"],s["role"]] for s in entry["selected"]]
              for uid,entry in entries.items() if uid in eligible and
              all(allows(s["ref"]) for s in entry["selected"])}
    valid(wanted=={uid:g["evidence"] for uid,g in groups.items()}, "different_sources")
    return wanted.keys()


def pending(queue, ledger, branch, check):
    """Inspect both receipt namespaces. Never promote a dangling answer into a read passage."""
    counts = Counter()
    for run in queue["runs"]:
        for row in run["packets"]:
            check()
            handle = row["input"]
            data = branch.get(handle)
            if handle in ledger["replies"]:
                valid(data is not None and data["input"]==handle and key(data)==ledger["replies"][handle],
                      "different_first_reply")
                counts.update(bound=1)
            else:
                valid(data is None or data["input"]==handle, "foreign_first_reply")
                counts.update(unread=row["stop"]-row["start"],pending=1,unbound=int(data is not None))
    valid(counts["bound"]==len(ledger["replies"]),"unknown_first_reply")
    return counts


def edition(check, store, item, access, part, visible, withdrawn, groups, policy):
    """Consume only the sentence rows the first pass actually answered and the second pass bound."""
    from catalog.services.research import book_compilation as bc, compilation_receipts as journal
    from catalog.services.research import reading_terms as terms, reading_attribution as attribution
    from scholar import exit_coverage as cv
    fetch = compile_book.fetcher(store)
    book, records, queue, _ = knowledge.reopen(item, access, part, check)
    ledger = fetch(part["entry"]["ledger"])
    read = journal.bound(fetch, ledger, part["entry"])
    tally = pending(queue,ledger,journal.Branch(store),check)
    wanted = attribution.eligible(visible,attribution.assess(book,part,records,fetch,check))
    spans = terms.Intervals(book,records,terms.disputed_for(policy,item["edition"],records),check)
    entries = {e["unit"]["id"]:e for r in records for e in r["entries"]}
    available = checked_sources(groups,wanted,entries,spans.allows)
    first, second, cited, units = {}, {}, {}, set()
    packets = bc.oc.packets(book,book.plan(check,780),fetch(queue["atlas"]),queue,ledger,
                            queue["model"],lambda h:read(h,ledger["replies"][h]),check)
    for packet, rows in packets:
        for row in rows[packet.start:packet.stop]:
            ref = row.proof
            valid(ref["id"] not in first and ref["id"] not in withdrawn
                  and not any(p["page_id"] in withdrawn for p in ref["segments"]), "invalid_sentence")
            first[ref["id"]] = ref
    for record in records:
        check()
        for sentence in record["coverage"]:
            uid = sentence["id"]
            valid(uid in first and uid not in second, "unbound_sentence")
            second[uid] = first[uid]
        for entry in record["entries"]:
            uid = entry["unit"]["id"]
            if uid not in available:
                continue
            valid(uid not in units and uid not in withdrawn and entry["selected"], "invalid_draft")
            units.add(uid)
            for selected in entry["selected"]:
                ref = selected["ref"]
                book.verify(ref)
                valid(selected["parent"]==second[selected["parent"]["id"]] and ref["id"] not in withdrawn,
                      "wrong_parent")
                valid(not cv.subtract(cv.intervals([ref],proofs=True),
                                      cv.intervals([selected["parent"]],proofs=True)), "outside_parent")
                cited[ref["id"]] = ref
    counts = part["summary"]["counts"]
    valid((len(first),len(second))==(counts["first"],counts["second"]), "incomplete_volume")
    valid(units==available and tally["unread"]==counts["need_first"],"missing_unit_or_packet")
    tally.update(books=1,first=len(first),second=len(second),searchable=len(units))
    return layers(first.values(),second.values(),cited.values()), units, tally, indexed_quotes(cited.values())

def audit(check,store,args):
    import compiled_sources_desk as ui
    from django.db import connection
    from scholar import exit_coverage as cv
    from resource_cycle import inactive
    from d2_ordered_wiki import sources
    from catalog.services.research import book_compilation as bc, reading_attribution
    with connection.cursor() as cursor:
        cursor.execute("show transaction_read_only")
        valid(cursor.fetchone()[0]=="on" and inactive(), "not_idle_or_readonly")

    def code():
        return [sha(Path(p)) for p in (__file__, cv.__file__, ui.__file__, knowledge.__file__,
                review.__file__, review.panel.__file__, review.study.__file__,reading_attribution.__file__)] + bc.signature()+[ui.signature()]

    before = code()
    study = review.study
    with study.study(), patch.multiple(review.panel,ROOT=study.ROOT,EXPOSURE=args.exposure):
        comparison = review.read_comparison(args.exposure, args.comparison)
        opened = review.panel.reopen(check,store)
    _, plan, _, rows, traces, counts, _, items, access, live, watch, budget = opened
    labels = locked(study.ROOT/"hypotheses.json",plan["labels"])
    books, allowed, _, _, preview, edits, off, fresh = sources(watch)
    heads = ui.heads()
    branch, receipt = ui.compilation(ui.latest())
    visible = ui.eligible(heads)
    pointer = ui.last(ui.BASE/ui.STATUS)
    index = ui.artifact(pointer["checkpoint"])
    policy = ui.artifact(heads[-1]["checkpoint"])
    ui.validate(index,heads,ui.active_generation(),ui.signature())
    valid(pointer["heads"]==index["heads"] and index["volumes"].keys()=={i["edition"] for i in items},
          "wrong_source_index")
    valid(books==items and len(items)==58 and allowed==access and branch==heads[0]
          and branch["checkpoint"]==key(receipt)==args.source and receipt["origin"]["preview"]==preview
          and receipt["origin"]["edits"]==key(edits) and len(rows)==48
          and rows.keys()==comparison["details"].keys(), "different_inputs")

    def current():
        watch()
        live()
        fresh()
        valid(ui.heads()==heads and inactive() and ui.last(ui.BASE/ui.STATUS)==pointer,
              "changed_heads_or_in_use")

    masks = {name:{} for name in LAYERS}
    seen, by_page = set(), {}
    totals = Counter()
    current()
    for i,item in enumerate(items,1):
        watch()
        ed = item["edition"]
        part = ui.artifact(receipt["books"][ed])
        valid(part["ordinal"]==i and part["edition"]==ed and not {item["asset"],item["rev"]} & off,
              "wrong_book")
        _, groups = ui.scoped(index,{ed:item["revision"]},visible,watch)
        local, units, tally, quotes = edition(watch,store,item,access,part,visible,off,groups,policy)
        valid(not by_page.keys() & quotes.keys(), "duplicate_quotes")
        by_page.update(quotes)
        valid(not seen & units, "duplicate_book")
        seen.update(units)
        for name in LAYERS:
            valid(not masks[name].keys() & local[name].keys(), "duplicate_page")
            masks[name].update(local[name])
        totals.update(tally)
        if i%2==0:
            current()
            budget.measure(i,"reading_intersection")
            if i%10==0:
                print("editions",i,flush=True)
    valid(seen<=visible and totals["searchable"]==sum(s["count"] for s in index["volumes"].values())
          and totals["first"]+totals["unread"]==receipt["counts"]["lines"]
          and all(totals[k]==receipt["counts"][k] for k in ("first","second")),
          "incomplete_shelf")
    result = aggregate(rows,traces,labels,masks,watch,by_page)
    valid([result[k]["A"]["final"]["questions"] for k in ("base","variant","control")]==[38,8,2]
          and result["all"]["C"]["final"]["points"]==comparison["counts"]["before_points"]
          and result["all"]["D2"]["final"]["points"]==comparison["counts"]["final_points"],
          "different_totals")
    current()
    ui.validate(index,heads,ui.active_generation(),ui.signature())
    valid(before==code() and ui.eligible(heads)==visible,"changed_program_or_visibility")
    outcome = dict(version=VERSION,code=before,heads=[h["checkpoint"] for h in heads],
                   exposure=args.exposure,comparison=args.comparison,original_source=plan["source"],
                   lookup=pointer["checkpoint"],layout_visible=len(visible),
                   readings=totals,verified=counts,groups=result,academic_scores=None,publication=False,
                   extra_model_calls=0)
    stamp = key(outcome)
    store.put(stamp,outcome)
    valid(store.get(stamp)==outcome,"failed_readback")
    current()
    print("intersection",stamp,dict(totals),counts,flush=True)
    for name in ("base","all"):
        for arm in ARMS:
            print(name,arm,dict(result[name][arm]["final"]),flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    for arg in ("exposure","comparison","source"):
        cli.add_argument(arg)
    args = cli.parse_args()
    with patch.multiple(session, TrialGuard=BatchGuard, Probe=StrictProbe):
        session.safe(lambda:session.protected("reading-intersection",False,lambda c,s:audit(c,s,args)))
