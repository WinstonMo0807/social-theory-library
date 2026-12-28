"""After both shards: check primary sources, mask review packets, then diagnose title exposure."""
from argparse import ArgumentParser
from collections import Counter,defaultdict
from pathlib import Path

from d2_four import summary
from d2_scholar_review import masked, stages, ARMS
from d2_scholar_trial import limited
from scholar import diagnostics, outside, desk_packet, edition_trial as trial
from scholar.edition_trial import ROOT,session,valid,key,locked,freeze,sha


def complete(plan,stamp,binding,batches,results,index):
    valid(len(results)==len(batches)==len(set(results))==2,"both_shards_required")
    entries = {}
    for n,(batch,digest) in enumerate(zip(batches,results,strict=True),1):
        folder = ROOT/str(n)
        data = locked(folder/"results.json",digest)
        seal = locked(folder/"seal.json",data["seal"])
        valid(seal==dict(plan=stamp,code=plan["code"],binding=binding,number=n,
                         questions=plan["batches"][n-1],identity=plan["identity"])
              and batch.keys()==data["entries"].keys() and not entries.keys() & batch.keys(),
              "wrong_shard")
        for qid,(handle,sig) in data["entries"].items():
            valid(handle==key(["paired-retrieval-1",data["seal"],qid,index["updatedAt"]]),"different_index")
            entries[qid]=(handle,sig,data["seal"])
    valid(len(entries)==48,"partial_study")
    return entries


def exposures(rows,labels,items):
    valid(rows.keys()==labels.keys()=={q for q in rows if len(rows[q])==3} and len(rows)==48,
          "unpaired_questions")
    works = {i["edition"]:i["work"] for i in items}
    observed = {}
    measures = Counter()
    costs = defaultdict(list)
    classes = defaultdict(list)
    for q,(row,arms,traces) in rows.items():
        target = labels[q]
        valid((target["category"]=="缺证核查")== (not target["catalogue_hypotheses"]), "wrong_control")
        if target["catalogue_hypotheses"]:
            observed[q] = diagnostics.inspect(row,arms,traces,works,target["catalogue_hypotheses"])
            if target["parent"] is None:
                classes[target["category"]].append(observed[q])
        else:
            measures["possible_negatives"] += 1
        extra = row["route"]
        admitted = set(extra["pool"])-set(traces["C"][1])
        novel = set(arms["D2"])-set(arms["C"])
        measures.update(questions=1,query_tokens=row["tokens"],
            warnings=sum(bool(w) for w in row["warnings"].values()),
            shallow_changed=int(arms["C"]!=arms["D"]),shallow_entered=len(row["entered"]),
            shallow_reranks=int(row["times"]["D"] is not None),
            offered=len(extra["offers"]),entered=len(admitted),added_top20=len(novel),
            admitted_top20=len(set(arms["D2"]) & admitted),
            before_shortlist_only=len(set(arms["C"])-set(extra["pool"])),
            outside_raw_top20=len(novel-set(traces["C"][0])),
            deep_changed=int(arms["C"]!=arms["D2"]),deep_reranks=extra["calls"])
        costs["embedding_ms"].append(row["embedding_ms"])
        for k in ("discovery_ms","go_ms","S","W","D","graph_with_proofs"):
            if row["times"][k] is not None:
                costs[k].append(row["times"][k])
        costs["supplement_ms"].append(extra["wall_ms"])
        if extra["calls"]:
            costs["extra_rerank_path_ms"].append(extra["rerank_path_ms"])
    base = [observed[q] for q in observed if labels[q]["parent"] is None]
    pairs = [observed[q] for q in observed if labels[q]["parent"] is not None]
    valid(len(base)==38 and len(pairs)==8 and measures["possible_negatives"]==2, "unbalanced")
    return dict(primary=diagnostics.summarize(base),variants=diagnostics.summarize(pairs),
                by_category={k:diagnostics.summarize(v) for k,v in classes.items()},
                versus={a+"_"+b:diagnostics.paired([r[a] for r in base],[r[b] for r in base])
                        for a,b in (("A","B"),("A","C"),("B","C"),("C","D"),("C","D2"),("D","D2"))},
                timings={k:summary(v) for k,v in costs.items()},measures=dict(measures),
                academic_scores=None,management_seconds=None)

def stratify(rows,labels,items,second):
    """Descriptive diagnostic only. The book is a hypothesis, and "second" means any second pass."""
    works = {i["edition"]:i["work"] for i in items}
    valid(second <= set(works.values()),"scope")
    strata = defaultdict(list)
    stages_by_form = defaultdict(Counter)
    details = {}
    for q,(row,arms,traces) in rows.items():
        planned = set(labels[q]["catalogue_hypotheses"])
        if not planned:
            continue
        def titles(ids):
            return {works[row["refs"][doc]["edition"]] for doc in ids}
        layer = "all_started" if planned<=second else "some_started" if planned&second else "none_started"
        form = "variants" if labels[q]["parent"] is not None else "base"
        if form=="base":
            strata[layer].append(diagnostics.inspect(row,arms,traces,works,planned))
        stages = stages_by_form[form]
        missed = planned - titles(arms["C"])
        stages["lost_by_C"] += len(missed)
        new = titles(o["document"] for o in row["route"]["offers"])
        trades = titles(c["entered"] for c in row["route"]["changes"])
        early = missed & new
        for work in missed:
            stages["D2_"+("in_top20" if work in titles(arms["D2"]) else
                   "after_entry" if work in trades else "no_entry" if work in early else "not_offered")] += 1
            stages["D_"+("in_top20" if work in titles(arms["D"]) else
                   "after_entry" if work in titles(row["entered"]) else "not_added")] += 1
        details[q] = dict(tier=layer,form=form,work_count=len(planned),missing=len(missed),
                          offered=len(early),entered=len(trades&missed),
                          lost_after_D2=len((planned & titles(arms["C"])) - titles(arms["D2"])))
    return dict(started_works=len(second),by_tier={k:diagnostics.summarize(v) for k,v in strata.items()},
                exits={k:dict(v) for k,v in stages_by_form.items()},traces=details)


def reading_depth(store,plan,items):
    def fetch(k):
        result = store.get(k)
        valid(key(result)==k,"changed_receipt")
        return result
    books = fetch(plan["source"])["books"]
    valid(books.keys()=={i["edition"] for i in items}, "missing_book")
    second = set()
    for item in items:
        ed = item["edition"]
        book = fetch(books[ed])
        valid(book["edition"]==ed,"wrong_edition")
        if book["summary"]["counts"]["second"]:
            second.add(item["work"])
    return second


def audit(check,store,args):
    from catalog.services.discovery_projection import verify_generation_index
    from matched_shelf import verified
    from readonly import g
    from d2_work import shelf
    watch,budget = limited(store,check)
    plan,batches = trial.open_plan(watch,args.plan)
    expected = trial.attest(plan,args.plan,args.binding,batches)
    index = verify_generation_index(g)
    entries = complete(plan,args.plan,args.binding,batches,args.results,index)
    prior = store.get(plan["locator"])
    valid(key(prior)==plan["locator"] and key(prior["identity"])==plan["identity"],"wrong_locator")
    identity = prior["identity"]
    items,access,live = shelf(watch)
    scope = {i["edition"]:i["revision"] for i in items}
    valid(key(scope)==identity["scope"] and len(scope)==58 and identity["generation"]==str(g.pk), "scope")
    def current():
        live()
        trial.heads(identity)
        valid(verify_generation_index(g)==index,"index_moved")
    current()
    stamp = key([args.plan,args.binding,args.results])
    salt = key([outside.VERSION,stamp])
    allowed = {i["edition"]:i for i in items}
    records,cards,main,omissions,details = {}, {}, [], [], {}
    counts = Counter()
    draws = Counter()
    for n,(qid,(handle,sig,seal)) in enumerate(entries.items(),1):
        watch()
        row = store.get(handle)
        valid(key(row)==sig and row["seal"]==seal and row["query"]==qid, "changed_result")
        arms,traces = stages(row,expected[qid])
        valid(set(arms)==set(traces)==set(ARMS), "missing_arm")
        ids = list(dict.fromkeys([d for top in arms.values() for d in top]+
                   [d for trace in traces.values() for branch in trace for d in branch]))
        refs = verified(g,ids,access,allowed,watch)
        valid(set(ids)==refs.keys() and all(refs[d]==row["refs"][d] for d in ids),"changed_original")
        record = dict(key=qid,seal=stamp,arms=arms,refs=refs)
        cards[qid] = masked(record,stamp)
        panel = desk_packet.attach(record,cards[qid],stamp,scope)
        valid(panel["candidates"],"empty_panel")
        main.append(panel)
        picked, strata, tally = outside.draw(stamp,qid,refs,arms,traces)
        other = outside.ticket(salt,qid,refs,picked,scope)
        valid(not {c["anchor"] for c in panel["candidates"]}&{c["anchor"] for c in other["candidates"]},
              "overlap")
        omissions.append(other)
        details[qid]=dict(strata=strata,counts=tally)
        draws.update(tally)
        counts.update(questions=1,slots=sum(map(len,arms.values())),rebound=len(refs),
                      candidates=len(panel["candidates"]),outside=len(picked),
                      cross_page=sum(len({s[0] for s in c["segments"]})>1 for c in panel["candidates"]))
        records[qid]=row,arms,traces
        if n%4==0:
            current()
            budget.measure(n,"locations")
            print("checked questions",n,flush=True)
    current()
    prompts = batches[0]|batches[1]
    valid(len(main)==len(omissions)==len(cards)==len(prompts)==48
          and cards.keys()==prompts.keys(),"incomplete_review")
    proof = freeze(ROOT/"review.json",dict(stamp=stamp,questions=prompts,cards=cards))
    def packet(name,panels):
        packet = dict(scope=scope,prompts=prompts,items=sorted(panels,key=lambda c:c["assessment"]))
        path = ROOT/name
        digest = freeze(path,packet)
        valid(locked(path,digest)==packet and path.stat().st_size<=6_000_000,"oversize_packet")
        return digest
    original = packet("desk.json",main)
    sample = packet("outside.json",omissions)
    audit = freeze(ROOT/"outside-draw.json",dict(salt=salt,details=details,counts=dict(draws)))
    current()
    print("masked",proof,"desk",original,"outside",sample,"sample",audit,dict(counts),flush=True)
    # No target hypotheses or category labels are accessed until the two masked queues exist.
    labels = locked(ROOT/"hypotheses.json",plan["labels"])
    result = dict(plan=args.plan,binding=args.binding,results=args.results,review=proof,desk=original,
                  outside=sample,sampling=audit,code=sha(Path(__file__)),counts=dict(counts),
                  depth=stratify(records,labels,items,reading_depth(store,plan,items)),
                  **exposures(records,labels,items))
    current()
    print("exposure",freeze(ROOT/"exposure.json",result),result["primary"],result["measures"],flush=True)


if __name__=="__main__":
    from unittest.mock import patch
    cli = ArgumentParser()
    cli.add_argument("plan")
    cli.add_argument("binding")
    cli.add_argument("results",nargs=2)
    args = cli.parse_args()
    with patch.object(session,"Probe",trial.StrictProbe):
        session.safe(lambda:session.protected("scholar-2-review",False,lambda check,store:audit(check,store,args)))
