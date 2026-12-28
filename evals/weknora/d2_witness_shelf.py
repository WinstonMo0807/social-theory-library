"""Reconcile the old opinions, then test a sealed selection on the same authorized shelf."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from d2_ordered_units import (BASE, MODEL, SHELF, STAGING, STATUS, Reader, desk, fetch,
    guarded, independent, inventory, key, linked_reading, program, safe, sha, shelf, summary, valid, volume)
from d2_ordered_review import LOG as REVIEWS
from d2_continuation_audit import reopen

CHECKED = "ordered-units.checked.jsonl"
LOG = "witness-shelf.status.jsonl"


def diagnose(old, entry, counts):
    voice = entry["unit"]["suggested_voice"]
    changed = old["suggested_voice"] != voice
    anchor = any(row["speaker"] for row in old["rows"])
    scope = any(row["scope"] for row in old["rows"])
    first = [row for row in old["rows"] if row["previous"]=="supports"]
    retained = sum(r["role"]=="supports" for r in first)
    counts.update(proposals=1, changed_voice=int(changed), anchored=int(anchor), scope=int(scope),
                  unlocated_change=int(changed and not anchor), proposed=int(voice!="未明"),
                  still_unknown=int(old["suggested_voice"]=="未明"),
                  changed_role=int("changed_role" in old["flags"]), all_lost=int(not retained),
                  partly_lost=int(0<retained<len(first)), inconsistent=int("inconsistent" in old["flags"]),
                  no_support=int("no_direct_basis" in old["flags"]), repeated_grade=int(old["grade"]=="原意相符"))
    counts.update(["voice_"+voice+"_"+old["suggested_voice"]])
    counts.update("basis_"+r["role"] for r in first)


def reconcile(check,store,args):
    from catalog.services.retrieval import claim_witness as w
    from django.contrib.auth import get_user_model
    from django.db import connection

    with connection.cursor() as c:
        c.execute("show transaction_read_only")
        valid(c.fetchone()[0]=="on","readonly")
    reader=get_user_model().objects.get(username="stl-test-reader",is_active=True,is_staff=False)
    oc=w.review.oc
    items,access,current=shelf(check)
    def heads():
        return [desk.last(BASE/f) for f in (STATUS,STAGING,CHECKED,REVIEWS,LOG)]
    active,pending,receipt,reviewed,previous=bound=heads()
    def steady():
        current()
        valid(heads()==bound,"changed_heads")
    steady()
    pin=active["checkpoint"]
    valid(pending["parent"]==receipt["parent"]==reviewed["units"]==pin and
          args.candidate==pending["checkpoint"]==receipt["candidate"],"changed_source")
    candidate=fetch(store,args.candidate)
    before=fetch(store,pin)
    audit=fetch(store,receipt["audit"])
    prior=fetch(store,reviewed["checkpoint"])
    valid(audit["current"]==pin and audit["candidate"]==args.candidate and audit["scope"]==len(items)==58
          and audit["status"]=="machine_candidate" and not audit["promoted"]
          and prior["state"]=="diagnostic_only" and prior["units"]==pin and prior["model"]==MODEL
          and prior["code"]==sha(Path(w.review.__file__))
          and before["shelf"]==candidate["shelf"]==SHELF and candidate["model"]==before["model"]==MODEL
          and candidate["code"]==before["code"]==program(oc) and prior["books"].keys()==before["books"].keys(),
          "protocol")
    source,snapshot,live=linked_reading(oc,store,candidate,check)
    valid({it["edition"] for it in items}==source["index"].keys(),"scope")
    inputs=dict(candidate=args.candidate,active=pin,audit=receipt["audit"],review=reviewed["checkpoint"],
                model=MODEL,scope=len(items),code=[sha(Path(m.__file__)) for m in (w,w.review,w.origin)])
    plan=fetch(store,args.seal) if args.seal else None
    if plan:
        valid(inputs==plan["inputs"] and plan["program"]==sha(Path(__file__)),"different_plan")
    def load(k,stamp):
        raw=store.get(k)
        valid(raw and key(raw)==stamp,"changed_answer")
        return raw
    chosen={}
    diagnosis=Counter()
    metrics={"old":Counter(),"added":Counter()}
    observed={}
    links={}
    held={}
    archive=Reader(check,store,args.batches)
    seen=set()
    try:
        for item in items:
            steady()
            ed=item["edition"]
            queue,atlas,ledger=inventory(oc,store,source,snapshot,item)
            if ed not in candidate["books"]:
                continue
            book,window=volume(item,access,store,check,current)
            data=candidate["books"][ed]
            records,view=oc.replay(book,window,atlas,queue,ledger,data,load,check)
            valid(all(data[k]==v for k,v in independent(view,records).items()) and
                  summary(records,view)==data["counts"],"replay")
            old_ids={row[-1] for row in before["books"].get(ed,{}).get("bindings",())}
            bindings=prior["books"].get(ed,{}).get("bindings",{})
            opinions=w.review.reopen(book,records,bindings,MODEL,load,check)
            buckets={"old":[],"added":[]}
            pairs={}
            for record in records:
                group="old" if record["id"] in old_ids else "added"
                for entry in record["entries"]:
                    uid=entry["unit"]["id"]
                    valid(uid not in seen and uid in view.notes and (uid in opinions)==(group=="old"),"different_notes")
                    seen.add(uid)
                    if group=="old":
                        diagnose(opinions[uid],entry,diagnosis)
                    pairs[uid]=(record,entry)
                    buckets[group].append(uid)
            selected={}
            for group,n in (("old",4),("added",8)):
                # Sample by stable block identity only. Do not look at labels or question terms.
                ranked=sorted(buckets[group],key=lambda k:key([w.VERSION,k]))
                for uid in ranked[:n]:
                    req,_=w.prepare(book,*pairs[uid],MODEL)
                    selected[uid]=[group,req[0]]
            chosen[ed]=selected
            if not plan:
                valid(all(store.get(k) is None for _,k in selected.values()),"already_read")
                continue
            valid(selected==plan["chosen"][ed],"different_selection")
            links[ed]={}
            for uid,(group,k) in selected.items():
                steady()
                record,entry=pairs[uid]
                req,_=w.prepare(book,record,entry,MODEL)
                target=metrics[group]
                marker=key(["witness-truncated",k])
                notice=store.get(marker)
                if notice:
                    valid(not store.get(k) and notice==dict(input=k,state="incomplete"),"mixed")
                    held[uid]=marker
                    continue
                try:
                    answer=archive.ask("witness-shelf",*req[:4],steady,req[4])
                except ValueError as exc:
                    if str(exc)!="incomplete generation":
                        raise
                    steady()
                    store.put(marker,dict(input=k,state="incomplete"))
                    held[uid]=marker
                    continue
                if answer is None:
                    continue
                result=w.bind(book,record,entry,MODEL,answer)
                valid(result["unit"]==uid and result["approval"]=="unreviewed" and not any(
                      result[s] for s in ("publication_eligible","retrieval_eligible","speaker_verified")),"official")
                links[ed][uid]=[k,key(answer),result["id"]]
                target.update(completed=1)
                target.update([result["grade"]])
                target.update(result["flags"])
                target.update(name+"_"+state for name,state in result["states"].items())
                refs=result["positions"]
                for ref in refs.values():
                    if ref["id"] not in observed:
                        reopen(book,ref,reader,check)
                        observed[ref["id"]]=int(len({s["page_number"] for s in ref["segments"]})>1)
                for removed in (item["rev"],record["id"],uid,req[0],result["response"],
                                *(r["id"] for r in refs.values())):
                    valid(w.bind(book,record,entry,MODEL,answer,[removed]) is None,"withdrawal")
                valid(w.bind(book,record,entry,MODEL,answer)==result,"restore")
                if "clause" in refs:
                    focus=refs["clause"]["id"]
                    first={p["ref"]["id"] for p in entry["selected"] if p["role"]=="supports"}
                    target.update(initial_basis=int(focus in first))
                    if group=="old":
                        row,=[r for r in opinions[uid]["rows"] if r["ref"]["id"]==focus]
                        target.update(["second_"+row["role"]])
                if group=="old":
                    target.update(grade_agreement=int(opinions[uid]["grade"]==result["grade"]),
                                  voice_agreement=int(opinions[uid]["suggested_voice"]==result["suggested_voice"]))
                steady()
    finally:
        archive.finish()
    steady()
    valid(linked_reading(oc,store,candidate,check)==(source,snapshot,live) and
          len(seen)==candidate["counts"]["proposals"] and diagnosis["proposals"]==before["counts"]["proposals"]
          and len(chosen)==4 and sum(map(len,chosen.values()))==24,"incomplete_inventory")
    prepared=dict(inputs=inputs,chosen=chosen,program=sha(Path(__file__)),diagnosis=dict(diagnosis))
    if plan is None:
        stamp=key(prepared)
        store.put(stamp,prepared)
        valid(fetch(store,stamp)==prepared,"changed_plan")
        print("sealed",stamp,dict(diagnosis),flush=True)
        return
    valid(prepared==plan,"different_plan")
    if sum(map(len,links.values()))+len(held)!=24:
        print("partial",sum(map(len,links.values())),len(held),flush=True)
        return
    report=dict(inputs=inputs,plan=args.seal,books=links,held=held,
                metrics={k:dict(v) for k,v in metrics.items()},state="diagnostic_only",
                locations=len(observed),cross_page=sum(observed.values()),expert_judgment=None)
    stamp=key(report)
    store.put(stamp,report)
    valid(fetch(store,stamp)==report,"changed_report")
    steady()
    if not previous:
        desk.append(BASE,LOG,dict(checkpoint=stamp,candidate=args.candidate,plan=args.seal))
    else:
        valid(previous["checkpoint"]==stamp,"different_trial")
    print("verified",stamp,len(held),report["metrics"],len(observed),sum(observed.values()),flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("candidate")
    cli.add_argument("--seal")
    cli.add_argument("--batches",type=int,choices=range(7),default=0)
    args=cli.parse_args()
    valid(args.seal or not args.batches,"missing_plan")
    safe(lambda:guarded("witness-shelf",lambda check,store:reconcile(check,store,args)))
