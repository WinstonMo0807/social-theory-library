"""Read-only editorial context. Local findings never become model input."""
import re

from catalog import models as m
from .intelligent_evidence import tokens, CIRCUMSTANCE
from .publication_eligibility import public_editions


def path_context(src, path):
    from catalog.path_editor import dependency_report
    from .reading_paths import reading_path_stage_groups
    groups = reading_path_stage_groups(path)
    report = dependency_report(groups)
    src.stamps.append([str(path.pk), report["active_count"], report["problems"]])
    for issue in report["problems"][:3]:
        src.notes.append(issue["detail"])
    titles = {}
    items = path.items.filter(status="active").select_related("work", "node", "stage").order_by("reading_order","pk")
    for item in items:
        src.track(item)
        title = item.work.title if item.work_id else item.node.canonical_name_zh if item.node_id else item.chapter_title
        key = item.stage.name if item.stage_id else item.stage_name
        titles.setdefault(key, []).append(title)
        if item.work_id:
            src.in_path.add(str(item.work_id))
        if len(titles[key]) <= 3:
            src.add("local", "已选 · "+key, title, private=True)
    if report["problems"]:
        src.path_blocked = True
        src.notes.insert(0, "请先修正先修关系，再安排新的阅读位置。")
        return
    for stage in path.stages.order_by("position","pk"):
        src.track(stage)
        src.positions.append((stage.name,stage.description,stage.learning_questions,titles.get(stage.name,[])))
        if len(src.positions)<=6:
            src.add("stage", "阅读阶段", stage.name, private=path.status!="published")
    src.add("goal", "阅读目标", path.learning_goal, private=path.status!="published")
    if src.task=="reading":
        from django.db.models import Q
        themes=path.topics.filter(editorial_status="published").values_list("pk",flat=True)
        match=Q(work__topic_relations__topic_id__in=themes,work__topic_relations__review_status="approved")
        if path.primary_discipline_id:
            match |= Q(work__discipline_relations__discipline_id=path.primary_discipline_id,
                       work__discipline_relations__review_status="approved")
        candidates=public_editions().filter(match).exclude(work_id__in=src.in_path).order_by("-is_primary","pk").distinct()
        seen=set()
        for edition in candidates[:16]:
            if edition.work_id in seen:
                continue
            seen.add(edition.work_id)
            title=(edition.active_catalog_revision.snapshot.get("work") or {}).get("title")
            src.track(edition)
            src.add("candidate","同主题或学科",title,url=f"/admin/library/works/{edition.work_id}?edition={edition.pk}")
            if len(seen)==4:
                break
    covered=" ".join(t for group in titles.values() for t in group)
    for name,_,questions,current in src.positions[:6]:
        if not current:
            src.notes.append(f"“{name}”还没选材料。")
        for question in (questions or [])[:2]:
            if isinstance(question,str) and not tokens(question)&tokens(covered):
                src.notes.append(f"现有题名看不出能否回答“{question[:60]}”。")


def suggest_position(src, title):
    if not title or src.path_blocked or not src.positions:
        return
    scored=[]
    for n,(name,description,questions,current) in enumerate(src.positions):
        if title in current:
            src.notes.append(f"“{title}”已在“{name}”中。请核对是否为不同版本。")
            return
        matches=tokens(title)&tokens(" ".join([name,description,str(questions)]))
        if matches:
            scored.append((len(matches),n,name,sorted(matches)[0],current))
    if scored:
        _,_,name,term,current=max(scored,key=lambda rank:(rank[0],-rank[1]))
        place=f"放在《{current[-1]}》之后" if current else "作为第一项"
        src.notes.insert(0,f"可试放在“{name}”，{place}。题名与阶段目标都提到“{term}”，请核对内容和先修要求。")
    else:
        src.notes.append("题名与各阶段目标没有明显重合，请补充章节或阅读问题。")


def reader(src, edition, asset, section):
    if section not in {"file","reader","ocr","outline","publication"}:
        return
    if section in {"file","reader","publication"}:
        files=edition.assets.order_by("kind","-is_current","-updated_at")
        digests={}
        current=set(edition.assets.filter(is_current=True).values_list("pk",flat=True))
        for item in files[:16]:
            src.track(item)
            state=item.get_status_display()+" · "+item.get_validation_status_display()
            if item.source_asset_id and item.source_asset_id not in current:
                state+=" · 来源已更换"
            if item.sha256 and item.sha256 in digests:
                state+=" · 与"+digests[item.sha256]+"内容相同"
            if item.sha256:
                digests[item.sha256]=item.get_kind_display()
            src.add("local",item.get_kind_display(),state,private=True,
                    url=f"/admin/library/works/{edition.work_id}/files?edition={edition.pk}")
        if asset:
            live=public_editions().filter(pk=edition.pk,active_catalog_revision__reader_asset=asset)
            visible=live.exists() and asset.access_status in {"public","registered"}
            indexed=bool(visible and asset.current_source and live.filter(
                active_catalog_revision__document_revision=asset.current_source,active_catalog_revision__fulltext_ready=True).exists())
            access="已登录的读者" if asset.access_status=="registered" else "有阅读权限的读者"
            src.notes.append(f"{access}可打开本版和请求下载。" if visible else "这份文件尚未作为当前阅读版本开放。")
            src.notes.append("全文和原页定位已有对应版本。" if indexed else "本版的全文检索和原文定位还未就绪。")
            if not asset.cloud_objects.filter(status="ready").exists():
                src.notes.append("未查到可用的云端副本，访问速度取决于源站。")
    if not asset or section=="publication":
        return
    previous=None
    for number,label in asset.pages.exclude(printed_label="").order_by("index").values_list("index","printed_label").iterator(chunk_size=256):
        text=label.strip()
        if not re.fullmatch(r"[0-9]{1,6}",text):
            if re.fullmatch(r"[IVXLCDMivxlcdm]+",text) and previous is None and number<=5:
                src.notes.append("前置页使用罗马数字，请与正文分开校准。")
            previous=None
            continue
        offset=int(text)-number
        if previous is not None and offset!=previous:
            src.add("local","页码偏移变化",f"PDF 第 {number} 页标为 {text}，按前一段应为 {number+previous}。",
                    private=True,url=f"/admin/library/assets/{asset.pk}/page-mapping")
            src.notes.append(f"请从 PDF 第 {number} 页开始核对页码。")
            break
        previous=offset
    if section in {"ocr","outline","reader"}:
        from django.db.models import Q
        suspects=list(asset.pages.filter(Q(confidence__lt=.75)|Q(text="")).order_by("index").values_list("index",flat=True)[:6])
        if suspects:
            src.notes.append("优先核对文字较少或置信度较低的页码（PDF） "+ "、".join(map(str,suspects))+"。")


def book_impact(src, edition):
    from .knowledge_publication import confirmed_bundle_links
    from .edition_file_workspace import impact_rows
    links=confirmed_bundle_links(edition,include_editorial_draft=True)
    types={"person":(m.Person,"preferred_name","人物"),"topic":(m.Topic,"name","主题"),
           "knowledge_node":(m.KnowledgeNode,"canonical_name_zh","理论与概念"),
           "theory_school":(m.TheorySchool,"name","流派"),"publisher":(m.PublisherAuthority,"canonical_name","出版社")}
    for key,(cls,field,title) in types.items():
        ids=[pk for kind,pk in links if kind==key]
        if ids:
            names=list(cls.objects.filter(pk__in=ids).order_by(field).values_list(field,flat=True)[:8])
            src.add("local",f"已确认关联 · {title}（{len(ids)}）","、".join(names),private=True)
    refs=impact_rows(edition,None)
    if refs.exists():
        src.notes.append(f"有 {refs.count()} 条馆藏依据指向本版文件。更换文件前请核对原页。")
    if links:
        src.notes.append(f"本版有 {len(links)} 个已确认关联。请在发布预览中核对公开范围。")


def entity_impact(src,kind,row):
    from .shared_curation import sources
    if kind not in {"scholar","topic","node"}:
        return
    curation=m.EvidenceCuration.objects.filter(object_type=kind,object_id=row.pk).first()
    if not curation:
        return
    src.track(curation)
    refs=list(m.EvidenceCurationReference.objects.filter(curation=curation).order_by("pk"))
    retained=0
    for source_kind in ("span","passage"):
        revision={getattr(ref,source_kind+"_id"):ref.document_revision_id for ref in refs if getattr(ref,source_kind+"_id")}
        for item in sources(source_kind,public=True).filter(pk__in=revision).select_related("page__asset__edition__active_catalog_revision"):
            active=item.page.asset.edition.active_catalog_revision
            if active and active.document_revision_id==revision[item.pk] and not getattr(item,"is_stale",False):
                retained+=1
    src.notes.append(f"已登记 {len(refs)} 条原文引用，匿名读者可核对 {retained} 条。")
    if retained!=len(refs):
        src.notes.insert(0,"部分原文已换版或读者不可见，请打开原文策展检查。")
    src.add("local","原文策展","查看原文和关联范围",private=True,url=f"/admin/preview/evidence/{kind}/{row.pk}")


def issue_context(src,issue):
    from .editorial_issues import issue_draft_payload, edit_version
    from .issue_publication_review import checks
    from .editorial_blocks import block_references
    draft=issue_draft_payload(issue)
    # Imported analysis blocks may predate the references field. Inspect a copy only.
    draft={**draft,"body_blocks":[{**b,"references":b.get("references") or []}
           if b.get("type")=="analysis" else b for b in draft.get("body_blocks",[])]}
    src.stamps.append(edit_version("recommendation_issue",issue.pk))
    for check in checks(draft):
        msg=check["title"]+"。"+check["detail"]
        src.notes.append(msg)
        src.add("local","请先处理" if check["severity"]=="blocking" else "提示",msg,
                private=True,url=f"/admin/recommendations/issues/{issue.pk}?section={check['section']}")
    seen=set()
    for item in draft.get("items",[]):
        key=item.get("edition_id") or item.get("title")
        if key and key in seen:
            src.notes.append(f"本期重复选入“{item.get('title','同一材料')}”。")
        seen.add(key)
    for n,block in enumerate(draft.get("body_blocks",[]),1):
        if not block.get("text"):
            continue
        references=block_references(block)
        if references:
            src.add("local", f"第 {n} 段 · {len(references)} 项来源",block["text"],private=True)
        elif block.get("type") in {"analysis","comparison","quote"}:
            src.notes.append(f"第 {n} 段未关联来源，请回到文章选材。")


def interpret(src,task,choice):
    if not choice or choice.get("kind")=="skip":
        return
    chosen=[src.rows[n-1] for n in choice["rows"]]
    if task=="reading":
        suggest_position(src,chosen[0]["text"])
        if choice.get("lens"):
            src.notes.insert(0, f"模型选了两份材料，建议比较{choice['lens']}。本机按题名拟问，请对照原文。")
        if choice.get("question_gap"):
            explanation="问题与原问题相同" if choice["question_gap"]=="repeated" else "问题没有区分两份材料"
            src.notes.insert(0,explanation+"。只列出两份候选，请先对照原文。")
        if getattr(src,"placement_target",None):
            idx,title=src.placement_target
            src.notes.insert(0,f"第 {idx} 项替换预览：{title} → {chosen[0]['text']}。请核对栏目目标和置顶设置。原页面未改动。")
    if task in {"attribution","relation","taxonomy","reading","prose"}:
        groups={r["group"] for r in chosen if r["group"]}
        for row in src.rows:
            if row["group"] in groups and row["role"]=="context" and CIRCUMSTANCE.search(row["text"]) and row not in chosen:
                src.notes.append("还要对照"+row["title"]+"中的限定或反例。")
                choice["rows"].append(src.rows.index(row)+1)
    if task in {"taxonomy","reading"}:
        alternatives=[r["text"] for r in src.rows if r not in chosen and r["role"]=="candidate" and
                      tokens(r["text"])&tokens(choice["cue"])]
        if alternatives:
            src.notes.append("名称相近，还请对照“"+alternatives[0]+"”的适用范围。")
    if task=="identity":
        scopes=[r["text"] for r in chosen if r["role"]=="heading"]
        if scopes:
            src.notes.append("这条署名仅在所选章节中核对。")
    if task=="relation" and choice["kind"]!="事件":
        src.notes.append("请对照箭头两端的原词。时间先后或共同出现不能证明影响。")



def finish(src,data):
    """Compute explanations only from material already resolved for this request."""
    from .intelligent_evidence import repeat_headers
    task=data["task"]
    if task=="structure":
        seen=set()
        last=0
        last_depth=0
        repeat=repeat_headers(src.rows)
        for row in src.rows:
            if row["role"]!="heading":
                continue
            text=row["text"]
            if text in repeat and text not in seen:
                src.notes.append(f"“{text[:42]}”在不同页重复，请核对是否为页眉。")
            if text in seen and text not in repeat:
                src.notes.append(f"有同名目录项“{text[:42]}”，请核对页码。")
            seen.add(text)
            page=re.search(r"目录·第(\d+)页",row["title"])
            if page:
                if int(page[1])<last:
                    src.notes.append(f"“{text[:42]}”的页码比上一项小。")
                last=int(page[1])
            number=re.match(r"^(\d+(?:\.\d+){1,5})\s",text)
            if number:
                depth=number[1].count(".")+1
                if last_depth and depth>last_depth+1:
                    src.notes.append(f"“{text[:42]}”可能缺上一级目录。")
                last_depth=depth
    elif task=="reading":
        if src.positions:
            for ref in data["refs"]:
                if ref["kind"]=="work" and str(ref["id"]) in src.in_path:
                    src.notes.append("所选作品已经在路径中，请先比较版本。")
            if data.get("edition"):
                title=next((r["text"].split(" · ")[0] for r in src.rows if r["role"]=="incoming"),"")
                suggest_position(src,title)
        candidates = [r["text"].split(" · ", 1)[0] for r in src.rows if r["role"] == "candidate"]
        # A request to make a pair is an instruction, not the subject of the reading.
        goals = [r["text"] for r in src.rows if r["role"] == "goal" and r.get("title") != "任务"]
        if candidates and goals and not any(tokens(g) & tokens(t) for g in goals for t in candidates):
            src.notes.append("题名没有直接提到阅读问题，请核对章节后再选。")
    elif task=="identity":
        by_name={}
        for r in src.rows:
            if r["role"]=="person":
                name=r["text"].split(" · ")[0]
                if name in by_name:
                    src.notes.append(f"人物库里有不止一位“{name}”。请对照年代和作品，暂不合并。")
                by_name[name]=True
    elif task=="edition":
        roles=[r for r in src.rows if r["role"]=="role" and "译" in r["title"]]
        if len({r["text"] for r in roles})>1 and len({r["title"] for r in roles})>1:
            src.notes.append("译者署名有差异，请对照版权页和贡献者。")
    elif task=="consistency":
        seen=set()
        for r in src.rows:
            if r["role"] in {"candidate","description","role"}:
                if r["text"] in seen:
                    src.notes.append(f"“{r['text'][:32]}”出现多次，请确认是否重复。")
                seen.add(r["text"])
    elif task=="relation":
        if data["section"]=="timeline":
            if not any(r["role"]=="year" for r in src.rows):
                src.notes.append("尚无可核对的日期。请从事件出处查找，保留原有时间精度。")
            return
        pairs=set()
        for r in src.rows:
            if r["role"]=="relation" and " → " in r["text"]:
                a,b=r["text"].split(" · ")[0].split(" → ",1)
                if (b,a) in pairs:
                    src.notes.append("已有关联包含两个方向，请分别回查依据。")
                pairs.add((a,b))
        if not pairs:
            src.notes.append("暂未找到能确认方向的馆内关系。可以先并列对读。")
    src.notes=list(dict.fromkeys(src.notes))



def articles(src, edition):
    rows=m.JournalIssueArticle.objects.filter(issue=edition).order_by("position","pk")
    prev=0
    for n,item in enumerate(rows[:40],1):
        src.track(item)
        label=" · ".join(t for t in [item.title,item.author_display,item.page_range] if t)
        src.add("local",f"本期第 {n} 篇",label,private=True)
        pages=[int(v) for v in re.findall(r"[0-9]{1,5}",item.page_range)]
        if pages:
            if pages[0]<prev or pages[-1]<pages[0]:
                src.notes.append(f"第 {n} 篇页码与前后次序不符，请对照整期目录。")
            prev=pages[-1]
        if not item.author_display:
            src.notes.append(f"第 {n} 篇缺少独立署名，请勿沿用整期主编。")


def placement(src,data,actor):
    from .content_placements import read
    plan=read(data["placement_kind"],data["placement"],actor=actor)
    src.stamps.extend([plan["expected_revision"],str(plan["published_revision_id"])])
    seen=set()
    changes=sum(v=="saved_unpublished" for v in plan["item_states"].values())
    src.notes.append(f"当前页面有 {len(plan['items'])} 项内容，{changes} 项变动尚未发布。")
    for warning in plan["publication_blockers"][:4]:
        src.notes.append(warning["detail"])
    work_ids=set()
    replace=[]
    for idx,item in enumerate(plan["items"],1):
        source=item.get("source") or {}
        title=source.get("title","")
        if source.get("work_id"):
            work_ids.add(source["work_id"])
        if title in seen or not title or not source.get("public_eligible"):
            replace.append((idx,title or "失效来源"))
        if not title:
            continue
        if title in seen:
            src.notes.append(f"“{title}”在本页出现多次，请核对是否要换一项。")
        seen.add(title)
        if idx>16:
            continue
        src.add("local",f"第 {idx} 项 · "+(item.get("area") or "现有位置"),title,private=True,url=source.get("edit_url") or "")
        usage=item.get("concept_usage") or {}
        if usage.get("term"):
            src.add("local","用法 · "+str(usage.get("usage_type","")),usage["term"],private=True)
    if len(plan["items"])>16:
        src.notes.append("已检查全页重复项，位置列表仅显示前 16 项。")
    from .intelligent_materials import related
    from .content_placements import parent_object
    menu=data["placement_kind"]
    parent=parent_object(menu,data["placement"],actor=actor)
    src.track(parent)
    pool=related(menu,parent) if menu not in {"site","timeline_event","issue"} else []
    selected=[ref for ref in data["refs"] if ref["kind"]=="work"]
    provenance="对读材料" if selected else "本页关联作品"
    ids={r["id"] for r in selected} if selected else set(pool)
    public=public_editions().filter(work_id__in=ids).select_related("active_catalog_revision").order_by("work_id","-is_primary","pk")
    found=set()
    choices=[]
    for edition in public:
        if str(edition.work_id) in work_ids or (not selected and edition.work_id in found):
            continue
        if selected and not any(ref["id"]==edition.work_id and
                (ref.get("edition_id")==edition.pk if ref.get("edition_id") else edition.work_id not in found)
                for ref in selected):
            continue
        revision=edition.active_catalog_revision
        snapshot=revision.snapshot or {}
        title=(snapshot.get("work") or {}).get("title")
        if not title or title in seen:
            continue
        found.add(edition.work_id)
        src.track(revision)
        label=(snapshot.get("edition") or {}).get("version_label")
        text=title+(" · "+label if label else "")
        choices.append(text)
        src.add("candidate",provenance,text,url=f"/admin/library/works/{edition.work_id}?edition={edition.pk}")
        if len(choices)>=4:
            break
    if not choices:
        src.notes.append("还没有合适的替补。请从对读中选择本页尚未列出的公开作品。")
    elif replace:
        idx,title=replace[0]
        src.placement_target=(idx,title)
        src.notes.append(f"第 {idx} 项“{title}”重复或来源不可用。可对照《{choices[0]}》，这本书已有公开版，尚未在本页列出。")
    else:
        src.notes.append("下列候选有公开版，尚未在本页列出。可按栏目目标选读，原顺序不变。")


def authority(src,kind,row,task,actor):
    from . import intelligent_materials as materials
    if kind in {"topic","discipline","subdiscipline","scholar"}:
        headings={"topic":[("问题", "problem_statement"),("研究维度","research_dimensions"),("方法","methods"),("关键概念","key_concepts")],
                  "discipline":[("学科说明","introduction")],
                  "subdiscipline":[("研究对象","research_object"),("研究方向","research_directions"),
                                   ("方法","methods"),("代表议题","representative_issues"),("形成时期","formation_period")],
                  "scholar":[("研究问题","key_concerns")]}
        labels=headings[kind]+[("核心问题","core_questions"),("其他名称","search_aliases")]
        for title,field in labels:
            value=getattr(row,field,None)
            if not value:
                continue
            parts=value if isinstance(value,list) else [value]
            for part in parts[:2]:
                if isinstance(part,dict):
                    part=part.get("title") or part.get("name") or part.get("label") or part.get("question")
                if isinstance(part,str):
                    src.add("description",title,re.split(r"(?<=[。！？])",part)[0],
                            private=row.editorial_status!="published" or field=="search_aliases")
    if kind=="node":
        for title,text in [("定义",row.definition),("适用范围",row.theoretical_boundary),
                           ("研究问题",row.core_questions),("基本命题",row.basic_propositions)]:
            if text:
                src.add("description",title,text,private=row.status!="published")
        if row.parent_id:
            src.track(row.parent)
            src.add("local","上级条目",row.parent.canonical_name_zh,private=True,url=materials.card("node",row.parent)["url"])
        src.notes.append("先对照定义和适用范围，再区分直接回应、条件不同或仅可比较。")
    if kind=="scholar":
        for step in (row.timeline or [])[:5]:
            if not isinstance(step,dict):
                continue
            when=step.get("date") or step.get("year") or step.get("time")
            if when:
                src.add("year","学者年表",str(when)+" · "+str(step.get("title") or step.get("event") or ""),
                        private=row.editorial_status!="published")
        for entry in (row.affiliations or [])[:5]:
            if isinstance(entry,dict):
                src.add("local","机构",entry.get("name") or entry.get("institution"),private=True)
    if task=="taxonomy" and kind in {"node","topic","discipline","subdiscipline"}:
        from .content_placements import PAGES
        cls,status,_=PAGES[kind]
        key="canonical_name_zh" if kind=="node" else "name"
        same=cls.objects.filter(**{status:"published"}).exclude(pk=row.pk)
        if kind=="node":
            same=same.filter(parent_id=row.parent_id,node_type=row.node_type)
        elif kind=="topic":
            same=same.filter(parent_id=row.parent_id)
        elif kind=="subdiscipline":
            same=same.filter(discipline_id=row.discipline_id)
        phrase=getattr(row,key)
        options=sorted(same.order_by(key,"pk")[:60],key=lambda obj:-len(tokens(phrase)&tokens(getattr(obj,key))))
        for obj in options[:3]:
            card=materials.card(kind,obj)
            src.track(obj)
            src.add("candidate",card["type"],card["label"],url=card["url"])
            definition=getattr(obj,"definition","") or getattr(obj,"research_object","") or getattr(obj,"description","")
            if definition:
                src.add("boundary","对照 · "+card["label"],re.split(r"(?<=[。！？])",definition)[0],
                        url=card["url"],private=True)


def source_details(src,task,rows):
    """Show the reason to revisit the source, without inventing a speaker or claim."""
    if task in {"attribution","relation","taxonomy"}:
        for r in rows:
            if r["role"]!="passage":
                continue
            text=r["text"]
            labels=[label for pattern,label in [(r"所谓|是指|定义为|指的是","定义"),
                    (r"采用|运用|借用|分析工具","分析用法"),(r"转述|据.{1,10}所说|转引","转述"),
                    (r"批判|反驳|不同意|否认","批评或否定"),(r"仅限|只有|除非|若|如果","条件或限制")]
                    if re.search(pattern,text)]
            if labels:
                src.notes.append(r["title"]+"有“"+"、".join(labels)+"”的线索。请结合上下文核对用法。")
    if task=="prose":
        src.notes.append("选好依据后只起草一句。填入后请检查原文，再保存。")



def claim_context(src,span):
    """Only previously published claims. A link is evidence of curation, never authorship."""
    from catalog.relation_source_anchor import public_anchor_rows, valid_locator
    links=m.ClaimEvidence.objects.filter(evidence_span=span,curated_claim__status="published").select_related("curated_claim")
    for link in links.order_by("sort_order","pk")[:3]:
        claim=link.curated_claim
        src.track(link)
        src.track(claim)
        src.add("local",f"馆内观点 · {link.get_role_display()}",claim.proposition,private=True)
        for text in (claim.qualifiers or [])[:2]:
            if isinstance(text,str):
                src.add("local","观点限定",text,private=True)
        others=claim.evidence_links.filter(role__in=["qualifies","opposes","attribution","primary","supports"]).exclude(evidence_span=span)
        targets={r.evidence_span_id:r for r in others.order_by("sort_order","pk")[:6]}
        for other in public_anchor_rows(authenticated=True).filter(pk__in=targets,is_stale=False):
            if not valid_locator(other,other.document_revision_id):
                continue
            row=targets[other.pk]
            src.track(other)
            src.track(row)
            src.add("local",f"{row.get_role_display()} · 第 {other.page.index} 页",other.original_text,
                    private=True,url=f"/reader/{other.page.asset_id}?page={other.page.index}&passage={other.pk}&revision={other.document_revision_id}")


def local_contrasts(src,task):
    """Surface certain local facts independently of an AI response. All remain reviewable."""
    from .intelligent_evidence import phase,YEAR
    from itertools import combinations
    if task=="consistency":
        lines=[r for r in src.rows if r["role"]=="description"]
        for a,b in combinations(lines,2):
            p=phase(a["text"])
            x,y=YEAR.findall(a["text"]),YEAR.findall(b["text"])
            if p and p==phase(b["text"]) and len(x)==len(y)==1 and x!=y:
                src.notes.insert(0,f"两处都提到{p}，年份分别为 {x[0]} 和 {y[0]}。请核对是否为同一对象。")
                break
    if task=="relation":
        material=[r["text"] for r in src.rows if r["role"] in {"description","passage","context"}]
        if len(material)>1 and any(CIRCUMSTANCE.search(line) for line in material):
            src.notes.append("有一处说法带条件或否定。请先比较研究对象和适用范围，再判断是否有分歧。")
    if task=="taxonomy":
        terms={r["text"] for r in src.rows if r["role"]=="candidate"}
        support=[r["text"] for r in src.rows if r["role"] in {"description","passage"}]
        hits=[name for name in sorted(terms) if any(name in text for text in support)]
        if hits:
            src.notes.append("说明或原文提到“"+"”“".join(hits[:3])+"”。请区分讨论对象、研究方法和作者所持观点。")
        elif terms:
            src.notes.append("尚未找到能支持归属的说明。名称相近不能确定分类。")
    if task=="structure":
        for first,second in zip(src.rows,src.rows[1:]):
            if first["role"]==second["role"]=="heading" and re.search(r"(?:著|编|译|撰)$",second["text"]):
                src.notes.append(f"“{first['text'][:34]}”后接“{second['text'][:26]}”，请核对署名范围。")
                break



def release_review(src, edition):
    """Use the actual publication diff and receipts. Neither is sent to GLM."""
    from .publication_commands import prepare_revision, catalog_publication_state
    preview = prepare_revision(edition)
    src.stamps.append(preview["fingerprint"])
    src.notes[:0] = ["上架前要处理："+s for s in preview["blocking"]]
    src.notes.extend("请核对："+s for s in preview["warnings"])
    if preview["can_publish"]:
        src.notes.append("已保存的版本通过了上架检查。请在原页确认发布。")
    if not edition.assets.filter(kind__in=["original","normalized"]).exists():
        src.notes.append("目前只有书目，读者不能在线阅读或下载文件。")
    url = f"/admin/library/works/{edition.work_id}?edition={edition.pk}#publication"
    state = catalog_publication_state(edition)
    active = edition.active_catalog_revision if state["catalog_revision_active"] else None
    if active:
        src.track(active)
        src.add("local","当前公开版本",f"第 {active.revision} 次修订已生效。",private=True,url=url)
    else:
        src.add("local","当前公开版本","本版尚未公开或已撤回。",private=True,url=url)
    events = m.KnowledgePublicationEvent.objects.filter(catalog_revision__edition=edition).select_related(
        "catalog_revision").order_by("-created_at","pk")
    recent = list(events[:3])
    if not recent:
        src.add("local","处理记录","未查到发布事件。若提交后没有收到结果，请先查看原操作记录，避免重复提交。",private=True,url=url)
    for event in recent:
        src.track(event)
        if event.status=="dead_letter" and event.last_error_code=="publication_superseded":
            detail="已有更新版本，旧任务已停止。"
        elif event.status in {"failed","dead_letter"}:
            detail="后续处理失败。请核对当前公开版本，再到原记录处理。"
        elif event.status=="completed":
            detail="后续处理已完成。"
        else:
            detail="仍有任务等待处理或正在执行，请勿重复提交。"
        src.add("local",f"第 {event.catalog_revision.revision} 次修订 · {event.get_event_type_display()}",
                detail,private=True,url=url)
    groups={}
    for diff in preview["changes"]:
        if diff["change"]=="unchanged":
            continue
        key = diff["field"]
        group = ("署名和分工" if key in {"authors","translators","editors","contributor_scopes"} else
                 "知识关联" if key in {"theories","topics","disciplines","subdisciplines"} else
                 "阅读和配图" if key in {"file","reader_asset","cover","recommendation_image","access_status"} else "书目")
        groups.setdefault(group,[]).append(diff)
    for group,changes in groups.items():
        src.add("local",group+" · "+str(len(changes))+" 项变化","、".join(row["label"] for row in changes),
                private=True,url=url)
    for changes in groups.values():
        for diff in changes[:4]:
            before=diff["before_display"] or "未填写"
            after=diff["after_display"] or "未填写"
            if active and diff["field"] in {"title","original_title","publisher","publication_year","version_label"}:
                src.add("edition","线上·"+diff["label"],before,url=url)
                src.add("incoming","本版·"+diff["label"],after,url=url)
            else:
                src.add("local",diff["label"],before[:80]+" → "+after[:80],private=True,url=url)


def event_sources(src, event):
    """Date precision and participants are recorded facts, not inferred from a title."""
    from .intelligent_materials import card
    url=f"/admin/theories/timeline?event={event.pk}"
    src.track(event)
    src.add("local","日期精度",event.get_date_precision_display(),private=True,url=url)
    src.add("local","事件出处",event.source or "尚未登记出处，请先核对事件记录。",private=True,url=url)
    stamp=event.date_label or str(event.start_year or "")
    if stamp:
        src.add("year","事件时间",stamp+" · "+event.title,url=url)
    for link in event.normalized_relations.select_related("scholar__person","discipline","work","node").order_by("sort_order","pk")[:6]:
        src.track(link)
        for kind in ("scholar","discipline","work","node"):
            target=getattr(link,kind)
            if not target:
                continue
            ref=card(kind,target)
            src.track(target)
            src.add("local",link.get_participant_role_display() or link.get_relation_type_display(),ref["label"],
                    private=True,url=ref["url"])
        if link.description:
            src.add("local","事件说明",link.description,private=True,url=url)
