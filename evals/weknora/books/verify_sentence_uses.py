"""Check same-sentence links independently against the signed coverage of each reading packet."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path

from books import knowledge, shelf_step
from contexts.session import protected, safe
from d2_discourse_plan import BASE, desk, key, sha, valid
from d2_scholar_trial import limited


def run(check, store, args):
    from catalog.services.research import book_review, reading_alternatives as alt, sentence_uses as su
    from catalog.services.research import scan_dependencies, scan_queue
    import book_review_desk as ui
    import voice_scope_desk as speech
    watch,budget = limited(store,check)
    plan,items,access,receipt,current = shelf_step.prepare(watch,store,args)
    head = desk.last(BASE/scan_dependencies.STATUS)
    policy = ui.artifact(plan["layout"])
    report = ui.artifact(plan["knowledge"])
    allowed = alt.usable(report,head,policy,scan_dependencies.VERSION,scan_queue.INDEX)
    catalog = ui.read("discourse-1/chapter-catalog.json",ui.MANIFEST)["editions"]
    table,forms,works = speech.load()
    continuation = speech.continuation_index(table)
    seen, shown, evidence, results = set(),set(),set(),{}
    counts = Counter()
    active = []
    for item in items:
        watch()
        ed = item["edition"]
        part = ui.artifact(receipt["books"][ed])
        if not part["summary"]["counts"]["drafts"]:
            continue
        active.append(ed)
        current()
        book, records, _, _ = knowledge.reopen(item,access,part,watch)
        view = book_review.EditionReview(book,records,allowed,watch)
        valid(view.entries.keys().isdisjoint(seen), "duplicate_unit")
        seen.update(view.entries)
        atlas, frames = speech.sources(book,catalog,table,forms)
        _,_,pairs,_,_ = speech.continued_source(book,catalog,continuation,forms,watch)
        expected = defaultdict(set)
        for record in records:
            for line in record["coverage"]:
                for uid,role,pid in line["uses"]:
                    if uid in allowed:
                        expected[line["id"]].add((uid,role,pid))
        counts.update(used_sentences=len(expected), uses=sum(map(len,expected.values())))
        multi = {k for k,uses in expected.items() if len({u for u,_,_ in uses})>1}
        within = {r[3] for r in frames["rows"] if r[3] in expected}
        groups = list(su.groups(view,atlas,frames,pairs,forms,watch))
        included = {g["parent"]["id"] for g in groups}
        valid(len(groups)==len(included) and multi|within <= included <= expected.keys(), "lost_sentence")
        short = []
        for g,card in zip(groups,su.cards(view,groups,"",watch),strict=True):
            watch()
            mid = g["parent"]["id"]
            uses = {(u,r,c["ref"]["id"]) for c in g["clips"] for u,r in c["uses"]}
            valid(uses==expected[mid] and {u for u,_,_ in uses}==set(g["members"])
                  and ("shared" in g["flags"])==(mid in multi) and ("speech" in g["flags"])==(mid in within),
                  "different_use")
            shown.update(g["members"])
            valid(len({r["id"] for r,_ in card["evidence"]})==len(card["evidence"]),"duplicate_proof")
            for ref,label in card["evidence"]:
                valid(all(book.verify(ref)) and label,"empty_proof")
                evidence.add(ref["id"])
            counts.update(g["flags"])
            counts.update(groups=1, shown_uses=len(uses), clips=len(g["clips"]),
                          cross_page=int(len(g["parent"]["segments"])>1),
                          shared_with_speech=int(mid in multi & within),
                          uses_distinct_clauses=int(mid in multi and len(g["clips"])>1),
                          unmarked_shared=int(mid in multi-within))
            for clip in g["clips"]:
                counts.update("relation_"+x for x in clip["routes"])
            for turn in g["turns"]:
                counts.update(turns=1, flagged=int(bool(turn["issues"])),
                              denial=int("denial" in turn["spans"]), negation=int("negation" in turn["spans"]))
            short.append(dict(id=card["id"],parent=mid,members=g["members"],flags=g["flags"],
                              proofs=[r["id"] for r,_ in card["evidence"]]))
        results[ed] = short
        budget.measure(0,"sentence_uses")
        print("book",part["ordinal"],len(view.entries),len(groups),flush=True)
        del view,book,records
    current()
    valid(seen==allowed and speech.MentionIndex(speech.vocabulary(works)).fingerprint==forms.lexicon,
          "visibility_changed")
    counts.update(visible=len(seen), shown=len(shown), withheld=policy["counts"]["contexts"],
                  unique_proofs=len(evidence), editions=len(items), drafted=len(active))
    data = dict(source=plan["source"],knowledge=plan["knowledge"],layout=plan["layout"],
                books=results,counts=dict(counts),version=su.VERSION,lexicon=forms.lexicon,
                program=[sha(Path(m.__file__)) for m in (ui,speech,su,alt)],
                tables=[speech.CATALOG,speech.CONTINUED],audit=sha(Path(__file__)),
                publication=False,academic_acceptance=None)
    stamp = key(data)
    store.put(stamp,data)
    current()
    valid(ui.artifact(stamp)==data,"lost_report")
    print("verified",stamp,dict(counts),flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    args = cli.parse_args()
    args.resume = None
    safe(lambda:protected("sentence-uses",False,lambda check,store:run(check,store,args)))
