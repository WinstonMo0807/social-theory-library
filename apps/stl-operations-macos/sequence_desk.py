"""Authorized, revision-locked chapter reading in the existing Mac research desk."""
from hashlib import sha256
from pathlib import Path

from django.contrib.auth import get_user_model

from catalog.models import Work
from catalog.services.academic_reading import authorized_volume,digest,ensure
from catalog.services.academic_wiki import page_link
from catalog.services.retrieval import chapter_dialogue as logic, report_book as paging
from catalog.services.retrieval import chapter_questions
from blind_review import BASE, read, verify_directory
from chapter_catalog import allowed,MANIFEST,TRAVERSAL
from context_desk import access, artifact, guard, LABELS
from continuous_desk import pieces, describe

INVENTORY = "7f5317b15b9f4e6d0023177e04b2225dbefc9732406863c76415ce2bb600ec31"
BATCH = "1c85dbca8b0d3b6b7e0c6cae8b2b75aa2e722a356970196268dfa2cce3a1bb50"
ROLES = "0671f8ee1cfe60f843a45612b120e9242a2833e2063b016a74ff2e1895593bf3"
PLAN = "89f18ebefed10c6feebe23ae814ff71ba79165f3c751e1b848de44a38be85ca0"
RESULTS = "9b304b1188fd082fa5deb358459547a79efd1a5c6e8813bd6b2016be83fa5267"
KINDS = dict(same_range="同一区间",other_range="不同区间")
LIMITS = dict(lines=48,limits=32,pairs=10,decisions=8,questions=8,inquiries=6,units=6,unit_reviews=6,book_review=6,
              unit_first=1,unit_links=6,range_words=6,range_paths=6,section_notes=6,route_search=6,book_sources=6,
              route_impact=6,adopted_changes=6,unit_delta=6,argument_compare=1,chapter_lookups=6,chapter_threads=6)
UNCERTAIN = dict(undecided="关系或方向不确定",no_source="缺少一侧依据",incomplete="说明不完整",
                 punctuation="引据仅有标点")


def load():
    verify_directory(BASE)
    verify_directory(BASE/"sequence-1")
    index=read("sequence-1/inventory.json",INVENTORY)
    spec=read("sequence-1/"+digest(index["selected"])+".json",BATCH)
    visits=read("sequence-1/"+BATCH+".json",ROLES)
    study=read("sequence-1/dialogue-plan.json",PLAN)
    outcomes=read("sequence-1/dialogue-results.json",RESULTS)
    def code(m):
        return sha256(Path(m.__file__).read_bytes()).hexdigest()
    ensure(index["guide"]==MANIFEST and index["previous"]==TRAVERSAL and
           index["version"]==code(logic.seq) and index["protocol"]==code(logic.seq.cr) and
           study["protocol"]==code(logic) and index["model"]==study["model"] and
           spec["scope"]==visits["scope"]==study["inventory"]==INVENTORY and
           study["batch"]==visits["batch"]==BATCH and visits["state"]=="review_only" and
           study["readings"]==ROLES and outcomes["plan"]==PLAN and outcomes["state"]=="review_only",
           "stale_reading")
    return index,spec,visits,study,outcomes


def replay(book,inputs,check):
    index,spec,visits,study,outcomes=inputs
    ed=book.source["edition"]
    meta=index["books"][ed]
    slot=str(meta["ordinal"])
    audit=study["books"][slot]
    ensure(book.snapshot==audit["snapshot"] and ed==audit["edition"],"different_book")
    plan=book.plan(check,780)
    atlas=artifact(meta["atlas"])
    units=artifact(meta["units"])
    ensure(logic.seq.groups(atlas)==units,"scope")
    display={}
    lines=[]
    def fetch(handle):
        check()
        return artifact(handle,visits["replies"][handle])
    for row,stage in zip(spec["entries"],visits["entries"],strict=True):
        if row["edition"]!=ed:
            continue
        unit=units[row["index_in_book"]]
        ensure(unit["id"]==row["unit"] and row["index"] in unit["runs"] and
               stage["route"]==row["route"], "section")
        group=list(logic.recover(book,plan,atlas,row,index["model"],fetch,check))
        ensure(digest({v.row.proof["id"]:v.role for v in group})==stage["tags"],"roles")
        display[unit["id"]]=unit
        lines.extend(group)
    pairs=logic.candidates(book,lines,check)
    ensure(len(lines)==audit["lines"] and digest(pairs)==audit["candidates"],"pair_set")
    decisions,questions={},{}
    for pair in pairs:
        handle=audit["selected"].get(pair["id"])
        if not handle:
            continue
        check()
        x,y=pair["positions"]
        stamp,bound=outcomes["entries"][handle]
        raw=artifact(handle,stamp)
        value=logic.bind(book,lines[x],lines[y],index["model"],raw)
        ensure(value["input"]==handle and digest(value)==bound,"changed_decision")
        decisions[pair["id"]]=(value,raw["reply"])
        question=chapter_questions.record(book,lines[x],lines[y],index["model"],raw)
        if question:
            questions[pair["id"]]=question
    view=logic.notebook(book,[d for d,_ in decisions.values()])
    ensure(decisions.keys()==audit["selected"].keys() and
           digest(view.dependency_map())==outcomes["books"][slot],"changed_graph")
    notes=chapter_questions.notebook(book,list(questions.values()))
    ensure(set(notes.notes)=={v["id"] for v in questions.values()},"missing_question")
    return display,lines,pairs,decisions,questions


def label(unit):
    pages=f'PDF {unit["start"][0]}–{unit["end"][0]}'
    if unit["kind"]=="provisional":
        pages+=" · 暂分"
    if any(f!="image_gap" for f in unit["flags"]):
        pages+=" · 结构待核"
    if unit["gaps"]:
        pages+=" · 无文字页 "+"、".join(map(str,unit["gaps"]))
    return pages


def browse(book,title,inputs,mode,query,check):
    units,lines,pairs,decisions,questions=replay(book,inputs,check)
    if mode=="inquiries":
        from inquiry_desk import browse as dossiers
        yield from dossiers(book,title,lines,inputs,query,check)
        return
    def matches(line):
        return query in "".join(book.verify(line.row.proof))
    def detail(line):
        items=[LABELS.get(k,k) for k in line.row.signals]
        if line.flags:
            items.append(describe(line.flags))
        return " · ".join(items) or "按上下文核读"
    if mode in ("lines","limits"):
        for i,line in enumerate(lines,1):
            if not i%32:
                check()
            if mode=="limits" and not (line.role in {"限定","异议","自我修正","注释"} or
                    (logic.CUES|{"negation"}).intersection(line.row.signals)):
                continue
            if query and not matches(line):
                continue
            ref=line.row.proof
            yield dict(id=ref["id"],title=title+" · "+label(units[line.unit]),
                       kind=f"第 {i} 句 · 机器初判 {line.role}",text=detail(line),
                       proofs=list(pieces(book,ref,"原句")))
        return
    for pair in pairs:
        uid=pair["id"]
        if mode=="decisions" and uid not in decisions:
            continue
        if mode=="questions" and uid not in questions:
            continue
        check()
        a,b=pair["positions"]
        left,right=lines[a],lines[b]
        if query and not (matches(left) or matches(right) or (mode=="questions" and
                any(query in questions[uid][k] for k in ("question","statement")))):
            continue
        proofs=[]
        notes=[f"甲 第 {a+1} 句 · "+label(units[left.unit]),f"乙 第 {b+1} 句 · "+label(units[right.unit])]
        if mode=="questions":
            held=questions[uid]
            notes.extend(["机器拟问 · "+held["question"],"需要补证 · "+held["follow_up"],
                          "两处均供核读，尚无确定关系。"])
            uid=held["id"]
        elif mode=="decisions":
            decision,raw=decisions[uid]
            if decision["status"]=="candidate":
                notes += ["机器拟问 · "+raw["问题"],"甲的待核释义 · "+raw["甲意"],"乙的待核释义 · "+raw["乙意"],
                          "待核关系 · "+raw["方向"]+" · "+raw["关系"],"机器理由 · "+raw["理由"]]
                for node in decision["nodes"]:
                    proofs.extend(pieces(book,node["evidence"][0]["ref"],node["side"]+" · 所选分句"))
            else:
                notes.append("暂不连线 · "+UNCERTAIN[decision["status"]])
                if raw["问题"].strip():
                    notes.append("机器拟问 · "+raw["问题"])
                if raw["理由"].strip():
                    notes.append("机器说明，尚未核定 · "+raw["理由"])
                for name,line in (("甲",left),("乙",right)):
                    code=raw[name+"据"]
                    if code!="无":
                        _,parts=logic.cc.sections(book,[line.row])
                        proofs.extend(pieces(book,parts[code][1],name+" · 待查分句"))
            if raw["待核"].strip():
                notes.append("待查 · "+raw["待核"])
        else:
            notes.append("由原词重合与逐句初判提名，尚未确认两处关系。")
        for name,line in (("甲",left),("乙",right)):
            notes.append(name+" · "+detail(line))
            for ref,role in ((line.previous,"前句"),(line.row.proof,"原句"),(line.following,"后句")):
                if ref:
                    proofs.extend(pieces(book,ref,name+" · "+role))
        yield dict(id=uid,title=title,kind=KINDS[pair["kind"]]+" · 发言者与关系待核",text="\n".join(notes),
                   proofs=proofs)


def open_sequence(user,request):
    access(user)
    check=guard()
    check(True)
    selected=request.get("editions")
    mode=request.get("mode")
    query=request.get("query","")
    ensure(request.get("discourse") is True and request.get("view")=="sequence" and
           request.get("section")=="continuous" and type(mode) is str and mode in LIMITS and
           type(query) is str and len(query)<=500 and "\x00" not in query and type(selected) is list and
           len(selected)<=2 and all(type(v) is str for v in selected) and len(set(selected))==len(selected)
           and not set(request)-{"op","discourse","view","section","editions","query","mode","cursor","decision","focus","notebook"}
           and ("notebook" not in request or (mode=="book_review" and request.get("focus")=="notebook"))
           and ("focus" not in request or mode=="book_review")
           and ("decision" not in request or mode=="unit_first"),"request")
    query=query.strip()
    if mode=="book_review":
        if request.get("focus")=="increments":
            from increment_desk import open_increment
            return open_increment(user,request,check,LIMITS[mode])
        if request.get("focus")=="notebook":
            from evidence_notes_desk import open_notes
            return open_notes(user,request,check,LIMITS[mode])
        if request.get("focus")=="scan_pages":
            from scan_preview import open_pages
            return open_pages(user,request,check,LIMITS[mode])
        from book_review_desk import open_review
        return open_review(user,request,check,LIMITS[mode])
    if mode=="chapter_threads":
        from chapter_thread_desk import open_chapters
        return open_chapters(user,request,check)
    if mode=="book_sources":
        from compiled_sources_desk import open_sources
        return open_sources(user,request,check,LIMITS[mode])
    if mode in ("route_search","route_impact","adopted_changes"):
        from route_desk import open_readings
        return open_readings(user,request,check)
    if mode in ("units","unit_delta","unit_links","unit_reviews","unit_first","range_words","range_paths",
                "section_notes","argument_compare","chapter_lookups"):
        from ordered_units_desk import open_units
        return open_units(user,request,check)
    inputs=load()
    index,spec,_,study,_=inputs
    manifest=read("discourse-1/chapter-catalog.json",MANIFEST)["editions"]
    statuses,books=allowed(user,manifest,selected)
    pilot={s["edition"] for s in study["books"].values()} & books.keys()
    ensure(set(selected)<=pilot,"unavailable")
    titles={str(k):v for k,v in Work.objects.filter(pk__in=[books[e]["work"] for e in pilot]).values_list("pk","title")}
    def item(ed):
        rows=[r for r in spec["entries"] if r["edition"]==ed]
        n=rows[0]["run"]["start"][0]
        ref=dict(asset=books[ed]["asset"],rev=books[ed]["rev"],segments=[dict(page_number=n)])
        return dict(id=ed,title=titles[books[ed]["work"]],pilot=True,url=page_link(ref),
                    info=f'试读 {sum(r["lines"] for r in rows)} 句 · PDF {n} 起')
    shelf=sorted([item(e) for e in pilot],key=lambda v:(v["title"],v["id"]))
    eds=sorted(selected)
    version=RESULTS
    if mode=="inquiries":
        from inquiry_desk import REVIEW
        from voice_scope_desk import CATALOG
        version=digest([RESULTS,REVIEW,CATALOG])
    stamp=digest([version,str(user.pk),[books[e] for e in eds],mode,query])
    first,skip=paging.resume(request.get("cursor"),stamp,eds)
    blocks,last,more=[],None,False
    for ed in eds[first:]:
        book=authorized_volume(books[ed],statuses,check)
        span=0
        for i,block in enumerate(browse(book,titles[books[ed]["work"]],inputs,mode,query,check)):
            span+=1
            if i<skip:
                continue
            if len(blocks)>=LIMITS[mode]:
                more=True
                break
            blocks.append(block)
            last=paging.cursor(stamp,ed,i)
        ensure(skip<=span,"lost_position")
        if more:
            break
        skip=0
    fresh=get_user_model().objects.filter(pk=user.pk,is_active=True).first()
    if fresh is None:
        raise PermissionError
    ensure(allowed(fresh,manifest,selected)==(statuses,books),"scope_changed")
    check(True)
    message="选一版或两版。试读范围内逐句回看，原文和机器解释分开。" if not eds else (
        f"本批 {len(blocks)} 条。仅查试读区间。不同区间可能属于同一章，线索不能证明影响或承继。"
        +("还有下一批。" if more else "本次范围已查完。"))
    if mode=="inquiries":
        message=("本书问题按原文顺序编号。机器释义和论证关系均待核。"+message)
    return dict(shelf=shelf,hits=[],blocks=blocks,stamp=stamp,message=message,cursor=last if more else None)
