"""Second pass over the ordered shelf. One authorized book and one local model at a time."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import sleep

from d2_ordered_read import (BASE, SHELF, FOLDER, MODEL, LOG, Reader, guarded, safe, fetch,
                              locked, key, sha, valid, shelf, volume, desk)
from d2_discourse_plan import PILOT

STATUS="ordered-units.status.jsonl"
STAGING="ordered-units.candidate.jsonl"
# Only this read-only predecessor is eligible for the transition. Rebind and
# check every old answer and dependency before extending it.
BEFORE_SINGLE_RETRY="d15bda3af4b7f0d99a03c6800265fc512844d92204b199e2407e16c058ea3dde"


def program(oc):
    return [sha(Path(m.__file__)) for m in (oc, oc.clauses, oc.cr, oc.progress, oc.progress.rq)]


def split_plan(store,handle,a,b):
    """Pre-emptive bisection is not a failed answer. Validate its two same-run receipts."""
    marker=store.get(key(["ordered-size-plan",handle]))
    if marker is None:
        return None
    previous=marker.get("previous",[])
    valid(marker==dict(request=handle,previous=previous,range=[a,b],version="long-2") and
          b-a>=7 and type(previous) is list and len(previous)==len(set(previous))==2 and
          handle not in previous and store.get(handle) is None and
          store.get(key(["ordered-truncation",handle])) is None,"invalid_size_plan")
    for uid in previous:
        valid(store.get(key(["ordered-truncation",uid]))==dict(request=uid,issue="incomplete")
              and store.get(uid) is None,"missing_truncation")
    return marker


def anticipate(store,handle,a,b,history,permit):
    """Only use preceding long root requests in this physical section. Keep prior answers intact."""
    marker=split_plan(store,handle,a,b)
    if marker:
        valid(marker["previous"]==history[-2:],"other_section")
    if (b-a>=7 and permit and len(history)>=2 and not marker and store.get(handle) is None
            and store.get(key(["ordered-truncation",handle])) is None):
        decision=dict(request=handle,previous=history[-2:],range=[a,b],version="long-2")
        store.put(key(["ordered-size-plan",handle]),decision)
        valid(split_plan(store,handle,a,b)==decision,"lost_plan")


def make(reader,oc,book,rows,packet,a,b,current,counts,ceiling,*,retry_only=False,_retry=False):
    method=oc.retry_request if _retry else oc.request
    req=method(book,rows,a,b,MODEL)
    handle,prompt,body,shape,limit=req
    split=key(["ordered-truncation",handle])
    reader.check()
    prior=reader.store.get(split)
    cached=reader.store.get(handle)
    planned=split_plan(reader.store,handle,a,b)
    if planned:
        counts.update(predivided=1)
    elif prior is not None:
        valid(cached is None and prior==dict(request=handle,issue="incomplete"),"bad_split")
    else:
        if cached is None and (reader.calls>=ceiling or retry_only and not _retry):
            if _retry:
                counts.update(retry_pending=1)
            return
        budget=getattr(reader,"chapter_budget",None) if cached is None else None
        if budget is not None:
            current()
            budget.before_request(reader.calls)
            reader.check()
        try:
            answer=reader.ask("ordered-units",handle,prompt,body,shape,current,limit)
        except ValueError as e:
            if str(e)!="incomplete generation":
                raise
            current()
            reader.store.put(split,dict(request=handle,issue="incomplete"))
            if budget:
                budget.after_receipt(reader.calls)
        else:
            valid(answer is not None,"missing_answer")
            if budget:
                budget.after_receipt(reader.calls)
            row=oc.bind(book,rows,packet,a,b,MODEL,answer)
            counts.update(cached=int(bool(cached)),fresh=int(not cached))
            if _retry:
                valid(row["source"].get("retry_of")==oc.request(book,rows,a,b,MODEL)[0],"wrong_retry")
                counts.update(single_recovered=1)
            yield row
            return
    if not planned:
        counts["truncated"]+=1
    if _retry:
        counts["unsplittable"]+=1
        return
    if b==a+1:
        yield from make(reader,oc,book,rows,packet,a,b,current,counts,ceiling,
                        retry_only=retry_only,_retry=True)
        return
    mid=(a+b)//2
    for i,j in [(a,mid),(mid,b)]:
        yield from make(reader,oc,book,rows,packet,i,j,current,counts,ceiling,retry_only=retry_only)


def independent(view,records):
    return dict(graph=key(view.dependency_map()),bindings=[[r["source"]["initial"],r["start"],r["stop"],
                 r["source"]["input"],r["source"]["response"],r["id"]] for r in records])


def summary(records,view):
    c=Counter(parts=len(records),relations=len(view.graph.collection(kind="relation")),
              wiki=len(view.graph.collection(kind="wiki_block")),leads=len(view.graph.collection(kind="reading_lead")))
    for r in records:
        c.update(covered=len(r["coverage"]),held=len(r["holds"]),pending=int(bool(r["check"])),
                 proposals=len(r["entries"]),empty=int(not r["entries"] and not r["holds"]))
        c.update("line_"+v["state"] for v in r["coverage"])
        for entry in r["entries"]:
            seen={}
            for p in entry["selected"]:
                c.update(["use_"+p["role"]])
                seen.setdefault(p["parent"]["id"],set()).add(p["role"])
                c.update(cross=int(len(p["ref"]["segments"])>1))
            c.update(multirole=int(any(len(s)>1 for s in seen.values())),revisit=len(entry["unit"]["revisit"]))
    return c


def current_reading(store,stamp):
    desk.verify_directory(FOLDER)
    source=locked(FOLDER/"shelf.json",SHELF)
    last=desk.last(BASE/LOG)
    snapshot=fetch(store,stamp)
    valid(last["state"] in ("finished_batch","snapshot") and last["checkpoint"]==stamp and
          snapshot["counts"]==last["counts"] and source["model"]==MODEL and snapshot["shelf"]==SHELF and
          snapshot["state"]=="review_only" and snapshot["books"].keys()==source["index"].keys(),"not_current")
    return source,snapshot


def inventory(oc,store,source,snapshot,item):
    ed=item["edition"]
    idx=source["index"][ed]
    queue=fetch(store,idx["queue"])
    atlas=fetch(store,queue["atlas"])
    history=fetch(store,idx["legacy"])
    ledger=fetch(store,snapshot["books"][ed])
    valid(ledger==oc.progress.project(queue,atlas,history,ledger["replies"]) and
          atlas["edition"]==ed and queue["snapshot"]==idx["snapshot"] and queue["model"]==MODEL,
          "stale_ledger")
    return queue,atlas,ledger


def linked_reading(oc,store,receipt,check):
    """Only re-use an older unit snapshot when all its exact answers remain in the live queue."""
    head=desk.last(BASE/LOG)
    source,live=current_reading(store,head["checkpoint"])
    pinned=fetch(store,receipt["reading"])
    valid(pinned["state"]==receipt["state"]=="review_only" and pinned["shelf"]==receipt["shelf"]==SHELF
          and pinned["books"].keys()==live["books"].keys() and receipt["books"].keys()<=live["books"].keys(),
          "wrong_parent")
    for ed,prior in pinned["books"].items():
        check()
        if ed in receipt["books"]:
            valid(receipt["books"][ed]["ledger"]==prior,"changed_binding")
        if live["books"][ed]!=prior:
            _,_,earlier=inventory(oc,store,source,pinned,{"edition":ed})
            _,_,current=inventory(oc,store,source,live,{"edition":ed})
            valid(earlier["replies"].items()<=current["replies"].items(),"lost_prior_answer")
    valid(desk.last(BASE/LOG)==head,"changed_during_check")
    return source,pinned,head


def validate_prior(store,oc):
    head=desk.last(BASE/STATUS)
    if not head:
        return {},False
    prev=fetch(store,head["checkpoint"])
    current=program(oc)
    upgrade=head["checkpoint"]==BEFORE_SINGLE_RETRY and prev["code"][1:]==current[1:]
    valid(prev["state"]=="review_only" and prev["shelf"]==SHELF and prev["model"]==MODEL
          and (prev["code"]==current or upgrade),"changed_protocol")
    return prev["books"],upgrade


def record_candidate(active, pending, stamp, report, fetch_prior):
    """Append only if this candidate still contains every previously bound passage."""
    valid(report["state"]=="review_only" and key(report)==stamp, "invalid_candidate")
    valid(active.get("checkpoint") and (not pending or pending==active or
          pending.get("parent")==active["checkpoint"]), "stale_parent")
    for pin in dict.fromkeys(h["checkpoint"] for h in (active,pending) if h):
        previous=fetch_prior(pin)
        valid(key(previous)==pin,"changed_predecessor")
        valid(previous["state"]=="review_only" and all(previous[k]==report[k] for k in
              ("shelf","code","model")), "candidate_protocol")
        for ed,old in previous["books"].items():
            new=report["books"].get(ed)
            valid(new and new["snapshot"]==old["snapshot"] and
                  set(map(tuple,old["bindings"])) <= set(map(tuple,new["bindings"])), "lost_candidate")
    return dict(state="review_only", checkpoint=stamp, parent=active.get("checkpoint"),
                reading=report["reading"],counts=report["counts"])


def chapter_runs(atlas,queue,ledger,root):
    """Resolve a whole physical chapter before inference. Never infer parentage by adjacency."""
    from catalog.services.retrieval import chapter_threads
    return tuple(chapter_threads.chapter(atlas,queue,ledger,root)["runs"])


def run(check,store,args):
    from catalog.services.retrieval import ordered_compilation as oc
    source,snapshot=current_reading(store,args.after)
    active=desk.last(BASE/STATUS)
    chapter=getattr(args,"chapter",None)
    preview=chapter is not None
    adaptive=getattr(args,"adaptive",False)
    valid(not adaptive or (preview and not args.retry_only),"adaptive_preview_only")
    stage=getattr(args,"stage",False) or preview
    pending_head=desk.last(BASE/STAGING) if stage else None
    if stage:
        valid(active.get("checkpoint") and (not pending_head or
              pending_head.get("parent")==active["checkpoint"]), "stale_parent")
    last,upgrade=validate_prior(store,oc)
    def recovered(handle,stamp):
        answer=store.get(handle)
        valid(answer is not None and key(answer)==stamp,"changed_answer")
        return answer
    items,statuses,current=shelf(check)
    valid({it["edition"] for it in items}==source["index"].keys() and len(items)==58,"shelf")
    chosen=set(args.books)
    valid(len(chosen)==len(args.books) and chosen,"selection")
    section=getattr(args,"section",None)
    valid(not preview or (section is None and len(chosen)==1 and type(chapter) is int and chapter>=0
          and not args.stage),"chapter_preview_only")
    scope=None
    valid(section is None or (len(chosen)==1 and section>=0),"single_edition_required")
    reader=Reader(check,store,args.batches)
    if preview and args.batches:
        from d2_chapter_budget import ChapterBudget
        from resource_cycle import host
        reader.chapter_budget=ChapterBudget(store,host.sample)
    entries,stats={},Counter()
    left=len(chosen)
    try:
        for i,item in enumerate(items,1):
            current()
            ed=item["edition"]
            valid(source["index"][ed]["ordinal"]==i,"wrong_edition")
            queue,atlas,ledger=inventory(oc,store,source,snapshot,item)
            if preview and i in chosen:
                scope=chapter_runs(atlas,queue,ledger,chapter)
                print("chapter",chapter,"runs",len(scope),"lines",sum(
                    queue["runs"][r]["counts"]["lines"] for r in scope),flush=True)
            if section is not None and i in chosen:
                valid(section<len(queue["runs"]) and
                      ledger["runs"][section]["counts"]["complete_runs"]==1,"unread_section")
            stats.update(books=1,read=ledger["counts"]["covered"],sentences=ledger["counts"]["sentences"])
            # Budget unpersisted requests equally. Never skip previously completed replies.
            ceiling=reader.calls
            if i in chosen:
                ceiling+=(4*args.batches-reader.calls+left-1)//left
                left-=1
            if not ledger["replies"]:
                valid(ed not in last,"lost_reading")
                continue
            book,plan=volume(item,statuses,store,check,current)
            if upgrade and ed in last:
                old_records,old_view=oc.replay(book,plan,atlas,queue,ledger,last[ed],recovered,check)
                valid(summary(old_records,old_view)==last[ed]["counts"],"changed_legacy_reading")
            pending=[]
            for packet,rows in oc.packets(book,plan,atlas,queue,ledger,MODEL,store.get,check):
                for a,b in oc.partition(book,rows,packet):
                    pending.append((packet.priority(rows),packet,rows,a,b))
            records=[]
            if section is None and not preview:
                pending.sort(key=lambda j:j[0])
            history={}
            for _,packet,rows,a,b in pending:
                check()
                # Reopen old replies for the whole shelf. Only issue new calls in
                # the chosen complete first-pass interval, in original order.
                selected=(i in chosen and packet.run in scope) if preview else (section is None or packet.run==section)
                permitted=ceiling if selected else reader.calls
                if preview and selected and b-a>=7:
                    recent=history.setdefault(packet.run,[])
                    uid=oc.request(book,rows,a,b,MODEL)[0]
                    if adaptive and reader.calls<permitted:
                        current()
                    anticipate(store,uid,a,b,recent,adaptive and reader.calls<permitted)
                records.extend(make(reader,oc,book,rows,packet,a,b,current,stats,permitted,
                                    retry_only=args.retry_only))
                if preview and selected and b-a>=7:
                    if store.get(key(["ordered-truncation",uid])):
                        recent.append(uid)
                    elif store.get(uid):
                        recent.clear()
            order={p["input"]:k for k,job in enumerate(queue["runs"]) for p in job["packets"]}
            records.sort(key=lambda r:(order[r["source"]["initial"]],r["start"]))
            view=oc.project(book,records)
            receipt=independent(view,records)
            old=last.get(ed,{}).get("bindings",[])
            valid({tuple(row) for row in old}<={tuple(row) for row in receipt["bindings"]},"lost_answer")
            summary_here=summary(records,view)
            records_seen={v["id"] for r in records for v in r["coverage"]}
            valid(len(records_seen)==summary_here["covered"]<=ledger["counts"]["covered"] and
                  not summary_here["leads"],"overlap")
            entries[ed]=dict(receipt,snapshot=book.snapshot,ledger=snapshot["books"][ed],
                             counts=dict(summary_here),ordinal=i)
            stats.update(summary_here)
            print("edition",i,"sentences",summary_here["covered"],"pending",
                  ledger["counts"]["covered"]-summary_here["covered"],"proposals",summary_here["proposals"],flush=True)
            current()
            sleep(.2)
    finally:
        reader.finish()
    current()
    valid(last.keys()<=entries.keys() and stats["read"]==snapshot["counts"]["covered"] and
          stats["sentences"]==snapshot["counts"]["sentences"] and stats["books"]==58,"incomplete")
    valid(current_reading(store,args.after)==(source,snapshot),"changed_readings")
    total={k:v for k,v in stats.items() if k not in ("fresh","cached")}
    report=dict(shelf=SHELF,reading=args.after,code=program(oc),model=MODEL,books=entries,
                state="review_only",counts=total)
    stamp=key(report)
    current()
    store.put(stamp,report)
    current()
    valid(desk.last(BASE/STATUS)==active,"changed_unit_source")
    if stage:
        candidate=record_candidate(active,pending_head,stamp,report,lambda k:fetch(store,k))
        current()
        valid(desk.last(BASE/STAGING)==pending_head and desk.last(BASE/STATUS)==active,"changed_candidate")
        if preview:
            # Keep the reviewed snapshot, the additional drafts and their lookups pinned.
            valid(scope and fetch(store,stamp)==report,"missing_preview")
            print("chapter_preview",stamp,flush=True)
        elif pending_head.get("checkpoint")!=stamp:
            desk.append(BASE,STAGING,candidate)
        if not preview:
            print("candidate_only",stamp,flush=True)
    elif active.get("checkpoint")!=stamp:
        desk.append(BASE,STATUS,dict(state="review_only",checkpoint=stamp,reading=args.after,counts=total))
    print("units",stamp,dict(stats),flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("--after",required=True)
    cli.add_argument("--batches",type=int,choices=range(25),default=0)
    cli.add_argument("--stage",action="store_true",
                     help="verify new replies without invalidating the current notebook and paired studies")
    cli.add_argument("--retry-only",action="store_true",
                     help="only generate for single sentences with an existing truncation marker")
    cli.add_argument("--books",type=int,nargs="+",choices=range(1,59),default=PILOT)
    cli.add_argument("--section",type=int,help="one complete first-pass run, zero-based, requires one --books ordinal")
    cli.add_argument("--chapter",type=int,help="chapter root plus all subsections, isolated preview only")
    cli.add_argument("--adaptive",action="store_true",
                     help="predivide long segments after two consecutive long truncations in one section")
    args=cli.parse_args()
    safe(lambda:guarded("ordered-units",lambda check,store:run(check,store,args)))
