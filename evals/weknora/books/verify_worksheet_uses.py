"""Replay the two existing private page revisions against fresh, page-local reading cards.

Proofs only. Does not authenticate to a server or update an upstream page.
"""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from books import knowledge, shelf_step, worksheet_sources as source
from contexts.session import protected, safe
from d2_discourse_plan import key, sha, valid
from d2_scholar_trial import limited


def run(check, store, args):
    from catalog.services.research import book_review, reading_alternatives as alt, sentence_uses as su
    from resource_cycle import inactive
    import book_review_desk as ui
    import voice_scope_desk as voices

    watch,budget = limited(store, check)
    valid(inactive(), "requires_offline")
    fetch = source.cycle.compile_book.fetcher(store)
    audit = fetch(args.uses)
    valid(key(audit)==args.uses and audit["publication"] is False and audit["academic_acceptance"] is None
          and audit["program"]==[sha(Path(m.__file__)) for m in (ui,voices,su,alt)]
          and audit["tables"]==[voices.CATALOG,voices.CONTINUED], "old_audit")
    plan,items,access,receipt,current = shelf_step.prepare(watch,store,args)
    valid(all(audit[k]==plan[k] for k in ("source","knowledge","layout")), "different_scope")
    # Use the compatibility receipt to bind this exact shelf to already verified remote history.
    evidence = fetch(args.evidence)
    online = fetch(evidence["prior"])
    valid(key(evidence)==args.evidence and key(online)==evidence["prior"] and evidence["online"] is False
          and evidence["writes"]==0 and online["seal"]==evidence["stored"], "wrong_receipt")
    seal,pages,journal,kb,fresh = source.assemble(watch,store,args)
    valid(seal==evidence["current"] and source.prefix(kb,pages,journal)==6
          and online["journal"]=={journal.path(n,k).name:sha(journal.path(n,k))
                                 for n in range(1,7) for k in ("intent","verified")}, "wrong_history")
    item = items[fetch(source.cycle.vue.AUDIT)["series"][0]["index"]-1]
    ed = item["edition"]
    book,records,_,_ = knowledge.reopen(item,access,fetch(receipt["books"][ed]),watch)
    valid(book.source["access"]=="public", "different_edition")
    index,forms,works = voices.load()
    valid(forms.lexicon==audit["lexicon"], "changed_terms")
    manifest = ui.read("discourse-1/chapter-catalog.json",ui.MANIFEST)["editions"]
    atlas, frames = voices.sources(book,manifest,index,forms)
    _,_,pairs,_,_ = voices.continued_source(book,manifest,voices.continuation_index(index),forms,watch)
    local = {r["id"]:r for r in audit["books"][ed]}
    visible = fetch(plan["layout"])["disputed"]["units"].keys()
    prior = set(dict(pages[3]["draft"]["dependencies"]))
    retained = set(dict(pages[4]["draft"]["dependencies"]))
    valid(retained < prior <= visible, "unknown_revision")
    trigger = fetch(seal)["impact"]["sentence"]
    changes = []
    for n, page in enumerate(pages[3:],4):
        watch()
        allowed = dict(page["draft"]["dependencies"]).keys()
        view = book_review.EditionReview(book,records,allowed,watch)
        valid(allowed==view.entries.keys() and page["draft"]["publication_eligible"] is False
              and page["draft"]["retrieval_eligible"] is False, "extra_draft")
        if n==5:
            for row in records:
                if any(e["unit"]["id"] in allowed for e in row["entries"]):
                    valid(trigger not in {ref["id"] for ref in row["context"]}, "retained_context")
        groups = list(su.groups(view,atlas,frames,pairs,forms,watch))
        stats = Counter()
        cards = {}
        for g,c in zip(groups,su.cards(view,groups,"",watch),strict=True):
            watch()
            ref = local[g["id"]]
            valid(g["parent"]["id"]==ref["parent"] and set(g["members"])==set(ref["members"]) & allowed
                  and set(g["flags"])<=set(ref["flags"]) and c["id"]==g["id"], "added_draft")
            if n==5:
                valid(all(r["id"]!=trigger for r,_ in c["evidence"]), "retained_sentence")
            stats.update(g["flags"])
            stats.update(narrowed=int(g["members"]!=ref["members"]))
            cards[c["id"]] = key(c)
        changes.append(dict(drafts=len(allowed),cards=cards,flags=dict(stats)))
        print("history",n,len(allowed),len(cards),dict(stats),flush=True)
        budget.measure(0,"page_local")
    before,held,restored = changes
    valid(before==restored and held["cards"].keys()<=before["cards"].keys(), "unstable")
    result = dict(uses=args.uses,evidence=args.evidence,stages=changes,code=sha(Path(__file__)),
                  removed=len(before["cards"])-len(held["cards"]),
                  updated=sum(v!=before["cards"][k] for k,v in held["cards"].items()),
                  publication=False,academic_acceptance=None,writes=0,online=False)
    current()
    fresh()
    valid(inactive() and voices.MentionIndex(voices.vocabulary(works)).fingerprint==forms.lexicon,
          "changed_inputs")
    stamp = key(result)
    store.put(stamp,result)
    valid(fetch(stamp)==result,"missing_receipt")
    print("verified",stamp,"removed",result["removed"],"changed",result["updated"],flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    for field in ("after","uses","evidence"):
        cli.add_argument("--"+field,required=True)
    cli.set_defaults(resume=None)
    args = cli.parse_args()
    safe(lambda:protected("worksheet-uses",False,lambda check,store:run(check,store,args)))
