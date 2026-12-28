"""Freeze a de-duplicated, ungraded pool before opening any bibliographic or heading key."""
from argparse import ArgumentParser
from collections import Counter,defaultdict
from unittest.mock import patch

import d2_four
from d2_paired_queue import card
from d2_outline_questions import (FOLDER,MODEL,SHELF,POLICY,guarded,safe,shelf,desk,volume,valid,locked,
                                  key,freeze)
from d2_outline_matrix import fingerprint

ARMS=tuple(POLICY["arms"])


def rank(row,ids,target):
    def inside(doc):
        r=row["refs"][doc]
        return r["edition"]==target["edition"] and any(
            target["first"]<=s["page_number"]<target["stop"] and s["start"]<s["end"] for s in r["segments"])
    return next((i for i,d in enumerate(ids,1) if inside(d)),None)


def pools(row):
    ids=row["ids"]
    stl=ids["s_sparse"]+ids["s_dense"]+ids["s_contextual"]
    native=ids["original"]+ids["native_dense"]
    changed=ids["patched"]+ids["dense"]
    return {"A":(stl,ids["S_pool"]),"B":(native,ids["native"]),
            "C":(changed,ids["W_pool"]),"D":(changed+row["entered"],ids["D_pool"]),
            "D2":(changed,ids["W_pool"])}


def score(check,store,args):
    from readonly import g
    from catalog.services.discovery_projection import verify_generation_index
    from matched_shelf import verified
    desk.verify_directory(FOLDER)
    data=locked(FOLDER/"seal-v2.json",args.seal)
    frozen=locked(FOLDER/"results.json",args.results)
    lock=locked(FOLDER/"questions.lock.json",data["lock"])
    plan=locked(FOLDER/"plan.json",data["plan"])
    valid(frozen["seal"]==args.seal and data["code"]==plan["code"]==fingerprint(check)
          and lock["plan"]==data["plan"] and data["questions"]==lock["questions"]
          and data["pairs"]==lock["pairs"] and data["index"]==verify_generation_index(g)
          and data["generation"]==str(g.pk) and plan["policy"]==POLICY and
          plan["scope"]==SHELF and plan["model"]==MODEL,"wrong_run")
    qs=locked(FOLDER/"queries.json",lock["questions"])
    items,access,current=shelf(check)
    allowed={it["edition"]:it for it in items}
    stamps={ed:it["revision"] for ed,it in allowed.items()}
    valid(len(items)==58 and qs.keys()==frozen["entries"].keys() and len(qs)==24,"incomplete")
    masked,records=[],{}
    time_by_arm=defaultdict(list)
    for qid,(handle,stamp) in frozen["entries"].items():
        current()
        row=store.get(handle)
        valid(key(row)==stamp and row["query"]==qid and row["seal"]==args.seal and
              row["arms"].keys()==set("ABCD"),"changed_result")
        arms=dict(row["arms"],D2=row["deep"])
        docs=list(dict.fromkeys([doc for ids in arms.values() for doc in ids]+
                  [doc for steps in pools(row).values() for ids in steps for doc in ids]))
        checked=verified(g,docs,access,allowed,check)
        valid(all(checked[k]==row["refs"][k] and checked[k]["revision"]==
                  allowed[checked[k]["edition"]]["rev"] for k in docs),"different_pages")
        with patch.object(d2_four,"ARMS",ARMS):
            masked.append(card(dict(row,arms=arms),qid,args.results,stamps))
        records[qid]=dict(row,arms=arms)
        for name,ms in row["times"].items():
            if name=="repository_us" and type(ms) in (float,int):
                time_by_arm["repository_ms"].append(ms/1000)
            elif type(ms) in (float,int):
                time_by_arm[name].append(ms)
        time_by_arm["embedding"].append(row["embedding_ms"])
    current()
    ids=[p["id"] for m in masked for p in m["candidates"]]
    valid(len(ids)==len(set(ids)) and ids,"duplicated")
    blind=freeze(FOLDER/"review.json",dict(scope=stamps,prompts=qs,
                 items=sorted(masked,key=lambda v:v["assessment"])))
    # Do not open target keys until all raw orderings, current sources and blinded records exist.
    pairs=locked(FOLDER/"pairs.json",lock["pairs"])
    targets=locked(FOLDER/"targets.json",plan["targets"])
    valid(pairs.keys()==qs.keys() and len(targets)==24 and sorted(pairs.values())==list(range(24)),"mapping")
    scores=defaultdict(lambda:defaultdict(Counter))
    origins=set()
    ranks={}
    changes=Counter()
    for qid,j in pairs.items():
        current()
        r=targets[j]
        book,_=volume(allowed[r["edition"]],access,store,check,current)
        headings={h["id"]:h for h in book.headings}
        valid(book.snapshot==r["snapshot"] and book.source["work"]==r["work"] and
              book.source["revision"]==r["revision"] and headings[r["heading"]]["page"]+1==r["first"]
              and headings[r["next_heading"]]["page"]==r["stop"],"heading_changed")
        origins.add(r["work"])
        row=records[qid]
        branches=row["arms"]
        stages=pools(row)
        ranks[qid]={}
        for name,order in branches.items():
            pos=rank(row,order,r)
            first,admitted=(bool(rank(row,ids,r)) for ids in stages[name])
            ranks[qid][name]=pos
            for category in ("all","named" if r["named"] else "implicit",r["metadata"]["提问角度"]):
                total=scores[category][name]
                total.update(n=1,work=int(any(allowed[row["refs"][k]["edition"]]["work"]==r["work"]
                                              for k in order)))
                total.update(raw=int(first),pool=int(admitted),
                             lost_before_pool=int(first and not admitted and not pos),
                             lost_after_pool=int(admitted and not pos),outside_pool=int(bool(pos) and not admitted))
                for n in POLICY["stages"]:
                    total["interval_"+str(n)]+=int(pos is not None and pos<=n)
        changes.update(C_D=int(branches["C"]!=branches["D"]),C_D2=int(branches["C"]!=branches["D2"]))
    current()
    valid(verify_generation_index(g)==data["index"] and fingerprint(check)==data["code"],"drift")
    totals={k:{arm:dict(v) for arm,v in arms.items()} for k,arms in scores.items()}
    ms={k:d2_four.summary(v) for k,v in time_by_arm.items()}
    data=dict(seal=args.seal,results=args.results,review=blind,pool=len(ids),works=len(origins),
              changes=dict(changes),navigation=totals,ranks=ranks,ms=ms,relevance=None,human=0)
    print("navigation",freeze(FOLDER/"navigation.json",data),"masked",blind,
          len(ids),len(origins),dict(changes),totals["all"],ms,flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("seal")
    parser.add_argument("results")
    args=parser.parse_args()
    safe(lambda:guarded("outline-score",lambda check,store:score(check,store,args)))
