"""Staff-only reverse lookup over verified original excerpts. No model text in the response."""
from catalog.models import Work
from catalog.services.academic_links import MentionIndex, vocabulary
from catalog.services.academic_reading import authorized_volume, digest, ensure
from catalog.services.academic_wiki import page_link
from catalog.services.discovery_projection import active_generation
from catalog.services.retrieval import route_documents
from catalog.services.retrieval.route_search import ReadingGuide
from chapter_catalog import MANIFEST, read, allowed, current_operator
from continuous_desk import pieces
from context_desk import artifact
from ordered_units_desk import current
from catalog.services.retrieval.reading_dependencies import ReadingDependencies

# Private pilot snapshots are explicit, as for the existing chapter preview.
CATALOGUE = "f00477ee54f8fd8b83303433d92439148959d36313be20d002727b6f97bfd980"


def _corrections(user, books, title, query, access, guide, generation, check):
    from catalog.models import PageTextRevision
    from catalog.services.retrieval import citation_changes
    route_documents.expected_scope(user,guide,generation)
    assets = {books[ed]["asset"]:ed for ed in guide.scope if not query or
              query.isdecimal() or query.casefold() in title(ed).casefold()}
    changes = PageTextRevision.objects.filter(applied_asset_id__in=assets.keys(),confirmed=True,
                                             applied_at__isnull=False,review_only=False)
    if query.isdecimal():
        ensure(len(query)<=8 and int(query)>0,"invalid_page")
        changes=changes.filter(page_index=int(query))
    rows=list(changes.order_by("-applied_at","pk")[:7])
    dependencies=ReadingDependencies(guide,check) if rows else None
    result=[]
    for row in rows[:6]:
        check()
        ed=assets[str(row.applied_asset_id)]
        book=authorized_volume(books[ed],access,check,raw_only=True)
        detail=citation_changes.inspect(row,book,user,check)
        record=detail["report"]
        n=record["page"]
        page=book.pages[n-1]
        event=record["event"]
        change=dependencies.impact([page.key])
        history="旧修订有独立页面快照。" if record["snapshot"] else "旧修订缺少独立页面快照，已核原文件对应的旧页文字。"
        prior={"completed":"完成","dead_letter":"需人工处理","failed":"失败",
               "processing":"处理中","pending":"等待处理"}.get(event["previous"],"状态不明")
        current=event["current"]
        ok=bool(current) and all(e["status"]=="completed" and e["consumers"] and
                              all(s in ("completed","skipped") for s in e["consumers"].values())
                              for e in current)
        message = ("现行发布任务已完成。" if ok else "现行发布状态仍需核对。")
        if event["replaced"]:
            message+=f"原发布任务状态为「{prior}」，后续发布沿用校订正文。"
        message+=(f"该页文字由 {record['old_length']} 字符改为 {record['current_length']} 字符。"
                  f"选定范围内该页关联 {len(change.pages)} 项工作稿、{len(change.routes)} 条追读路径。"+history)
        edits=detail["edits"]
        if any(x.coarse for x in edits):
            message+="本页较长，仅标出改动的外部范围，需核整页。"
        else:
            message+=(f"逐字对齐找到 {len(edits)} 处差异，其中 {sum(e.whitespace for e in edits)} 处仅涉及空白。"
                      "对齐位置供核读，旧引据仍按原修订保留。")
        refs=[]
        for edit,a,b in citation_changes.samples(edits,page.text):
            start,stop=edit.before
            x,y=edit.after
            label=f"改动附近 · 旧 [{start}, {stop}) → 现 [{x}, {y})"
            refs.extend(pieces(book,book.evidence([(n,a,b)]),label))
        if refs:
            message+=f"列出 {len(refs)} 处互不重叠的现行原文供检查。"
        result.append(dict(id=digest([row.pk,record]),title=title(ed),kind=f"已采用勘误 · PDF 第 {n} 页",
                           text=message,proofs=refs))
    msg = "只核对当前文件已采用的勘误，工作稿计数仅限本次选择。未重试任务或修改原文。"
    if len(rows)>6:
        msg += "仅显示最近六项，可指定书名或 PDF 页码缩小范围。"
    if not rows:
        msg += "所选范围内没有匹配记录。"
    return result,msg


def open_readings(user, request, check):
    ensure(not request.get("cursor") and "decision" not in request,"read_only")
    user = current_operator(user)
    selected = request["editions"]
    query = request.get("query","").strip()
    preview = request["mode"] == "route_impact"
    edition_list = read("discourse-1/chapter-catalog.json",MANIFEST)["editions"]
    access, books = allowed(user,edition_list,selected)
    from chapter_thread_desk import current as chapter_state
    page,log,_,_,_ = current()
    report = artifact(CATALOGUE)
    head,chapter=chapter_state()
    ensure(chapter and report["protocol"]=="ordered-reading-1" and
           report["preview"]==head["checkpoint"],"rebuild_required")
    units=chapter[1][2]
    identity = report["identity"]
    generation = active_generation()
    ensure(report["state"]=="private_diagnostic" and identity["units"]==page["checkpoint"] and
           str(generation.pk)==identity["generation"] and
           all(identity["scope"].get(ed)==i["revision"] for ed,i in books.items()),"rebuild_required")
    works = {item["work"] for item in books.values()}
    def validate():
        check(True)
        latest,live=chapter_state()
        ensure(live and latest==head and allowed(current_operator(user),edition_list,selected)==(access,books)
               and current()[:2]==(page,log) and generation==active_generation()
               and MentionIndex(vocabulary(works)).fingerprint==identity["vocabulary"],"changed_reading")
    validate()
    titles = {str(k):title for k,title in Work.objects.filter(pk__in=works).values_list("pk","title")}
    def title(ed):
        return titles[books[ed]["work"]]
    def item(ed):
        book = books[ed]
        compiled = ed in units["books"]
        info = "有二读稿，可作出发文献" if compiled else "与出发文献同时选取可查对读线索"
        ref = dict(asset=book["asset"],rev=book["rev"],segments=[dict(page_number=1)])
        return dict(id=ed,title=title(ed),pilot=compiled,info=info,url=page_link(ref))
    scope = {ed:books[ed]["revision"] for ed in sorted(selected or books)}
    shelf = sorted((item(ed) for ed in books),key=lambda r:(r["title"],r["id"]))
    stamp = digest([CATALOGUE,scope,request["mode"],query,str(user.pk),page["checkpoint"],log["checkpoint"]])
    def volumes(wanted):
        for ed in sorted(wanted):
            check()
            yield artifact(*report["entries"][ed])
    blocks = []
    msg = "输入理论问题或几个相关词。不选书时查授权馆藏，选书后只看范围内的原文和关联。"
    if preview:
        msg = "输入问题或原词，预查核引修改的影响。只计算已选范围，不执行撤回。"
    if request["mode"]=="adopted_changes":
        guide = ReadingGuide(volumes,scope,identity["generation"],check)
        blocks,msg=_corrections(user,books,title,query,access,guide,generation,check)
    elif query:
        guide = ReadingGuide(volumes,scope,identity["generation"],check)
        offers, _ = route_documents.resolve(user,guide,generation,query,check,limit=6)
        dependencies = ReadingDependencies(guide,check) if preview and offers else None
        loaded = {}
        def excerpt(pid,label):
            ref = guide.positions[pid]["proof"]
            ed = ref["edition"]
            ensure(ed in scope,"unselected_book")
            if ed not in loaded:
                loaded[ed] = authorized_volume(books[ed],access,check,raw_only=True)
            return list(pieces(loaded[ed],ref,label))
        for offer in offers:
            check()
            src = guide.positions[offer.via]["proof"]["edition"]
            dst = guide.positions[offer.excerpt]["proof"]["edition"]
            evidence = excerpt(offer.excerpt,"问题匹配原文")
            heading = title(dst)
            kind = "二读摘录"
            description = "请核对谁在说话、前提和反例。"
            if offer.link:
                heading += " · 回查《"+title(src)+"》"
                kind = "异处同词" if src==dst else "跨版同词"
                evidence.extend(excerpt(offer.via,"同词出发原文"))
                description = "同一写法可能含义不同。发言、比较条件及学术关系待核。"
            if offer.split:
                kind += " · 已按原页回切"
            if preview:
                change = dependencies.impact([offer.excerpt])
                windows = dependencies.impact([offer.document])
                affected = {guide.positions[k]["proof"]["edition"]
                            for rid in change.routes for k in dependencies.endpoints[rid]}
                names = sorted(title(ed) for ed in affected)
                kind = "原文撤回预查 · " + kind
                direct={path["unit"] for path in guide.paths[offer.excerpt] if not path["edge"]}
                ensure(direct<=change.pages,"unbound_source")
                description = (
                    f"这处原文被 {len(direct)} 项工作稿直接选用。"
                    f"连同上下文和对读，暂撤原文需重核 {len(change.pages)} 项工作稿，"
                    f"停用 {len(change.routes)} 条追读路径。涉及 {len(names)} 版，"
                    + "、".join(names[:3]) + ("等。" if len(names)>3 else "。") +
                    f"只撤对应检索窗口会停用 {len(windows.routes)} 条路径，保留原书出处。")
            blocks.append(dict(id=digest([stamp,offer.document,offer.excerpt]),title=heading,
                               kind=kind,text=description,proofs=evidence))
        msg = (f"查了 {len(scope)} 版范围内的 {len(guide.positions)} 处已编材料，最多显示六处。"
               "只查原文用词，机器释义不参与匹配。新增摘录已纳入，对读线索沿用此前核对范围。")
        if preview:
            msg += "仅预查选定范围内的工作稿和路径，未执行撤回。不同条目可能共用同一来源。"
        if not blocks:
            msg += "没有找到同时符合条件的原文。未编材料仍可走全文检索。"
        if query.startswith(('"','“')):
            msg = "逐字查找请使用原文检索。这里不扩展引号开头的查询。"
    validate()
    return dict(shelf=shelf,stamp=stamp,blocks=blocks,hits=[],message=msg,cursor=None)
