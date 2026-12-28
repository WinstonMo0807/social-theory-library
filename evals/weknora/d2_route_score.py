"""Mask the six arms, rebind references, then examine chapter and passage controls separately."""
from argparse import ArgumentParser
from collections import Counter,defaultdict
from unittest.mock import patch

import d2_four
from d2_paired_queue import card
from d2_outline_score import rank, pools
from d2_route_questions import (ROOT,KINDS,PROTOCOL,MODEL,SHELF,desk,locked,freeze,key,guarded,
                                safe,valid,volume,load_routes)
from d2_route_matrix import pin


def position(row, ids, target):
    if "source" not in target:
        return rank(row,ids,target)
    ref=target["source"]
    for i,k in enumerate(ids,1):
        loc=row["refs"][k]
        if loc["edition"]==ref["edition"] and loc["revision"]==ref["rev"] and all(
                any(s["page_number"]==t["page_number"] and s["start"]<=t["start"]<t["end"]<=s["end"]
                    for s in loc["segments"]) for t in ref["segments"]):
            return i
    return None


def score(check,store,args):
    from readonly import g
    from matched_shelf import verified
    folder=ROOT/args.kind
    desk.verify_directory(ROOT)
    desk.verify_directory(folder)
    data=locked(folder/"seal.json",args.seal)
    complete=locked(folder/"results.json",args.results)
    lock=locked(folder/"lock.json",data["lock"])
    qs=locked(folder/"queries.json",lock["queries"])
    plan=locked(ROOT/"plan.json",lock["plan"])
    _,identity,items,access,current=load_routes(check,store,plan["catalogue"])
    valid(plan["catalogue"]==data["catalogue"] and data["code"]==plan["code"]==pin(check)
          and args.kind==data["kind"] and complete["seal"]==args.seal and lock["plan"]==data["plan"]
          and data["questions"]==lock["queries"] and qs.keys()==complete["entries"].keys() and len(qs)==24
          and data["index"]==identity["index"] and data["generation"]==str(g.pk)
          and plan["scope"]==SHELF and plan["model"]==MODEL and plan["protocol"]==PROTOCOL,"drift")
    books={i["edition"]:i for i in items}
    entries={}
    cards=[]
    stats=Counter()
    elapsed=defaultdict(list)
    for qid,(handle,stamp) in complete["entries"].items():
        current()
        row=store.get(handle)
        valid(key(row)==stamp and row["query"]==qid and row["seal"]==args.seal,"changed")
        extra=row["route"]
        stages=pools(row)
        stages["D3"]=(stages["C"][0]+[r["entered"] for r in extra["changes"]], extra["pool"])
        arms=dict(row["arms"],D2=row["deep"],D3=extra["top"])
        valid(arms.keys()==set(PROTOCOL["arms"]) and len(extra["pool"])<=32 and len(extra["changes"])<=8
              and (extra["calls"]==1 if extra["changes"] else arms["C"]==arms["D3"] and not extra["calls"]),
              "incorrect_budget")
        docs=list(dict.fromkeys([doc for ids in arms.values() for doc in ids]+
                               [doc for pair in stages.values() for ids in pair for doc in ids]))
        current_refs=verified(g,docs,access,books,check)
        valid(all(current_refs[k]==row["refs"][k] for k in docs),"different_source")
        with patch.object(d2_four,"ARMS",tuple(PROTOCOL["arms"])):
            cards.append(card(dict(row,arms=arms),qid,args.results,identity["scope"]))
        entries[qid]=(row,arms,stages)
        stats.update(offers=len(extra["offers"]),offered=int(bool(extra["offers"])),
                     linked=sum(bool(o["link"]) for o in extra["offers"]),
                     traded=extra["calls"],changed=int(arms["C"]!=arms["D3"]),
                     changed_old=int(arms["C"]!=arms["D2"]),
                     entered=len(extra["changes"]),new=sum(r["new"] for r in extra["changes"]),
                     from_outside=sum(r["entered"] not in stages["C"][0] for r in extra["changes"]),
                     top_new=len(set(arms["D3"])-set(arms["C"])),
                     top_outside=sum(k not in stages["C"][0] for k in arms["D3"]))
        elapsed["wall"].append(extra["wall_ms"])
        elapsed["lookup"].append(extra["wall_ms"]-(extra["rerank_path_ms"] or 0))
        if extra["calls"]:
            elapsed["rerank"].append(extra["rerank_path_ms"])
    current()
    ids=[c["id"] for v in cards for c in v["candidates"]]
    valid(ids and len(set(ids))==len(ids),"duplicate")
    blind=freeze(folder/"review.json",dict(scope=identity["scope"],prompts=qs,
                 items=sorted(cards,key=lambda v:v["assessment"])))
    # The retrieval runner never reads either of these keys.
    pairs=locked(folder/"pairs.json",lock["pairs"])
    targets=locked(folder/"targets.json",plan["targets"][args.kind])
    valid(pairs.keys()==qs.keys() and len(targets)==12 and
          sorted(pairs.values())==[[i,h] for i in range(12) for h in (False,True)],"broken_pair")
    counts=defaultdict(lambda:defaultdict(Counter))
    personal=defaultdict(dict)
    positions={}
    for qid,(i,named) in pairs.items():
        current()
        target=targets[i]
        ed=target["edition"]
        book,_=volume(books[ed],access,store,check,current)
        valid(book.snapshot==target["snapshot"] and book.source["revision"]==target["revision"]
              and book.source["work"]==target["work"],"wrong_book")
        if args.kind=="chapter":
            hdr={h["id"]:h for h in book.headings}
            valid(hdr[target["heading"]]["page"]+1==target["first"] and
                  hdr[target["next_heading"]]["page"]==target["stop"],"chapter")
        else:
            book.verify(target["source"])
        row,arms,stages=entries[qid]
        pos=positions[qid]={}
        personal[i][named]=(qid,pos)
        for arm,order in arms.items():
            p=position(row,order,target)
            pos[arm]=p or 21
            raw,admitted=(bool(position(row,ids,target)) for ids in stages[arm])
            for group in ("all", "named" if named else "bare"):
                c=counts[group][arm]
                c.update(n=1,work=int(any(books[row["refs"][k]["edition"]]["work"]==target["work"]
                                           for k in order)),raw=int(raw),pool=int(admitted),
                         lost=int(raw and not admitted),after=int(admitted and not p))
                for cutoff in PROTOCOL["stages"]:
                    c["at_"+str(cutoff)]+=int(bool(p and p<=cutoff))
    pairs_summary={}
    for arm in PROTOCOL["arms"]:
        diffs=Counter()
        for i,group in personal.items():
            plain,base=group[False]
            qualified,altered=group[True]
            valid(qs[qualified]=="《"+targets[i]["metadata"]["书名"]+"》中，"+qs[plain],"not_matched")
            for cutoff in (3,20):
                a,b=base[arm]<=cutoff,altered[arm]<=cutoff
                diffs["plus_"+str(cutoff)]+=int(b and not a)
                diffs["minus_"+str(cutoff)]+=int(a and not b)
        pairs_summary[arm]=dict(diffs)
    for cutoff in (3,20):
        stats["gained_"+str(cutoff)]=sum(p["D3"]<=cutoff<p["C"] for p in positions.values())
        stats["lost_"+str(cutoff)]=sum(p["C"]<=cutoff<p["D3"] for p in positions.values())
    current()
    valid(pin(check)==plan["code"],"different_code")
    report=dict(seal=args.seal,results=args.results,blind=blind,pool=len(ids),human=0,semantic=None,
                ranks=positions,totals={k:{a:dict(c) for a,c in v.items()} for k,v in counts.items()},
                deltas=dict(stats),paired=pairs_summary,times={k:d2_four.summary(v) for k,v in elapsed.items()})
    print("metrics",freeze(folder/"metrics.json",report),"queue",blind,len(ids),dict(stats),report["times"])
    for arm in PROTOCOL["arms"]:
        print(arm,[[c[k] for k in ("work","raw","pool","at_1","at_3","at_5","at_10","at_20")]
                   for c in (counts["bare"][arm],counts["named"][arm])],pairs_summary[arm],flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("kind",choices=KINDS)
    cli.add_argument("seal")
    cli.add_argument("results")
    args=cli.parse_args()
    safe(lambda:guarded("route-score",lambda check,store:score(check,store,args)))
