"""Open answer coordinates only after all six result lists and the anonymous pool are sealed."""
from collections import Counter,defaultdict
import sys
from unittest.mock import patch

import d2_four
from d2_title_matrix import FOLDER,locked,valid,key,freeze,fingerprint,safe
from d2_title_sample import guarded,signature,shelf
from d2_third import hits
from d2_paired_queue import card
from d2_unseen_score import contains
from d2_terms_score import measure


def score(check,store):
    from readonly import g
    from matched_shelf import verified
    from research_tasks import documents
    from catalog.services.academic_reading import authorized_volume
    pin=sys.argv[1]
    online=locked(FOLDER/"live.json",pin)
    seal=online["seal"]
    data=locked(FOLDER/"seal-v2.json",seal)
    report=locked(FOLDER/"results.json",online["results"])
    valid(report["seal"]==seal and data["code"]==fingerprint(check),"seal")
    queries=locked(FOLDER/"queries.json",data["questions"])
    valid(set(queries)==set(report["entries"])==set(online["entries"]) and len(queries)==24,"incomplete")
    items,statuses,current=shelf(check)
    allowed={v["edition"]:v for v in items}
    revisions={e:i["revision"] for e,i in allowed.items()}
    coverage={r["edition"]:r for r in locked(FOLDER/"coverage.json",data["coverage"])}
    def get(qid):
        def read(pair):
            handle,stamp=pair
            row=store.get(handle)
            valid(key(row)==stamp and row["seal"]==seal,"record")
            return row
        r=read(report["entries"][qid])
        live=read(online["entries"][qid])
        valid(r["query"]==qid==live["qid"] and set(live["order"])==live["refs"].keys(),"question")
        for k,ref in live["refs"].items():
            valid(r["refs"].setdefault(k,ref)==ref,"citation")
        r["times"].update(http=live["http"],http_validated=live["elapsed"])
        r["arms"].update(D2=r["deep"],HTTP=live["order"])
        return r
    queue=[]
    observations=defaultdict(list)
    trial=Counter()
    for qid in queries:
        current()
        row=get(qid)
        ids={d for seq in row["arms"].values() for d in seq}
        valid(verified(g,sorted(ids),statuses,allowed,check)=={k:row["refs"][k] for k in ids},"missing_reference")
        with patch.object(d2_four,"ARMS",("A","B","C","D","D2","HTTP")):
            queue.append(card(row,qid,pin,revisions))
        trial["candidates"]+=len(ids)
        trial["tokens"]+=row["tokens"]
        trial["D_changed"]+=row["arms"]["C"]!=row["arms"]["D"]
        trial["D2_changed"]+=row["arms"]["C"]!=row["arms"]["D2"]
        trial["HTTP_short"]+=len(row["arms"]["HTTP"])<20
        for name,ms in row["times"].items():
            if type(ms) in (int,float):
                observations[name].append(ms)
    review=freeze(FOLDER/"review.json",sorted(queue,key=lambda x:x["assessment"]))
    plan=locked(FOLDER/"plan.json",data["plan"])
    valid(plan["code"]==signature(),"sample")
    origins=locked(FOLDER/"origins.json",plan["answers"])
    pairs=locked(FOLDER/"pairs.json",data["pairs"])
    modes=("plain","title")
    valid(len(origins)==12 and origins.keys()==pairs.keys() and
          {p[m] for p in pairs.values() for m in modes}==set(queries),"pairs")
    details={}
    totals=defaultdict(lambda:defaultdict(Counter))
    for uid,origin in origins.items():
        current()
        pair=pairs[uid]
        item=allowed[origin["line"]["edition"]]
        book=authorized_volume(item,statuses,check,raw_only=True)
        line,=book.verify(origin["line"])
        fragment,=book.verify(origin["passage"])
        q=queries[pair["plain"]]
        valid(queries[pair["title"]]==f"相关书目线索《{item['title'].strip()}》。{q}" and
              fragment in line and len(fragment)==12,"source")
        trial["deep_source_with_any_unit"]+=coverage[item["edition"]]["units"]>0
        docs=documents(g,item).filter(vector_ready=True,text__contains=fragment).values_list("pk",flat=True)
        visible=verified(g,list(map(str,docs)),statuses,allowed,check)
        for part in ("line","passage"):
            trial["index_"+part]+=any(contains(v,origin[part]) for v in visible.values())
        for mode in modes:
            qid=pair[mode]
            r=get(qid)
            values=hits(r,origin)
            for extra in ("D2","HTTP"):
                values[extra]=measure(r["refs"],r["arms"][extra],origin)
            for arm,state in values.items():
                order=r["arms"][arm]
                state["work"]=any(allowed[r["refs"][d]["edition"]]["work"]==item["work"] for d in order)
                state["edition"]=any(r["refs"][d]["edition"]==item["edition"] for d in order)
                rank=next((i for i,d in enumerate(order,1) if contains(r["refs"][d],origin["passage"])),None)
                state["rr20"]=1/rank if rank else 0
                totals[mode][arm].update(state)
            details[qid]=values
        for arm in totals["plain"]:
            old,new=[details[pair[m]][arm]["top20"] for m in modes]
            totals["delta"][arm].update(gain=int(new and not old),loss=int(old and not new))
    current()
    timings={k:d2_four.summary(v) for k,v in observations.items()}
    stamp=freeze(FOLDER/"scores.json",dict(live=pin,review=review,totals=totals,details=details,
                 stats=trial,latency=timings,human=False))
    print("score",stamp,"review",review,dict(trial),flush=True)
    for mode in modes:
        print(mode,{arm:[v[k] for k in ("work","edition","top20","whole","top3","first")]
                    for arm,v in totals[mode].items()},flush=True)


if __name__=="__main__":
    safe(lambda:guarded("title-score",score))
