"""Portable public-source machine drafts. Visible only to an authorized local reviewer."""
from catalog.services.research.edition_labels import publications
from catalog.services.academic_reading import digest, ensure
from catalog.services.academic_wiki import page_link
from catalog.services.research import book_review, reading_alternatives, scan_dependencies, scan_queue
from catalog.services.research import selected_notebook as notes
from catalog.services.retrieval import report_book as paging
from catalog.services.retrieval.academic_exact import live_scope
from blind_review import BASE, last, read, verify_directory
from book_review_desk import reopen
from chapter_catalog import MANIFEST, allowed, current_operator
from context_desk import artifact
from continuous_desk import pieces
from ordered_desk import compilation, latest


def scope(user, manifest, selected):
    actor = current_operator(user)
    _, books = allowed(actor, manifest, selected)
    _, statuses, sources = live_scope(None, None)
    public = {s["edition"]:s for s in sources if s["access"]=="public"
              and books.get(s["edition"])==s}
    ensure(set(selected)<=public.keys(), "unavailable_edition")
    titles = {ed:card["caption"] for ed,card in publications(public,statuses).items()}
    return statuses,public,titles


def heads():
    return last(BASE/book_review.STATUS),last(BASE/scan_dependencies.STATUS)


def open_notes(user, request, check, limit):
    verify_directory(BASE)
    verify_directory(BASE/"discourse-1")
    selected = sorted(request["editions"])
    query = request.get("query","").strip()
    exporting = "notebook" in request
    if exporting:
        payload = request["notebook"]
        ensure(type(payload) is dict and set(payload)=={"stamp","keys"} and selected and
               "cursor" not in request,"bad_export")
        keys = notes.selected(payload["keys"])
    manifest = read("discourse-1/chapter-catalog.json",MANIFEST)["editions"]
    statuses,books,titles = scope(user,manifest,selected)
    snapshot = latest()
    active = compilation(snapshot) if snapshot else None
    head,layout = heads()
    ensure(active and head and layout,"missing_knowledge")
    branch,receipt = active
    report = artifact(head["checkpoint"])
    book_review.active(branch,head,report)
    visible = reading_alternatives.usable(report,layout,artifact(layout["checkpoint"]),
                                         scan_dependencies.VERSION,scan_queue.INDEX)
    stamp = digest([notes.VERSION,notes.reading_attribution.VERSION,notes.scope_evidence.VERSION,
                    str(user.pk),branch["checkpoint"],head,layout,query,
                    [(books[ed],titles[ed]) for ed in selected]])
    if exporting:
        ensure(payload["stamp"]==stamp,"stale_selection")
    start,skip = paging.resume(request.get("cursor"),stamp,selected)
    blocks,chosen,more,cursor = [],[],False,None
    fragments,parents = {},{}
    for pos,ed in enumerate(selected[start:],start):
        check()
        item = books[ed]
        part = artifact(receipt["books"][ed])
        ensure(part["edition"]==ed,"wrong_edition")
        if not part["summary"]["counts"]["drafts"]:
            continue
        records=[]
        review = reopen(item,statuses,part,snapshot[1]["index"][ed],visible,check,records)
        findings=notes.reading_attribution.assess(review.book,part,records,artifact,check)
        for i,card in enumerate(notes.cards(review,titles[ed],query,check,findings,records)):
            if exporting:
                if card["id"] in keys:
                    chosen.append(card)
                    for ref,_ in card["evidence"]:
                        rid=ref["id"]
                        parent=review.lines[review.parents[rid]]
                        ensure(parents.setdefault(rid,parent)==parent,"different_parent")
                        if rid not in fragments:
                            review.book.verify(parent)
                            fragments[rid]=review.book.verify(ref)
                continue
            if pos==start and i<skip:
                continue
            if len(blocks)==limit:
                more=True
                break
            proofs=[p for ref,role in card.pop("evidence") for p in pieces(review.book,ref,role)]
            blocks.append(dict(card,proofs=proofs))
            cursor=paging.cursor(stamp,ed,i)
        del review, records, findings
        if more:
            break
    if exporting:
        result = dict(stamp=stamp,keys=keys,markdown=notes.render(
            chosen,keys,fragments=fragments,parents=parents))
    else:
        shelf=[]
        for ed,item in books.items():
            check()
            row=artifact(receipt["books"][ed])
            ensure(row["edition"]==ed,"wrong_edition")
            has_reading=bool(row["summary"]["counts"]["drafts"])
            shelf.append(dict(id=ed,title=titles[ed],pilot=has_reading,
                              info="有工作稿，选中后复核" if has_reading else "暂无工作稿",
                              url=page_link(dict(asset=item["asset"],rev=item["rev"],segments=[dict(page_number=1)]))))
        hint = "选一版或两版公开馆藏，逐稿勾选。保留问题、机器释义及原页定位，未核发言者。"
        if selected:
            hint = ("只列公开来源的工作稿。图文暂缓或直接依据仅有标题的稿件，请回全部工作稿复核。"
                    "跨页勾选仅在同一次筛选内保留。")
        result = dict(shelf=sorted(shelf,key=lambda r:(not r["pilot"],r["title"],r["id"])),
                      stamp=stamp,blocks=blocks,cursor=cursor if more else None,hits=[],message=hint)
    check(True)
    ensure(scope(user,manifest,selected)==(statuses,books,titles) and latest()==snapshot
           and compilation(snapshot)==active and heads()==(head,layout),"stale_notebook")
    check(True)
    return result
