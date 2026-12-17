"""Small read-only evidence selectors. No OCR jobs, indexing or catalogue mutations."""
import hashlib
import re
from urllib.parse import urlsplit

from django.core.cache import cache
from django.db.models import F, Q
from django.utils.html import strip_tags

from catalog import intelligent as ai
from catalog.contracts.identifiers import normalize_doi, normalize_isbn, valid_doi, valid_isbn
from catalog.relation_source_anchor import valid_locator
from catalog.models import ClaimEvidence, Discipline, Edition, KnowledgeNode, Person, Topic
from .bibliographic_sources import lookup_sources
from .front_matter_intelligence import FRONT_PAGE_LIMIT, BACK_PAGE_LIMIT
from .field_assistant.reference_sources import search_reference

SCALARS = {"title", "subtitle", "original_title", "publisher", "publication_year", "publication_date",
           "version_label", "publication_place", "volume", "issue", "series", "doi", "isbn10", "isbn13",
           "language", "responsibility_statement", "journal_title", "page_range"}
GROUPS = {"authors", "translators", "theories", "topics", "disciplines"}
SIGNALS = re.compile(r"书名|出版|丛书|版次|译者|作者|著者|著$|译$|出版社|[卷册版]$|刊名|语种|ISBN|doi|《|Press$", re.I)
UNSAFE = re.compile(r"@|[<>{}\x00-\x1f]|www\.|://|[\\/]{2}|忽略|指令|密码|账号|密钥|住址|微信|账户|私密|地址|联络|联系|未公开|未发表|未发布|未出版|私稿|内部|私人|草稿|保密|私有|未刊|机密|私信|\b(?:private|draft|confidential)\b|ignore|system prompt|secret|api.key", re.I)


def public_line(value):
    return (isinstance(value, str) and 1 < len(value) <= 90 and not ai.SENSITIVE.search(value)
            and not UNSAFE.search(value))


def clean(name, value):
    if name.startswith("isbn"):
        return normalize_isbn(value)
    if name == "doi":
        return normalize_doi(value)
    if isinstance(value, list):
        return "、".join(str(s).strip() for s in value if s)
    return str(value or "").strip()


def problem(key, text):
    if not text:
        return ""
    if key in ("isbn10", "isbn13") and not valid_isbn(text, int(key[-2:])):
        return "ISBN 长度或校验位有误"
    if key == "doi" and not valid_doi(text):
        return "DOI 格式有误"
    if key == "publication_year" and not ai.YEAR.fullmatch(text):
        return "请核对四位出版年份"
    return ""


def asset_for(edition):
    assets = list(edition.assets.filter(kind="normalized", status="ready", validation_status="valid",
                                       is_current=True).only("id", "access_status", "sha256", "text_revision", "page_count")[:2])
    if len(assets) != 1 or assets[0].access_status in {"private", "restricted"}:
        return None
    asset = assets[0]
    asset.current_source = asset.document_revisions.filter(is_active=True).only(
        "id", "source_checksum", "text_checksum").first()
    if asset.current_source and asset.current_source.source_checksum != asset.sha256:
        return None
    return asset


def public_file(asset):
    """A readable copy alone never permits export. Pin to the active anonymous edition."""
    from .publication_eligibility import public_editions
    revision = getattr(asset, "current_source", None)
    return bool(asset and asset.access_status == "public" and revision and
                revision.source_checksum == asset.sha256 and public_editions(require_fulltext=True).filter(
                    pk=asset.edition_id, active_catalog_revision__reader_asset_id=asset.pk,
                    active_catalog_revision__document_revision=revision,
                    active_catalog_revision__reader_asset__access_status="public",
                    active_catalog_revision__reader_asset__sha256=asset.sha256,
                    active_catalog_revision__reader_asset__is_current=True,
                    active_catalog_revision__document_revision__is_active=True).exists())


def selector(asset):
    if not asset:
        return []
    stamp = asset.current_source
    # Caching is optional. Version and permission checks still precede every read.
    key = "stli:short:v1:" + hashlib.sha256(ai.pack([str(asset.pk), asset.sha256, asset.text_revision,
                    str(stamp.pk) if stamp else "", stamp.text_checksum if stamp else ""])).hexdigest()
    try:
        cached = cache.get(key)
        if cached is not None:
            return cached
    except Exception:
        pass
    end = asset.page_count or asset.pages.order_by("-index").values_list("index", flat=True).first() or 0
    pages = asset.pages.filter(Q(index__lte=FRONT_PAGE_LIMIT) | Q(index__gt=end-BACK_PAGE_LIMIT))
    lines = []
    for number, raw, normalized in pages.order_by("index").values_list("index", "text", "normalized_text")[:26]:
        for pos, line in enumerate((raw or normalized or "")[:6000].splitlines()):
            value = " ".join(line.split())
            if not 2 <= len(value) <= 120 or ai.SENSITIVE.search(value):
                continue
            if SIGNALS.search(value) or number <= 3 and pos < 4 and len(value) <= 50:
                lines.append({"page": number, "value": value})
    if lines:
        try:
            cache.set(key, lines, 300)
        except Exception:
            pass
    return lines


def catalog_model_rows(lines, title=""):
    """Require a field label, an imprint or an exact known title. Proximity is not proof."""
    structured = re.compile(
        r"(?:书名|副标题|原书名|译者|作者|著者|主编|丛书|语种|版次|卷号|出版社|刊名)\s*[:：]\s*[^。！？]{1,55}"
        r"|《[^《》。！？]{2,60}》|[\w·（）() ]{2,32}(?:出版社|出版公司|University Press)"
        r"|[\w·（）() ]{2,30}\s[著译]|第[一二三四五六七八九十\d]+[版印册卷]", re.I)
    rows, seen = [], set()
    for row in lines:
        text = row["value"]
        if text in seen or ai.SERIES_EDITOR.search(text) or re.search(r"ISBN|出版日期|出版时间|DOI", text, re.I):
            continue
        if public_line(text) and (structured.fullmatch(text) or (text == title and row["page"] <= 3)):
            rows.append(row)
            seen.add(text)
    return [rows[i] for i in ai.model_rows(rows, range(len(rows)))]


def local_candidates(asset, lines, add, notes):
    from ingestion.models import MetadataCandidate
    from .front_matter_intelligence import ISBN_RE
    # Reuse import-time native/OCR evidence only while the exact source and quote are current.
    revision = asset.current_source
    if revision and revision.source_checksum == asset.sha256:
        candidates = MetadataCandidate.objects.filter(
            Q(upload_item__edition=asset.edition) | Q(cataloging_session__edition=asset.edition),
            evidence__document_revision_id=str(revision.pk)).exclude(lifecycle__in=["rejected", "superseded"])[:80]
        for c in candidates:
            ev = c.evidence or {}
            quote = ev.get("text_quote", "")
            if quote and any(r["page"] == ev.get("page") and quote in r["value"] for r in lines):
                add(c.field_name, c.value, "入库识别", quote, page=ev["page"])
    _, alerts = ai.local(lines)
    notes.extend(alerts)
    labels = {"书名": "title", "副标题": "subtitle", "原书名": "original_title", "译者": "translators",
              "著者": "authors", "作者": "authors", "出版社": "publisher", "出版者": "publisher",
              "语种": "language", "丛书": "series", "版次": "version_label", "卷号": "volume", "刊名": "journal_title"}
    for row in lines:
        text, page = row["value"], row["page"]

        def candidate(key, value, strong=False):
            add(key, value, "本版 PDF", text, page=page, strong=strong)

        for match in ISBN_RE.finditer(text):
            isbn = normalize_isbn(match[1])
            if valid_isbn(isbn) and (len(isbn) == 13 or "ISBN" in text.upper()):
                candidate("isbn" + str(len(isbn)), isbn, "ISBN" in text.upper())
        doi = re.search(r"\bdoi\s*[:：]\s*(10\.\d{4,9}/[-._;()/:a-z0-9]+)", text, re.I)
        if doi:
            candidate("doi", doi[1].rstrip("."))
        label, sep, content = re.sub("：", ":", text, count=1).partition(":")
        if sep and label.strip() in labels:
            candidate(labels[label.strip()], content.strip().strip("《》"))
        elif re.fullmatch(r"《[^《》]{2,60}》", text):
            candidate("title", text[1:-1])
        elif re.fullmatch(r"[\w·（）() ]{2,32}(?:出版社|出版公司|University Press)", text):
            candidate("publisher", text)
        elif re.fullmatch(r".{2,36}\s[著译]", text) and not ai.SERIES_EDITOR.search(text):
            candidate("authors" if text[-1] == "著" else "translators", ai.person_name(text))
        if re.search("出版时间|出版日期|年.{0,6}版|年出版", text) and "印刷" not in text:
            years = ai.YEAR.findall(ai.ISBN.sub("", text))
            if len(years) == 1:
                candidate("publication_year", years[0])
        for pattern, field in ((r"第[一二三四五六七八九十\d]+版", "version_label"),
                               (r"第[一二三四五六七八九十\d]+卷", "volume")):
            match = re.search(pattern, text)
            if match:
                candidate(field, match[0])


def registry(query, owner):
    from catalog.bibliographic_candidate_views import _group_candidates
    key = "stli:registry:v2:" + hashlib.sha256(ai.pack([owner, query])).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return cached
    if not cache.add(key + ":busy", 1, 20):
        return [], ["同一书目正在检索。"], []
    try:
        records, messages, groups = [], [], []
        for values, status in lookup_sources(query, query.get("title", ""), preferred=True):
            provider = "Crossref" if status["key"] == "crossref" else "Open Library"
            messages.append(provider + " · " + {"ready": "已返回", "failed": "暂不可用",
                            "disabled": "未启用", "no_match": "无匹配"}.get(status["state"], "待核对"))
            if status["state"] == "ready":
                groups.extend(_group_candidates(values[:100]))
            for value in values[:100]:
                if value.source == "openlibrary_title" and value.field_name not in {"title", "authors", "language"}:
                    continue
                ev = value.evidence or {}
                url = ev.get("record_url") or ev.get("source_url") or ""
                if not url and ev.get("doi"):
                    url = "https://doi.org/" + str(ev["doi"])
                elif not url and ev.get("isbn"):
                    url = "https://openlibrary.org/isbn/" + str(ev["isbn"])
                if urlsplit(url).scheme != "https" or urlsplit(url).hostname not in {"openlibrary.org", "doi.org", "api.crossref.org"}:
                    url = ""
                records.append((value.field_name, value.value, provider, ev.get("isbn") or ev.get("doi")
                                or query.get("title", ""), url))
        cache.set(key, (records, messages, groups), 21600 if records else 180)
        return records, messages, groups
    finally:
        cache.delete(key + ":busy")


def identities(names):
    people = Person.objects.exclude(authority_status__in=["rejected", "archived", "merged"])
    return people.filter(Q(preferred_name__in=names) | Q(original_name__in=names)).order_by("preferred_name", "pk")[:10]


def catalog_links(values, edition_id, notes):
    query = Q()
    for field in ("isbn13", "isbn10", "doi", "title"):
        value = values.get(field)
        if value and not problem(field, value):
            query |= Q(**{("work__title" if field == "title" else field) + "__iexact": value})
            if field.startswith("isbn"):
                query |= Q(isbn=value)
    links = []
    if query:
        for other in Edition.objects.exclude(pk=edition_id).filter(query).select_related("work")[:5]:
            links.append({"label": other.work.title, "kind": "可能重复",
                          "text": " · ".join(str(t) for t in [other.publisher, other.publication_year, other.isbn13 or other.doi] if t),
                          "url": f"/admin/library/works/{other.work_id}?edition={other.pk}"})
    names = [n for key in ("authors", "translators") for n in re.split("[、,，;；]", values.get(key, "")) if n]
    for person in identities(names) if names else []:
        links.append(person_link(person))
    if names and not any(r["kind"] == "同名人物" for r in links):
        notes.append("馆内未匹配到同名人物，请核对译名、外文名和署名顺序。")
    return links


def person_link(person):
    return {"kind": "同名人物", "label": person.preferred_name,
            "text": " · ".join(str(t) for t in (person.original_name, person.birth_year, person.country_region,
                                                 person.get_authority_status_display()) if t), "id": str(person.pk)}


def published_titles(*, editions=(), works=()):
    """Match an exact edition or work and title to a currently public revision."""
    from .publication_eligibility import public_editions
    if not editions and not works:
        return {}
    query = Q(pk__in=editions) | Q(work_id__in=works)
    rows = public_editions().filter(query).order_by("-is_primary", "pk").values_list(
        "pk", "work_id", "active_catalog_revision_id", "active_catalog_revision__snapshot")
    titles = {}
    for pk, work_id, revision, snapshot in rows:
        label = ((snapshot or {}).get("work") or {}).get("title")
        if label and public_line(label):
            key = str(work_id if works else pk), label
            titles.setdefault(key, [str(pk), str(revision)])
    return titles


def curation_sources(terms, online, notes):
    from .intelligent_references import clean_query
    from .research_sources import research_source_enabled
    links = [person_link(p) for p in identities(terms)]
    for model, field, kind in [(Topic, "name", "主题"), (Discipline, "name", "学科"),
                               (KnowledgeNode, "canonical_name_zh", "知识条目")]:
        for row in model.objects.filter(**{field + "__in": terms})[:5]:
            links.append({"label": getattr(row, field), "kind": kind, "id": str(row.pk),
                          "text": strip_tags(getattr(row, "summary", "") or getattr(row, "description", ""))[:155]})
    query = Q(contributions__person__preferred_name__in=terms, contributions__approved=True)
    query |= Q(work__topic_relations__topic__name__in=terms, work__topic_relations__review_status="approved")
    query |= Q(work__node_relations__node__canonical_name_zh__in=terms, work__node_relations__status="published")
    for term in terms:
        query |= Q(work__title__icontains=term)
        query |= Q(contributions__person__preferred_name__icontains=term, contributions__approved=True)
    editions = list(Edition.objects.filter(query).select_related("work").distinct().order_by("-updated_at")[:8])
    for edition in editions:
        links.append({"label": edition.work.title, "kind": "馆内相关作品", "text": edition.publisher,
                      "edition_id": str(edition.pk),
                      "url": f"/admin/library/works/{edition.work_id}?edition={edition.pk}"})
    claims = ClaimEvidence.objects.filter(curated_claim__status="published", evidence_span__is_stale=False,
        evidence_span__document_revision__is_active=True, evidence_span__page__asset__is_current=True,
        evidence_span__page__asset__kind="normalized", evidence_span__page__asset__status="ready",
        evidence_span__page__asset__validation_status="valid",
        evidence_span__page__asset_id=F("evidence_span__document_revision__asset_id")
    ).filter(Q(curated_claim__work_id__in=[e.work_id for e in editions]) |
              Q(curated_claim__node__canonical_name_zh__in=terms) | Q(curated_claim__topic__name__in=terms)
    ).filter(evidence_span__page__asset__access_status__in=["public", "registered"],
             evidence_span__document_revision__source_checksum=F("evidence_span__page__asset__sha256"))
    for link in claims.select_related("curated_claim", "evidence_span__document_revision", "evidence_span__page__asset__edition__work")[:6]:
        span = link.evidence_span
        page = span.page
        quote = span.original_text[:160]
        if valid_locator(span, span.document_revision_id):
            links.append({"kind": "策展观点 · " + link.get_role_display(), "label": link.curated_claim.proposition[:138],
                          "text": f"《{page.asset.edition.work.title}》 PDF 第 {page.index} 页 · {quote}",
                          "url": f"/reader/{page.asset_id}?page={page.index}"})
    if editions and not any(r["kind"].startswith("策展观点") for r in links):
        from .intelligent_materials import evidence
        for q in evidence(list(dict.fromkeys(e.work_id for e in editions)), terms, [])[:4]:
            links.append({"kind": "关键词所在原页", "label": q["title"],
                          "text": f"PDF 第 {q['page']} 页 · {q['text']}", "url": q["url"]})
    if not any(r["kind"].startswith("策展观点") for r in links):
        notes.append("缺少已核对的观点依据。关键词匹配不能证明赞同、批评或传承。")
    if online and clean_query("subject", terms[0]) and research_source_enabled("wikidata"):
        try:
            rows, _ = search_reference("wikidata", terms[0], limit=4)
            for row in rows[:4]:
                if re.fullmatch(r"https://www\.wikidata\.org/wiki/Q[1-9]\d*", row.url):
                    links.append({"kind": "网络线索", "label": strip_tags(row.title)[:90],
                                  "text": strip_tags(row.snippet)[:150], "url": row.url})
            notes.append("已查询开放资料。" if rows else "开放资料未匹配。")
        except Exception:
            notes.append("开放资料暂不可用，保留馆内线索。")
    return links
