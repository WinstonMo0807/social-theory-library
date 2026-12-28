"""One foreground, source-only sweep over the 58 authorized editions. Never starts a model."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic,sleep

from d2_ordered_units import (BASE,SHELF,STATUS,STAGING,MODEL,desk,fetch,guarded,inventory,
    linked_reading,program,key,safe,shelf,volume,valid,independent,summary,sha)

LOG="chapter-lookups.status.jsonl"


def run(check,store,args):
    from catalog.services.retrieval import ordered_compilation as oc,chapter_lookups as look
    from django.db import connection
    with connection.cursor() as cursor:
        cursor.execute("show transaction_read_only")
        valid(cursor.fetchone()[0]=="on","database")
    items,access,current=shelf(check)
    ledger=BASE/"ordered-units.checked.jsonl"
    receipt=desk.last(ledger)
    head=desk.last(BASE/STATUS)
    pending=desk.last(BASE/STAGING)
    valid(receipt["candidate"]==args.candidate==pending["checkpoint"] and
          head["checkpoint"]==pending["parent"]==receipt["parent"],"expired")
    audit=fetch(store,receipt["audit"])
    candidate=fetch(store,args.candidate)
    valid(audit["status"]=="machine_candidate" and audit["candidate"]==args.candidate and
          audit["current"]==head["checkpoint"] and audit["promoted"] is False and
          candidate["state"]=="review_only" and candidate["model"]==MODEL and
          candidate["code"]==program(oc),"stale_candidate")
    manifest,snapshot,live=linked_reading(oc,store,candidate,check)
    valid(len(items)==58 and {b["edition"] for b in items}==manifest["index"].keys(),"wrong_shelf")
    def stable():
        current()
        valid(desk.last(BASE/STATUS)==head and desk.last(BASE/STAGING)==pending and
              desk.last(ledger)==receipt and desk.last(BASE/"ordered.status.jsonl")==live,"changed")
    def load(k,sig):
        answer=store.get(k)
        valid(answer and key(answer)==sig,"changed_answer")
        return answer
    from catalog.services.academic_links import MentionIndex,vocabulary
    words=MentionIndex(vocabulary(set()))
    origins=[]
    for item in items:
        ed=item["edition"]
        if ed not in candidate["books"]:
            continue
        book,plan=volume(item,access,store,check,stable)
        queue,atlas,visits=inventory(oc,store,manifest,snapshot,item)
        entry=candidate["books"][ed]
        records,view=oc.replay(book,plan,atlas,queue,visits,entry,load,check)
        valid(all(entry[k]==v for k,v in independent(view,records).items()) and
              entry["counts"]==summary(records,view),"changed_notes")
        origins.extend(look.origins(book,atlas,queue,records,view))
    index=look.Index(origins,words.entries.values())
    valid(len(index.origins)==candidate["counts"]["proposals"],"missing_proposals")
    def files():
        return [sha(Path(m.__file__)) for m in (look,look.literal,look.literal.oc,look.rq,look.rq.sequence,
                look.rq.cr,look.cues)]
    inputs=dict(code=files(),candidate=args.candidate,audit=receipt["audit"],shelf=SHELF,
                lexicon=words.fingerprint,protocol=look.VERSION)
    def compile_one(book,plan,atlas,queue):
        data=look.scan(book,plan,atlas,queue,index,check)
        pairs=list(look.rebound(book,plan,atlas,queue,index,data,check))
        network=look.graph(index,book,pairs)
        valid(len(pairs)==sum(map(len,data["by_origin"].values())) and
              all(n["id"] in network.nodes and n in network.backlinks(n["target"]) and
                  n in network.backlinks(n["parents"][0]) for n,_ in pairs),"missing_link")
        if pairs:
            first=pairs[0][0]
            closure=network.affected([first["target"]])
            remaining=look.graph(index,book,pairs,withdrawn=[first["target"]])
            valid(first["id"] in closure and remaining.nodes.keys()==network.nodes.keys()-closure,
                  "wrong_withdrawal")
            valid(not look.graph(index,book,pairs,withdrawn=[book.source["rev"]]).nodes,"withdrawn_book")
        stats=Counter()
        locations=Counter()
        marks=Counter()
        used=set()
        distinct=set()
        for n,points in pairs:
            src=index.origins[n["origin"]]
            used.add(n["origin"])
            distinct.add(n["target"])
            locations.update([n["direction"]])
            marks.update([n["cue"]])
            txt="".join(book.verify(points["other"]))
            stats.update(paths=1,listed=int(n["listed"]),cross_page=int(len(points["line"]["segments"])>1),
                         split_word=int(len(points["other"]["segments"])>1),
                         not_in_draft=int(txt not in src.unit["question"] and txt not in src.unit["statement"]),
                         outside_basis_page=int(src.book.snapshot==book.snapshot and
                           not {v["page_id"] for v in points["line"]["segments"]}.intersection(
                               s["page_id"] for s in points["basis"]["segments"])))
        return dict(table=data,counts=dict(stats),locations=dict(locations),cues=dict(marks),
                    graph=key([n["id"] for n,_ in pairs]),origins=sorted(used),targets=len(distinct))

    totals,locations,categories=Counter(),Counter(),Counter()
    used=set()
    editions={}
    start=monotonic()
    created=0
    for i,item in enumerate(items,1):
        stable()
        ed=item["edition"]
        book,plan=volume(item,access,store,check,stable)
        queue,atlas,_=inventory(oc,store,manifest,snapshot,item)
        handle=key([inputs,book.snapshot,manifest["index"][ed]["queue"]])
        if store.get(handle) is None:
            if created>=args.batches*4:
                print("saved through",i-1,"new",created,"not published",flush=True)
                return
            created+=1
        report=store.step("chapter-lookups",handle,lambda:compile_one(book,plan,atlas,queue),stable)
        data=report["table"]
        valid(data["snapshot"]==book.snapshot and data["atlas"]==queue["atlas"] and
              data["counts"]["lines"]==queue["counts"]["lines"] and store.get(handle)==report,"different_table")
        editions[ed]=dict(snapshot=book.snapshot,table=[handle,key(report)])
        totals.update(report["counts"])
        totals.update(data["counts"])
        totals.update(books=1,targets=report["targets"],with_paths=int(bool(report["targets"])))
        locations.update(report["locations"])
        categories.update(report["cues"])
        used.update(report["origins"])
        if not i%4 or i==len(items):
            print("through",i,"new",created,"lines",totals["lines"],"paths",totals["paths"],
                  "s",round(monotonic()-start,1),flush=True)
            stable()
            sleep(.35)
    stable()
    valid(len(editions)==58 and totals["lines"]==351208 and files()==inputs["code"]
          and MentionIndex(vocabulary(set())).fingerprint==words.fingerprint,"changed_scope")
    totals.update(origins=len(used),proposals=len(index.origins))
    report=dict(state="private_locations",inputs=inputs,books=editions,counts=dict(totals),
                locations=dict(locations),cues=dict(categories))
    stamp=key(report)
    store.put(stamp,report)
    stable()
    valid(fetch(store,stamp)==report,"missing_report")
    if desk.last(BASE/LOG).get("checkpoint")!=stamp:
        desk.append(BASE,LOG,dict(state=report["state"],checkpoint=stamp,counts=dict(totals)))
    print("shelf",stamp,dict(totals),dict(locations),dict(categories),flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("candidate")
    parser.add_argument("--batches",type=int,choices=range(1,16),default=1)
    options=parser.parse_args()
    safe(lambda:guarded("chapter-lookups",lambda check,store:run(check,store,options)))
