"""Where could the deep drafts possibly help? Use the existing rankings, never rerun or tune."""
from collections import Counter
from pathlib import Path

from scholar.desk_packet import ROOT, cli, freeze, guarded, limited, load, locked, safe, sha, valid


def measure(check,store,args):
    watch,budget = limited(store,check)
    plan,review,_,books,_,_,records,current = load(watch,store,args)
    packet = locked(ROOT/"desk.json",args.desk)
    valid(packet["prompts"]==review["questions"],"different_review")
    hypotheses = locked(ROOT/"hypotheses.json",plan["labels"])
    offered = set()
    shallow = set()
    groups = {"base":Counter(),"variants":Counter()}
    rows = []
    for i,(qid,row,arms,pools) in enumerate(records(),1):
        def works(ids):
            return {books[row["refs"][d]["edition"]]["work"] for d in ids}
        offers = works([r["document"] for r in row["route"]["offers"]])
        proposed = works(row["entered"])
        offered.update(offers)
        shallow.update(proposed)
        h = hypotheses[qid]
        wanted = set(h["catalogue_hypotheses"])
        if wanted:
            name = "base" if h["parent"] is None else "variants"
            baseline = works(arms["C"])
            missing = wanted-baseline
            rows.append((name,wanted,missing))
            d = groups[name]
            d.update(prompts=1, targets=len(wanted), missing=len(missing),
                     deep_offered_target=len(offers & wanted), deep_offered_missing=len(offers & missing),
                     deep_added_missing=len(works(set(pools["D2"][1])-set(pools["C"][1])) & missing),
                     deep_recovered=len(works(arms["D2"]) & missing),
                     shallow_added_missing=len(proposed & missing),
                     shallow_recovered=len(works(arms["D"]) & missing),
                     deep_lost=len((baseline & wanted)-works(arms["D2"])),
                     shallow_lost=len((baseline & wanted)-works(arms["D"])))
        if i%4==0:
            budget.measure(i,"scope")
    current()
    for name,wanted,missing in rows:
        groups[name].update(targets_in_observed_deep_works=len(wanted & offered),
                            missing_in_observed_deep_works=len(missing & offered))
    valid(groups["base"]["prompts"]==38 and groups["variants"]["prompts"]==8,"missing_rows")
    report = dict(review=args.review,desk=args.desk,code=sha(Path(__file__)),groups=dict(groups),
                  distinct_deep_works_offered=len(offered),distinct_shallow_works_entered=len(shallow),
                  academic_scores=None)
    print("scope audit",freeze(ROOT/("scope-"+report["code"]+".json"),report))
    print(report["distinct_deep_works_offered"],report["distinct_shallow_works_entered"],dict(groups))


if __name__=="__main__":
    args = cli(desk=True)
    safe(lambda:guarded("scholar-scope",lambda check,store:measure(check,store,args)))
