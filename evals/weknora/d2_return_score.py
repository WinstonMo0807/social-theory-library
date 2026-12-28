"""Unseal only after all arms, source-only followups, and blinded human packets are immutable."""
from collections import defaultdict, Counter
import math
import sys

from d2_return_context import combined, inputs
from d2_return_matrix import FOLDER, key, locked, valid, POLICY, freeze, safe
from d2_return_sample import shelf,guarded,canonical
from d2_unseen_score import contains
from d2_third import hits


def rank(rows, source, same=False):
    return next((i for i,v in enumerate(rows,1) if contains(v,source,same_page=same)), None)


def measures(rows, target, extra):
    """Compare two six-position reading lists. Do not relabel unjudged documents as incorrect."""
    count = {}
    for field,label in (("primary","p"),("related","r")):
        ref = target[field]
        pos = rank(rows,ref["passage"])
        count.update({label+"1":pos==1,label+"3":bool(pos and pos<=3),label+"20":bool(pos),
            label+"mrr":1/pos if pos else 0,label+"page":bool(rank(rows,ref["passage"],True)),
            label+"whole":bool(rank(rows,ref["line"])),label+"6":bool(pos and pos<=6),
            label+"plus":bool(rank(rows[:3]+extra,ref["passage"]))})
    for k in ("3","6","20","plus"):
        count["both"+k]=count["p"+k] and count["r"+k]
    count["gain"]=count["bothplus"] and not count["both6"]
    count["loss"]=count["both6"] and not count["bothplus"]
    return {k:int(v) if type(v) is bool else v for k,v in count.items()}


def quantiles(rows):
    return [round(sorted(rows)[math.ceil(p*len(rows))-1],2) for p in (.5,.95)]


def score(check,store):
    from catalog.services.academic_reading import authorized_volume
    from readonly import g
    from matched_shelf import verified
    receipt, = sys.argv[1:]
    supplement = locked(FOLDER/"supplement.json",receipt)
    data,http,entries,queries = inputs(check,supplement["online"])
    queue = locked(FOLDER/"review.json",supplement["queue"])
    valid(len(queue)==24 and set(queries)==set(supplement["entries"])=={q["question"] for q in queue}
          and all(q["answerable"] is None and all(c["relevance_grade"] is None for c in q["candidates"])
                  for q in queue),"not_blind")
    plan = locked(FOLDER/"plan.json",data["plan"])
    pairs = locked(FOLDER/"pairs.json",data["pairs"])
    origins = locked(FOLDER/"answers.json",plan["answers"])
    valid(pairs.keys()==origins.keys() and set(pairs.values())==queries.keys(), "wrong_pairs")
    items,statuses,current = shelf(check)
    allowed = {i["edition"]:i for i in items}
    totals = {k:defaultdict(Counter) for k in ("all","no8")}
    trace,usage,times = {},Counter(),defaultdict(list)
    for uid,qid in pairs.items():
        current()
        target = origins[uid]
        ed = target["primary"]["line"]["edition"]
        book = authorized_volume(allowed[ed],statuses,check,raw_only=True)
        raw, = book.verify(target["primary"]["line"])
        book.verify(target["related"]["line"])
        valid(all(book.verify(target[k]["passage"])==[target["term"]] for k in ("primary","related")),
              "changed_term")
        norm = canonical(queries[qid])
        copy = any(norm[i:i+8] in canonical(raw) for i in range(len(norm)-7))
        row,live = combined(store,qid,http,entries)
        k,stamp = supplement["entries"][qid]
        revisit = store.get(k)
        valid(key(revisit)==stamp and revisit["query"]==qid and
              revisit["seal"]==supplement["seal"],"changed_context")
        ids = set().union(*row["arms"].values())
        valid(verified(g,sorted(ids),statuses,allowed,check)=={i:row["refs"][i] for i in ids},"stale")
        for name,ms in row["times"].items():
            if type(ms) in (int,float):
                times[name].append(ms)
        times["http"].append(live["http"])
        times["scan"].append(revisit["scan"])
        times["expand"].extend(revisit["expand"].values())
        usage.update(questions=1, copy8=int(copy), tokens=row["tokens"], D_changed=int(row["arms"]["C"]!=row["arms"]["D"]),
                     D2_changed=int(row["arms"]["C"]!=row["arms"]["D2"]),pages=revisit["pages"],
                     sentences=revisit["matches"],candidates=len(ids))
        stats = {}
        early = [hits(row,target[k]) for k in ("primary","related")]
        for arm,order in row["arms"].items():
            rows = [row["refs"][d] for d in order]
            extra = []
            for r in revisit["extra"][arm]:
                line = r["line"]
                extra.append(dict(edition=line["edition"],revision=line["rev"],asset=line["asset"],
                                  segments=line["segments"]))
                if line["edition"]==ed:
                    book.verify(line)
            valid(len(extra)<=3,"excess_context")
            m = measures(rows,target,extra)
            for label,stage in zip(("p","r"),early,strict=True):
                if arm in stage:
                    m[label+"raw"]=int(stage[arm]["raw"])
                    m[label+"pool"]=int(stage[arm]["pool"])
            stats[arm]=m
            totals["all"][arm].update(m)
            if not copy:
                totals["no8"][arm].update(m)
        trace[qid]=dict(copy=copy,arms=stats)
    current()
    outcome = dict(input=receipt,trace=trace,usage=dict(usage),metrics=totals,judgments=None,
                   timing={k:quantiles(v) for k,v in times.items()})
    print("receipt",freeze(FOLDER/"scores.json",outcome),dict(usage),flush=True)
    for control, arms in totals.items():
        cols = "p1 p3 p20 r3 r20 both6 bothplus gain loss".split()
        print(control," ".join(cols))
        for arm,v in arms.items():
            print(arm,*[v[k] for k in cols])


if __name__=="__main__":
    safe(lambda:guarded("return-score",score))
