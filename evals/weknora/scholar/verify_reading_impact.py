"""Post-seal comparison of the current draft dependencies with a prior blinded reading panel."""
from argparse import ArgumentParser
from collections import Counter,defaultdict
from pathlib import Path
from unittest.mock import patch

from scholar import paired_review as review, reading_cautions as prior
from scholar.edition_trial import key,locked,session,sha,valid,StrictProbe
from contexts.batch_guard import BatchGuard


def rebind(check,store,old,inventory):
    from catalog.services.research.result_readings import ResultReadings
    from django.db import connection
    with connection.cursor() as c:
        c.execute("show transaction_read_only")
        valid(c.fetchone()[0]=="on","not_readonly")
    record=store.get(old["packet_receipt"])
    study=review.study
    valid(key(record)==old["packet_receipt"] and record["policy"]==review.POLICY
          and record["pilot"] is record["publication"] is False and record["academic_scores"] is None
          and record["code"]==[sha(Path(m.__file__)) for m in (review,review.panel,study)],"changed_envelope")
    with study.study(),patch.multiple(review.panel,ROOT=study.ROOT,EXPOSURE=record["exposure"]):
        comparison=review.read_comparison(record["exposure"],record["origin"])
        _,plan,pool,rows,_,_,_,items,access,live,watch,budget=review.panel.reopen(check,store)
    historical=store.get(plan["locator"])["identity"]
    valid(plan["source"]==old["source"] and key(historical)==plan["identity"],"changed_history")
    g,user,books,allowed,guide,current,now,_,_,graph=study.current_routes.prepare(
        watch,store,inventory["source"],with_graph=True)
    valid(items==books and access==allowed and all(now[k]==inventory[k] for k in ("source","knowledge","layout"))
          and all(historical[k]==now[k] for k in ("generation","scope","publication","academic_acceptance")),
          "changed_scope")
    changed=sorted(k for k in historical.keys()|now.keys() if historical.get(k)!=now.get(k))
    print("identity_fields",changed,flush=True)
    packet=locked(study.ROOT/("reading-"+record["origin"]+".json"),record["packet"])
    scope={i["edition"]:i["revision"] for i in items}
    cards={p["question"]:p for p in packet["items"]}
    valid(len(scope)==58 and packet["scope"]==scope and packet["prompts"]==pool["questions"]
          and len(cards)==len(packet["items"])==48 and cards.keys()==rows.keys()==comparison["details"].keys(),
          "changed_cards")
    # Fresh engine and new receipt. No queries go to an embedding provider, generator or search server.
    engine=ResultReadings(user,g,guide,graph,watch)
    seal=key([review.POLICY,record["origin"],pool["stamp"],plan["identity"]])
    questions,links,groups={},{},{}
    for i,(qid,row) in enumerate(rows.items(),1):
        watch()
        hits={d:row["refs"][d] for d in row["arms"]["C"]}
        deep={d:row["refs"][d] for d in row["arms"]["D2"]}
        stamp=comparison["details"][qid]
        valid(key([list(hits),hits])==stamp["order"],"different_order")
        primary=engine.resolve(hits)
        reply=engine.companion(hits,pool["questions"][qid])
        card,tags,points=review.reading_ticket(seal,qid,scope,hits,deep,primary,reply)
        valid(key(reply)==stamp["reply"] and card==cards[qid] and key([list(hits),hits])==stamp["order"]
              and not groups.keys()&tags.keys() and all(stamp["counts"][k]==v for k,v in points.items()),
              "changed_supplement")
        groups.update(tags)
        questions[qid]=reply["units"]
        for unit in reply["units"]:
            uid=unit["unit"]
            links[uid]=graph.links[uid]
        if i%4==0:
            current()
            live()
            budget.measure(i,"supplements")
            print("bound",i,flush=True)
    valid(groups==record["groups"] and now["routes"]==study.current_routes.fingerprint(guide),"moved")
    return questions,links,items,access,now,current,live,watch,changed


def assess(check,store,args):
    import book_review_desk as local, compiled_sources_desk as active
    from catalog.services.research import reading_impact as impact, reading_attribution as voice, scope_evidence
    from catalog.services.retrieval import route_documents
    from django.contrib.auth import get_user_model
    from resource_cycle import inactive
    from catalog.services.research import result_readings, worksheet_sources

    def code():
        return [sha(Path(p)) for p in (__file__,impact.__file__,voice.__file__,scope_evidence.__file__,
            result_readings.__file__,worksheet_sources.__file__,local.__file__,active.__file__,prior.__file__,
            review.study.current_routes.__file__,review.__file__)]
    before=code()
    old=local.artifact(args.prior)
    inv=local.artifact(args.inventory)
    valid(inactive() and old["version"]==prior.VERSION and old["academic_scores"] is None
          and old["publication"] is inv["publication"] is inv["delivered"] is False,"foreign_inventory")
    questions,links,items,access,identity,current,live,watch,changed=rebind(check,store,old,inv)
    snap=local.latest()
    head,receipt=local.compilation(snap)
    heads=active.heads()
    visible=active.eligible(heads)
    valid(head["checkpoint"]==identity["source"]==key(receipt) and links.keys()<=visible,"stale_material")

    def fresh():
        watch()
        current()
        live()
        admin=get_user_model().objects.get(username="stl-test-admin",is_active=True)
        valid(set(route_documents.available(admin))==set(access) and heads==active.heads(),"changed_access")
    index=impact.ReadingImpact(questions,fresh)
    by_edition=defaultdict(set)
    for uid,link in links.items():
        by_edition[link.edition].add(uid)
    flags={}
    public=set()
    for item in items:
        ed=item["edition"]
        if ed not in by_edition:
            continue
        fresh()
        targets=by_edition[ed]
        if item["access"]=="public":
            public.update(targets)
        records=[]
        part=local.artifact(receipt["books"][ed])
        view=local.reopen(item,access,part,snap[1]["index"][ed],targets,watch,records)
        valid(view.entries.keys()==targets,"lost_draft")
        index.bind(view,records)
        findings=voice.assess(view.book,part,records,local.artifact,watch)
        for r in records:
            if r["id"] not in view.packets:
                continue
            for node,_ in scope_evidence.inspect(view,r,watch):
                uid=node["target"]
                valid(uid not in flags and links[uid].evidence==index.evidence[uid][1],"changed_roles")
                flags[uid]=prior.inspect_unit(links[uid],findings[uid],node)
        del records,view,findings
    valid(flags.keys()==links.keys() and prior.report(questions,flags)==old["counts"]
          and key({u:sorted(f) for u,f in flags.items()})==old["assignment"],"changed_warnings")
    reach=index.reach(watch)
    tally=Counter(questions=len(questions),drafts=len(links),public_scope=len(public),source_inputs=len(reach),
                  references=sum(len({p["excerpt"] for row in rows for p in row["evidence"]})
                                 for rows in questions.values()))
    for mid,n in reach.items():
        direct,context=index.uses[mid]
        tally.update(cited=int(bool(direct)),context_only=int(not direct),
                     shared_context=int(bool(direct and context)),multiple_questions=int(n>1))
    examples={}
    for kind in ("cited_only","context_only","mixed"):
        eligible=[m for m,(d,c) in index.uses.items() if
                  {"cited_only":bool(d and not c),"context_only":not d,"mixed":bool(d and c)}[kind]]
        if not eligible:
            continue
        mid=min(eligible,key=lambda m:(-reach[m],m))
        lost=index.impact({mid})
        direct,context=index.uses[mid]
        valid(len(lost)==reach[mid] and not index.impact(set()),"unexpected_invalidation")
        for q,rows in questions.items():
            watch()
            kept=[r for r in rows if r["unit"] not in direct|context]
            if q not in lost:
                valid(kept==rows,"missed_dependency")
                continue
            removed={p["excerpt"] for r in rows if r not in kept for p in r["evidence"]}
            retained={p["excerpt"] for r in kept for p in r["evidence"]}
            valid(lost[q]["remaining"]==len(kept) and lost[q]["lost"]==len(removed-retained)
                  and lost[q]["shared"]==len(removed&retained),"changed_count")
        examples[kind]=dict(questions=len(lost),no_supplements=sum(not v["remaining"] for v in lost.values()),
             cited=sum(v["cited"] for v in lost.values()),context_only=sum(v["context_only"] for v in lost.values()),
             orphaned=sum(v["lost"] for v in lost.values()),shared=sum(v["shared"] for v in lost.values()))
    all_marked={q for q,rows in questions.items() if rows and all(flags[r["unit"]] for r in rows)}
    missing={q for q,rows in questions.items() if any("empty_scope" in flags[r["unit"]] for r in rows)}
    tally.update(all_marked=len(all_marked),empty_scope=len(missing),both=len(all_marked&missing))
    valid(inactive() and code()==before,"changed_program")
    report=dict(prior=args.prior,inventory=args.inventory,identity=key(identity),changed=changed,program=before,
                counts=dict(tally),examples=examples,models=0,new_ranking=False,academic_scores=None,publication=False)
    stamp=key(report)
    fresh()
    store.put(stamp,report)
    valid(store.get(stamp)==report,"missing_report")
    print("impact",stamp,dict(tally),examples,flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("prior")
    parser.add_argument("inventory")
    args=parser.parse_args()
    with patch.object(session,"Probe",StrictProbe),patch.object(session,"TrialGuard",BatchGuard):
        session.safe(lambda:session.protected("reading-impact",False,lambda g,s:assess(g,s,args)))
