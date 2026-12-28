"""Regenerate private section drafts under a current scope. Keep only digests and counts."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import time_ns

from d2_ordered_units import (BASE,MODEL,SHELF,STATUS,desk,fetch,key,safe,guarded,shelf,valid,
                              volume,program,linked_reading,inventory,summary,independent,sha,locked)
from d2_ordered_review import LOG,controls
from d2_ordered_sections import summarize
from d2_continuation_audit import reopen
from d2_voice_scope import freeze


def run(check,store,args):
    from django.contrib.auth import get_user_model
    from catalog.services.retrieval import section_notebook as sn,review_cues
    valid(Path(args.sections).name==args.sections and args.sections.startswith("ordered-sections-"),"path")
    reader=get_user_model().objects.get(username="stl-test-reader",is_active=True,is_staff=False)
    coverage=locked(BASE/args.sections,args.seal)
    oc=sn.oc
    units=fetch(store,coverage["units"])
    review=fetch(store,args.review)
    valid(units["state"]==coverage["state"]=="review_only" and units["model"]==MODEL and
          units["code"]==program(oc) and units["shelf"]==SHELF and units["reading"]==coverage["reading"],
          "old_material")
    valid(review["state"]=="diagnostic_only" and review["units"]==coverage["units"] and
          review["version"]==sn.review.VERSION and review["model"]==MODEL and
          review["books"].keys()==units["books"].keys() and
          review["control_counts"]==controls(sn.review,check,store,review["controls"]) and
          review["code"]==sha(Path(sn.review.__file__)),"old_opinion")
    src,snap,latest=linked_reading(oc,store,units,check)
    items,access,current=shelf(check)
    valid({i["edition"] for i in items}==coverage["coverage"].keys(),"scope")
    def authorize():
        current()
        valid(desk.last(BASE/LOG)["checkpoint"]==args.review and
              desk.last(BASE/STATUS)["checkpoint"]==coverage["units"],"moved")
    def load(handle,stamp):
        raw=store.get(handle)
        valid(raw and key(raw)==stamp,"changed_reply")
        return raw
    counts,checks,by_role,summary_pages=Counter(),Counter(),Counter(),{}
    for item in items:
        ed=item["edition"]
        if ed not in units["books"]:
            continue
        authorize()
        book,plan=volume(item,access,store,check,authorize)
        entry=units["books"][ed]
        queue,atlas,ledger=inventory(oc,store,src,snap,item)
        records,view=oc.replay(book,plan,atlas,queue,ledger,entry,load,check)
        valid(entry["counts"]==summary(records,view) and all(entry[k]==v for k,v in
              independent(view,records).items()),"work")
        profile=summarize(atlas,queue,ledger,records)
        valid(profile==coverage["coverage"][ed],"coverage")
        state=review["books"][ed]
        valid(state["snapshot"]==book.snapshot and state["graph"]==entry["graph"],"review")
        readings=sn.review.reopen(book,records,state["bindings"],MODEL,load,check)
        for record in records:
            check()
            for entry in record["entries"]:
                uid=entry["unit"]["id"]
                counts.update(proposals=1,reviewed=int(uid in readings))
                judged={x["ref"]["id"]:x["role"] for x in readings.get(uid,{}).get("rows",[])}
                for mark in entry["selected"]:
                    if mark["role"]!="supports":
                        continue
                    clip=mark["ref"]
                    cues={kind for kind,a,b in review_cues.offsets("".join(book.verify(clip)))}
                    role=judged.get(clip["id"],"pending")
                    by_role.update([role])
                    counts.update(initial_support=1)
                    for label in ("condition","negation","objection","revision"):
                        if label in cues:
                            by_role.update([label+"_"+role])
        for r in profile["runs"]:
            if not r["lines"] or r["second"]!=r["lines"]:
                continue
            index=r["run"]
            args_here=(book,plan,atlas,queue,index,records,view,readings,check)
            page=sn.build(*args_here)
            data,proofs=page
            c=data["counts"]
            valid(not data["publication_eligible"] and not data["retrieval_eligible"] and
                  c["lines"]==r["lines"] and c["units"]==r["open"]["proposals"],"incomplete")
            for proof in proofs.values():
                check()
                reopen(book,proof,reader,check)
                checks.update(proofs=1,cross=int(len(proof["segments"])>1))
            ids=list(data["blocks"])
            full=sn.markdown(book,page,view,ids) if ids else ""
            if ids:
                valid(full==sn.markdown(book,page,view,ids[::-1]) and
                      all((" ^"+view.notes[k]) in full for k in ids),"wrong_order")
                for uid in ids:
                    check()
                    one=sn.markdown(book,page,view,[uid])
                    valid("[[#^" not in one and (" ^"+view.notes[uid]) in one,"extra_note")
                    after=sn.build(*args_here,withdrawn=[uid])
                    surviving=after[0]["blocks"]
                    valid(surviving.keys()==set(ids)-{uid} and all(surviving[k]==data["blocks"][k]
                          for k in surviving),"lost_sibling")
                    if surviving:
                        valid(view.notes[uid] not in sn.markdown(book,after,view,list(surviving)),"dangling")
                    if uid in readings:
                        cleared=sn.build(*args_here,withdrawn=[readings[uid]["id"]])[0]["blocks"]
                        valid(cleared[uid]["second"] is None and all(cleared[k]==data["blocks"][k] for k in
                              cleared if k!=uid),"wrong_retraction")
                        checks.update(opinions=1)
                    checks.update(singles=1,withdrawn=1)
            for marker in {book.source["revision"],*(s["proof"] for s in data["sentences"])}:
                check()
                valid(sn.build(*args_here,withdrawn=[marker]) is None,"missing_sentence")
                checks.update(stops=1)
            valid(sn.build(*args_here)==page,"failed_restore")
            checks.update(restores=1)
            summary_pages[data["id"]]=dict(markdown=key(full),counts=c,edition=ed,run=index,
                                           hazards=data["hazards"],gaps=data["gaps"],empty=data["empty"])
            print("run",index,c,"hazards",len(data["hazards"]),flush=True)
        authorize()
    valid(len(summary_pages)==coverage["counts"]["second_complete"] and
          counts["initial_support"]==units["counts"]["use_supports"] and
          counts["reviewed"]==review["counts"]["reviews"] and counts["proposals"]==review["counts"]["proposals"]
          and linked_reading(oc,store,units,check)==(src,snap,latest),"partial")
    authorize()
    data=dict(sections=args.seal,review=args.review,units=coverage["units"],pages=summary_pages,
              code=sha(Path(sn.__file__)),counts=dict(counts),checks=dict(checks),roles=dict(by_role),
              state="review_only")
    path=BASE/("section-notebook-"+str(time_ns())+".json")
    print(path.name,freeze(path,data),dict(counts),dict(checks),dict(by_role),flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    for field in ("sections","seal","review"):
        parser.add_argument("--"+field,required=True)
    args=parser.parse_args()
    safe(lambda:guarded("section-notebook",lambda check,store:run(check,store,args)))
