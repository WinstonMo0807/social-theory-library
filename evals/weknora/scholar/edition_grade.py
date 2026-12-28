"""Rebind a frozen comparison after reading progresses. No personal notes are imported."""
from argparse import ArgumentParser
from pathlib import Path
from unittest.mock import patch

from d2_route_panel import votes_for
from d2_scholar_review import masked, report, stages
from scholar import edition_review as review, edition_trial as trial
from scholar.edition_trial import ROOT, desk, session, key, valid, locked, sha


EXPOSURE = "54d7076653b271e16d94ff6a2b007e265e279b834f8c3f6c2d5132a5c9b24465"


def submit(folder,digest,receipt,records,traces,cards,labels,stamp):
    valid(digest is not None,"missing_packet")
    votes = votes_for(folder,digest,receipt,cards)
    return report(records,traces,cards,labels,votes,stamp)


def reopen(check,store,*,include_leads=False):
    """Bind an existing paper. Optionally include discarded leads for source exclusion."""
    from catalog.services.discovery_projection import verify_generation_index
    from d2_work import shelf
    from matched_shelf import verified
    from readonly import g

    desk.verify_directory(ROOT)
    watch,budget = review.limited(store,check)
    summary = locked(ROOT/"exposure.json",EXPOSURE)
    plan = locked(ROOT/"plan.json",summary["plan"])
    batches = [locked(ROOT/str(i)/"queries.json",sig) for i,sig in enumerate(plan["batches"],1)]
    expected = trial.attest(plan,summary["plan"],summary["binding"],batches)
    index = verify_generation_index(g)
    entries = review.complete(plan,summary["plan"],summary["binding"],batches,summary["results"],index)
    stamp = key([summary["plan"],summary["binding"],summary["results"]])
    proof = summary["review"]
    pool = locked(ROOT/"review.json",proof)
    cards = pool["cards"]
    valid(pool["questions"]==batches[0]|batches[1] and pool["stamp"]==stamp and
          entries.keys()==cards.keys(), "different_study")
    # New working notes do not change an old trial. Source and permission drift still block it.
    locator = store.get(plan["locator"])
    identity = locator["identity"]
    items,access,live = shelf(watch)
    allowed = {i["edition"]:i for i in items}
    scope = {ed:i["revision"] for ed,i in allowed.items()}
    valid(key(locator)==plan["locator"] and key(identity)==plan["identity"] and len(scope)==58
          and key(scope)==identity["scope"] and identity["generation"]==str(g.pk),"changed_shelf")

    def current():
        live()
        valid(verify_generation_index(g)==index,"index_changed")

    current()
    records,traces,counts_extra = {},{},dict(lead_refs=0,additional_refs=0)
    for n,(qid,(handle,signature,seal)) in enumerate(entries.items(),1):
        watch()
        row = store.get(handle)
        valid(key(row)==signature and row["seal"]==seal and row["query"]==qid,"changed_result")
        arms,trace = stages(row,expected[qid])
        ids = list(dict.fromkeys([d for ranking in arms.values() for d in ranking]+
                                 [d for pair in trace.values() for stage in pair for d in stage]))
        extra = set()
        if include_leads:
            leads = {c["doc"] for c in row["leads"]}
            extra = (set(row["refs"]) | leads | {d for branch in row["ids"].values() for d in branch}
                     | {o["document"] for o in row["route"]["offers"]})-set(ids)
            counts_extra["lead_refs"] += len(leads)
            counts_extra["additional_refs"] += len(extra)
        refs = verified(g,ids+sorted(extra),access,allowed,watch)
        valid(set(ids)|extra==refs.keys() and all(refs[d]==row["refs"][d] for d in ids)
              and all(refs[d]==ref for d,ref in row["refs"].items() if d in refs),"changed_original")
        record = dict(key=qid,seal=stamp,refs=refs,arms=arms)
        valid(masked(record,stamp)==cards[qid],"changed_mask")
        records[qid],traces[qid] = record,trace
        if n%4==0:
            current()
            budget.measure(n,"panel")
            print("checked",n,flush=True)
    current()
    counts = dict(questions=len(cards),candidates=sum(len(c["candidates"]) for c in cards.values()),
                  rebound=sum(len(r["refs"]) for r in records.values())-counts_extra["additional_refs"])
    valid(all(summary["counts"][k]==v for k,v in counts.items()),"missing_candidates")
    return (summary,plan,pool,records,traces,counts,counts_extra,items,access,current,watch,budget)


def run(check,store,packet):
    (summary,plan,pool,records,traces,counts,_,_,_,current,_,_) = reopen(check,store)
    proof,stamp,cards = summary["review"],pool["stamp"],pool["cards"]
    result = dict(exposure=EXPOSURE,review=proof,counts=counts,code=sha(Path(__file__)),
                  judgments=packet,academic_scores=None)
    if packet is not None:
        labels = locked(ROOT/"hypotheses.json",plan["labels"])
        result["academic_scores"] = submit(ROOT,packet,proof,records,traces,cards,labels,stamp)
    current()
    digest = key(result)
    store.put(digest,result)
    valid(store.get(digest)==result,"missing_receipt")
    print("panel",digest,counts,"packet",packet is not None,flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--judgments")
    args = cli.parse_args()
    with patch.object(session,"Probe",trial.StrictProbe):
        session.safe(lambda:session.protected("scholar-2-panel",False,lambda check,store:run(check,store,args.judgments)))
