"""Post-seal bibliographic checks. Never label a passage using an expected title."""
from collections import defaultdict, Counter
from pathlib import Path


from d2_four import summary
from d2_scholar_review import ARMS
from scholar.desk_packet import ROOT, cli, freeze, guarded, limited, load, locked, safe, sha, valid


def inspect(row, arms, stages, works, hypotheses):
    """Account for each *work*, including admission and rank losses in multi-work questions."""
    wanted = set(hypotheses)
    valid(wanted and wanted<=set(works.values()) and set(arms)==set(stages)==set(ARMS), "different_scope")
    def titles(seq):
        return [works[row["refs"][d]["edition"]] for d in seq]
    result = {}
    for name,top in arms.items():
        raw, short = stages[name]
        found, pool = set(titles(raw)), set(titles(short))
        final = titles(top)
        valid(len(final)<=20 and len(top)==len(set(top)), "wrong_rank")
        ranks = [final.index(w)+1 if w in final else 21 for w in wanted]
        losses = Counter()
        for work in wanted:
            if work in final:
                losses["found"] += 1
                if work not in pool:
                    losses["outside_pool"] += 1
            elif work in pool:
                losses["after_shortlist"] += 1
            elif work in found:
                losses["before_shortlist"] += 1
            else:
                losses["absent"] += 1
        result[name] = dict(first=min(ranks), all=max(ranks), losses=dict(losses),
                            raw_all=wanted<=found, short_all=wanted<=pool)
    return result


def summarize(rows):
    out = {}
    for arm in ARMS:
        outcomes = [r[arm] for r in rows]
        losses = Counter()
        for result in outcomes:
            losses.update(result["losses"])
        out[arm] = dict(n=len(rows), first3=sum(v["first"]<=3 for v in outcomes),
                        any20=sum(v["first"]<=20 for v in outcomes),
                        all20=sum(v["all"]<=20 for v in outcomes),
                        raw=sum(v["raw_all"] for v in outcomes), pool=sum(v["short_all"] for v in outcomes),
                        work_counts=dict(losses))
    return out


def paired(before, after):
    pairs = list(zip(before,after,strict=True))
    def compare(a,b):
        return "retained" if a and b else "lost" if a else "gained" if b else "neither"
    return dict(Counter(compare(a["all"]<=20,b["all"]<=20) for a,b in pairs))


def run(check,store,args):
    watch, budget = limited(store,check)
    plan,review,_,items,_,_,records,current = load(watch,store,args)
    # The queue must already have been masked and rebound before any catalogue hypothesis is read.
    packet = locked(ROOT/"desk.json",args.desk)
    valid(packet["prompts"]==review["questions"] and
          {r["question"] for r in packet["items"]}==review["cards"].keys(), "different_packet")
    labels = locked(ROOT/"hypotheses.json",plan["labels"])
    valid(labels.keys()==review["questions"].keys(), "different_questions")
    works = {e:i["work"] for e,i in items.items()}
    measures = Counter()
    costs = defaultdict(list)
    observed = {}
    for q,row,arms,stages in records():
        target = labels[q]
        valid((target["category"]=="缺证核查")== (not target["catalogue_hypotheses"]), "control")
        if target["catalogue_hypotheses"]:
            observed[q] = inspect(row,arms,stages,works,target["catalogue_hypotheses"])
        else:
            measures["no_hypothesis"] += 1
        extra = row["route"]
        offers = {p["document"] for p in extra["offers"]}
        entered = set(extra["pool"])-set(stages["C"][1])
        novel = set(arms["D2"])-set(arms["C"])
        measures.update(queries=1, query_tokens=row["tokens"], warnings=sum(bool(v) for v in row["warnings"].values()),
                        shallow_changed=int(arms["C"]!=arms["D"]), shallow_entered=len(row["entered"]),
                        shallow_reranks=int(row["times"]["D"] is not None), deep_offered=int(bool(offers)),
                        deep_proposals=len(offers), deep_entered=len(entered), deep_reranks=extra["calls"],
                        deep_changed=int(arms["C"]!=arms["D2"]), deep_new20=len(novel),
                        deep_entered20=len(entered & set(arms["D2"])),
                        deep_outside_raw20=len(novel-set(stages["C"][0])))
        costs["embedding_ms"].append(row["embedding_ms"])
        for k in ("discovery_ms","go_ms","S","W","D","graph_with_proofs"):
            if row["times"][k] is not None:
                costs[k].append(row["times"][k])
        costs["supplement_ms"].append(extra["wall_ms"])
        if extra["calls"]:
            costs["extra_rerank_path_ms"].append(extra["rerank_path_ms"])
        if measures["queries"]%4==0:
            budget.measure(0,"diagnostics")
    current()
    base = [q for q in observed if labels[q]["parent"] is None]
    pairs = [q for q in observed if labels[q]["parent"] is not None]
    valid(len(base)==38 and len(pairs)==8 and all(labels[q]["parent"] in base for q in pairs)
          and measures["queries"]==48 and measures["no_hypothesis"]==2, "missing_items")
    rows = [observed[q] for q in base]
    report = dict(review=args.review, desk=args.desk, code=sha(Path(__file__)), timings={
        k:summary(v) for k,v in costs.items()}, measured=dict(measures), academic_scores=None,
        primary=summarize(rows), variants=summarize([observed[q] for q in pairs]),
        versus={a+"_to_"+b:paired([r[a] for r in rows],[r[b] for r in rows])
                for a,b in (("A","B"),("A","C"),("B","C"),("C","D"),("C","D2"))},
        rephrased={a:paired([observed[labels[q]["parent"]][a] for q in pairs],
                            [observed[q][a] for q in pairs]) for a in ARMS},
        by_kind={kind:summarize([observed[q] for q in base if labels[q]["category"]==kind])
                 for kind in sorted({labels[q]["category"] for q in base})},
        meaning="Catalogue hypotheses only. No passage, position, author or relevance gold.")
    print("diagnosis",freeze(ROOT/("diagnosis-"+report["code"]+".json"),report),flush=True)
    for k in ("primary","variants","versus","rephrased","measured","timings"):
        print(k,report[k])


if __name__=="__main__":
    args = cli(desk=True)
    safe(lambda:guarded("scholar-diagnostics",lambda check,store:run(check,store,args)))
