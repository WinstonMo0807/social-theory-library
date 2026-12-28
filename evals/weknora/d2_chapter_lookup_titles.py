"""Independently intersect both sides of each selected match with verified heading coordinates."""
from argparse import ArgumentParser
from collections import Counter,defaultdict
from pathlib import Path
from time import time_ns

from d2_ordered_units import (BASE,STAGING,desk,fetch,guarded,linked_reading,valid,shelf,safe,
                              volume,inventory,key,sha)
from d2_chapter_lookups import LOG
from d2_exam import freeze


def audit(check,store,prior):
    from catalog.services.retrieval import ordered_compilation as oc,chapter_lookups as look
    from django.db import connection
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()[0]=="on","db")
    latest=desk.last(BASE/LOG)
    parent=desk.last(BASE/STAGING)
    brief=fetch(store,parent["checkpoint"])
    src,pinned,_=linked_reading(oc,store,brief,check)
    tables=[fetch(store,stamp) for stamp in (prior,latest["checkpoint"])]
    initial,final=(r["inputs"] for r in tables)
    valid(initial["candidate"]==final["candidate"]==parent["checkpoint"] and
          initial["shelf"]==final["shelf"] and initial["lexicon"]==final["lexicon"]
          and final["code"][0]==sha(Path(look.__file__)) and initial["protocol"]=="chapter-lookups-1"
          and final["protocol"]=="chapter-lookups-2","drift")
    items,access,stable=shelf(check)
    totals=Counter()
    counts=[Counter(),Counter()]
    keys=[set(),set()]
    limits={}
    def read(k,sig):
        v=store.get(k)
        valid(key(v)==sig,"changed")
        return v
    for i,item in enumerate(items,1):
        check()
        ed=item["edition"]
        book,plan=volume(item,access,store,check,stable)
        q,atlas,ledger=inventory(oc,store,src,pinned,item)
        headers={}
        for r,run in enumerate(atlas["runs"]):
            if not run["title"]:
                totals.update(no_verified_title=1)
                continue
            book.verify(run["title"])
            header,=run["title"]["segments"]
            for n,line in enumerate(look.rq.cr.lines(book,plan,run,check)):
                s=line.proof["segments"][0]
                if s["page_id"]!=header["page_id"] or s["start"]>=header["end"]:
                    break
                headers[r,n]=line.proof["id"],header["end"]-s["start"]
        if ed in brief["books"]:
            records,view=oc.replay(book,plan,atlas,q,ledger,brief["books"][ed],read,check)
            for s in look.origins(book,atlas,q,records,view):
                title=atlas["runs"][s.run]["title"]
                for k,pair in s.supports.items():
                    part=pair["ref"]["segments"][0]
                    limit=0
                    if title:
                        head,=title["segments"]
                        if part["page_id"]==head["page_id"]:
                            limit=max(0,head["end"]-part["start"])
                    limits[s.unit["id"],k]=limit
                    totals.update(primary=1,primary_touches_title=int(limit>0))
        for report,deltas,seen in zip(tables,counts,keys,strict=True):
            table=read(*report["books"][ed]["table"])["table"]
            valid(table["snapshot"]==book.snapshot==atlas["snapshot"],"snapshot")
            for rows in table["by_origin"].values():
                for h in rows:
                    a,b,size=h["span"]
                    end=dict(h["context"])[h["n"]]
                    seen.add((h["unit"],h["basis"],a,size,ed,end,b,h["kind"],*h["cue"]))
                    location=headers.get((h["run"],h["n"]))
                    if location:
                        line,cut=location
                        valid(end==line,"different_line")
                        deltas.update(mixed=1,target_word=int(b<cut),target_marker=int(h["cue"][0]<cut),
                                      unsafe=int(b<cut or h["cue"][0]<cut))
        if not i%16:
            print("through",i,flush=True)
    stable()
    valid(latest==desk.last(BASE/LOG) and parent==desk.last(BASE/STAGING),"current")
    for report,deltas,seen in zip(tables,counts,keys,strict=True):
        valid(len(seen)==report["counts"]["paths"],"duplicates")
        deltas.update(all=len(seen),source_word=sum(a<limits[u,k] for u,k,a,*_ in seen))
    valid(not counts[1]["source_word"] and not counts[1]["unsafe"],"title_leak")
    result=dict(prior=prior,current=latest["checkpoint"],counts=totals,before=counts[0],after=counts[1],
                removed=len(keys[0]-keys[1]),other=len(keys[1]-keys[0]),code=sha(Path(__file__)))
    out=BASE/f"chapter-lookup-title-control-{time_ns()}.json"
    print(out.name,freeze(out,result),dict(totals),dict(counts[0]),dict(counts[1]),
          result["removed"],result["other"])


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("prior")
    args=parser.parse_args()
    safe(lambda:guarded("chapter-lookup-title-control",lambda check,store:audit(check,store,args.prior)))
