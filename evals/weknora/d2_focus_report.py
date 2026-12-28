"""Supplement only after opening the second study. All grades remain unset."""
from collections import Counter,defaultdict
from d2_focus import pin, ROOT
from d2_prefix import safe
from d2_unseen import BASE, valid, TrialGuard, key, sha, protection, freeze, shelf, canonical
from d2_four import summary
from d2_unseen_score import contains
import argparse
import json


def position(ids, refs, passage):
    valid(len(set(ids))==len(ids)<=100,"not raw unique shortlist")
    return next((n for n,i in enumerate(ids,1) if contains(refs[i],passage)),None)


def report(args,check):
    def locked(name,digest):
        path=ROOT/(name+".json")
        valid(not path.is_symlink() and sha(path)==digest,"file")
        return json.loads(path.read_bytes())
    scores=locked("scores",args.scores)
    seal=locked("seal",scores["seal"])
    valid(seal["code"]==pin(check),"drift")
    results=locked("results",scores["results"])
    pairs=locked("pairs",seal["pairs"])
    questions=locked("queries",seal["questions"])
    origins=locked("origins",locked("plan",seal["plan"])["answers"])
    branch=locked("branch",args.branch)
    valid(branch["seal"]==results["seal"]==scores["seal"] and len(pairs)==12,"sealed")
    items,access,current=shelf(check)
    from readonly import g
    from theory_jobs import Archive
    from matched_shelf import verified
    allowed={i["edition"]:i for i in items}
    times=defaultdict(list)
    totals={}
    with Archive(BASE/"artifacts") as store:
        for mode in ("quote","question"):
            counts=defaultdict(Counter)
            for uid,pair in pairs.items():
                current()
                qid=pair[mode]
                def load(src):
                    handle,digest=src["entries"][qid]
                    row=store.get(handle)
                    valid(key(row)==digest and row["query"]==qid and row["seal"]==scores["seal"],"drift")
                    return row
                row,raw=load(results),load(branch)
                ids=row["ids"]
                sources={"original":"original","previous":"patched","patched":"focused"}
                for k,source in sources.items():
                    valid(raw[source]==ids[k],"substitution")
                    times[source].append(raw[source+"_us"]/1000)
                union=set(i for k in ("original","previous","patched","dense","s_sparse","s_dense") for i in ids[k])
                valid(verified(g,union,access,allowed,check)=={i:row["refs"][i] for i in union},"stale")
                for name in ("original","previous","patched","dense","s_sparse","s_dense"):
                    rank=position(ids[name],row["refs"],origins[uid]["passage"])
                    counts[name].update(dict(first=rank==1,top3=rank is not None and rank<=3,any=rank is not None))
                fact=scores["details"][uid][mode]
                c,d=fact["C"],fact["D"]
                counts["D_vs_C"].update(dict(gain=d["top20"] and not c["top20"],
                        loss=c["top20"] and not d["top20"],
                        entrant=d["top20"] and not c["raw"],
                        restored=d["top20"] and c["raw"] and not c["pool"]))
                if mode=="question" and questions[pair["quote"]] not in canonical(questions[qid]):
                    counts["without_literal"].update({a:fact[a]["top20"] for a in "ABCD"})
                for k in ("B","C","D"):
                    a,b=fact["A"]["top20"],fact[k]["top20"]
                    counts["A_vs_"+k]["both" if a and b else "A" if a else k if b else "neither"]+=1
            totals[mode]=counts
            print(mode,{k:dict(v) for k,v in counts.items()})
    current()
    ms={k:summary(v) for k,v in times.items()}
    print(ms,freeze(ROOT/"branches.json",dict(scores=args.scores,branch=args.branch,counts=totals,ms=ms)))


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument("scores")
    cli.add_argument("branch")
    args=cli.parse_args()
    with TrialGuard(ROOT,"focus-report") as m:
        report(args,lambda:protection(m.check))


if __name__=="__main__":
    safe(main)
