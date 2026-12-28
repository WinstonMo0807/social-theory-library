"""Rebind shared supporting clauses and measure how much overlap is due to one long sentence."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path

from books import knowledge
from contexts.session import protected,safe
from d2_discourse_plan import BASE,desk,key,sha,valid
from d2_ordered_wiki import sources
from d2_scholar_trial import limited


def run(check,store,after):
    import ordered_desk as ui
    from catalog.services.research import book_compilation, book_review, reading_alternatives as alt, scan_dependencies
    watch,budget = limited(store,check)
    items,access,_,_,preview,edits,_,fresh = sources(watch)
    head,receipt = ui.compilation(ui.latest())
    report = desk.last(BASE/book_review.STATUS)
    scan = desk.last(BASE/scan_dependencies.STATUS)
    valid(head["checkpoint"]==after==scan["source"] and report["checkpoint"]==scan["knowledge"]
          and receipt["origin"]["preview"]==preview and receipt["origin"]["edits"]==key(edits)
          and len(items)==58, "different_head")
    active = book_review.active(head,report,ui.artifact(report["checkpoint"]))
    from books import layout_impact
    policy = ui.artifact(scan["checkpoint"])
    blocked = active-policy["disputed"]["units"].keys()
    # Include indirect reliance on suspect context, even when no suspect words were quoted.
    valid(policy["source"]==after and policy["knowledge"]==report["checkpoint"]
          and policy["code"]==layout_impact.programs() and policy["publication"] is False
          and policy["disputed"]["units"].items()<=ui.artifact(report["checkpoint"])["result"]["units"].items()
          and set(policy["holds"])<=blocked and len(blocked)==policy["counts"]["contexts"],"unknown_hold")
    def current():
        watch()
        fresh()
        valid(head==desk.last(BASE/book_compilation.STATUS) and report==desk.last(BASE/book_review.STATUS)
              and scan==desk.last(BASE/scan_dependencies.STATUS), "moved")

    seen,details,totals = set(),{},Counter()
    for i,item in enumerate(items,1):
        watch()
        part = ui.artifact(receipt["books"][item["edition"]])
        valid(part["edition"]==item["edition"] and part["ordinal"]==i,"wrong_edition")
        if not part["entry"]["bindings"]:
            continue
        current()
        book,records,_,_ = knowledge.reopen(item,access,part,watch)
        view = book_review.EditionReview(book,records,active-blocked,watch)
        valid(not seen.intersection(view.entries), "duplicate_draft")
        seen.update(view.entries)
        groups = list(alt.families(view,watch))
        counts = Counter(lines=0,drafts=len(view.entries),groups=len(groups))
        # Independent reconstruction from the inverted citation index, not the selected list.
        rows = defaultdict(set)
        for pid,uses in view.citations.items():
            for uid,role in uses:
                if role=="supports":
                    rows[uid].add(pid)
        expected = defaultdict(set)
        for uid,refs in rows.items():
            expected[tuple(sorted(refs))].add(uid)
        valid({tuple(g["basis"]):set(g["members"]) for g in groups}==
              {k:v for k,v in expected.items() if len(v)>1} and rows.keys()==view.entries.keys(),
              "wrong_members")
        for g in groups:
            watch()
            counts.update(grouped=len(g["members"]),changed_other_roles=int(g["variants"]>1),
                          same_other_roles=int(g["variants"]==1))
            counts.update("different_"+field for field in g["differing"])
        lengths = []
        for record in records:
            watch()
            context = {r["id"]:r for r in record["context"]}
            for row in record["coverage"]:
                size = sum(map(len,book.verify(context[row["id"]])))
                selected = [(uid,pid) for uid,role,pid in row["uses"]
                            if uid in view.entries and role=="supports"]
                counts.update(lines=1,characters=size,
                              supporting=int(bool(selected)),
                              shared_sentence=int(len({k for k,_ in selected})>1))
                prior = [(uid,pid) for uid,role,pid in row["uses"] if role=="supports"]
                lengths.append([size,len({k for k,_ in prior}),len({p for _,p in prior}),
                                len({k for k,_ in selected}),len({p for _,p in selected})])
        counts.update(support_uses=sum(map(len,rows.values())),
                      different_support_sets=len(expected),
                      distinct_supports=len(set().union(*rows.values())))
        valid(counts["lines"]==part["summary"]["counts"]["second"],"missing_reading")
        details[item["edition"]] = dict(counts=dict(counts),groups=groups)
        totals.update(counts)
        print("book",i,dict(counts),"small sample",lengths if len(lengths)<=10 else [],flush=True)
        del book,view,records
        budget.measure(0,"same_basis")
    current()
    valid(seen==active-blocked and totals["lines"]==receipt["counts"]["second"],"lost_scope")
    data = dict(source=after,knowledge=report["checkpoint"],layout=scan["checkpoint"],by_edition=details,
                counts=dict(totals),withheld=len(blocked),program=[sha(Path(f)) for f in (__file__,alt.__file__)],
                publication=False,academic_acceptance=None)
    stamp = key(data)
    store.put(stamp,data)
    valid(ui.artifact(stamp)==data,"missing_receipt")
    print("verified",stamp,dict(totals),"withheld",len(blocked),flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    args = cli.parse_args()
    safe(lambda:protected("same-basis",False,lambda check,store:run(check,store,args.after)))
