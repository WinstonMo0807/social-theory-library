"""Repartition the verified D2 shelf without queueing any model work."""
from collections import Counter
from pathlib import Path
import json
import os

from d2_work import BASE, SHA, desk, shelf, volume, TrialGuard
from d2_voice_control import protection
from d2_prefix import safe
from d2_unseen import freeze, key, sha, valid

ROOT=BASE/"discourse-1"
PILOT=(2,35,46,4)
MODEL="56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90"


def signature(dr):
    import inspect
    return key([SHA,PILOT,sha(Path(__file__)),inspect.getsource(dr.portions),
                inspect.getsource(dr.prepare),inspect.getsource(dr.packet)])


def inspect_volume(dr,book,plan,check):
    parts=plan["parts"]
    previous=0
    pair=[]
    stats=Counter()
    assignments=[]
    for i,part in enumerate(parts):
        if i%32==0:
            check()
        data,refs=dr.prepare(book,plan,i)
        blocks=list(dr.portions(data))
        flat=[row for block in blocks for row in block["focus"]]
        valid(flat==data["focus"] and list(refs)==[row[0] for row in flat],"lost sentence")
        chars=sum(len("".join(text.split())) for _,_,text in flat)
        valid(chars or not flat,"empty slot")
        stats.update(windows=1,characters=chars,sentences=len(flat),empty=int(not flat),
                     requests=len(blocks))
        assignments.append([part["proof"],key(blocks),len(flat),len(blocks)])
        if (not pair and i>0 and (i-1)*10>=len(parts) and min(previous,chars)>=400
                and part["group"] is not None and parts[i-1]["group"]==part["group"]
                and part["ranges"][0][0]-parts[i-1]["ranges"][-1][0]<=1):
            pair=[i-1,i]
        previous=chars
    valid(stats["characters"]==plan["characters"],"character count")
    return dict(snapshot=book.snapshot,stats=dict(stats),pair=pair,assignments=assignments)


def audit(check,store):
    items,access,scope=shelf(check)
    from catalog.services.retrieval import discourse_reading as dr
    profile=signature(dr)
    rows=[]
    totals=Counter()
    pilot=[]
    for n,item in enumerate(items,1):
        book,plan=volume(item,access,store,check,scope)
        handle=key([profile,book.snapshot,key(plan)])
        row=store.step("discourse-plan",handle,lambda:inspect_volume(dr,book,plan,check),scope)
        valid(row["snapshot"]==book.snapshot,"wrong revision")
        totals.update(row["stats"])
        rows.append([handle,key(row)])
        if n in PILOT:
            pilot.append([n,row["pair"],[row["assignments"][j][-2:] for j in row["pair"]]])
        if n%10==0:
            print("verified",n,flush=True)
    valid(signature(dr)==profile,"protocol changed")
    scope()
    report=dict(profile=profile,rows=rows,totals=dict(totals),pilot=pilot)
    print(dict(seal=freeze(ROOT/"plan.json",report),totals=dict(totals),pilot=pilot),flush=True)


def pilot_part(dr,store,report,n,book,plan,index):
    valid(n in PILOT and report["profile"]==signature(dr),"unknown pilot")
    handle,stamp=report["rows"][n-1]
    valid(handle==key([report["profile"],book.snapshot,key(plan)]),"changed plan")
    row=store.get(handle)
    valid(key(row)==stamp and index in row["pair"],"changed pair")
    data,refs=dr.prepare(book,plan,index)
    blocks=list(dr.portions(data))
    valid(row["assignments"][index]==[plan["parts"][index]["proof"],key(blocks),len(refs),len(blocks)],
          "changed assignments")
    return blocks


def guarded(name,fn):
    os.umask(0o077)
    desk.verify_directory(BASE)
    ROOT.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(ROOT)
    with TrialGuard(ROOT,name) as monitor:
        def check():
            protection(monitor.check)
        check()
        from readonly import g
        from theory_jobs import Archive
        with Archive(BASE/"artifacts") as store:
            try:
                fn(check,store)
                check()
            except InterruptedError:
                store.event(name,"foreground","paused")
                raise


if __name__=="__main__":
    safe(lambda:guarded("discourse-plan",audit))
