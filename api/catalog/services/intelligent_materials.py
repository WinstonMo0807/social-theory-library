"""Resolve the editor's temporary set on demand, using current object and evidence policies."""
from django.db.models import F, Q
from rest_framework import serializers

from catalog.models import Work, ScholarProfile, KnowledgeRelation, ScholarRelation, EvidenceCuration, PersonNodeRelation
from catalog.relation_source_anchor import valid_locator
from .content_placements import PAGES
from .curation_projects import visible_issues
from .intelligent_harness import LOCAL_ONLY, WRITE
from .intelligent_review import keywords, model, ANGLES
from .shared_curation import sources

NAMES = {"work": "作品", "scholar": "学者", "node": "理论与概念", "topic": "主题", "reading_path": "阅读路径",
         "discipline": "学科", "subdiscipline": "子学科", "issue": "特别策划"}
FIELDS = {"work": "title", "scholar": "person__preferred_name", "node": "canonical_name_zh", "topic": "name",
          "reading_path": "title", "discipline": "name", "subdiscipline": "name", "issue": "title"}


class Reference(serializers.Serializer):
    kind = serializers.ChoiceField(choices=list(NAMES))
    id = serializers.UUIDField()
    edition_id = serializers.UUIDField(required=False)

    def validate(self, attrs):
        if attrs.get("edition_id") and attrs["kind"] != "work":
            raise serializers.ValidationError("版本只能用于作品。")
        return attrs


def queryset(kind, actor):
    if kind == "issue":
        return visible_issues(actor)
    if kind == "work":
        return Work.objects.all()
    if kind == "scholar":
        return ScholarProfile.objects.select_related("person").exclude(
            person__authority_status__in=["archived", "merged", "rejected"])
    rows = PAGES[kind][0].objects.all()
    if kind == "node":
        return rows.exclude(status__in=["archived", "rejected"])
    return rows


def card(kind, row):
    key = str(row.pk)
    title = row.person.preferred_name if kind == "scholar" else getattr(row, FIELDS[kind])
    href = ("/admin/library/works/" if kind == "work" else PAGES[kind][2]) + key
    return {"kind": kind, "id": key, "label": title, "url": href,
            "type": row.get_node_type_display() if kind == "node" else NAMES[kind]}


def find(terms, actor):
    if not terms:
        return []
    output = []
    for kind, field in FIELDS.items():
        match = Q()
        for term in terms:
            match |= Q(**{field+"__icontains": term})
            if kind == "scholar":
                match |= Q(person__original_name__icontains=term) | Q(
                    person__name_variants__name__icontains=term,
                    person__name_variants__is_verified=True, person__name_variants__displayable=True)
            if kind == "node":
                match |= Q(canonical_name_en__icontains=term) | Q(aliases__alias__icontains=term, aliases__is_verified=True)
            if kind == "topic":
                match |= Q(search_aliases__icontains=term)
            if kind == "work":
                match |= Q(editions__contributions__approved=True, editions__contributions__person__preferred_name__icontains=term)
                match |= Q(original_title__icontains=term) | Q(uniform_title__icontains=term)
        for row in queryset(kind, actor).filter(match).distinct().order_by(field, "pk")[:6]:
            item = card(kind, row)
            item["published"] = getattr(row, "editorial_status", getattr(row, "status", "")) == "published"
            output.append(item)
    return sorted(output, key=lambda r: r["label"] not in terms)


def related(kind, row):
    if kind == "work":
        return [row.pk]
    if kind == "scholar":
        ids = row.person.contributions.filter(approved=True).values_list("edition__work_id", flat=True)
    elif kind == "reading_path":
        ids = row.items.filter(work_id__isnull=False, status="active").values_list("work_id", flat=True)
    elif kind in {"topic", "discipline", "subdiscipline"}:
        ids = row.work_relations.filter(review_status="approved").values_list("work_id", flat=True)
    elif kind == "node":
        ids = row.work_relations.filter(status="published").values_list("work_id", flat=True)
    else:
        return []
    return list(ids.order_by("work_id" if kind not in {"scholar"} else "edition__work_id").distinct()[:10])


def next_section(kind, row, works):
    """Describe the next useful check, never a new publication requirement."""
    if kind in {"scholar", "node", "topic"}:
        evidence = EvidenceCuration.objects.filter(object_type=kind, object_id=row.pk, active_revision__isnull=False).exists()
        if not works:
            return "核对关联作品", "materials" if kind == "node" else "works"
        if not evidence:
            return "核对原文选材", "passages"
    if kind == "node":
        return "核对关系方向", "relations"
    if kind == "scholar":
        return "核对学术关系", "theory"
    if kind == "topic":
        return "整理争论与问题", "questions"
    if kind == "reading_path":
        return ("检查先修关系", "dependencies") if works else ("安排阅读阶段", "paths")
    return "打开编辑", ""


def connections(groups, *, identities=False, within_pair=False):
    def identity(row):
        if not identities:
            return {}
        return {"identity": [row._meta.model_name, str(row.pk), row.updated_at.isoformat(), row.relation_type]}

    output = []
    for kind, cls, name in (("scholar", ScholarRelation, "scholar"), ("node", KnowledgeRelation, "node")):
        source, target = "source_"+name, "target_"+name
        ids = list(groups.get(kind, {}))
        if not ids:
            continue
        query = Q(**{source+"_id__in": ids}) | Q(**{target+"_id__in": ids})
        if within_pair:
            if len(ids)!=2:
                continue
            query=Q(**{source+"_id":ids[0],target+"_id":ids[1]}) | Q(**{source+"_id":ids[1],target+"_id":ids[0]})
        paths = [s + ("__person" if kind == "scholar" else "") for s in (source, target)]
        for row in cls.objects.select_related(*paths).filter(query, status="published").order_by("pk")[:6]:
            output.append({**identity(row), "left": card(kind, getattr(row, source)), "right": card(kind, getattr(row, target)),
                           "direction": row.direction, "relation": row.get_relation_type_display() if kind == "node" else row.summary[:100],
                           "pin": str(row.evidence_span_id or ""), "revision": str(row.source_document_revision_id or "")})
    people = [s.person_id for s in groups.get("scholar", {}).values()]
    nodes = list(groups.get("node", {}))
    if (people and nodes) or (not within_pair and (people or nodes)):
        people_match, node_match = Q(person_id__in=people), Q(node_id__in=nodes)
        cross = PersonNodeRelation.objects.select_related("person__scholar_profile__person", "node").filter(
            (people_match & node_match) if within_pair else (people_match | node_match), status="published",
            person__scholar_profile__editorial_status="published", node__status="published").order_by("pk")
        for row in cross[:6]:
            scholar = card("scholar", row.person.scholar_profile)
            node = card("node", row.node)
            output.append({**identity(row), "left": node if row.node_is_source else scholar,
                           "right": scholar if row.node_is_source else node,
                           "direction": row.direction, "relation": row.relation_label or row.get_relation_type_display(),
                           "pin": str(row.evidence_span_id or ""), "revision": str(row.source_document_revision_id or "")})
    return output


def evidence(work_ids, terms, relations, versions=None):
    pinned = {r["pin"]: r["revision"] for r in relations if r["pin"]}
    if not pinned and not (work_ids and terms):
        return []
    base = sources("span").filter(is_stale=False, document_revision__is_active=True,
                document_revision__source_checksum=F("page__asset__sha256"),
                page__asset__access_status__in=["public", "registered"], page__asset__kind="normalized",
                page__asset__is_current=True, page__asset__status="ready", page__asset__validation_status="valid")
    if versions:
        base = base.filter(~Q(page__asset__edition__work_id__in=versions.keys()) | Q(
            page__asset__edition_id__in=[e for ids in versions.values() for e in ids]))
    rows = list(base.filter(pk__in=pinned)) if pinned else []
    if terms and work_ids:
        query = Q()
        for term in terms:
            query |= Q(original_text__icontains=term)
        # Per-work limit keeps a single long book from crowding out all other sources.
        for wid in work_ids[:6]:
            rows.extend(base.filter(query, page__asset__edition__work_id=wid)
                        .order_by("-page__asset__edition__is_primary", "page_number", "start_offset")[:2])
    result = {}
    for span in rows:
        key = str(span.pk)
        if not valid_locator(span, pinned.get(key, span.document_revision_id)):
            continue
        page = span.page
        edition = page.asset.edition
        text = span.original_text
        pos = min((text.casefold().find(t.casefold()) for t in terms if t.casefold() in text.casefold()), default=0)
        start = max(0, pos-72)
        result[key] = {"id": key, "work": str(edition.work_id), "edition_id": str(edition.pk), "title": edition.work.title, "page": page.index,
                       "printed": span.printed_page_label or page.printed_label, "edition": edition.version_label,
                       "text": text[start:start+216], "revision": str(span.document_revision_id),
                       "url": f"/reader/{page.asset_id}?page={page.index}&passage={span.pk}&revision={span.document_revision_id}"}
    return list(result.values())


def indexed_passages(terms, actor, notes):
    """An explicit search can find works even before a topic has been catalogued."""
    from catalog.models import DocumentRevision
    from .retrieval.objects import search

    found = {}
    for term in terms[:2]:
        if not 2 <= len(term) <= 80 or '"' in term:
            continue
        # Exact, permission-scoped keyword retrieval only. No embeddings, graph or reranker.
        try:
            group = search(f'"{term}"', actor, source_types=["original_text"], mode="keyword",
                           limit=12)["groups"]["original_text"]
        except Exception:
            notes.append("馆内原文检索暂不可用，已保留其他材料。")
            break
        if group["status"] != "ready":
            notes.append("部分原文暂时无法检索，未命中不代表书中没有相关讨论。")
            if group["status"] == "failed":
                break
        rows = [r for r in group["results"] if r.get("page_text_range") and r.get("reader_available")
                and term.casefold() in r["text"].casefold()]
        # Retrieval checks the exact page slice. Recheck that its file and edition are current.
        revisions = DocumentRevision.objects.filter(
            pk__in=[r["document_revision_id"] for r in rows], is_active=True,
            source_checksum=F("asset__sha256"), asset__is_current=True, asset__status="ready",
            asset__validation_status="valid", asset__kind="normalized",
            asset__access_status__in=["registered", "public"]
        ).values_list("pk", "asset_id", "asset__edition_id", "asset__edition__work_id")
        allowed = {tuple(map(str, ids)) for ids in revisions}
        for r in rows:
            rev, asset, edition, work = (r[k] for k in ("document_revision_id", "asset_id", "edition_id", "work_id"))
            if (rev, asset, edition, work) not in allowed or work in found:
                continue
            page = r["pdf_page"]
            start = max(0, r["text"].casefold().find(term.casefold()) - 72)
            found[work] = {"id": r["id"], "work": work, "edition_id": edition, "title": r["title"],
                           "page": page, "printed": r.get("printed_page_label", ""),
                           "edition": r.get("bibliography", {}).get("version_label", ""),
                           "text": r["text"][start:start+216], "revision": rev,
                           "url": f"/reader/{asset}?page={page}&revision={rev}"}
            if len(found) == 6:
                return list(found.values())
    return list(found.values())


def materials(data, actor, *, lookup=True):
    terms = keywords(data["command"], {}) if data["command"] else []
    groups, items, work_ids, notes = {}, [], [], []
    versions = {}
    if len({(r["kind"], r["id"], r.get("edition_id")) for r in data["refs"]}) != len(data["refs"]):
        raise serializers.ValidationError("请移除重复的材料。")
    for kind in dict.fromkeys(r["kind"] for r in data["refs"]):
        ids = [r["id"] for r in data["refs"] if r["kind"] == kind]
        groups[kind] = queryset(kind, actor).in_bulk(ids)
    for ref in data["refs"]:
        kind, key = ref["kind"], ref["id"]
        obj = groups[kind].get(key)
        if not obj:
            notes.append("一项材料已变化或不可访问，已排除。")
            continue
        entry = card(kind, obj)
        if ref.get("edition_id"):
            edition = obj.editions.filter(pk=ref["edition_id"]).first()
            if not edition:
                raise serializers.ValidationError("所选版本已变化。请重新选择。")
            versions.setdefault(key, []).append(edition.pk)
            entry["edition_id"] = str(edition.pk)
            entry["label"] += " · " + (edition.version_label or edition.publisher or str(edition.publication_year or "版次待核对"))
            entry["url"] += "?edition=" + str(edition.pk)
        works = related(kind, obj)
        work_ids.extend(works)
        action, section = next_section(kind, obj, works)
        path = entry["url"] + (("&" if "?" in entry["url"] else "?")+"section="+section if section else "")
        items.append({**entry, "action": action, "target": path})
    work_ids = list(dict.fromkeys(work_ids))
    hits = find(terms, actor) if lookup else []
    if lookup and not terms and work_ids:
        hits = [card("work", w) for w in Work.objects.filter(pk__in=work_ids)[:10]]
    links = connections(groups)
    quotes = evidence(work_ids, terms, links, versions)
    if lookup and terms and not items and not hits and not data["refs"]:
        quotes = indexed_passages(terms, actor, notes)
        hits = [card("work", w) for w in Work.objects.filter(pk__in=[q["work"] for q in quotes])]
    if terms and items and not quotes:
        notes.append("所选材料暂未找到可定位的原文。可换关键词，或先选定作品。")
    draft = ""
    if len(items) >= 2:
        a, b = [i["label"] for i in items[:2]]
        if data["cloud"] and not (LOCAL_ONLY.search(data["command"]) or WRITE.search(data["command"])):
            from .intelligent_sources import public_line
            from .publication_eligibility import public_editions
            focus = data["command"].strip()
            rows = [dict(role="goal", title="任务", text="为两项材料拟一个对读问题")]
            if focus:
                rows.append(dict(role="goal", title="问题", text=focus))
            # Use the exact activated title. No unpublished titles, private issue names or snippets.
            selected = [i for i in items if i["kind"] == "work"]
            editions = public_editions().filter(work_id__in=[i["id"] for i in selected])
            available = {}
            for work, pk, snapshot in editions.values_list("work_id", "pk", "active_catalog_revision__snapshot"):
                available.setdefault(str(work), {})[str(pk)] = ((snapshot or {}).get("work") or {}).get("title")
            for entry in selected:
                choices = available.get(entry["id"], {})
                edition = entry.get("edition_id") or (next(iter(choices)) if len(choices) == 1 else None)
                title = choices.get(edition)
                if title and title not in [r["text"] for r in rows]:
                    rows.append(dict(role="candidate", title="候选", text=title))
            lines = [dict(r, value=r["title"]+"｜"+r["text"]) for r in rows]
            choice = {}
            if sum(r["role"]=="candidate" for r in lines) < 2:
                notes.append("请选两部已公开的作品。有多个版本时，请先确定版本。")
            elif all(public_line(r["value"]) for r in lines):
                choice, _ = model("reading", lines, actor, focus, notes, False)
            if choice.get("kind") == "对读" and choice.get("text"):
                draft = choice["text"]
                if choice.get("lens"):
                    notes.append("模型选了两份材料和比较角度，本机按题名拟问。")
            else:
                notes.append("没有得到可核对的对读问题，已保留所选材料。")
        else:
            draft = f"把“{a}”与“{b}”放在一起读。{ANGLES['context']}"
    return {"items": items, "hits": hits, "relations": links, "quotes": quotes, "notes": notes, "draft": draft}
