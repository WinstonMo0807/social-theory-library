"""Blind candidate packets precede opening the known-location key. No human grades inferred."""
from collections import Counter, defaultdict
import sys
from unittest.mock import patch

import d2_four
from d2_paired_queue import card
from d2_terms_matrix import FOLDER, LOCK, pin, locked, valid, key, freeze, safe
from d2_terms_sample import canonical, fingerprint, guarded, shelf
from d2_third import hits
from d2_unseen_score import contains


def measure(refs, ids, origin):
    def has(seq, ref="passage", same=False):
        return any(contains(refs[d],origin[ref],same_page=same) for d in seq)
    return dict(first=has(ids[:1]),top3=has(ids[:3]),top20=has(ids),page=has(ids,same=True),
                whole=has(ids,"line"))


def score(check,store):
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.retrieval.term_navigation import supplement
    from readonly import g
    from research_tasks import documents
    from matched_shelf import verified
    seal,results=sys.argv[1:]
    data=locked(FOLDER/"seal-v2.json",seal)
    valid(data["lock"]==LOCK and data["code"]==pin(check),"study code")
    lock=locked(FOLDER/"questions.lock.json",LOCK)
    valid(all(data[k]==lock[k] for k in ("questions","pairs","plan")),"wrong questions")
    queries=locked(FOLDER/"queries.json",data["questions"])
    report=locked(FOLDER/"results.json",results)
    entries=report["entries"]
    valid(len(entries)==24 and entries.keys()==queries.keys() and report["seal"]==seal,"incomplete")
    items,statuses,current=shelf(check)
    allowed={v["edition"]:v for v in items}
    stamps={k:v["revision"] for k,v in allowed.items()}
    stats=Counter()
    timings=defaultdict(list)
    queue=[]
    def get(qid):
        handle,sig=entries[qid]
        r=store.get(handle)
        valid(key(r)==sig and r["seal"]==seal and r["query"]==qid,"changed")
        return r
    for qid in entries:
        current()
        r=get(qid)
        e=r["extra"]
        expected=supplement(r["arms"]["C"],e["direct"])
        valid(all(e[k]==v for k,v in expected.items()) and set(e["direct"])==set(e["proofs"]),"changed supplement")
        arms=dict(r["arms"],E=e["ordered"])
        docs=set(d for seq in arms.values() for d in seq)
        valid(verified(g,docs,statuses,allowed,check)=={d:r["refs"][d] for d in docs},"changed source")
        with patch.object(d2_four,"ARMS",tuple("ABCDE")):
            queue.append(card(dict(r,arms=arms),qid,results,stamps))
        stats.update(verified=len(docs),direct=len(e["direct"]),added=len(e["added"]),
            displaced=len(e["displaced"]),unmapped=e["missing"],embedding_tokens=r["tokens"],
            warnings=sum(map(len,r["warnings"].values())))
        for name,ms in dict(r["times"],extra=e["ms"],embedding=r["embedding_ms"]).items():
            if type(ms) in (float,int):
                timings[name].append(ms)
    queue.sort(key=lambda c:c["assessment"])
    review=freeze(FOLDER/"review.json",queue)
    plan=locked(FOLDER/"plan.json",data["plan"])
    valid(plan["program"]==fingerprint(),"changed plan")
    origins=locked(FOLDER/"origins.json",plan["answers"])
    pairs=locked(FOLDER/"pairs.json",data["pairs"])
    modes=("implicit","explicit")
    valid(set(pairs)==set(origins) and len({v["line"]["work"] for v in origins.values()})==12 and
          {p[m] for p in pairs.values() for m in modes}==set(queries),"wrong pairs")
    counts=defaultdict(lambda:defaultdict(Counter))
    details={}
    for uid,origin in origins.items():
        current()
        pair=pairs[uid]
        item=allowed[origin["line"]["edition"]]
        book=authorized_volume(item,statuses,check,raw_only=True)
        line,=book.verify(origin["line"])
        phrase,=book.verify(origin["passage"])
        word,=book.verify(origin["term"])
        q=queries[pair["implicit"]]
        valid(queries[pair["explicit"]]==f"关于“{word}”，{q}" and word in phrase and phrase in line
              and store.get(pair["handle"])["response"]["question"].strip()==q,"pair drift")
        docs=documents(g,item).filter(vector_ready=True,text__contains=phrase).values_list("pk",flat=True)
        refs=verified(g,list(map(str,docs)),statuses,allowed,check)
        for label in ("passage","line"):
            stats["indexed_"+label]+=any(contains(v,origin[label]) for v in refs.values())
        simple=canonical(q)
        flags=dict(retained=word in q,placeholder="隐去" in q or "〔" in q,
                   overlap=any(simple[i:i+8] in canonical(line) for i in range(len(simple)-7)))
        stats.update(flags)
        stats["clean"]+=not any(flags.values())
        facts={}
        for m in modes:
            r=get(pair[m])
            extra=r["extra"]
            results_by_arm=hits(r,origin)
            results_by_arm["E"]=measure(r["refs"],extra["ordered"],origin)
            results_by_arm["direct"]=measure(r["refs"],extra["direct"],origin)
            facts[m]=results_by_arm
            for arm,row in results_by_arm.items():
                counts[m][arm].update(row)
                if not any(flags.values()):
                    counts["clean_"+m][arm].update(row)
            old,new=(results_by_arm[k]["top20"] for k in ("C","E"))
            stats[m+"_gained"]+=new and not old
            stats[m+"_lost"]+=old and not new
            stats[m+"_leads"]+=bool(extra["direct"])
        details[uid]=dict(flags=flags,facts=facts)
    current()
    valid(data["code"]==pin(check),"drift")
    timing={k:d2_four.summary(v) for k,v in timings.items()}
    receipt=freeze(FOLDER/"scores.json",dict(seal=seal,results=results,review=review,counts=counts,
                   details=details,timing=timing,stats=stats,human_grades=None))
    print("score",receipt,dict(stats),timing)
    for mode,table in counts.items():
        print(mode,{k:[v.get(t) for t in ("raw","pool","first","top3","top20","whole","page")]
                    for k,v in table.items()})


if __name__=="__main__":
    safe(lambda:guarded("term-score",score))
