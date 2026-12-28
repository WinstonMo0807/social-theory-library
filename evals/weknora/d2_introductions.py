"""Validate each trial against raw scoped passages; count introductions without endorsing them."""
from collections import Counter,defaultdict
from pathlib import Path
from time import sleep
import sys

from d2_report_origin import ROOT,READING,QUOTES,CATALOG,guarded,safe,freeze,locked,sha,key,valid,volume,shelf

SELECTION = "584b2faa6289ab1ddb002560b772d8256e3c4616482064ec71811cf98211f409"


def run(check,store,results):
    from catalog.services.retrieval import report_introduction as lead,report_origin as ro,report_book as rb
    from catalog.services.retrieval import speaker_index as si
    from catalog.services.academic_links import MentionIndex,vocabulary
    from context_desk import PERSON_INDEX
    receipt=locked(ROOT/"readings.json",results)
    plan=locked(ROOT/"selection.json",SELECTION)
    source=locked(ROOT/"passages.json",QUOTES)
    catalog=locked(READING/"chapter-catalog.json",CATALOG)
    directory=store.get(PERSON_INDEX)
    items,statuses,current=shelf(check)
    def lexicon():
        index=MentionIndex(vocabulary({i["work"] for i in items}))
        valid(index.fingerprint==source["lexicon"]==directory["lexicon"],"lexicon")
        return index
    terms=lexicon()
    valid(key(directory)==PERSON_INDEX and receipt["plan"]==SELECTION and not receipt["approved"]
          and plan["quotes"]==QUOTES and plan["protocol"]==sha(Path(ro.__file__))
          and source["code"]==sha(Path(ro.rp.__file__)),"changed")
    stats,scope,conditional=Counter(),Counter(),Counter()
    traces={}
    for i,item in enumerate(items,1):
        current()
        ed=item["edition"]
        book,parts=volume(item,statuses,store,check,current)
        atlas=store.get(catalog["editions"][ed]["atlas"])
        per=store.get(directory["books"][ed])
        valid(key(per)==directory["books"][ed],"name_index")
        positions=defaultdict(list)
        for v in si.collect([per],{ed:item},terms.fingerprint):
            positions[v["page"]].append(v["right"])
        k,s=source["entries"][ed]["receipt"]
        data=store.get(k)
        valid(key(data)==s and data["atlas"]==key(atlas) and data["snapshot"]==book.snapshot,"snapshot")
        records=data["reports"]
        picked,context_key,handle=plan["books"][ed]
        seen=[]
        for j,(r,context) in enumerate(ro.contexts(book,parts,atlas,records,check)):
            check()
            intro=lead.inspect(book,r,context)
            seen.append(intro["id"])
            kinds={f["kind"] for f in intro["fields"]}
            stats.update("with_"+kind for kind in kinds)
            stats["reports"]+=1
            for f in r["frames"]:
                if f["category"]!="predicate_only":
                    continue
                n,a=ro.coords(f["reporting"])
                nearest=min([a-end for end in positions[n] if end<=a] or [999])
                scope.update(unknown=1,within150=int(nearest<=150),adjacent=int(nearest==0),
                             near_page_edge=int(a<50),within16=int(nearest<=16))
            if not j or r["id"]==picked:
                before=lead.graph(book,r,context,intro)
                for ref in intro["refs"]:
                    after=lead.graph(book,r,context,intro,withdrawn=[ref])
                    valid(before.nodes.keys()-after.nodes.keys()==before.affected([ref]),"stale_introduction")
                    stats["lead_withdrawals"]+=1
            if r["id"]!=picked:
                continue
            reply=store.get(handle)
            valid(key(context)==context_key and key(reply)==receipt["entries"][ed][0],"input")
            trial=ro.bind(book,r,context,plan["model"],reply)
            valid(key(trial)==receipt["entries"][ed][1],"output")
            view=rb.review_graph(book,r,context,trial)
            for ref in trial["dependencies"]+[r["id"]]:
                check()
                after=rb.review_graph(book,r,context,trial,withdrawn=[ref])
                valid(trial["id"] not in after.nodes and set(after.nodes)==set(view.nodes)-view.affected([ref]),
                      "stale_review")
                stats["review_withdrawals"]+=1
            valid(view.nodes==rb.review_graph(book,r,context,trial).nodes,"restoration")
            stats.update(samples=1,
                         no_field=int(not trial["refs"]),empty_all=int(set(trial["status"].values())=={"empty"}),
                         has_subject=int("subject" in kinds),has_title=int("title" in kinds))
            stats.update("selection_"+status for status in trial["status"].values())
            for label,field in (("condition","condition"),("response","following")):
                signals=[v for v in r["signals"] if v["kind"]==field]
                if signals:
                    conditional[label+"_cue"]+=1
                    conditional[label+"_"+trial["status"][label]]+=1
            for kind,slot in (("subject","actor"),("title","work")):
                if kind in kinds:
                    conditional[kind+"_"+trial["status"][slot]]+=1
                    if slot in trial["refs"]:
                        conditional[kind+"_same"]+=int(any(v["kind"]==kind and v["ref"]==trial["refs"][slot]
                                                           for v in intro["fields"]))
        valid(len(seen)==len(records),"missing_reports")
        traces[ed]=key(seen)
        current()
        if not i%4:
            print("through",i,stats["reports"],flush=True)
            sleep(.35)
    current()
    lexicon()
    valid(len(traces)==58 and stats["samples"]==58 and stats["reports"]==source["counts"]["pair_report"] and
          scope["unknown"]==source["counts"]["match_predicate_only"],"scope")
    out=dict(plan=SELECTION,results=results,stats=dict(stats),scope=dict(scope),conditional=dict(conditional),
             witnesses=traces,terms=sum(v["kind"]=="person" for v in terms.entries.values()),
             code=sha(Path(lead.__file__)),state="review_only")
    print("introductions",freeze(ROOT/"introductions.json",out),out["terms"],dict(stats),dict(scope),
          dict(conditional),flush=True)


if __name__=="__main__":
    safe(lambda:guarded("introduction-audit",lambda check,store:run(check,store,sys.argv[1])))
