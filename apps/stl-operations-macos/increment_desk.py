"""Current, authorized book review since a previous lookup refresh. No historical prose is read."""
import fcntl
import json
import os
import stat

from catalog.models import Work
from catalog.services.academic_reading import digest, ensure
from catalog.services.academic_wiki import page_link
from catalog.services.research import book_review, increment_review as review, reading_attribution
from catalog.services.retrieval import report_book as paging, route_documents
from blind_review import BASE, read, verify_directory
from chapter_catalog import MANIFEST, allowed, current_operator
from context_desk import artifact
from continuous_desk import pieces
from ordered_desk import compilation, latest
import book_review_desk
import compiled_sources_desk as sources


def recent(path, span):
    """Bound the local read and leave older records untouched. Count actual index refreshes."""
    ensure(span in review.WINDOWS.values() and not path.is_symlink(),"invalid_history")
    if not path.exists():
        return []
    ensure(path.is_file(),"invalid_history")
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
        fcntl.flock(f,fcntl.LOCK_SH)
        info=os.fstat(f.fileno())
        ensure(stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid() and not info.st_mode&0o077,
               "unsafe_history")
        start=max(0,info.st_size-32768)
        f.seek(start)
        data=f.read(32768)
    ensure(not data or data.endswith(b"\n"),"unfinished_history")
    rows=data.splitlines()[int(bool(start)):]
    selected=[]
    for line in reversed(rows[-span-1:]):
        row=json.loads(line)
        ensure(type(row) is dict and set(row)=={"at","checkpoint","heads"}
               and type(row["at"]) is int and 0<row["at"]<253402300800
               and type(row["heads"]) is list and len(row["heads"])==3
               and all(isinstance(v,str) and len(v)==64 and not set(v)-set("0123456789abcdef")
                       for v in [row["checkpoint"],*row["heads"]]),"invalid_history")
        ensure(not selected or row["at"]<=selected[-1]["at"],"unordered_history")
        selected.append(row)
    return selected


def previous(head, now, scope):
    """An older index can identify a known draft. It is never used to render evidence."""
    old=artifact(head["checkpoint"])
    ensure(old["heads"]==head["heads"] and old["generation"]==now["generation"]
           and old["code"]==now["code"] and old["version"]==now["version"] and old["publication"] is False
           and old["academic_acceptance"] is None and all(
               old["volumes"][ed]["revision"]==now["volumes"][ed]["revision"]==revision
               for ed,revision in scope.items()),"changed_edition")
    prior=artifact(head["heads"][1])
    result=prior["result"]
    ensure(prior["source"]==head["heads"][0] and prior["state"]=="private_only"
           and prior["version"]==result["version"]==book_review.KNOWLEDGE
           and result["generation"]==old["generation"] and isinstance(result["units"],dict)
           and len(result["units"])==prior["counts"]["active"]==prior["counts"]["drafts"],
           "wrong_baseline")
    return result["units"]


def reopen(item, status, snapshot, receipt, eligible, selected, check):
    ed=item["edition"]
    part=artifact(receipt["books"][ed])
    records=[]
    view=book_review_desk.reopen(item,status,part,snapshot[1]["index"][ed],selected.keys(),check,records)
    findings=reading_attribution.assess(view.book,part,records,artifact,check)
    ensure(view.entries.keys()==selected.keys()==reading_attribution.eligible(eligible,findings),
           "changed_scope")
    for uid,entry in view.entries.items():
        check()
        unit=entry["unit"]
        current=selected[uid]
        ensure(current["edition"]==ed and current["needs_scope"]==bool(not unit["scope"].strip())
               and current["revisit"]==bool(unit["revisit"])
               and current["evidence"]==[[p["ref"]["id"],p["role"]] for p in entry["selected"]],
               "changed_use")
    return view,records,findings


def open_increment(user,request,check,limit):
    selected=sorted(request["editions"])
    query=request.get("query","").strip()
    span,tag,phrase=review.parse(query)
    verify_directory(BASE)
    verify_directory(BASE/"discourse-1")
    manifest=read("discourse-1/chapter-catalog.json",MANIFEST)["editions"]

    def authority():
        return allowed(current_operator(user),manifest,selected)
    status,books=authority()
    history=recent(BASE/sources.STATUS,span)
    state,g=sources.heads(),sources.active_generation()
    ids=selected or sorted(books)
    scope={ed:books[ed]["revision"] for ed in ids}
    stamp=digest([review.VERSION,review.scope_evidence.VERSION,reading_attribution.VERSION,
                  str(user.pk),str(g.pk),scope,selected,query,history,state])

    def current():
        check(True)
        ensure(authority()==(status,books)
               and sources.heads()==state and sources.active_generation()==g
               and recent(BASE/sources.STATUS,span)==history,"changed_reading")

    def pending(message):
        ensure(request.get("cursor") is None,"stale_cursor")
        current()
        return dict(shelf=[],blocks=[],hits=[],stamp=stamp,cursor=None,message=message)

    if not history or history[0]["heads"]!=[h["checkpoint"] for h in state]:
        return pending("本轮查找目录尚未与顺读记录同步。请稍后重查。")
    if len(history)<=span:
        return pending("缺少所选次数的旧目录记录，可缩短比较区间。")
    index=artifact(history[0]["checkpoint"])
    sources.validate(index,state,g,sources.signature())
    prior=previous(history[-1],index,scope)
    eligible=sources.eligible(state)
    snapshot=latest()
    branch,receipt=compilation(snapshot)
    ensure(branch==state[0],"changed_reading")
    names={str(k):title for k,title in Work.objects.filter(pk__in={b["work"] for b in books.values()})
           .values_list("pk","title")}
    changes={}
    for ed in ids:
        check()
        info=index["volumes"][ed]
        ensure(type(info["count"]) is int and info["count"]>=0,"invalid_count")
        if not info["count"]:
            continue
        part=artifact(info["handle"])
        ensure(part["generation"]==str(g.pk) and part["edition"]==ed and part["revision"]==scope[ed]
               and len(part["groups"])==info["count"]
               and all(v["edition"]==ed for v in part["groups"].values()),"wrong_volume")
        fresh=review.arrivals(part["groups"],eligible,prior)
        if fresh:
            changes[ed]=fresh
        del part
    shelf=[]
    for ed,b in books.items():
        n=len(changes.get(ed,()))
        ref=dict(asset=b["asset"],rev=b["rev"],segments=[dict(page_number=1)])
        note=(f"新增 {n} 份可核机稿" if n else "未见新增可核稿") if ed in scope else "未选入此次对照"
        shelf.append(dict(id=ed,title=names[b["work"]],pilot=bool(n),info=note,url=page_link(ref)))
    shelf.sort(key=lambda r:(not r["pilot"],r["title"],r["id"]))
    blocks,cursor=[],None
    start,skip=paging.resume(request.get("cursor"),stamp,selected)
    more=False
    for i,ed in enumerate(selected[start:],start):
        if ed not in changes:
            ensure(not (i==start and skip),"stale_cursor")
            continue
        current()
        guide,units=sources.scoped(index,{ed:scope[ed]},eligible,check)
        auth=route_documents.expected_scope(user,guide,g)
        view,records,findings=reopen(books[ed],status,snapshot,receipt,eligible,units,check)
        cards=review.cards(view,records,findings,changes[ed],tag,phrase,check)
        by_id={digest([review.VERSION,uid]):uid for uid in changes[ed]}
        documents=set()
        seen=0
        for ordinal,card in enumerate(cards):
            seen+=1
            if i==start and ordinal<skip:
                continue
            if len(blocks)==limit:
                more=True
                break
            uid=by_id[card["id"]]
            documents.update(d for pid,_ in units[uid]["evidence"] for d in guide.positions[pid]["windows"])
            proofs=[p for ref,label in card.pop("evidence") for p in pieces(view.book,ref,label)]
            ensure(proofs and len({p["key"] for p in proofs})==len(proofs),"wrong_proofs")
            blocks.append(dict(card,title=names[books[ed]["work"]],proofs=proofs))
            cursor=paging.cursor(stamp,ed,ordinal)
        ensure(i!=start or seen>=skip,"stale_cursor")
        if documents:
            ensure(route_documents.reconstruct(guide,g,*auth,sorted(documents),check).keys()==documents,
                   "incomplete_readback")
        ensure(route_documents.expected_scope(user,guide,g)==auth,"changed_scope")
        del cards,view,records,findings,guide,units
        if more:
            break
    current()
    count=sum(map(len,changes.values()))
    msg=f"与 {span} 次目录更新前相比，所查 {len(ids)} 版新增 {count} 份目前可核的机稿。"
    if selected:
        msg+=(f"本页 {len(blocks)} 份。" if blocks else "当前筛选没有匹配。")
        msg+="按版优先列出发言、反证和限定疑点。邻句仅供对照，所有判断均待核。"
    else:
        msg+="请选择有新增稿的一版或两版。暂缓稿及重新开放的旧稿不计入新增。"
    return dict(shelf=shelf,stamp=stamp,blocks=blocks,hits=[],cursor=cursor if more else None,message=msg)
