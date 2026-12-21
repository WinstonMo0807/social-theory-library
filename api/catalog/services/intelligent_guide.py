"""A reviewable, short, single-purpose request. No editor or publication writes."""
import hashlib
import re

from django.db.models import Q
from django.utils.dateparse import parse_datetime
from django.utils.html import strip_tags
from rest_framework.exceptions import PermissionDenied, ValidationError

from catalog import intelligent as ai, models as m
from common.capabilities import Capability, has_capability, capability_snapshot
from distribution import intelligent_budget as budget

from . import intelligent_materials as materials, intelligent_sources as source
from .intelligent_harness import LOCAL_ONLY, WRITE
from . import intelligent_evidence as evidence, intelligent_context as context
from .intelligent_review import Changed, model, snapshot
from .publication_eligibility import public_editions

LABELS = {
    "edition": "译本 版次 印次 卷册 出版项",
    "structure": "篇名 署名 层级 错序 页眉",
    "identity": "作者 译者 主编 编者 校注 摄影 同名",
    "taxonomy": "主要学科 相关学科 子学科 研究主题 分析工具 讨论对象 仅提及",
    "attribution": "本人陈述 直接引述 转述 批评对象 历史描述",
    "relation": "直接回应 引用 借用 批评 仅可比较 事件",
    "reading": "对读 选读 补充",
    "prose": "简介 导读 提纲 说明",
    "consistency": "角色 对象 范围 年代 版本 归属",
}
LANE = {"edition": "catalog", "identity": "catalog", "structure": "quality", "consistency": "quality"}
SECTIONS = {
    "intake": ("edition", "identity"), "file": ("edition", "structure"),
    "work": ("prose", "edition"), "contributors": ("identity",),
    "bibliography": ("edition", "structure", "consistency"), "classification": ("taxonomy",),
    "knowledge": ("taxonomy", "relation", "attribution"), "reader": ("structure",),
    "curation": ("attribution", "reading", "prose", "relation"), "publication": ("consistency",),
    "scholar": ("identity", "prose", "attribution", "relation", "reading", "consistency"),
    "node": ("taxonomy", "relation", "attribution", "prose", "reading", "consistency"),
    "topic": ("taxonomy", "relation", "attribution", "prose", "reading", "consistency"),
    "discipline": ("taxonomy", "prose", "consistency"), "subdiscipline": ("taxonomy", "prose", "consistency"),
    "reading_path": ("reading", "prose", "consistency"), "issue": ("reading", "prose", "consistency"),
    "materials": ("reading", "prose", "taxonomy", "identity", "relation", "consistency"),
    "person": ("identity",), "outline": ("structure",), "ocr": ("structure",),
    "timeline": ("relation",), "media": ("prose",), "candidate": ("consistency", "identity", "taxonomy"),
}
# The UI may suggest a public name or a goal, never upload free-form documents.
HINTS = {"name": "名称", "goal": "目标", "role": "署名", "term": "检索词", "candidate": "候选",
         "heading": "目录", "stage": "阶段", "year": "时间", "caption": "图注", "description":"公开说明"}
TEXT = re.compile(r"\d+(?:[.-]\d+)*|[A-Za-z]+|[\u3400-\u9fff]{2}")
UNSAFE_TEXT = re.compile(r'[“”"「」《》<>\r\n]|https?[:：]|已确认|已发布|已上架|已生效|已保存')


def parse_choice(task, obj, rows):
    if obj == {"kind": "skip"}:
        return {"kind": "skip"}
    writing = task in {"reading", "prose"}
    expected = {"kind", "rows", "cue"} | ({"text"} if writing else set())
    kind, ids, cue = obj.get("kind"), obj.get("rows"), obj.get("cue")
    if (set(obj) != expected or kind not in LABELS[task].split() or not isinstance(ids, list)
            or not 1 <= len(ids) <= 4 or not all(type(i) is int and 1 <= i <= len(rows) for i in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError("unusable choice")
    picked = [rows[i-1] for i in ids]
    if any(row.get("draft") for row in picked):
        raise ValueError("a draft is not a source")
    roles = [r["role"] for r in picked]
    texts = [r["text"] for r in picked]
    # GLM sometimes copies the wire label as well. Strip only a complete, selected
    # source row with the exact label and text. Never search other rows for a match.
    if isinstance(cue,str) and "｜" in cue:
        hit=next((r for r in picked if r["role"] not in {"goal","term","instruction"}
                  and r.get("title") and cue==r["title"]+"｜"+r["text"]),None)
        if hit:
            cue=hit["text"]
            obj={**obj,"cue":cue}
    if (not isinstance(cue, str) or not 1 <= len(cue.strip()) <= 60 or cue != cue.strip()
            or not any(cue in s for s in texts) or "instruction" in roles):
        raise ValueError("no literal anchor")
    if task == "edition" and (not {"incoming", "edition"} <= set(roles) or len(set(texts)) < 2):
        raise ValueError("missing edition")
    if task == "consistency" and (len(ids) != 2 or len(set(texts)) != 2):
        raise ValueError("not a contrast")
    if task == "identity" and (not any(x in {"role", "person", "line"} for x in roles)
                               or kind == "同名" and len(ids) < 2):
        raise ValueError("no responsibility")
    if task == "identity":
        credit_text = " ".join(r.get("title", "") + r["text"] for r in picked)
        if kind == "同名":
            if roles.count("person") < 2 or len(set(texts)) < 2:
                raise ValueError("same name not established")
        elif not re.search({"作者":"作者|著|撰", "译者":"译", "主编":"主编", "编者":"编",
                             "校注":"校|注", "摄影":"摄"}[kind], credit_text):
            raise ValueError("role not in evidence")
    if task == "structure" and not {"heading", "line"}.intersection(roles):
        raise ValueError("no heading")
    if task == "taxonomy" and (not any(r["role"] == "candidate" and cue in r["text"] for r in picked)
                                or not set(roles) - {"candidate", "stage"}):
        raise ValueError("no category or evidence")
    if task == "attribution" and ("passage" not in roles or not any(
            r["role"] in {"context", "passage"} and cue in r["text"] for r in picked)):
        raise ValueError("no passage")
    if task == "relation":
        if kind == "事件":
            if len(ids) < 2 or not any(r["role"]=="year" and cue in r["text"] for r in picked):
                raise ValueError("undated")
        elif (len(ids) < 3 or texts[0] == texts[1] or not set(roles[:2]) <= {"name", "candidate", "person"}
              or not {"relation", "passage"}.intersection(roles[2:])):
            raise ValueError("missing direction or proof")
        elif not any((r["role"] == "relation" and (texts[0]+" → "+texts[1]+" · " in r["text"] or
                       kind=="仅可比较" and texts[0]+" ↔ "+texts[1]+" · " in r["text"])) or
                      (r["role"]=="passage" and texts[0] in r["text"] and texts[1] in r["text"])
                      for r in picked[2:]):
            raise ValueError("unrelated endpoints")
    if task == "reading":
        n = 2 if kind == "对读" else 1
        if len(ids) < n or len(set(texts[:n])) != n or any(role != "candidate" for role in roles[:n]):
            raise ValueError("missing reading")
        if kind == "对读":
            if len(ids) != 2:
                raise ValueError("expected two works")
            if len({t.split(" · ", 1)[0].strip().casefold() for t in texts}) != 2:
                raise ValueError("different editions of one title")
        if kind == "对读" and isinstance(obj.get("text"), str) and obj["text"] in evidence.LENSES:
            if cue not in texts[0] or len(ids) != 2 or any(UNSAFE_TEXT.search(t) for t in texts):
                raise ValueError("invalid comparison anchor")
            focus = " ".join(r["text"] for r in rows if r["role"] in {"goal", "term"}
                             and r.get("title") != "任务" and not r["text"].startswith("为两项材料拟"))
            angle = obj["text"]
            draft = evidence.comparison_question(angle, texts[0], texts[1], focus)
            obj = {**obj, "text": draft, "lens": angle}
    if writing:
        phrase = obj.get("text")
        if (not source.public_line(phrase) or (not obj.get("lens") and UNSAFE_TEXT.search(phrase))
                or task == "reading" and (len(phrase) > 50 or not phrase.endswith(("？", "?")))
                or task == "prose" and not {"passage", "description", "relation", "role", "caption", "candidate"}.intersection(roles)):
            raise ValueError("unsupported draft")
        # No new numbers or Latin names. Chinese paraphrases still need human review.
        terms = TEXT.findall(phrase)
        if not any(t in text for t in terms for text in texts) or any(
                re.match(r"[0-9A-Za-z]", t) and not any(t in text for text in texts) for t in terms):
            raise ValueError("ungrounded wording")
    evidence.validate(task, obj, rows, picked)
    if task=="reading" and kind=="对读":
        gap=evidence.comparison_gap(obj,picked,rows)
        if gap:
            if not any(cue in r["text"] for r in picked[:2]):
                raise ValueError("comparison titles not identified")
            return {"kind":kind,"rows":ids[:2],"cue":cue,"question_gap":gap}
        if not obj.get("lens"):
            # Older free-text replies must also have a specific, shared basis.
            focus = " ".join(r["text"] for r in rows if r["role"] in {"goal", "term"}
                             and r.get("title") != "任务" and not r["text"].startswith("为两项材料拟"))
            evidence.comparison_question("研究对象", texts[0], texts[1], focus)
    return obj


def brief_text(value):
    if not isinstance(value, (str, int, list)):
        return ""
    if isinstance(value, list):
        value = "、".join(str(v) for v in value if isinstance(v, (str, int)))
    return " ".join(strip_tags(str(value)).split())


class Sources:
    def __init__(self):
        self.rows, self.notes, self.stamps = [], [], []
        self.task = ""
        self.local = False
        self.file_public = False
        self.pins = {}
        self.person_ids = set()
        self.positions, self.in_path, self.path_blocked = [], set(), False

    def add(self, role, title, text, *, url="", private=False, group=""):
        text = brief_text(text)
        if not text:
            return
        # A pinned excerpt always needs three consecutive slots, even in a large set.
        if len(self.rows) >= (40 if group else 37):
            return
        line = f"{title}｜{text}"
        row = {"role": role, "title": title, "text": text[:220], "url": url,
               "allowed": not private and len(line.encode("utf-16-le")) <= 200 and source.public_line(line),
               "group": group}
        if row not in self.rows:
            self.rows.append(row)

    def track(self, row):
        self.stamps.append([str(row.pk), str(getattr(row, "updated_at", ""))])

    def version(self, edition, role="edition", label="馆藏"):
        self.track(edition)
        self.track(edition.work)
        parts = [edition.work.title, edition.version_label, edition.publisher, edition.publication_year, edition.isbn or edition.doi]
        self.add(role, label, " · ".join(str(v) for v in parts if v),
                 url=f"/admin/library/works/{edition.work_id}?edition={edition.pk}")

    def candidate(self, data, actor):
        from ingestion.models import MetadataCandidate
        if not has_capability(actor, Capability.VIEW_EVIDENCE):
            raise PermissionDenied("当前账户不能查看审核依据。")
        kind = data["candidate_kind"]
        cls = {"metadata": MetadataCandidate, "theory": m.TheoryReviewTask, "field_enrichment": m.EnrichmentCandidate,
               "query_lexicon": m.QueryLexiconCandidate, "new_authority": m.NewAuthorityCandidate}[kind]
        row = cls.objects.filter(pk=data["candidate"]).first()
        if not row:
            raise Changed()
        self.track(row)
        self.notes.append("请在原卡片上核对出处，再决定是否采用。")
        if kind == "theory":
            if row.work_id:
                self.track(row.work)
                self.add("name", "作品", row.work.title, url=materials.card("work",row.work)["url"])
            if row.candidate_node_id:
                self.track(row.candidate_node)
                self.add("candidate", "馆内条目", row.candidate_node.canonical_name_zh,
                         url=materials.card("node", row.candidate_node)["url"])
            self.add("candidate", "建议名称", row.suggested_node_name)
            self.add("local","待审依据",row.evidence_text,private=True)
        elif kind == "query_lexicon":
            self.add("name", "现有词", row.anchor_term)
            self.add("candidate", "建议用词", row.proposed_term)
        elif kind == "new_authority":
            self.add("name", "待建条目", row.primary_term)
        else:
            public = row.field_name in (source.SCALARS | source.GROUPS)
            if kind == "field_enrichment":
                self.add("name", "原值", row.current_value, private=not public)
            elif row.catalog_context and row.catalog_edition_id:
                self.version(row.catalog_edition, label="当前版本")
            self.add("candidate", "候选值", row.value if kind=="metadata" else row.proposed_value, private=not public)
            if kind=="field_enrichment":
                peers=cls.objects.filter(target_type=row.target_type,target_id=row.target_id,field_name=row.field_name,status=row.status)
            elif row.cataloging_session_id:
                peers=cls.objects.filter(cataloging_session_id=row.cataloging_session_id,field_name=row.field_name,lifecycle=row.lifecycle)
            elif row.upload_item_id:
                peers=cls.objects.filter(upload_item_id=row.upload_item_id,field_name=row.field_name,lifecycle=row.lifecycle)
            else:
                peers=cls.objects.none()
            for i,other in enumerate(peers.exclude(pk=row.pk).order_by("-confidence","pk")[:4],1):
                self.track(other)
                self.add("candidate", f"同栏候选 {i}",other.value if kind=="metadata" else other.proposed_value, private=not public)

    def intake(self, data):
        from ingestion.intake_confirmation import item_rows, version, candidates, edition_version
        item = item_rows().filter(pk=data["intake"]).first()
        if not item or version(item) != data["version"]:
            raise Changed()
        self.track(item)
        meta = item.recognized_metadata or {}
        for k, title in (("title", "书名"), ("authors", "作者"), ("translators","译者"), ("volume","卷次"), ("publisher", "出版社"),
                         ("publication_year", "出版年"), ("isbn", "ISBN"), ("version_label", "版次")):
            self.add("role" if k in {"authors","translators"} else "incoming", "收件·"+title, meta.get(k))
        if data.get("other"):
            edition = m.Edition.objects.select_related("work").filter(pk=data["other"]).first()
            if not edition or edition_version(edition) != data.get("other_version"):
                raise Changed()
            options = [edition]
        else:
            options = candidates(item)[:3]
        for idx, edition in enumerate(options, 1):
            self.version(edition, label=f"馆藏{idx}")
            self.credits(edition, f"馆藏{idx}")
            if item.sha256 and edition.assets.filter(kind="original", sha256=item.sha256).exists():
                self.notes.append(f"馆藏{idx} 已有相同的原件。请先核对版本，避免重复收录。")

    def credits(self, edition, label):
        for c in edition.contributions.filter(approved=True).select_related("person")[:5]:
            self.track(c)
            self.track(c.person)
            self.add("role", f"{label}·{c.get_role_display()}", c.person.preferred_name)
            if isinstance(c.scope,dict):
                scope=c.scope.get("chapter_title") or c.scope.get("title") or c.scope.get("label")
                if scope:
                    self.add("local",c.person.preferred_name+" · 适用范围",scope,private=True)
                for part in (c.scope.get("chapters") or [])[:5]:
                    if not isinstance(part,dict) or not part.get("title"):
                        continue
                    pages=f"（PDF 第 {part['page_start']}–{part['page_end']} 页）" if part.get("page_start") and part.get("page_end") else ""
                    self.add("local",c.person.preferred_name+" · "+c.get_role_display(),part["title"]+pages,private=True)


    def describe(self, text, title, public):
        for sentence in re.split(r"(?<=[。！？])|\n", text or "")[:3]:
            self.add("description", title, sentence, private=not public)

    def file(self, asset, page, task):
        self.track(asset)
        self.notes.append(f"阅读文件共 {asset.page_count or '未知'} 页。"
                          + ("可以核对当前文字版本。" if asset.current_source else "还没有可核对的文字版本。"))
        released = source.public_file(asset)
        self.file_public = released
        if task == "structure":
            outline = asset.outline_revisions.filter(source_checksum=asset.sha256, is_active=True).first()
            if outline and outline.document_revision_id == getattr(asset.current_source, "pk", None):
                self.track(outline)
                nodes = [v for v in outline.nodes if isinstance(v, dict)]
                ix = next((i for i,v in enumerate(nodes) if page and v.get("pdf_page")==page),0)
                for node in nodes[max(0,ix-2):ix+4]:
                    number = node.get("pdf_page")
                    valid = type(number) is int and 1 <= number <= (asset.page_count or 0)
                    self.add("heading", f"目录·第{number}页" if valid else "页码待核对", node.get("title"),
                             private=not released or not valid, url=f"/reader/{asset.pk}?page={number}" if valid else "")
            pages = asset.pages.order_by("index")
            if page:
                pages = pages.filter(index__gte=max(1, page-1), index__lte=page+1)
            elif pages.exclude(chapter_title="").exists():
                pages = pages.exclude(chapter_title="")
            for p in pages[:10]:
                self.track(p)
                url = f"/reader/{asset.pk}?page={p.index}"
                title = f"第{p.index}页"
                if p.printed_label:
                    title += f"（书页{p.printed_label}）"
                self.add("heading", title, p.chapter_title, url=url, private=not released)
                if page or not p.chapter_title:
                    for line in (p.text or "").splitlines()[:4]:
                        if re.search(r"^第.{1,8}[章部篇节]|[.…]{2,}\s*\d+$|^目录$|[著译编]$", line.strip()):
                            self.add("heading", title, line, url=url, private=not released)
                if not p.text.strip() or p.confidence < .75:
                    self.notes.append(f"第 {p.index} 页的文字可能不完整。请对照原页。")
                    self.add("line", title, "打开原页", private=True, url=url)
        elif task in ("edition", "identity", "consistency"):
            for line in source.catalog_model_rows(source.selector(asset))[:10]:
                n = line["page"]
                self.add("incoming" if task == "edition" else "line", f"第{n}页", line["value"],
                         url=f"/reader/{asset.pk}?page={n}", private=not released)

    def book(self, edition, asset, data):
        task = data["task"]
        self.version(edition, "incoming", "本版")
        self.credits(edition, "本版")
        if task in ("edition","identity","consistency"):
            from ingestion.intake_confirmation import item_rows
            for item in item_rows().filter(edition_id=edition.pk).order_by("-updated_at")[:2]:
                self.track(item)
                values=item.recognized_metadata or {}
                for key,role,label in (("authors","role","作者"),("translators","role","译者"),
                                       ("version_label","incoming","版次"),("volume","incoming","卷次")):
                    self.add(role,"收件·"+label,values.get(key),url=f"/admin/intake/{item.pk}",private=True)
        if task in ("edition", "consistency"):
            others = m.Edition.objects.select_related("work").filter(work_id=edition.work_id).exclude(pk=edition.pk)
            if data.get("other"):
                others = others.filter(pk=data["other"])
                if not others.exists():
                    raise Changed()
            for n, other in enumerate(others.order_by("-is_primary", "pk")[:4], 1):
                self.version(other, label=f"馆藏{n}")
                self.credits(other, f"馆藏{n}")
        if task in ("taxonomy", "relation", "reading", "consistency"):
            work = edition.work
            for kind, target, key in (("discipline", work.discipline_relations, "discipline"),
                                      ("subdiscipline", work.subdiscipline_relations, "subdiscipline"),
                                      ("topic", work.topic_relations, "topic"), ("node", work.node_relations, "node")):
                filters = {"status": "published"} if kind == "node" else {"review_status": "approved"}
                for item in target.select_related(key).filter(**filters).order_by("-is_primary", "pk")[:3]:
                    obj = getattr(item, key)
                    self.track(item)
                    self.track(obj)
                    card = materials.card(kind, obj)
                    self.add("candidate", ("主要" if item.is_primary else "相关")+card["type"],
                             card["label"], url=card["url"])
        if data["section"] in {"bibliography","contributors","publication"}:
            context.articles(self,edition)
        context.reader(self,edition,asset,data["section"])
        if data["section"] == "publication":
            context.release_review(self,edition)
            context.book_impact(self,edition)
        if task in ("taxonomy", "prose", "reading", "consistency"):
            active = public_editions().filter(pk=edition.pk).first()
            # Never treat the mutable draft as the activated snapshot.
            if active:
                work = active.active_catalog_revision.snapshot.get("work") or {}
                self.describe(work.get("abstract"), "已发布简介", True)
            if not active or work.get("abstract") != edition.work.abstract:
                self.describe(edition.work.abstract, "草稿简介", False)
        if asset:
            self.file(asset, data.get("page"), task)
            if task in {"taxonomy", "attribution", "relation"} and asset.current_source:
                from .field_assistant.theory_evidence import theory_evidence
                form = {"title": edition.work.title, "abstract": edition.work.abstract,
                        "theories": [h["value"] for h in data["hints"] if h["kind"]=="term"]}
                for clue in theory_evidence(edition, form, data["command"]):
                    if clue["revision_id"] != str(asset.current_source.pk):
                        continue
                    label = "仅提及" if clue["basis"] == "mention" else ("已发布" if clue["reviewed"] else "待核对")
                    self.add("local", label+"·"+clue["name"], clue["quote"], private=True, url=clue["url"])
                    if clue["speaker"]:
                        self.add("local", "说话者", clue["speaker"], private=True, url=clue["url"])
        elif edition.assets.filter(kind="normalized").exists():
            self.local = True
            self.notes.append("无法确认阅读文件的版本或权限。请先检查文件。")
        elif data["section"] in {"reader", "file", "outline", "ocr"}:
            self.notes.append("这本书还没有可读的文件。")

    def passages(self, works, terms, links, edition_ids, data):
        from catalog.relation_source_anchor import public_anchor_rows, valid_locator

        base = public_anchor_rows(authenticated=True).filter(is_stale=False)
        if edition_ids:
            base = base.filter(page__asset__edition_id__in=edition_ids)
        pins = {link["pin"]: link["revision"] for link in links if link["pin"] and link["revision"]}
        match = Q(pk__in=pins)
        for term in terms[:3]:
            match |= Q(page__asset__edition__work_id__in=works, original_text__icontains=term)
        if data.get("passage"):
            pins = {str(data["passage"]): str(data["revision"])}
            match = Q(pk=data["passage"], document_revision_id=data["revision"], page__asset__edition__work_id__in=works)
        count = 0
        for span in base.filter(match).order_by("page_number", "start_offset", "pk")[:12]:
            if not valid_locator(span, pins.get(str(span.pk), span.document_revision_id)):
                continue
            self.track(span)
            page = span.page
            self.track(page)
            key = str(span.pk)
            stamp = hashlib.sha256(ai.pack([key,str(span.document_revision_id),str(page.asset_id),
                    page.asset.sha256,page.asset.access_status,page.index,span.start_offset,span.end_offset,
                    span.original_text,hashlib.sha256(page.text.encode()).hexdigest()])).hexdigest()
            if data.get("pin") and stamp != data["pin"]["digest"]:
                raise Changed()
            self.pins[key]={"work":str(page.asset.edition.work_id),"edition":str(page.asset.edition_id),
                            "passage":key,"revision":str(span.document_revision_id),"digest":stamp}
            self.stamps.append(stamp)
            public = (page.asset.access_status == "public" and public_anchor_rows().filter(pk=span.pk).exists()
                      and public_editions(require_fulltext=True).filter(pk=page.asset.edition_id,
                          active_catalog_revision__reader_asset_id=page.asset_id,
                          active_catalog_revision__document_revision_id=span.document_revision_id,
                          active_catalog_revision__reader_asset__is_current=True).exists())
            preceding = re.split(r"(?<=[。！？])", page.text[:span.start_offset].strip())
            before = next((s for s in reversed(preceding) if s.strip()), "")
            after = re.split(r"(?<=[。！？])", page.text[span.end_offset:].strip())[0]
            title = f"第{page.index}页"
            if span.printed_page_label or page.printed_label:
                title += f"·书页{span.printed_page_label or page.printed_label}"
            lines = [("context", "上文", before), ("passage", title, span.original_text), ("context", "下文", after)]
            public = public and all(source.public_line(label+"｜"+s.strip()) and s.strip() for _, label, s in lines)
            if len(self.rows)>37:
                break
            for role, label, text in lines:
                url = f"/reader/{page.asset_id}?page={page.index}&passage={key}&revision={span.document_revision_id}"
                self.add(role, label, text, url=url, private=not public, group=key)
            context.claim_context(self,span)
            count += 1
            if count == 3:
                break
        if not count:
            if data.get("passage"):
                raise Changed()
            self.notes.append("没找到能核对版本和页码的原文。请换一个书中用过的词。")

    def discovered_work(self, titles, key, title, label, url):
        stamp = titles.get((str(key), title))
        if stamp:
            self.stamps.append(stamp)
            url += "?edition=" + stamp[0]
        self.add("candidate", label, title, url=url, private=not stamp)

    def entity(self, ref, actor, main, works, editions, groups):
        kind = ref["kind"]
        row = materials.queryset(kind, actor).filter(pk=ref["id"]).first()
        if not row:
            raise Changed()
        self.track(row)
        entry = materials.card(kind, row)
        if kind == "issue":
            self.add("name", "当前策划", entry["label"], private=True)
            if main:
                context.issue_context(self,row)
            return
        groups.setdefault(kind, {})[row.pk] = row
        label, url = entry["label"], entry["url"]
        private = False
        if kind=="work" and not main and self.task in {"reading","prose","consistency"}:
            available=public_editions().filter(work_id=row.pk).select_related("active_catalog_revision")
            if ref.get("edition_id"):
                available=available.filter(pk=ref["edition_id"])
            variants=list(available.order_by("-is_primary","pk")[:2])
            if len(variants)==1:
                revision=variants[0].active_catalog_revision
                self.track(revision)
                snapshot=revision.snapshot or {}
                label=(snapshot.get("work") or {}).get("title")
                if not label:
                    raise Changed()
                version=snapshot.get("edition") or {}
                info=version.get("version_label") or version.get("publisher") or version.get("publication_year")
                if info:
                    label+=" · "+str(info)
                url+="?edition="+str(variants[0].pk)
                editions.append(variants[0].pk)
                self.add("candidate","候选" if self.task=="reading" else entry["type"],label,url=url)
                works.append(row.pk)
                return
            private=True
            self.notes.append("所选作品有多个公开版。请选择具体版本。" if variants else "所选作品未查到对应的公开版，仅在馆内列出。")
        if ref.get("edition_id"):
            edition = row.editions.filter(pk=ref["edition_id"]).first()
            if not edition:
                raise Changed()
            self.track(edition)
            editions.append(edition.pk)
            label += " · " + (edition.version_label or edition.publisher or str(edition.publication_year or "版次待核对"))
            url += "?edition="+str(edition.pk)
        self.add("name" if main else "candidate", entry["type"], label, url=url,private=private)
        related = materials.related(kind, row)
        works.extend(related)
        if kind == "scholar":
            self.track(row.person)
            if row.person_id not in self.person_ids:
                self.person_ids.add(row.person_id)
                self.add("person", "人物", materials_person(row.person))
        if kind == "topic" and row.parent_id:
            self.add("name", "上级主题", row.parent.name, url=materials.card("topic",row.parent)["url"])
        if kind == "subdiscipline" and row.discipline_id:
            self.add("name", "所属学科", row.discipline.name, url=materials.card("discipline",row.discipline)["url"])
        if kind == "reading_path":
            context.path_context(self,row)
        if main:
            context.entity_impact(self,kind,row)
            context.authority(self,kind,row,self.task,actor)
        if kind in {"scholar", "node", "topic", "discipline", "subdiscipline"}:
            status = getattr(row, "editorial_status", getattr(row, "status", ""))
            text = getattr(row, "short_description", "") or getattr(row, "summary", "") or getattr(row, "definition", "") or getattr(row, "description", "")
            self.describe(text, entry["type"]+"简介", status == "published")
        if main:
            titles = source.published_titles(works=related)
            for work in m.Work.objects.filter(pk__in=related).order_by("title", "pk")[:6]:
                self.track(work)
                if str(work.pk) not in self.in_path:
                    self.discovered_work(titles, work.pk, work.title, "关联作品", materials.card("work", work)["url"])


def materials_person(person):
    return " · ".join(str(t) for t in (person.preferred_name, person.original_name,
                                     person.birth_year, person.country_region) if t)


def named_pair(src, data, actor):
    """Resolve a requested pair before browsing suggestions. Never substitute a near match."""
    from .intelligent_citations import published_copies
    instruction = data.get("instruction", "")
    titles = re.findall(r"《([^《》\n]+)》", instruction)
    if data["section"] != "reading_path" or src.task != "reading" or "对读" not in instruction or len(titles) != 2:
        return False
    # Keep editor context visible but out of the title-only request.
    for row in src.rows:
        row["allowed"] = False
    src.add("goal", "任务", "为两项材料拟一个对读问题")
    resolved = set()
    for title in dict.fromkeys(t.strip() for t in titles):
        copies = published_copies(title)
        if len(copies) != 1:
            reason = "有多个版本，请先选定版次" if copies else "没有匹配的公开版本，请核对书名"
            src.notes.insert(0, f"《{title}》{reason}。")
            continue
        edition = copies[0]
        resolved.add(edition.work_id)
        src.track(edition.active_catalog_revision)
        src.add("candidate", "候选", title,
                url=f"/admin/library/works/{edition.work_id}?edition={edition.pk}")
    if len(resolved) != 2:
        src.local = True
        if len(resolved) == 1 and len(set(titles)) == 1:
            src.notes.insert(0, "请指定两部不同的作品。")
    else:
        src.add("goal", "问题", "比较《" + titles[0].strip() + "》和《" + titles[1].strip() + "》")
    return True


def collect(data, actor):
    src = Sources()
    task = src.task = data["task"]
    if data.get("event"):
        event=m.TheoryTimelineEvent.objects.filter(pk=data["event"],merged_into_id__isnull=True).first()
        if not event:
            raise Changed()
        context.event_sources(src,event)
        dates=[h["value"] for h in data["hints"] if h["kind"]=="year"]
        saved=event.date_label or str(event.start_year or "")
        if dates and saved and saved not in dates:
            src.notes.append(f"已保存的事件时间为“{saved}”，当前填写的是“{dates[0]}”。请按原始出处核对时间精度。")
        if event.review_status!="approved":
            src.local=True
            src.notes.append("这条事件尚未通过审核，只在馆内核对。")
    if data.get("placement"):
        context.placement(src,data,actor)
    works, editions, groups, terms = [], [], {}, []
    if data.get("candidate"):
        src.candidate(data, actor)
    if data.get("person"):
        person = m.Person.objects.exclude(authority_status__in=["archived","merged","rejected"]).filter(pk=data["person"]).first()
        if not person:
            raise Changed()
        src.track(person)
        terms.append(person.preferred_name)
        src.person_ids.add(person.pk)
        src.add("person", "当前人物", materials_person(person))
        for credit in person.contributions.filter(approved=True).select_related("edition__work").order_by("pk")[:5]:
            src.track(credit)
            e = credit.edition
            src.track(e)
            src.track(e.work)
            src.add("role", credit.get_role_display(), person.preferred_name+" · "+e.work.title,
                    url=materials.card("work",e.work)["url"]+"?edition="+str(e.pk))
    if data.get("intake"):
        src.intake(data)
    if data.get("publication_id"):
        from .publication_desk import version as release_version
        from .workspace_edits import workspace_edit_version
        row = m.Edition.objects.select_related("work").get(pk=data["publication_id"])
        if data.get("version") and release_version(row) != data["version"]:
            raise Changed()
        src.stamps.append(release_version(row))
        data = {**data, "edition": row.pk, "version": workspace_edit_version(row)}
    if data.get("media"):
        media = m.MediaAsset.objects.filter(pk=data["media"]).first()
        if not media or media.updated_at != parse_datetime(data["version"]):
            raise Changed()
        src.track(media)
        src.add("caption", "图片说明", media.alt_text, private=True)
        if not media.alt_text:
            src.notes.append("还没有图片说明，请先核对原图。")
        src.notes.append(f"原图 {media.width} × {media.height} 像素。只核对文字，不将图片发给模型。")
        if media.width*5!=media.height*4:
            src.notes.append("如用作 4∶5 肖像，边缘会被裁切，请检查主体位置。")
        src.add("role", "署名", media.credit, private=True)
        src.add("name", "来源", media.source_label, private=True)
        if not media.source_label or not media.credit:
            src.notes.append("请查看原图和来源记录，核实署名和使用许可。")
    if data.get("edition") or data.get("asset"):
        if data.get("edition"):
            edition, asset, stamp = snapshot(data["edition"], data["version"])
        else:
            current = m.Asset.objects.select_related("edition").filter(pk=data["asset"]).first()
            if not current or not current.edition_id:
                raise Changed()
            from .workspace_edits import workspace_edit_version
            edition, asset, stamp = snapshot(current.edition_id, workspace_edit_version(current.edition))
        if data.get("asset") and (not asset or asset.pk != data["asset"]):
            raise Changed()
        src.stamps.append(stamp)
        works.append(edition.work_id)
        editions.append(edition.pk)
        src.book(edition, asset, data)
        if task in {"attribution","relation"}:
            for node in m.KnowledgeNode.objects.filter(work_relations__work_id=edition.work_id,
                    work_relations__status="published",status="published").order_by("pk").distinct()[:6]:
                groups.setdefault("node",{})[node.pk]=node
                src.track(node)
    if data.get("object"):
        src.entity(data["object"], actor, True, works, editions, groups)
    for ref in data["refs"]:
        if not data.get("placement"):
            src.entity(ref, actor, False, works, editions, groups)
    pair = named_pair(src, data, actor)
    for hint in data["hints"]:
        k, v = hint["kind"], hint["value"]
        if pair and (k != "goal" or v == "为两项材料拟一个对读问题"):
            continue
        title = HINTS[k]
        if task == "reading" and k == "goal":
            title = "任务" if v == "为两项材料拟一个对读问题" else "问题"
        src.add("incoming" if task == "edition" and k == "name" else k, title, v,
                private=k == "heading" and not src.file_public)
        if k in {"name", "term", "role"}:
            terms.append(v)
    # Keep the full instruction local. Only quoted names aid retrieval.
    terms[:0]=re.findall(r"[《“「]([^》”」\n]{2,50})[》”」]",data.get("instruction",""))[:2]
    if data["command"]:
        terms.insert(0, data["command"])
    terms.extend(r["text"] for r in src.rows if r["role"] in ("name", "role") and not r["group"] and r["title"] != "当前策划")
    terms = list(dict.fromkeys(v for v in terms if 1 < len(v) <= 60))[:5]
    if task == "identity":
        terms.extend(re.sub(r"\s*(著|译|主编|编者|校注)$","",s) for s in terms[:])
        for person in source.identities(terms):
            src.track(person)
            if person.pk not in src.person_ids:
                src.person_ids.add(person.pk)
                src.add("person", "人物库", materials_person(person), url="/admin/people?source="+str(person.pk))
    if not pair and task in {"taxonomy", "reading", "relation", "prose", "edition"} and terms and not data.get("placement") and data["section"]!="issue":
        found = materials.find(terms[:3], actor)
        titles = source.published_titles(works=[r["id"] for r in found if r["kind"] == "work"])
        for item in found:
            if item["kind"] == "issue" or item["id"] == str(data.get("object", {}).get("id")):
                continue
            if task == "edition":
                if item["kind"] == "work" and not editions:
                    for e in m.Edition.objects.select_related("work").filter(work_id=item["id"]).order_by("-is_primary", "pk")[:2]:
                        src.version(e)
                continue
            if task == "taxonomy" and item["kind"] not in {"node", "topic", "subdiscipline", "discipline"}:
                continue
            if item["id"] in src.in_path:
                continue
            if item["kind"] == "work":
                if any(r["role"]=="candidate" and r["url"].split("?")[0]==item["url"] for r in src.rows):
                    continue
                src.discovered_work(titles, item["id"], item["label"], item["type"], item["url"])
            else:
                src.add("candidate", item["type"], item["label"], url=item["url"], private=not item.get("published"))
    if task in {"relation", "attribution", "consistency","taxonomy"}:
        links = materials.connections(groups)
        if data.get("object") and data["refs"]:
            selected = {str(ref["id"]) for ref in [data["object"], *data["refs"]]}
            links = [l for l in links if {l["left"]["id"],l["right"]["id"]} <= selected]
        for link in links:
            a, b = link["left"], link["right"]
            for node in (a, b):
                src.add("name", node["type"], node["label"], url=node["url"])
            arrow = "→" if link["direction"] == "directed" else "↔"
            src.add("relation", "已发布关系", f'{a["label"]} {arrow} {b["label"]} · {link["relation"]}')
        if task == "relation" and not data.get("event") and terms and data["section"] in {"timeline","scholar","node"}:
            q = Q()
            for term in terms[:3]:
                q |= Q(title__icontains=term)
            for event in m.TheoryTimelineEvent.objects.filter(q, review_status="approved").order_by("start_year","pk")[:4]:
                context.event_sources(src,event)
        if task in {"attribution","relation","taxonomy"} and (works or links) and not data.get("pin"):
            src.passages(works, terms, links, editions, data)
    pin = data.get("pin")
    if pin:
        row=m.Edition.objects.filter(pk=pin["edition"],work_id=pin["work"]).first()
        if not row or (data.get("edition") and row.pk != data["edition"]):
            raise Changed()
        src.passages([row.work_id],[],[],[row.pk],dict(data,passage=pin["passage"],revision=pin["revision"]))
        if sum(r["group"]==str(pin["passage"]) for r in src.rows)<1:
            raise Changed()
    if data.get("passage") and not any(row["role"]=="passage" for row in src.rows):
        raise Changed()
    if any(LOCAL_ONLY.search(s) or WRITE.search(s) for s in [data["command"],data.get("instruction","")]+[h["value"] for h in data["hints"]]):
        src.local = True
    if data.get("section") == "file" and data.get("object", {}).get("kind") == "work":
        for n, edition in enumerate(m.Edition.objects.select_related("work").filter(
                work_id=data["object"]["id"]).order_by("-is_primary", "pk")[:5]):
            is_selected = edition.pk == data["object"].get("edition_id") if data["object"].get("edition_id") else n == 0
            src.version(edition, "incoming" if is_selected else "edition", "当前版本" if is_selected else "馆藏"+str(n+1))
    context.source_details(src,task,src.rows)
    context.local_contrasts(src,task)
    context.finish(src,data)
    from .intelligent_frame import include_frame, edition_warning
    if task == "edition" and any(edition_warning(r["text"]) for r in src.rows if r["role"] == "incoming"):
        src.local = True
        src.notes.insert(0, "印次不能证明版次。请在版权页分别核对两个数字。")
    include_frame(src, data)
    if src.path_blocked and task=="reading":
        src.local=True
    if src.local:
        for row in src.rows:
            row["allowed"] = False
    return src


def ready(task, rows):
    roles = {r["role"] for r in rows}
    evidence_rows = [r for r in rows if not r.get("draft")]
    if len(evidence_rows) < 2 or not evidence.useful(task, evidence_rows):
        return False
    return {
        "edition": {"incoming", "edition"} <= roles,
        "identity": bool({"role", "line"} & roles) or sum(r["role"] == "person" for r in rows) >= 2,
        "structure": "heading" in roles,
        "taxonomy": "candidate" in roles,
        "attribution": {"context", "passage"} <= roles,
        "relation": "year" in roles or (bool({"relation", "passage"} & roles)
            and sum(r["role"] in {"name", "candidate", "person"} for r in rows) >= 2),
        "prose": bool({"description", "role", "caption", "relation", "passage", "candidate"} & roles),
        "reading": "candidate" in roles,
        "consistency": len({r["text"] for r in rows}) >= 2,
    }[task]


def guide(data, actor):
    task = data["task"]
    src = collect(data, actor)
    identity = [str(actor.pk), task, data["section"], src.stamps, src.rows, src.notes]
    digest = hashlib.sha256(ai.pack(identity)).hexdigest()
    if data.get("fingerprint") and digest != data["fingerprint"]:
        raise Changed()
    result = {}
    if data["cloud"]:
        ids = sorted(set(data["selected"]))
        if ids[-1] > len(src.rows) or len(ids) != len(data["selected"]):
            raise Changed()
        picked = [src.rows[n-1] for n in ids]
        if task=="reading" and any(r.get("draft") and r["allowed"] and i not in ids
                                   for i,r in enumerate(src.rows,1)):
            raise ValidationError("请勾选本次问题，或另填一个可公开的问题。")
        if any(r.get("draft") for r in picked) and not data.get("allow_question"):
            raise PermissionDenied("请先确认可以发送当前问题。")
        group_ids = {r["group"] for r in picked if r["group"]}
        if any(not r["allowed"] for r in picked) or src.local:
            raise PermissionDenied("所选资料只能在馆内核对。")
        if group_ids and (not data["allow_excerpt"] or any(
                sum(r["group"] == key for r in picked) != 3 for key in group_ids)):
            raise ValidationError("请同时选中原文和上下文，并确认可以发送。")
        if task=="attribution" and len(group_ids)>1:
            raise ValidationError("请一次选一段原文和它的上下文。")
        if task == "reading" and any(r["role"] == "goal" and re.search("对读|比较两", r["text"])
                                    for r in src.rows if r["allowed"]):
            if (not any(r["role"] == "goal" and re.search("对读|比较两", r["text"]) for r in picked)
                    or len({r["text"].split(" · ", 1)[0].strip().casefold()
                            for r in picked if r["role"] == "candidate"}) < 2):
                raise ValidationError("请选中对读问题和两部不同的作品。")
        if not ready(task, picked):
            raise ValidationError("还缺少判断依据。请补选材料。")
        rows = [dict(r, value=r["title"]+"｜"+r["text"]) for r in picked]
        if len(ai.pack([r["value"] for r in rows])) >= 2220:
            raise ValidationError("所选文字太长。请少选几行。")
        result, _ = model(task, rows, actor, digest, src.notes, False)
        if result.get("rows"):
            result = {**result, "rows": [ids[n-1] for n in result["rows"]]}
        fresh = type(actor).objects.filter(pk=actor.pk, is_active=True, token_version=actor.token_version).first()
        if not fresh:
            raise PermissionDenied("登录已变化。请重新打开助手。")
        if (capability_snapshot(fresh).access_level not in {"admin", "superadmin"} or
                not all(has_capability(fresh, cap) for cap in [Capability.EDIT_METADATA, Capability.RUN_ENRICHMENT])):
            raise PermissionDenied("请重新登录并核对权限。")
        after = collect(data, fresh)
        if hashlib.sha256(ai.pack([str(actor.pk), task, data["section"], after.stamps,
                                   after.rows, after.notes])).hexdigest() != digest:
            raise Changed()
    if result and task in {"prose","reading"} and result.get("rows"):
        result["rows"]=[n for n in result["rows"] if src.rows[n-1]["role"] not in {"term","goal"}]
    context.interpret(src,task,result)
    from .intelligent_skills import select
    skills = select(data["section"],task,data.get("instruction",""))
    return {"skills": skills, "rows": src.rows, "notes": src.notes, "choice": result or None, "pins": src.pins, "fingerprint": digest,
            "configured": ai.configured(), "quota": budget.status(str(actor.pk)),
            "ready": ready(task, [r for r in src.rows if r["allowed"]])}


def issue_rows(operation, titles, sources, actor, question=""):
    if (capability_snapshot(actor).access_level not in {"admin", "superadmin"}
            or not has_capability(actor, Capability.RUN_ENRICHMENT)):
        raise PermissionDenied("当前账户不能使用云端核对。")
    if (not isinstance(titles, list) or not 1 <= len(titles) <= 12 or len(titles) != len(sources)
            or operation == "comparison" and len(titles) < 2):
        raise ValidationError("请选 1 至 12 项公开材料。比较时至少选两项。")
    goal = {"guide": "用题名介绍本期阅读范围，不推断作品观点",
            "outline": "只写一个提纲标题，不写论断",
            "comparison": "为两项材料拟一个对读问题"}[operation]
    lines = [("goal", "任务", goal)]
    if question:
        if not isinstance(question, str) or LOCAL_ONLY.search(question) or WRITE.search(question):
            raise ValidationError("请核对要公开的问题。")
        lines.append(("goal", "问题", question))
    for i, row in enumerate(sources):
        item = row["source"]
        if (row["target"]["type"] not in {"work", "edition", "node", "person", "reading_path", "timeline"}
                or not item.get("title") or titles[i] != item["title"]):
            raise ValidationError("公开题名已变化或包含原文。请重新选材。")
        lines.append(("candidate", "候选", item["title"]))
    rows = [dict(role=role, title=title, text=s, value=title+"｜"+s) for role,title,s in lines]
    if (any(not source.public_line(r["value"]) or len(r["value"].encode("utf-16-le")) > 200 for r in rows)
            or len(ai.pack([r["value"] for r in rows])) >= 2220):
        raise ValidationError("请减少材料，或缩短要发送的问题。")
    return rows


def issue_candidate(job, sources):
    stats, actor = job.stats, job.created_by
    operation = stats["assistant_operation"]
    rows = issue_rows(operation, stats["cloud_titles"], sources, actor, stats.get("cloud_question", ""))
    task = "reading" if operation == "comparison" else "prose"
    notes = []
    choice, _ = model(task, rows, actor, stats["edit_version"], notes, False)
    if not choice.get("text") or (operation == "comparison" and choice["kind"] != "对读"):
        raise ValidationError("没有得到可核对的短稿。")
    offset = len(rows) - len(sources)
    keys = [sources[n-offset-1]["source_key"] for n in choice["rows"] if n > offset]
    if not keys or (operation == "outline" and choice["kind"] != "提纲"):
        raise ValidationError("没有找到对应的选材。")
    heading = operation == "outline"
    suggestion = {"kind": "heading" if heading else "paragraph", "level": 1 if heading else 0,
                  "text": choice["text"], "source_keys": keys, "gap": ("模型选择材料和角度，本机按题名拟问。请核对原文。" if choice.get("lens") else "仅据公开题名起草，请核对原文。")}
    return {"suggestions": [suggestion]}, {"provider": "Workers AI", "name": "GLM-4.7-Flash"}
