"""Select at most two currently readable editions. Only open their source pages."""
from uuid import UUID
from django.contrib.auth import get_user_model
from django.conf import settings

from catalog.models import Asset, Work
from catalog.services.academic_reading import authorized_volume, digest, ensure
from catalog.services.academic_wiki import page_link
from catalog.services.retrieval.academic_exact import live_scope
from catalog.services.retrieval import chapter_map as cm, chapter_gap
from blind_review import BASE, read, verify_directory
from context_desk import access, artifact, guard

MANIFEST = "487610d380290ced5f746d86c7b1c708d9941681a71b4eed8897e171956fef0e"
GAPS = "89f9a8ffbd7eaa3c997b7b538d76cf68bdec3733090f8091f6efd12c67ee6205"
TRAVERSAL = "d19b40bea3d44c51c544ecd6208e123ac815fec761d616a91cbeb5ad438ccc90"
FLAGS = dict(unassigned="无所属标题", shared_start="同处多标题", title_unmatched="页首与章题不符",
             inferred="推定边界", structure_review="结构待核")
KINDS = dict(chapter="章", section="节", part="部", references="参考文献", appendix="附录",
             preface="前言", unassigned="未归组", provisional="暂分", observed="观察分界")


def allowed(user, manifest, selected):
    access(user)
    who,statuses,items = live_scope(user,None)
    books = {v["edition"]:v for v in items if v["edition"] in manifest and
             all(manifest[v["edition"]]["source"].get(k)==w for k,w in v.items())}
    ensure(who and set(selected)<=books.keys(), "unavailable_source")
    return statuses,books


ORIGINAL_GAPS = "fcd45e925e46944e82e5b91aa750a3dfcaeafce971af61252b77eb8a26bf5ace"
GAP_FILTERS = ("#文字层","#重复","#前后有文","#浅色","#采样全白")


def original_pages(book,entry,pages):
    """A separate local receipt. Do not expand a reader's edition selection."""
    mapping=artifact(ORIGINAL_GAPS)
    ensure(mapping["prior"]==GAPS and mapping["protocol"]=="original-gap-links-1"
           and mapping["review"] is None,"stale_gap_mapping")
    result=artifact(mapping["editions"][book.source["edition"]])
    rows=result["pages"]
    ensure(result["snapshot"]==book.snapshot and result["asset"]==book.source["asset_hash"]
           and result["previous"]==entry[1] and result["human_review"] is None
           and [(p["page"],p["n"]) for p in rows]==[(p["page"],p["n"]) for p in pages],
           "stale_original")
    return {p["n"]:p for p in rows}


def gap_note(row,measurement):
    labels=set()
    if row["glyphs"]:
        labels.add("#文字层")
    notes=[]
    if measurement["same"]:
        labels.add("#重复")
        numbers="、".join(map(str,measurement["same"]))
        notes.append(f"去掉空白后，文字层与同版第 {numbers} 页相同。先辨认是否为重复标记。")
    left,right=measurement["left"],measurement["right"]
    if left and right:
        labels.add("#前后有文")
        notes.append(f"前后有文字的是第 {left}、{right} 页。中间 {measurement['run']} 页须单独核对，不能拼接成引文。")
    if measurement["kind"]=="white_sample":
        labels.add("#采样全白")
        notes.append("原件灰度采样全白，仍需核实原图。")
    elif measurement["kind"]=="variable" and not row["dark"]:
        labels.add("#浅色")
        notes.append("未检出深色像素，但原件采样有灰度变化，注意浅色图文。")
    return labels,"".join(notes)


def page_review(book, plan, title, query, check, entry):
    if entry is None:
        ensure(not plan["blank"],"missing_pages")
        return []
    report = artifact(*entry)
    ensure(report["snapshot"]==book.snapshot and report["asset"]==book.source["asset_hash"]
           and report["version"]==chapter_gap.VERSION,"stale_pdf")
    pages = [v for v in report["rows"] if not v["control"]]
    ensure([v["n"] for v in pages]==plan["blank"],"missing_page")
    asset = Asset.objects.get(pk=book.source["asset"])
    path, stamp = chapter_gap.fingerprint(asset.file.path,settings.MEDIA_ROOT,report["asset"],check)
    measures=original_pages(book,entry,pages)
    blocks = []
    for r in sorted(pages,key=lambda v:(v["inside"]<500,not v["glyphs"],v["n"])):
        check()
        n = r["n"]
        page = book.pages[n-1]
        ensure(page.key==r["page"] and page.checksum==r["page_hash"] and not page.text.strip(),"changed_page")
        labels,note=gap_note(r,measures[n])
        if query and query!=str(n) and query not in labels:
            continue
        text = (f"当前修订无可检索文字。PDF 文字层提取 {r['glyphs']} 个非空白字符，"
                f"页内深色像素 {r['inside']} 个。请核实图像、版面和页边标记。")
        if "poppler" in r:
            text += f"另一渲染器测得 {r['poppler']['inside']} 个。"
        text += note
        priority = "优先看图" if r["inside"]>=500 else ("先核文字层" if r["glyphs"] else "查看原页")
        k = digest([book.snapshot,page.key,r["raster"]])
        link = page_link(dict(asset=book.source["asset"],rev=book.source["rev"],segments=[dict(page_number=n)]))
        blocks.append(dict(id=k,title=f"{title} · PDF 第 {n} 页",kind=priority,text=text,
                           proofs=[dict(key=k,url=link,exact="",role="看原图",voice="仅有页级定位",
                                        page=n,edition=book.source["edition"])]))
    ensure(stamp==chapter_gap.signature(path), "file_changed")
    return blocks


def routes(book,outline,title,query,check):
    from catalog.services.retrieval import chapter_routes as cr
    groups,unresolved = cr.groups(book,outline,check,query)
    def proof(ref,role,key):
        exact, = book.verify(ref)
        seg, = ref["segments"]
        return dict(key=key,url=page_link(ref),exact=exact,role=role,
                    voice=f"页内字符 [{seg['start']}, {seg['end']})",page=seg["page_number"],
                    edition=ref["edition"],start=seg["start"],end=seg["end"])
    blocks = []
    for group in groups:
        check()
        heading = group["title"]
        proofs = [proof(heading,"目标章题",heading["id"])]
        for row in group["notes"]:
            marker, = row["marker"]["segments"]
            proofs.append(proof(row["context"],f"提及章号 · 字符 {marker['start']} 起",row["id"]))
        for row in group["hits"]:
            proofs.append(proof(row["context"],"目标区间的原词",row["literal"]["id"]))
        first,last = group["start"][0],group["end"][0]
        note = (f"PDF 第 {first} 至 {last} 页 · {len(group['notes'])} 处提及。"
                "章号可能指别的书，也可能出现在目录或注文中。")
        if query:
            note+=f"区间内 {len(group['hits'])} 页有原词，每页只列首处。"
        if group["gaps"]:
            note+="无正文页请看原图。"
        blocks.append(dict(id=heading["id"],title=title+" · "+proofs[0]["exact"],
                           kind="按章号回查 · 指代待核",text=note,proofs=proofs))
    summary = (f"未连线的章号中，重号 {unresolved['ambiguous']} 处，"
               f"结构待核 {unresolved['unverified']} 处，找不到对应章题 {unresolved['missing']} 处。")
    return blocks,summary


def render(item, receipt, statuses, title, query, check, gaps=None, route_notes=None, progress=None, branch=None):
    book = authorized_volume(item,statuses,check)
    plan = book.plan(check,780)
    if gaps is not None:
        return page_review(book,plan,title,query,check,gaps.get(item["edition"]))
    row = artifact(*receipt["segmentation"])
    outline = cm.intervals(book,plan,row,check)
    outline["pointers"] = list(cm.pointers(book,outline,check))
    ensure(digest(outline)==receipt["atlas"], "outline_changed")
    if route_notes is not None:
        blocks,summary = routes(book,outline,title,query,check)
        route_notes.append(f"{title}（{item['edition'][:8]}）　"+summary)
        return blocks
    checkpoints = None
    if progress is not None:
        from ordered_desk import reopen
        checkpoints = reopen(progress, book, plan, outline, check, branch)
    visited = {}
    if checkpoints is None:
        key = receipt["ledger"]
        folder = BASE / "continuity-1"
        if folder.exists() or folder.is_symlink():
            verify_directory(folder)
            path = folder / "ledger.json"
            if path.exists() or path.is_symlink():
                updated = read("continuity-1/ledger.json", TRAVERSAL)
                ensure(updated["prior"] == MANIFEST and updated["state"] == "review_only", "stale_ledger")
                candidate = updated["editions"].get(item["edition"])
                if candidate:
                    ensure(candidate["old"] == key and candidate["snapshot"] == book.snapshot, "wrong_history")
                    key = candidate["ledger"]
        ledger = artifact(key)
        ensure(ledger["snapshot"]==book.snapshot, "wrong_ledger")
        visited = dict(ledger["visited"])
        ensure(len(visited)==len(ledger["visited"]) and
               all(plan["parts"][i]["proof"]==k for i,k in visited.items()), "wrong_window")
    heads = {h["id"]:h["title"] for h in book.headings}
    result = []
    for ordinal, r in enumerate(outline["runs"]):
        check()
        part = plan["parts"][r["first"]]
        ref = r["title"]
        if not ref:
            n,a,b = part["ranges"][0]
            ref = book.evidence([(n,a,min(b,a+80))])
        exact, = book.verify(ref)
        heading = heads.get(r["group"],"")
        if query and query not in heading and query not in exact:
            continue
        first, stop = r["first"], r["stop"]
        count = sum(i in visited for i in range(first,stop))
        detail = [f"PDF 第 {r['start'][0]} 至 {r['end'][0]} 页 · {r['slots']} 个句段",
                  f"{stop-first} 个窗口中 {count} 个有试读记录，均待核"]
        previews = []
        if checkpoints is not None:
            detail[-1], previews = checkpoints[ordinal]
        if r["gaps"]:
            detail.append("无可检索文字的页　"+"、".join(map(str,r["gaps"])))
        if r["empty"]:
            detail.append(f"{len(r['empty'])} 个窗口无可判句")
        status = " · ".join(FLAGS[x] for x in r["flags"]) or "章题已对上"
        result.append(dict(id=digest([book.snapshot,first]),title=title+" · "+(heading or "未归组文字"),
                           kind=KINDS.get(r["kind"],"分段")+" · "+status,text="\n".join(detail),
                           proofs=[dict(key=ref["id"],url=page_link(ref),exact=exact,role="回原页",
                                        voice="页首章题" if r["title"] else "区间起点",
                                        page=r["start"][0],edition=item["edition"]), *previews]))
    return result


def current_operator(user):
    actor = get_user_model().objects.filter(pk=user.pk, is_active=True).first()
    if actor is None:
        raise PermissionError
    access(actor)
    return actor


def open_catalog(user,request):
    access(user)
    check = guard()
    check(True)
    selected = request.get("editions",[])
    q = request.get("query","")
    images = request.get("gaps",False)
    inbound = request.get("routes",False)
    terms = request.get("usages",False)
    ensure(request.get("section")=="atlas" and request.get("discourse") is True and
           type(selected) is list and len(selected)<=2 and all(type(k) is str for k in selected) and
           len(set(selected))==len(selected) and type(q) is str and len(q)<=500 and
           all(type(flag) is bool for flag in (images,inbound,terms)) and sum((images,inbound,terms))<=1 and
           "\x00" not in q and not set(request)-{"op","discourse","section","editions","query","gaps","routes","usages"},
           "bad_request")
    verify_directory(BASE)
    verify_directory(BASE/"discourse-1")
    manifest = read("discourse-1/chapter-catalog.json",MANIFEST)["editions"]
    statuses,books = allowed(current_operator(user),manifest,selected)
    gaps = None
    if images:
        ensure(not q.strip().startswith("#") or q.strip() in GAP_FILTERS,"bad_gap_filter")
        data = read("discourse-1/chapter-gaps.json",GAPS)
        gaps = {ed:(k,s) for ed,k,s in data["entries"] if ed in books}
    titles = {str(k):t for k,t in Work.objects.filter(pk__in=[v["work"] for v in books.values()])
              .values_list("pk","title")}
    shelf, blocks = [], []
    notes = [] if inbound else None
    progress = branch = None
    whole = not (images or inbound or terms) and q.strip().split(maxsplit=1)[:1] == ["#全书"]
    if whole:
        q = q.strip()[len("#全书"):].strip()
    if selected and terms:
        from ordered_desk import usages
        blocks = usages(selected,books,manifest,statuses,titles,q,check,authorized_volume)
    elif selected and not (images or inbound):
        from ordered_desk import latest, notice
        progress = latest()
        if whole and progress:
            from ordered_desk import compilation
            branch = compilation(progress)
    for ed, item in books.items():
        title = titles[item["work"]]
        url = page_link(dict(asset=str(UUID(item["asset"])), rev=str(UUID(item["rev"])),
                             segments=[dict(page_number=1)]))
        info = "核对章题" if gaps is None else ("有原页待查" if ed in gaps else "无此类页")
        shelf.append(dict(id=ed,title=title,info=f"版本 {ed[:8]} · "+info,url=url))
        if ed in selected and not terms and (not whole or branch):
            blocks.extend(render(item,manifest[ed],statuses,title,q.strip(),check,gaps,notes,progress,branch))
    ensure(allowed(current_operator(user),manifest,selected)==(statuses,books), "changed_scope")
    check(True)
    msg = (f"选中 {len(selected)} 版，共 {len(blocks)} 个区间。按章题或所列起点文字筛选。"
           "按相邻标题分段，子节单列。章题相符不表示已经读完。" if selected else
           "在左边选择一版或两版，核对原页、章题和试读进度。")
    if images:
        msg = (f"所选范围显示 {len(blocks)} 页。输入 PDF 页码或 {'、'.join(GAP_FILTERS)}。采样只用于安排核页次序。"
               if selected else "选择一版或两版查看无正文页，打开 PDF 判断是否有图表或漏字。")
    if inbound:
        msg = (f"显示 {len(blocks)} 个被提及的章题。按同版章号列出邻近原文，所指和论证关系须另核。"
               "输入原词只查目标章题之后、下一标题之前的页内连续文字，子节另列在章题清单。"
               +"\n"+"\n".join(notes) if selected else "选择一版或两版，从章题回查书中提及该章号的原文。")
    stamp = GAPS if images else MANIFEST
    if terms:
        msg = (f"所选 {len(selected)} 版，找到 {len(blocks)} 处界定或命名线索。"
               "按词形对读，保留原句和相邻语境。没有命中仍可能有其他说法。" if selected else
               "选择一版或两版，核对原文中的界定和命名。输入原词可缩小范围。")
        stamp = digest([MANIFEST,selected,q,[row["id"] for row in blocks]])
    if whole:
        msg = "选一版或两版查看全书初读和二读。" if not selected else "本机尚无全书编纂回执。"
        if branch:
            ensure(latest()==progress and compilation(progress)==branch, "changed_compilation")
            stamp = branch[0]["checkpoint"]
            msg = f"本次列出 {len(blocks)} 个区间。章内统计包含子节。待核稿不计为学术定稿。"
            for ed in selected:
                data = artifact(branch[1]["books"][ed])
                counts = data["summary"]["counts"]
                msg += (f'\n{titles[books[ed]["work"]]}（{ed[:8]}）全书 {counts["lines"]} 句，'
                        f'未初读 {counts["need_first"]} 句，初读后待二读 {counts["need_second"]} 句，'
                        f'已二读 {counts["second"]} 句。')
            ensure(allowed(current_operator(user),manifest,selected)==(statuses,books), "changed_scope")
            check(True)
    elif progress is not None:
        msg += notice(progress)
        stamp = progress[0]["checkpoint"]
    if not (images or inbound or terms or whole):
        msg += " 输入 #全书 查看两遍进度和待二读原句，可在空格后加章题。"
    return dict(shelf=sorted(shelf,key=lambda r:(r["title"],r["id"])),hits=[],blocks=blocks,
                stamp=stamp,message=msg)
