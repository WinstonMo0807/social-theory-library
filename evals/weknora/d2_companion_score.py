"""Post-hoc coverage diagnostic. Never flatten the primary and on-demand lists into one metric."""
from collections import Counter
from d2_companion import ROOT, KINDS, LIMIT, CATALOGUE, RESULTS, fingerprint, load_routes
from d2_route_questions import guarded, safe, locked, key, desk, freeze, valid
from d2_route_losses import METRICS
from d2_route_score import position

PLAN="fffb0662894ed1dabe1206f457c8805ffa2a5a597c358420bb5ffcf753acd2f4"
RUNS=dict(chapter="d3286a54554b0df65a7c2e5c8ba8949b043906ae751a2637868b9c57945bf4f8",
          excerpt="9ce906e1ddc3307c5fbb2359597ace6240f5702911b3a0c2de17b56e120e80cf")


def score(check,store):
    from catalog.services.retrieval.route_search import ReadingGuide,Offer
    from catalog.services.retrieval.parallel_reading import additional
    path=ROOT/"companion-1"
    desk.verify_directory(ROOT)
    desk.verify_directory(path)
    plan=locked(path/"plan.json",PLAN)
    valid(plan["code"]==fingerprint() and plan["primary"]==RESULTS and
          plan["limit"]==LIMIT and plan["source"]==CATALOGUE and set(RUNS)==set(KINDS),"inputs")
    both={k:locked(path/(k+".json"),RUNS[k]) for k in KINDS}
    parts,identity,_,_,current=load_routes(check,store,CATALOGUE)
    guide=ReadingGuide(parts,identity["scope"],identity["generation"],check)
    figures={}
    for k,panel in both.items():
        current()
        source=ROOT/k
        desk.verify_directory(source)
        metrics=locked(source/"metrics.json",METRICS[k])
        raw=locked(source/"results.json",RESULTS[k])
        valid(panel["plan"]==PLAN and panel["primary"]==metrics["results"]==RESULTS[k] and
              raw["seal"]==metrics["seal"] and raw["entries"].keys()==panel["entries"].keys() and
              len(raw["entries"])==24,"scope")
        data=locked(source/"seal.json",metrics["seal"])
        protocol=locked(ROOT/"plan.json",data["plan"])
        pairs=locked(source/"pairs.json",locked(source/"lock.json",data["lock"])["pairs"])
        targets=locked(source/"targets.json",protocol["targets"][k])
        tally=Counter()
        for qid,(handle,sig) in raw["entries"].items():
            check()
            row=store.get(handle)
            slot,stamp=panel["entries"][qid]
            extra=store.get(slot)
            first=row["arms"]["C"]
            valid(key(row)==sig and row["query"]==extra["question"]==qid and
                  slot==key(["follow",PLAN,k,qid,sig]) and key(extra)==stamp and
                  extra["primary"]==key(first) and extra["plan"]==PLAN,"modified")
            original=[row["refs"][doc] for doc in first]
            before=[Offer(**v) for v in row["route"]["offers"]]
            shown=tuple(Offer(**v) for v in extra["links"])
            valid(shown==additional(guide,before,original) and len(shown)<=LIMIT, "not_reproducible")
            target=targets[pairs[qid][0]]
            rank=position(row,first,target)
            valid((rank or 21)==metrics["ranks"][qid]["C"],"different_primary")
            proofs=[guide.positions[v.excerpt]["proof"] for v in shown]
            refs={p["id"]:dict(p,revision=p["rev"]) for p in proofs}
            direct=position({"refs":refs},list(refs),target)
            window=position({"refs":guide.documents},[v.document for v in shown],target)
            tally.update(checked=1,primary=int(bool(rank)),requested=int(bool(shown)),lines=len(shown),
                         skipped=len(before)-len(shown),extra_exact=int(bool(direct) and not rank),
                         extra_window=int(bool(window) and not rank),
                         gained_at_three=int(bool(direct and direct<=3) and not rank),
                         already_answered=int(bool(rank and direct)),
                         previous_loss_preserved=int(bool(rank) and metrics["ranks"][qid]["D3"]>20))
        current()
        figures[k]=dict(tally)
        print(k,figures[k],flush=True)
    print("score",freeze(path/"review-measures.json",dict(plan=PLAN,inputs=RUNS,totals=figures,
          human=None,opened=True,standard_live=False)))


if __name__=="__main__":
    safe(lambda:guarded("companion-positions",score))
