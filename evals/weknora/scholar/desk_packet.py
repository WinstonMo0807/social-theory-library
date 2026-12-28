"""Attach only verified original locations to the sealed scholar review.

Keep the assessment IDs, ordinal masking and adjudication template immutable.
Neither titles, leads, scores, related questions nor expected works are exported.
"""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import sleep

import d2_scholar_review as study
from d2_scholar_trial import (ROOT, attest, freeze, guarded, guides, key, limited,
                              locked, open_plan, safe, sha, valid)


def attach(record, ticket, stamp, scope):
    """Check the original, blind template before deriving a separate operator view."""
    valid(record["seal"]==stamp and ticket==study.masked(record,stamp), "changed_mask")
    proofs = {loc["anchor"]:loc for loc in record["refs"].values()}
    rows = []
    for item in ticket["candidates"]:
        loc = proofs[item["anchor"]]
        ed = item["edition"]
        valid(ed in scope and ed==loc["edition"] and item["revision"]==loc["revision"] and
              item["segments"]==[[s["page_number"],s["start"],s["end"]] for s in loc["segments"]]
              and item["segments"] and all(0<a and 0<=b<c for a,b,c in item["segments"]),
              "different_location")
        hashes = [s["content_hash"] for s in loc["segments"]]
        valid(all(hashes) and loc["asset"] and loc["checksum"] and scope[ed], "missing_locator")
        rows.append(dict(item, asset=loc["asset"], checksum=loc["checksum"],
                         segment_hashes=hashes, source_revision=scope[ed]))
    return dict(ticket,candidates=rows)


def load(watch, store, args):
    """Only after both disjoint batches, the original two sets of offers and the review are sealed."""
    plan,batches = open_plan(watch,args.plan)
    g,_,identity,items,access,_,current = guides(watch,store)
    expected = attest(args.plan,args.binding,batches,identity)
    entries = study.complete(plan,args.plan,args.binding,batches,identity,args.results)
    stamp = key([args.plan,args.binding,args.results])
    review = locked(ROOT/"review.json",args.review)
    valid(review["stamp"]==stamp and review["questions"]==batches[0]|batches[1]
          and entries.keys()==review["cards"].keys() and len(items)==58, "different_study")
    editions = {item["edition"]:item for item in items}
    valid(identity["scope"]=={ed:item["revision"] for ed,item in editions.items()}, "revision")
    current()
    def records():
        for i,(qid,(handle,signature,seal)) in enumerate(entries.items(),1):
            watch()
            row = store.get(handle)
            valid(key(row)==signature and row["seal"]==seal and row["query"]==qid,"changed_result")
            arms, traces = study.stages(row, expected[qid]["197"])
            yield qid, row, arms, traces
            if i%4==0:
                current()
                sleep(.25)
    return plan,review,g,editions,access,identity["scope"],records,current


def prepare(check, store, args):
    from matched_shelf import verified
    watch,budget = limited(store,check)
    _,review,g,editions,access,scope,records,current = load(watch, store, args)
    stats = Counter()
    cards = []
    seen = set()
    for qid,row,arms,_ in records():
        # Restrict to the exact judged pool. Re-open against the actual generation and ACL.
        ids = list(dict.fromkeys(doc for ranking in arms.values() for doc in ranking))
        refs = verified(g,ids,access,editions,watch)
        valid(refs.keys()==set(ids) and all(row["refs"][doc]==loc for doc,loc in refs.items()),
              "stale_evidence")
        record = dict(key=qid,arms=arms,refs=refs,seal=review["stamp"])
        card = attach(record,review["cards"][qid],review["stamp"],scope)
        valid(card["candidates"], "empty_review")
        cards.append(card)
        stats.update(questions=1, slots=sum(map(len,arms.values())), candidates=len(card["candidates"]))
        for item in card["candidates"]:
            valid(item["id"] not in seen,"duplicate_item")
            seen.add(item["id"])
            stats.update(segments=len(item["segments"]), cross_page=int(len({s[0] for s in item["segments"]})>1))
        if len(cards)%4==0:
            budget.measure(0,"rebind")
            print("verified questions",len(cards),flush=True)
    current()
    valid(len(cards)==48 and len(seen)==stats["candidates"],"missing_questions")
    packet = dict(scope=scope,prompts=review["questions"],items=sorted(cards,key=lambda c:c["assessment"]))
    path = ROOT/"desk.json"
    stamp = freeze(path,packet)
    valid(locked(path,stamp)==packet and path.stat().st_size<=6_000_000, "incompatible_packet")
    current()
    receipt = dict(source=args.review,desk=stamp,counts=dict(stats),code=sha(Path(__file__)),
                   decisions=None,expert_review=False)
    rid = freeze(ROOT/("desk-"+stamp+".json"),receipt)
    print("packet",stamp,"receipt",rid,dict(stats),flush=True)


def cli(*, desk=False):
    parser = ArgumentParser()
    parser.add_argument("plan")
    parser.add_argument("binding")
    parser.add_argument("results",nargs=2)
    parser.add_argument("review")
    if desk:
        parser.add_argument("desk")
    return parser.parse_args()


if __name__=="__main__":
    args = cli()
    safe(lambda:guarded("scholar-packet",lambda check,store:prepare(check,store,args)))
