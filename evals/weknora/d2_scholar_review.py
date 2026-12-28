"""Release the pooled, masked queue only after all five rankings for all prompts exist."""
from argparse import ArgumentParser
from collections import Counter

from d2_assess import ARMS, masked
from d2_panel import aggregate, evaluate
from d2_outline_score import pools
from d2_scholar_trial import (ROOT, attest, freeze, guarded, guides, key, limited, locked,
                              open_plan, safe, valid)


def stages(row, expected):
    extra = row["route"]
    arms = dict(row["arms"], D2=extra["top"])
    before,after = row["ids"]["W_pool"],extra["pool"]
    added = [c["entered"] for c in extra["changes"]]
    valid(set(row["arms"])==set("ABCD") and key(extra["offers"])==expected
          and len(after)==len(set(after))<=32 and before[:8]==after[:8]
          and len(extra["offers"])<=8 and set(added)<={o["document"] for o in extra["offers"]}
          and len(added)==len(set(added))<=8 and set(added)==set(after)-set(before)
          and set(before)-set(after)=={c["displaced"] for c in extra["changes"] if c["displaced"]}
          and extra["calls"]==int(bool(added)) and (added or arms["D2"]==arms["C"]),
          "inconsistent supplement")
    stages = pools(row)
    stages["D2"] = (stages["C"][0]+[o["document"] for o in extra["offers"]],after)
    return arms, stages


def complete(plan, stamp, binding, batches, identity, results):
    valid(len(results)==2 and len(set(results))==2, "two results required")
    entries = {}
    for n,(batch,digest) in enumerate(zip(batches,results,strict=True),1):
        folder = ROOT/str(n)
        result = locked(folder/"results.json",digest)
        seal = locked(folder/"seal.json",result["seal"])
        valid(seal==dict(plan=stamp,code=plan["code"],binding=binding,number=n,
                         questions=plan["batches"][n-1],identity=key(identity)) and
              batch.keys()==result["entries"].keys() and not entries.keys() & batch.keys(), "wrong shard")
        for qid,(handle,sig) in result["entries"].items():
            valid(handle==key(["paired-retrieval-1",result["seal"],qid,identity["index"]["updatedAt"]]),
                  "wrong receipt")
            entries[qid] = (handle,sig,result["seal"])
    valid(len(entries)==48,"partial run")
    return entries


def diagnosis(record, trace, decision):
    direct = {v["anchor"] for v in decision["candidates"] if v["role"]=="direct"}
    def first(ids):
        return next((i for i,d in enumerate(ids,1) if record["refs"][d]["anchor"] in direct),None)
    return {arm:dict(proposed=first(raw) is not None,shortlist=first(short) is not None,
                     first_direct=first(record["arms"][arm]))
            for arm,(raw,short) in trace.items()}


def report(records, traces, cards, labels, votes, stamp):
    valid(records.keys()==cards.keys()==labels.keys()==votes.keys()==traces.keys() and len(records)==48,
          "incomplete judgments")
    rows, causes = {}, {}
    for qid,record in records.items():
        score = evaluate(record,cards[qid],votes[qid],seal=stamp,mask=masked)
        rows[qid] = score
        if score["status"]=="graded":
            causes[qid] = diagnosis(record,traces[qid],votes[qid])
    base = [k for k,v in labels.items() if v["parent"] is None]
    pairs = {k:v["parent"] for k,v in labels.items() if v["parent"] is not None}
    valid(len(base)==40 and len(pairs)==len(set(pairs.values()))==8 and set(pairs.values())<=set(base),
          "different pairs")
    return dict(primary=aggregate([rows[k] for k in base],40,arms=ARMS),
                parallel=aggregate([rows[k] for k in pairs],8,arms=ARMS),
                pairs=pairs, assessed=rows, direct_evidence_in_pool=causes)


def review(check,store,args):
    from matched_shelf import verified
    watch,budget = limited(store,check)
    plan,batches = open_plan(watch,args.plan)
    g,_,identity,items,access,_,current = guides(watch,store)
    expected = attest(args.plan,args.binding,batches,identity)
    entries = complete(plan,args.plan,args.binding,batches,identity,args.results)
    stamp = key([args.plan,args.binding,args.results])
    allowed = {i["edition"]:i for i in items}
    records,traces,cards = {},{},{}
    stats = Counter()
    for i,(qid,(handle,sig,seal)) in enumerate(entries.items(),1):
        current()
        row = store.get(handle)
        valid(key(row)==sig and row["seal"]==seal and row["query"]==qid,"changed result")
        arms,trace = stages(row,expected[qid]["197"])
        docs = list(dict.fromkeys([d for ids in arms.values() for d in ids]+
                                  [d for pair in trace.values() for ids in pair for d in ids]))
        bound = verified(g,docs,access,allowed,watch)
        valid(all(bound[d]==row["refs"][d] for d in docs),"stale evidence")
        records[qid] = dict(key=qid,seal=stamp,arms=arms,refs=bound)
        traces[qid] = trace
        cards[qid] = masked(records[qid],stamp)
        stats.update(candidates=len(cards[qid]["candidates"]),rebound=len(docs),
                     supplement_calls=row["route"]["calls"],warnings=sum(bool(w) for w in row["warnings"].values()))
        if i%4==0:
            budget.measure(i,"checked")
    current()
    payload = dict(stamp=stamp,questions=batches[0]|batches[1],cards=cards)
    digest = freeze(ROOT/"review.json",payload)
    print("masked review",digest,dict(stats),flush=True)
    if args.judgments:
        from d2_route_panel import votes_for
        votes = votes_for(ROOT,args.judgments,digest,cards)
        labels = locked(ROOT/"hypotheses.json",plan["labels"])
        grades = report(records,traces,cards,labels,votes,stamp)
        current()
        print("assessment",freeze(ROOT/("assessment-"+args.judgments+".json"),grades))


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("plan")
    cli.add_argument("binding")
    cli.add_argument("results",nargs=2)
    cli.add_argument("--judgments")
    args = cli.parse_args()
    safe(lambda:guarded("scholar-review",lambda check,store:review(check,store,args)))
