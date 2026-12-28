"""Assemble chapter views from first and second readings without publishing to the catalogue."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import sleep,monotonic

from d2_ordered_units import (BASE,STATUS,STAGING,LOG,MODEL,SHELF,guarded,safe,shelf,volume,
    current_reading,inventory,record_candidate,desk,valid,key,fetch,sha,program,summary,independent)
from d2_continuation_audit import reopen

RECEIPTS="chapter-threads.status.jsonl"


def run(check,store,args):
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.services.academic_links import MentionIndex,vocabulary
    from catalog.services.retrieval import chapter_threads as ct
    import ordered_units_desk as ui
    with connection.cursor() as db:
        db.execute("show transaction_read_only")
        valid(db.fetchone()[0]=="on","database")
    oc=ct.oc
    reader=get_user_model().objects.get(username="stl-test-reader",is_active=True,is_staff=False)
    items,statuses,current=shelf(check)
    verified=ui.increment(ui.current())
    head,prior,live=(desk.last(BASE/name) for name in (STATUS,STAGING,LOG))
    valid(verified and prior==verified[0] and live==verified[1],"unverified")
    preview=fetch(store,args.preview)
    record_candidate(head,prior,args.preview,preview,lambda k:fetch(store,k))
    source,snapshot=current_reading(store,live["checkpoint"])
    valid(preview["code"]==program(oc) and preview["model"]==MODEL and preview["shelf"]==SHELF and
          preview["reading"]==live["checkpoint"] and len(items)==58 and
          {v["edition"] for v in items}==source["index"].keys(),"scope")
    words=MentionIndex(vocabulary(set()))
    def files():
        return [sha(Path(m.__file__)) for m in (ct,ct.look,ct.look.literal,ct.look.cues,ct.ar,ct.rq.sequence)]
    inputs=dict(code=files(),preview=args.preview,latest=live["checkpoint"],protocol=ct.VERSION,
                shelf=SHELF,lexicon=words.fingerprint,previous=prior["checkpoint"])
    previous_head=desk.last(BASE/RECEIPTS)
    reuse={}
    if previous_head:
        last=fetch(store,previous_head["checkpoint"])
        old=fetch(store,last["inputs"]["preview"])
        valid(last["state"]==previous_head["state"]=="private_preview" and
              last["counts"]==previous_head["counts"],"invalid_previous")
        if last["inputs"]["latest"]==live["checkpoint"]:
            record_candidate(head,dict(parent=head["checkpoint"],checkpoint=key(old)),
                             args.preview,preview,lambda k:fetch(store,k))
    if args.reuse:
        valid(previous_head.get("checkpoint")==args.reuse and
              dict(last["inputs"],preview=args.preview)==inputs and
              last["books"].keys()==source["index"].keys(),"incompatible_previous")
        reuse={ed:binding for ed,binding in last["books"].items()
               if preview["books"].get(ed)==old["books"].get(ed)}
    def stable():
        current()
        valid(all(desk.last(BASE/name)==v for name,v in ((STATUS,head),(STAGING,prior),(LOG,live))),"source_changed")
        valid(desk.last(BASE/RECEIPTS)==previous_head,"other_preview")
    def load(k,sig):
        data=store.get(k)
        valid(data and key(data)==sig,"changed_answer")
        return data
    def one(book,plan,queue,atlas,ledger):
        ed=book.source["edition"]
        totals,issues,checks=Counter(),Counter(),Counter()
        groups={}
        records=[]
        opened=set()
        def recover(ref):
            if ref["id"] not in opened:
                check()
                reopen(book,ref,reader,check)
                opened.add(ref["id"])
                checks.update(reopened=1,cross=int(len(ref["segments"])>1))
        if ed in preview["books"]:
            entry=preview["books"][ed]
            records,view=oc.replay(book,plan,atlas,queue,ledger,entry,load,check)
            valid(summary(records,view)==entry["counts"] and entry["ledger"]==snapshot["books"][ed] and
                  all(entry[k]==v for k,v in independent(view,records).items()),"new_drafts")
            previous=verified[2]["books"].get(ed)
            old=set()
            if previous:
                past,original=oc.replay(book,plan,atlas,queue,ledger,previous,load,check)
                valid(original.dependency_map().items()<=view.dependency_map().items() and
                      all(view.proofs[k]==v for k,v in original.proofs.items()),"lost_previous")
                old={r["id"] for r in past}
            checks.update(reused=len(old),records=len(records))
            for r in records:
                if r["id"] not in old:
                    checks.update(new_lines=len(r["coverage"]),new_drafts=len(r["entries"]))
                    for ref in r["context"]:
                        recover(ref)
                    for e in r["entries"]:
                        for p in e["selected"]:
                            recover(p["ref"])
        for g,problems in ct.inventory(atlas,queue,ledger):
            check()
            checks.update(outlines=1,chapters=int(g["kind"]=="chapter"),
                          all_lines=sum(queue["runs"][i]["counts"]["lines"] for i in g["runs"]))
            if problems:
                issues.update(problems)
                checks.update(skipped=1)
                continue
            args=(book,plan,atlas,queue,ledger,g["root"],records,load,words,check)
            t=ct.assemble(*args)
            valid(t and len(t.rows)==t.counts["lines"]==sum(queue["runs"][i]["counts"]["lines"]
                  for i in g["runs"]) and not t.graph.collection(kind="reading_lead"),"missing")
            multi=len(g["runs"])>1
            checks.update(ready=1,multi=int(multi),multi_lines=len(t.rows) if multi else 0,
                          full=int(not t.counts["missing"]))
            for j,row in enumerate(t.rows):
                if not j%16:
                    check()
                ref=t.proofs[row["original"]]
                if multi or j in (0,len(t.rows)-1):
                    recover(ref)
                for uid,role,proof in row["uses"]:
                    valid(proof in t.proofs and proof in t.graph.nodes[uid]["refs"],"wrong_use")
            for i,n in enumerate(t.links()):
                if not i%32:
                    check()
                left,right=(t.rows[n[k]] for k in ("source_index","target_index"))
                valid(left["run"]!=right["run"] and n in t.graph.backlinks(left["id"]) and
                      n in t.graph.backlinks(right["id"]) and n["meaning"]=="unverified" and not any(
                          n[k] for k in ("speaker_verified","publication_eligible","retrieval_eligible")),"bridge")
                if i==0:
                    for field in ("basis","word","other"):
                        recover(t.proofs[n[field]])
                checks.update(from_draft=int(bool(n["proposal"])),backwards=int(n["source_index"]>n["target_index"]))
            if multi:
                chosen=t.rows[len(t.rows)//2]
                valid(ct.assemble(*args,withdrawn=[chosen["original"]]) is None,"withdrawn_line")
                valid(ct.assemble(*args,withdrawn=[chosen["initial"]]) is None,"withdrawn_answer")
                valid(ct.assemble(*args,withdrawn=[book.source["rev"]]) is None,"withdrawn_revision")
                if t.links():
                    n=t.links()[0]
                    off=ct.assemble(*args,withdrawn=[n["id"]])
                    valid(off and off.graph.nodes.keys()==t.graph.nodes.keys()-{n["id"]},"over_withdrawal")
                    checks.update(links_removed=1)
                valid(ct.assemble(*args).seal==t.seal,"not_restored")
                checks.update(restored=1)
            totals.update(t.counts)
            groups[str(g["root"])]=dict(group=g["id"],seal=t.seal,counts=t.counts)
        valid(checks["all_lines"]==queue["counts"]["lines"] and
              checks["skipped"]+checks["ready"]==checks["outlines"],"incomplete_volume")
        return dict(snapshot=book.snapshot,groups=groups,counts=dict(totals),holds=dict(issues),checks=dict(checks))
    started=monotonic()
    aggregate={k:Counter() for k in ("counts","holds","checks")}
    entries={}
    created=0
    reopened_now=0
    for i,item in enumerate(items,1):
        stable()
        ed=item["edition"]
        queue,atlas,ledger=inventory(oc,store,source,snapshot,item)
        book,plan=volume(item,statuses,store,check,stable)
        valid(book.snapshot==queue["snapshot"]==atlas["snapshot"],"stale")
        handle=key(["chapter-threads",inputs,sha(Path(__file__)),book.snapshot,ed])
        if ed in reuse:
            handle,sig=reuse[ed]
            record=load(handle,sig)
            valid(record["checks"]["all_lines"]==queue["counts"]["lines"],"inherited_length")
        else:
            fresh=store.get(handle) is None
            if fresh:
                if created>=args.batches*4:
                    print("checked through",i-1,"not activated",flush=True)
                    return
                created+=1
            record=store.step("chapter-threads",handle,lambda:one(book,plan,queue,atlas,ledger),stable)
            if fresh:
                reopened_now+=record["checks"]["reopened"]
        valid(record==store.get(handle) and record["snapshot"]==book.snapshot,"lost_report")
        entries[ed]=[handle,key(record)]
        for k,v in aggregate.items():
            v.update(record[k])
        if not i%4 or i==len(items):
            print("through",i,"reopened",aggregate["checks"]["reopened"],
                  "lines",aggregate["counts"]["lines"],round(monotonic()-started,1),flush=True)
            sleep(.25)
    stable()
    checks=aggregate["checks"]
    valid(len(entries)==58 and checks["all_lines"]==snapshot["counts"]["sentences"] and
          checks["new_lines"]==preview["counts"]["covered"]-verified[2]["counts"]["covered"] and
          checks["new_drafts"]==preview["counts"]["proposals"]-verified[2]["counts"]["proposals"] and
          ui.increment(ui.current())==verified and files()==inputs["code"] and
          words.fingerprint==MentionIndex(vocabulary(set())).fingerprint,"changed_scope")
    result=dict(inputs=inputs,state="private_preview",books=entries,
                **{k:dict(v) for k,v in aggregate.items()})
    stamp=key(result)
    store.put(stamp,result)
    stable()
    valid(fetch(store,stamp)==result,"receipt")
    if desk.last(BASE/RECEIPTS).get("checkpoint")!=stamp:
        desk.append(BASE,RECEIPTS,dict(checkpoint=stamp,state=result["state"],counts=result["counts"]))
    print("preview",stamp,"new",created,"inherited",len(reuse),"reopened_now",reopened_now,
          *(dict(x) for x in aggregate.values()),flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("preview")
    parser.add_argument("--reuse",help="current sealed chapter receipt, recheck access and all 58 snapshots")
    parser.add_argument("--batches",type=int,choices=range(1,16),default=1)
    options=parser.parse_args()
    safe(lambda:guarded("chapter-threads",lambda check,store:run(check,store,options)))
