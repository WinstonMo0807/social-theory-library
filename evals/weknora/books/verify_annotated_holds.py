"""Read-only rehearsal of source holds on the current shelf and the delivered subset, separately."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from books import knowledge, shelf_step, worksheet_evidence as prior, worksheet_overlap
from d2_discourse_plan import key, sha, valid
from d2_scholar_trial import limited
from resource_cycle import inactive
from scholar.edition_trial import StrictProbe, session


def positions(view, page):
    """Recount surviving reading links independently, including deduplicated scope marks."""
    from catalog.services.research import book_review, scope_evidence as scope, worksheet_review, reading_attribution
    book,records,sheet,findings,_,watch=view.inputs
    ids=set(page.scope)
    review=book_review.EditionReview(book,records,ids,watch)
    audit=scope.project(review,records,watch)
    expected=Counter()
    text=page.page["draft"]["content"]
    def capture(ref):
        book.verify(ref)
        for s in ref["segments"]:
            expected[s["page_number"],s["start"],s["end"]]+=1
    cited={}
    for uid in sheet.blocks:
        label=sheet.blocks[uid].split("核读编号 ")[-1]
        valid((label in text)==(uid in ids),"dangling_note")
        if uid not in ids:
            continue
        for item in review.entries[uid]["selected"]:
            ref=item["ref"]
            cited[ref["id"]]=ref
            capture(ref)
        node=page.scope[uid]
        marks={n["id"] for n in node["hits"]+node["fields"] if n["id"]}
        if node["occurrence"]:
            marks.add(node["occurrence"])
        for pid in marks:
            capture(audit.proofs[pid])
    for group in page.graph.collection(kind="shared_excerpt"):
        capture(cited[group["refs"][0]])
    actual=Counter()
    for n,a,b,asset,m,rev in prior.READER.findall(text):
        valid(n==m and asset==book.source["asset"] and rev==book.source["rev"],"wrong_url")
        actual[int(n),int(a),int(b)]+=1
    valid(actual==expected and text.count("https://")==sum(actual.values()) and
          text.count(worksheet_review.NOTICE)==sum(
              bool(reading_attribution.CAUTION.intersection(findings[u]["reasons"])) for u in ids),
          "changed_links")
    return sum(actual.values())


def series(view,baseline):
    from catalog.services.research import reading_attribution
    findings=view.inputs[3]
    cautions={uid for uid in view.original.scope if reading_attribution.CAUTION.intersection(findings[uid]["reasons"])}
    a,b=worksheet_overlap.choose(view.uses,cautions)
    rows=[]
    signatures=[]
    for i,events in enumerate(({"A":a},{"A":a,"B":b},{"B":b},{},{"B":b,"A":a},{"A":a},{"A":a,"C":a},{})):
        page,stats=view.project(events)
        if i<4:
            valid({k:stats[k] for k in baseline[i]}==baseline[i],"changed_projection")
        rows.append(dict(stats,links=positions(view,page)))
        signatures.append(key(page.page))
    valid(signatures[1]==signatures[4] and signatures[0]==signatures[5]==signatures[6]
          and signatures[3]==signatures[7]==key(view.original.page),"changed_order")
    return rows


def verify(check,store,args):
    import book_review_desk as ui, wiki_review_desk as delivered, compiled_sources_desk as live
    from catalog.services.research import annotated_holds as hold, worksheet_evidence as ev
    watch,budget=limited(store,check)
    plan,items,access,receipt,current=shelf_step.prepare(watch,store,args)
    inv=ui.artifact(args.inventory)
    valid(inactive() and inv["version"]==ev.VERSION and inv["source"]==args.after and
          all(inv[k]==plan[k] for k in ("knowledge","layout")) and
          not inv["delivered"] and not inv["publication"],"wrong_inventory")
    visible=live.eligible(live.heads())
    audit=ui.artifact(delivered.AUDIT)
    chosen,=audit["series"]
    proof=ui.artifact(delivered.PROOF)
    note=ui.artifact(proof["seal"])
    previous=ui.artifact(delivered.PLAN)
    valid(audit["preview"]==receipt["origin"]["preview"] and note["baseline"]==delivered.PLAN
          and note["stages"][:-1]==previous["stages"],"wrong_selection")
    totals=Counter()
    seen=set()
    rows=None
    for i,item in enumerate(items,1):
        watch()
        ed=item["edition"]
        part=ui.artifact(receipt["books"][ed])
        size=part["summary"]["counts"]["drafts"]
        totals.update(editions=1,all_drafts=size)
        if item["access"]!="public":
            totals.update(excluded_by_access=size)
            continue
        if not size:
            continue
        current()
        book,records,queue,title=knowledge.reopen(item,access,part,watch)
        findings=ev.attribution.assess(book,part,records,ui.artifact,watch)
        for sheet in ev.wiki.pages(book,records,queue,title,watch):
            pid=sheet.spec["page_metadata"]["projection"]
            valid(pid not in seen,"repeated")
            seen.add(pid)
            view=hold.AnnotatedHolds(book,records,sheet,findings,visible,watch,current,expected=inv["projections"][pid])
            n=len(view.original.scope)
            links=positions(view,view.original)
            totals.update(pages=1,drafts=n,blocked=len(sheet.blocks)-n,links=links)
            if view.uses:
                mid=min(view.uses,key=lambda k:(-len(view.uses[k][0]),-len(view.uses[k][1]),k))
                held,stats=view.project({"check":mid})
                left=positions(view,held)
                restored,_=view.project({})
                valid(stats["cited"] and left<links and restored.page==view.original.page,"not_reversible")
                totals.update(available=1,hidden=stats["held"],direct=stats["cited"],context=stats["context_only"],
                              removed_links=links-left)
            else:
                valid(not n and not links and not view.project({})[0].graph.nodes,"blank")
            del view
        budget.measure(i,"annotated-holds")
        if i==chosen["index"]:
            base=ui.artifact(ui.artifact(audit["preview"])["inputs"]["preview"])["books"][ed]
            wanted={r[-1] for r in base["bindings"]}
            early=[r for r in records if r["id"] in wanted]
            valid(len(early)==len(wanted),"changed_record")
            sheet,=(s for s in ev.wiki.pages(book,early,queue,title,watch)
                    if s.spec["page_metadata"]["projection"]==chosen["projection"])
            subset=[r for r in records if any(e["unit"]["id"] in sheet.blocks for e in r["entries"])]
            view=hold.AnnotatedHolds(book,subset,sheet,findings,visible,watch,current,expected=note["stages"][-1])
            rows=series(view,previous["counts"])
            valid(rows[3]["links"]==note["counts"]["links"],"changed_subset")
            del view
        del book,records
    current()
    valid(rows and len(items)==58 and seen==inv["projections"].keys() and
          all(totals[k]==inv["counts"][k] for k in ("editions","all_drafts","excluded_by_access","pages",
              "available","links","drafts","blocked")) and inactive(),"lost_page")
    report=dict(inventory=args.inventory,verified=delivered.PROOF,counts=dict(totals),series=rows,
                live=False,models=0,publication=False,code=[sha(Path(m)) for m in
                (__file__,hold.__file__,ev.__file__,prior.__file__,worksheet_overlap.__file__,delivered.__file__)])
    seal=key(report)
    store.put(seal,report)
    valid(store.get(seal)==report,"lost_rehearsal")
    print("verified-holds",seal,dict(totals))
    print("subset",[(s["visible"],s["groups"],s["links"]) for s in rows])


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("--after",required=True)
    parser.add_argument("--inventory",required=True)
    parser.set_defaults(resume=None)
    args=parser.parse_args()
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("annotated-holds",False,lambda g,s:verify(g,s,args)))
