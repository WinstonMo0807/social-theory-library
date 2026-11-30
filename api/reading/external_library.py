"""Stateless read tools for external models. Grants never authenticate site requests."""
import re
from dataclasses import replace
from difflib import SequenceMatcher
from urllib.parse import urlencode
from uuid import UUID

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.db.models import F, Prefetch, Q
from django.urls import reverse
from rest_framework import serializers
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed, NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from catalog import models as m
from catalog.services.knowledge_sources import digest
from catalog.services.publication_eligibility import current_retrieval_source_q
from catalog.services.semantic_search import viewer_access_statuses
from common.private_responses import PrivateAccountResponses
from .curated_sources import KINDS, read_editorial
from .social_ambiguity import inspect_citation, annotate_search
from .library_query import LibraryScopeError, build_library_query, requested_literal
from .library_retrieval import LibraryRetrievalService

GRANT = "stl.external-library.reader.v1"
LOCATOR = "stl.external-library.quote.v1"
TTL = 3600
ACCESS = viewer_access_statuses(authenticated=True)
GUIDANCE = "问馆方如何理解一个问题，用 editorial 查馆方解释并注明栏目和页面。问作者写了什么，用 search 或 literal 查书中原文。遇到转述或概念义项不清，用 interpret 核对具体引文；仍有疑问时保留不确定性。逐字查找可以覆盖所有可读版本。每处引用都附版本、页码和 reader_link，让读者能打开原页。说明谁提出了这个观点，以及在哪些条件下成立。两本书提到同一人物或概念时，只能据此找到相关原文。证据不足就说明缺哪一处。"


class ReaderGrantView(PrivateAccountResponses, APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        user = request.user
        grant = signing.dumps([str(user.pk), user.token_version], salt=GRANT)
        return Response({"token": grant, "token_type": "Bearer", "expires_in": TTL,
                         "tools_url": request.build_absolute_uri(reverse("library-reader-tools")),
                         "schema_url": request.build_absolute_uri(reverse("library-reader-schema"))})


class ReaderGrantAuthentication(BaseAuthentication):
    def authenticate_header(self, request):
        return 'Bearer realm="STL read tools"'

    def authenticate(self, request):
        header = get_authorization_header(request).split()
        if not header:
            return None
        try:
            if len(header) != 2 or header[0].lower() != b"bearer":
                raise ValueError
            uid, version = signing.loads(header[1].decode("ascii"), salt=GRANT, max_age=TTL)
            user = get_user_model().objects.get(pk=uid, token_version=version, is_active=True)
        except (ValueError, signing.BadSignature, get_user_model().DoesNotExist) as exc:
            raise AuthenticationFailed("只读凭证无效或已过期，请在书库重新生成。") from exc
        return user, None


def assets(*, require_fulltext=True):
    return m.Asset.objects.filter(current_retrieval_source_q(asset_prefix="", access_statuses=ACCESS, require_fulltext=require_fulltext))


def pages(*, require_fulltext=True):
    return m.RevisionPage.objects.filter(
        current_retrieval_source_q(asset_prefix="document_revision__asset", access_statuses=ACCESS, require_fulltext=require_fulltext),
        document_revision_id=F("document_revision__asset__edition__active_catalog_revision__document_revision_id"),
    ).select_related("document_revision__asset__edition__active_catalog_revision")


def book(asset):
    revision = asset.edition.active_catalog_revision
    return {"title": (revision.snapshot.get("work") or {}).get("title", ""),
            "work_id": str(asset.edition.work_id), "edition_id": str(asset.edition_id),
            "document_revision_id": str(revision.document_revision_id)}


def excerpt(page, start, end, *, citation=None):
    if not 0 <= start < end <= len(page.text) or digest(page.text) != page.content_hash:
        raise NotFound("这段引文暂时无法核实。")
    text = page.text[start:end]
    anchor = citation or signing.dumps([str(page.pk), start, end, digest(text)], salt=LOCATOR)
    asset = page.document_revision.asset
    query = urlencode({"page":page.page_number, "revision":page.document_revision_id, "citation":anchor})
    return {**book(asset), "source_kind": "book_text", "source_label": "书中原文", "asset_id": str(asset.pk), "page": page.page_number, "printed_page": page.printed_label,
            "start": start, "end": end, "quote": text, "citation": anchor,
            "reader_url": f"/reader/{asset.pk}?{query}",
            "reader_link": f"{settings.PUBLIC_WEB_URL.rstrip('/')}/reader/{asset.pk}?{query}"}


def validate(citation, *, asset_id=None, selection=None):
    try:
        pk, start, end, fingerprint = signing.loads(citation, salt=LOCATOR)
        eligible = pages(require_fulltext=False)
        if asset_id is not None:
            eligible = eligible.filter(document_revision__asset_id=asset_id)
        page = eligible.get(pk=pk)
        result = excerpt(page, start, end, citation=citation)
        if digest(result["quote"]) != fingerprint:
            raise ValueError
    except (signing.BadSignature, ValueError, m.RevisionPage.DoesNotExist) as exc:
        raise NotFound("这段引文无法核实。请重新检索原文。") from exc
    if selection is not None:
        left, right = selection
        if not start <= left < right <= end:
            raise serializers.ValidationError("所选文字超出了这段引文。请核对起止位置。")
        if (left, right) != (start, end):
            return excerpt(page, left, right)
    return result


class ReaderQuoteFocus(PrivateAccountResponses, APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, asset_id):
        citation = request.query_params.get("citation", "")
        if not citation or len(citation) > 2000:
            raise NotFound("找不到这处引文。")
        row = validate(citation, asset_id=asset_id)
        return Response({"id":citation, "asset_id":str(asset_id), "document_revision_id":row["document_revision_id"],
                         "title":row["title"], "page_index":row["page"], "printed_label":row["printed_page"],
                         "text":row["quote"], "start":row["start"], "end":row["end"],
                         "bbox":[], "width":0, "height":0, "geometry_status":"unknown"})


def named_work_scope(question):
    """Resolve an explicit title using only the reader-visible publication snapshot."""
    if re.search(r"跨书|其他(?:书|文献|作品)|另一本|哪些(?:书|文献|作品)|(?:比较|对照|对比).{0,80}《", question):
        return None, None
    titles = list(dict.fromkeys(re.findall(r"《([^《》\n]{2,120})》", question)))
    if len(titles) != 1:
        return None, None
    title = titles[0].strip()
    key = "edition__active_catalog_revision__snapshot__work__title"
    shelf = assets(require_fulltext=False).select_related("edition__active_catalog_revision")
    exact = shelf.filter(**{key+"__iexact": title})
    ids = list(exact.order_by().values_list("edition__work_id", flat=True).distinct()[:2])
    if len(ids) == 1:
        return ids[0], None
    matches = [book(asset) for asset in exact.order_by("pk")[:5]]
    if not matches and len(title) >= 4:
        nearby = shelf.filter(Q(**{key+"__istartswith":title[:2]}) | Q(**{key+"__iendswith":title[-2:]}))
        scored = []
        for asset in nearby.order_by("pk")[:80]:
            item = book(asset)
            similarity = SequenceMatcher(None, title.casefold(), item["title"].casefold(), autojunk=False).ratio()
            if similarity >= 0.76:
                scored.append((similarity, item))
        matches = [item for _, item in sorted(scored, key=lambda row: -row[0])[:5]]
    return None, {"passages":[], "retrieval_sufficient":False, "match":"none", "requested_title":title,
                  "reason":"work_confirmation_needed" if matches else "work_title_not_found", "candidate_books":matches,
                  "guidance":"有相近或同名书目。请核对书名和版本，选定作品后用 work_id 再查。"
                             if matches else "在可读馆藏中没有找到这个书名。请核对书名或译名，再查原文。"}


def question_phrases(question):
    """Literal leads, never a claim that a quotation answers the question."""
    quoted = re.findall(r'“([^”\n]{2,80})”|「([^」\n]{2,80})」|"([^"\n]{2,80})"', question)
    phrases = [next(part.strip() for part in item if part) for item in quoted]
    if re.search(r"[\u3400-\u9fff]", question):
        phrases.extend(re.findall(r"(?<![A-Za-z])[A-Za-z][A-Za-z-]{3,}(?:[ \t]+[A-Za-z][A-Za-z-]{1,}){0,5}", question))
    return list(dict.fromkeys(term for term in phrases if len(term) >= 2))[:3]


def section_pages(nodes, section, page_count):
    """Find a unique reader-visible section, stopping before its next sibling."""
    def norm(text):
        return re.sub(r"\s+", "", text).casefold()
    wanted = norm(section)
    def matches_title(title):
        text = norm(title)
        return text.startswith(wanted) and not (wanted[-1].isdigit() and text[len(wanted):len(wanted)+1].isdigit())
    def trusted(node):
        return node.get("calibration_status") in ("confirmed", "native") or node.get("source") == "pdf_bookmark"
    matches = [i for i, node in enumerate(nodes) if matches_title(node.get("title", ""))]
    if len(matches) != 1:
        return None
    i = matches[0]
    start = nodes[i].get("pdf_page")
    level = nodes[i].get("level", 1)
    if not start or not trusted(nodes[i]):
        return None
    sibling = next((n for n in nodes[i+1:] if n.get("level", 1) <= level), None)
    if sibling and (not sibling.get("pdf_page") or not trusted(sibling)):
        return None
    upper = sibling["pdf_page"] - 1 if sibling else page_count
    return (start, upper) if upper and start <= upper else None


def find_passages(question, limit, work_id=None, *, asset=None):
    from catalog.services.document_outline import public_outline

    from .external_sections import observed_section, section_leads
    from catalog.services.retrieval.author_scope import named_foreword_author

    unresolved = None
    if work_id is None:
        work_id, unresolved = named_work_scope(question)
    sections = list(dict.fromkeys(re.findall(r"序言|序文|前言|第[一二三四五六七八九十百0-9]+章|\b(?:foreword|preface|chapter [0-9]+)\b", question, re.I)))
    if len(sections) == 1 and sections[0].casefold() in {"序言", "前言", "preface", "序文", "foreword"}:
        shelf = assets().select_related("edition__active_catalog_revision")
        editions = []
        if asset is not None:
            editions = [asset]
        elif work_id:
            editions = shelf.filter(edition__work_id=work_id)
        elif unresolved and unresolved.get("candidate_books"):
            editions = shelf.filter(edition_id__in=[r["edition_id"] for r in unresolved["candidate_books"]])
        elif not unresolved and (signer := named_foreword_author(question)):
            revs = list(pages().filter(text__icontains=signer).order_by()
                        .values_list("document_revision_id", flat=True).distinct()[:13])
            if len(revs) <= 12:
                editions = shelf.filter(edition__active_catalog_revision__document_revision_id__in=revs)
        observed = observed_section(question, editions)
        if observed:
            edition, lower, upper, _ = observed
            within = Q(page_number__range=(lower, upper))
            indexed = retrieve_passages(question, limit, edition.edition.work_id,
                                        page_filter=within, asset=edition)
            resolved = section_leads(question, observed, limit, pages(), excerpt,
                                     indexed=indexed if indexed.get("retrieval_sufficient") else None)
            if resolved:
                return resolved
            if indexed["passages"]:
                return indexed
    if unresolved is not None:
        return unresolved
    if (asset is not None and not asset.edition.active_catalog_revision.fulltext_ready
            or asset is None and work_id and not assets().filter(edition__work_id=work_id).exists()
            and assets(require_fulltext=False).filter(edition__work_id=work_id).exists()):
        return {"passages":[], "retrieval_sufficient":False, "match":"none", "reason":"work_index_pending",
                "guidance":"这一版可以阅读，索引还在准备。可以用 literal 查原句，用 contents 查目录，用 page 读原页。"}
    if not sections:
        return retrieve_passages(question, limit, work_id, asset=asset)
    if not work_id:
        return {"passages":[], "retrieval_sufficient":False, "match":"none", "reason":"work_scope_needed",
                "guidance":"请先从目录选定作品和版本，再查这篇序言或这一章。"}
    ranges = {}
    editions = [asset] if asset else assets().select_related("edition__active_catalog_revision").filter(edition__work_id=work_id)
    for edition_asset in editions:
        nodes = public_outline(edition_asset, access_statuses=ACCESS)
        bounds = [section_pages(nodes, section, edition_asset.page_count) for section in sections]
        if all(bounds):
            ranges[str(edition_asset.edition.active_catalog_revision.document_revision_id)] = bounds
    if ranges:
        page_filter = Q()
        for revision, bounds in ranges.items():
            for lower, upper in bounds:
                page_filter |= Q(document_revision_id=revision, page_number__range=(lower, upper))
        found = retrieve_passages(question, limit, work_id, page_filter=page_filter, asset=asset)
        if found["passages"]:
            return found
    return {"passages":[], "retrieval_sufficient":False, "match":"none", "reason":"section_evidence_missing",
            "sections":sections, "guidance":"这本书还没有能在指定章节内核实的引文。可用 contents 查目录，用 page 读原页。"}


def retrieve_passages(question, limit, work_id, *, page_filter=None, asset=None):
    query, scope, _ = build_library_query(conversation=None, question=question, retrieval_profile="stable",
                                         scope={"work_id": str(work_id)} if work_id else None)
    scope = replace(scope, semantic_filters={**scope.semantic_filters, "_allowed_access_statuses": ACCESS})
    section_limited = page_filter is not None
    if asset is not None:
        scope = replace(scope, asset_id=str(asset.pk))
        revision_filter = Q(document_revision_id=asset.edition.active_catalog_revision.document_revision_id)
        page_filter = revision_filter if page_filter is None else page_filter & revision_filter
    response = LibraryRetrievalService().retrieve(library_query=query, resolved_scope=scope)
    available = pages()
    if work_id:
        available = available.filter(document_revision__asset__edition__work_id=work_id)
    if page_filter is not None:
        available = available.filter(page_filter)
    results = []
    every_revision_verified = True
    for hit in response.evidence:
        page = available.filter(document_revision__asset_id=hit.asset_id, page_number=hit.page_index).first()
        text = hit.original_passage
        revision = hit.retrieval_provenance.get("document_revision_id")
        if page and revision and str(page.document_revision_id) != str(revision):
            continue
        if not page or not text:
            continue
        offsets = hit.retrieval_provenance.get("source_offsets")
        if (revision and isinstance(offsets, (list, tuple)) and len(offsets) == 2
                and all(type(n) is int for n in offsets) and 0 <= offsets[0] < offsets[1] <= len(page.text)
                and page.text[offsets[0]:offsets[1]] == text):
            start = offsets[0]
        elif page.text.count(text) == 1:
            start = page.text.index(text)
        else:
            continue
        every_revision_verified &= bool(revision) and len(text) <= 1200 and not hit.retrieval_provenance.get("excerpt_truncated", False)
        results.append(excerpt(page, start, start + min(len(text), 1200)))
        if len(results) == limit:
            break
    if results:
        complete = not section_limited and response.sufficient and every_revision_verified and len(results) == len(response.evidence)
        # Discovery can return the requested number of neighbours for a book
        # the library does not own. A signed page proves the text is accessible.
        if not work_id and asset is None:
            literal = requested_literal(question)
            if not literal or not any(literal in item["quote"] for item in results):
                return {"passages": results, "retrieval_sufficient": False, "match": "discovery",
                        "reason": "source_scope_unconfirmed",
                        "guidance": f"找到 {len(results)} 段可能相关的原文。请核对书名、作者和原句。题目指定了作品时，请选定那本书再查。"}
        from catalog.services.retrieval.author_scope import requested_author_sources
        sources = [{"id": row["citation"], "source_work": row["title"], "exact": row["quote"],
                    "locator": {"document_revision_id": row["document_revision_id"]}} for row in results]
        if requested_author_sources(question, sources) == set():
            return {"passages": results, "retrieval_sufficient": False, "match": "discovery",
                    "reason": "author_source_unconfirmed", "guidance": "这些原页尚不能确认题中作者的说法。请核对署名和正文出处。"}
        return {"passages": results, "retrieval_sufficient": complete, "match": "discovery", "guidance": GUIDANCE}
    # An unavailable generation cannot establish relevance. For an explicit topic
    # question we can still locate its exact wording in the eligible source pages.
    phrase = requested_literal(question)
    if not phrase:
        topic = re.match(r"^(?:请问[，, ]*)?(?:(?:书库|馆藏)(?:中|里)?)?(?:有)?哪些(?:文献|文章|著作|书籍|作品|书)(?:中)?(?:讨论|提到|涉及|提及|研究)(?:了|过)?([^？?。，,！!；;\n]{2,48})[？?。]?(?:请(?:给出|列出|注明|提供).*)?$", question.strip())
        if topic:
            phrase = topic.group(1).strip()
    if phrase and 2 <= len(phrase) <= 160:
        located = literal_passages(phrase, limit, work_id, distinct_works=not work_id, page_filter=page_filter)
        return {**located, "retrieval_sufficient": False, "phrase": phrase,
                "guidance": "以下原页含有该词。请读引文后判断是在讨论这个问题，还是仅仅提到。当前检索不足以说明覆盖了哪些文献。"}
    for term in question_phrases(question):
        located = literal_passages(term, limit, work_id, distinct_works=not work_id, page_filter=page_filter)
        if located["passages"]:
            return {**located, "phrase":term, "match":"literal_mention", "retrieval_sufficient":False,
                    "guidance":"这些原页含有题中的词。请核对书名、章节和发言者，再判断能否回答问题。"}
    return {"passages": [], "retrieval_sufficient": False, "match": "none", "guidance": GUIDANCE,
            "reason": response.insufficiency_reason or "no_verified_source"}


def literal_passages(phrase, limit, work_id, *, distinct_works=False, page_filter=None, exact_asset=None):
    # Literal matching reads the same authenticated page snapshots as "page".
    # Publication, rights, current revision and PDF checksum still apply.
    available = pages(require_fulltext=False).filter(text__contains=phrase)
    if exact_asset is not None:
        available = available.filter(document_revision_id=exact_asset.edition.active_catalog_revision.document_revision_id)
    if page_filter is not None:
        available = available.filter(page_filter)
    if work_id:
        available = available.filter(document_revision__asset__edition__work_id=work_id)
    if distinct_works:
        from django.db.models import Window
        from django.db.models.functions import RowNumber
        available = available.annotate(work_rank=Window(RowNumber(), partition_by=F("document_revision__asset__edition__work_id"),
                                                        order_by=[F("document_revision_id").asc(), F("page_number").asc()])).filter(work_rank=1)
    results = []
    for page in available.order_by("document_revision_id", "page_number")[:limit]:
        start = page.text.find(phrase)
        if start >= 0:
            results.append(excerpt(page, max(0, start - 128), min(len(page.text), start + len(phrase) + 192)))
        if len(results) == limit:
            break
    return {"passages": results, "match": "literal", "guidance": GUIDANCE}


def grounded_statements(statements, revisions):
    from catalog.services.academic_vocabulary import PREDICATES
    from catalog.services.knowledge_public import assertion_public, prime_assertion_visibility

    source_rows = m.AssertionSource.objects.select_related("attribution", "document_revision__asset")
    people = m.AssertionParticipant.objects.select_related("entity", "edition")
    segments = m.EvidenceSegment.objects.select_related("page__document_revision__asset__edition__active_catalog_revision")
    links = m.AssertionEvidence.objects.select_related("anchor").order_by("pk").prefetch_related(
        Prefetch("anchor__segments", queryset=segments, to_attr="reader_segments"))
    statements = list(statements.prefetch_related(
        Prefetch("sources", queryset=source_rows, to_attr="retrieval_sources"),
        Prefetch("participants", queryset=people, to_attr="retrieval_participants"),
        Prefetch("evidence", queryset=links, to_attr="reader_evidence")))
    visibility = {}
    prime_assertion_visibility(statements, visibility)
    rows = []
    for statement in statements:
        sources = statement.retrieval_sources
        if not sources or any(revisions.get(s.document_revision_id) != (s.edition_id, s.work_id) for s in sources) or not assertion_public(statement, visibility=visibility):
            continue
        source_ids = {s.document_revision_id for s in sources}
        evidenced = set()
        evidence = []
        for link in statement.reader_evidence:
            segments = link.anchor.reader_segments
            if (not segments or link.anchor.document_revision_id not in source_ids
                    or digest([seg.page.text[seg.start:seg.end] for seg in segments]) != link.anchor.content_hash):
                evidence = []
                break
            for seg in segments:
                if (seg.page.document_revision_id not in revisions or seg.page.document_revision_id != link.anchor.document_revision_id
                        or digest(seg.page.text[seg.start:seg.end]) != seg.content_hash):
                    evidence = []
                    break
                if not 0 <= seg.start < seg.end <= len(seg.page.text):
                    evidence = []
                    break
                evidenced.add(seg.page.document_revision_id)
                evidence.append({**excerpt(seg.page, seg.start, min(seg.end, seg.start + 1200)), "stance": link.stance})
            else:
                continue
            break
        if not evidence or evidenced != source_ids:
            continue
        rows.append({"id": str(statement.pk), "claim": statement.text, "expression": statement.expression,
                     "predicate": statement.predicate, "predicate_label": PREDICATES.get(statement.predicate, statement.predicate),
                     "direction": statement.direction, "conditions": statement.conditions,
                     "participants": [{"role": p.role, "entity_id": str(p.entity_id) if p.entity_id else None,
                                       "name": p.entity.label if p.entity_id else None,
                                       "work_id": str(p.work_id or p.edition.work_id) if p.work_id or p.edition_id else None,
                                       "edition_id": str(p.edition_id) if p.edition_id else None}
                                      for p in statement.retrieval_participants],
                     "sources": [{"work_id": str(s.work_id), "edition_id": str(s.edition_id), "document_revision_id": str(s.document_revision_id),
                                  "expression": s.expression, "attribution": s.attribution.label if s.attribution_id else None}
                                 for s in sources], "evidence": evidence})
    return rows


def knowledge(work_id, limit, offset):
    from catalog.services.editorial_blocks import block_references
    from .curated_work_sources import published_selections
    from .curated_sources import read_editorial

    if not assets(require_fulltext=False).filter(edition__work_id=work_id).exists():
        raise NotFound()
    groups, more = published_selections(work_id, offset, limit)
    editorial = read_editorial({"work_id": work_id, "offset": offset, "limit": limit})
    more = more or editorial["next_offset"] is not None
    selections = {"editorial": editorial["editorial"], "editorial_selections": [group for group in groups if len(group["work_ids"]) == 1],
                  "cross_book_readings": [{**group, "relation_type": "selected_in_same_editorial_entry",
                                          "relation_label": "同一馆编条目选读"}
                                         for group in groups if len(group["work_ids"]) > 1]}
    revisions = {r: (e, w) for r, e, w in assets().values_list(
        "edition__active_catalog_revision__document_revision_id", "edition_id", "edition__work_id")}
    if work_id not in {work for _, work in revisions.values()}:
        return {**selections, "assertions": [], "wiki": [], "stated_work_relations": [], "shared_assertion_sources": [],
                "shared_entity_contexts": [], "next_offset": offset + limit if more else None, "reason": "work_index_pending",
                "guidance": "这部作品可以阅读。知识条目还在准备，可先查目录或打开原页。"}
    statements = m.Assertion.objects.filter(
        Q(sources__work_id=work_id) | Q(participants__work_id=work_id) | Q(participants__edition__work_id=work_id),
        status="published").distinct().order_by("pk")
    rows = grounded_statements(statements[offset:offset + limit], revisions)
    ids = {row["id"] for row in rows}
    verified = {row["id"]: row for row in rows}
    wiki = []
    for page in m.KnowledgePage.objects.filter(work_id=work_id, status="published").order_by("pk"):
        for i, block in enumerate(page.body_blocks):
            references = block_references(block)
            if not references or any(r["type"] != "assertion" for r in references):
                continue
            try:
                cited = list(dict.fromkeys(str(UUID(str(r.get("id")))) for r in references))
            except ValueError:
                continue
            if ids.isdisjoint(cited):
                continue
            missing = set(cited) - verified.keys()
            if missing:
                additional = m.Assertion.objects.filter(pk__in=missing, status="published")
                verified.update(dict.fromkeys(missing))
                verified.update((row["id"], row) for row in grounded_statements(additional, revisions))
            if not all(verified.get(key) for key in cited):
                continue
            anchor = next((key for key in cited if any(source["work_id"] == str(work_id)
                          for source in verified[key]["sources"])), None)
            if anchor in ids:
                wiki.append({"title": page.title, "section": i + 1, "text": str(block.get("text") or ""),
                             "assertions": cited, "cited_assertions": [verified[key] for key in cited]})
    relations = [{"assertion_id": row["id"], "work_ids": sorted({s["work_id"] for s in row["sources"]})}
                 for row in rows if len({s["work_id"] for s in row["sources"]}) > 1]
    shared_entities = []
    participants = m.AssertionParticipant.objects.filter(assertion_id__in=ids, entity__isnull=False)
    entity_ids = participants.values_list("entity_id", flat=True)
    related = m.Assertion.objects.filter(status="published", participants__entity_id__in=entity_ids).exclude(
        sources__work_id=work_id).distinct().order_by("pk")[:limit]
    others = grounded_statements(related, revisions) if ids else []
    if others:
        links = list(m.AssertionParticipant.objects.filter(assertion_id__in=ids | {r["id"] for r in others},
            entity_id__in=entity_ids).values_list("assertion_id", "entity_id"))
        by_entity = {}
        for assertion, entity in links:
            by_entity.setdefault(str(entity), set()).add(str(assertion))
        for other in others:
            for entity, linked in by_entity.items():
                if other["id"] in linked and ids & linked:
                    shared_entities.append({"kind": "shared_entity_context", "entity_id": entity,
                        "source_assertion_ids": sorted(ids & linked), "other": other})
    # A shared subject can suggest further reading. Only an explicit, published
    # predicate with distinct subject/object works expresses a cross-work claim.
    typed = [link for link in stated_work_relations(rows, revisions)
             if str(work_id) in (link["subject_work_id"], link["object_work_id"])]
    return {**selections, "assertions": rows, "wiki": wiki, "stated_work_relations":typed, "shared_assertion_sources": relations,
            "shared_entity_contexts": shared_entities,
            "next_offset": offset + limit if more or statements[offset + limit:offset + limit + 1].exists() else None}


def stated_work_relations(rows, revisions):
    visible = {str(work) for _, work in revisions.values()}
    for row in rows:
        endpoints = [{p["work_id"] for p in row["participants"] if p["role"] == role and p.get("work_id")}
                     for role in ("subject", "object")]
        if not row["predicate"] or any(len(ids) != 1 or not ids <= visible for ids in endpoints):
            continue
        subject, target = (next(iter(ids)) for ids in endpoints)
        if subject != target:
            yield {"assertion_id": row["id"], "subject_work_id": subject, "object_work_id": target,
                   "predicate": row["predicate"], "direction": row["direction"]}


def published_work_relation_probe(revision_ids):
    """Check that a reader can resolve a stated relation and its primary evidence."""
    revisions = {r: (e, w) for r, e, w in assets().filter(
        edition__active_catalog_revision__document_revision_id__in=revision_ids).values_list(
            "edition__active_catalog_revision__document_revision_id", "edition_id", "edition__work_id")}
    claims = (m.Assertion.objects.filter(status="published", sources__document_revision_id__in=revisions)
              .exclude(predicate="").filter(participants__role="subject").filter(participants__role="object")
              .order_by("pk").distinct())
    while batch := list(claims.values_list("pk", flat=True)[:64]):
        rows = grounded_statements(m.Assertion.objects.filter(pk__in=batch).order_by("pk"), revisions)
        for row in rows:
            relation = next(stated_work_relations([row], revisions), None)
            if relation:
                locations = [{k: ev[k] for k in ("document_revision_id", "page", "start", "end")}
                             for ev in row["evidence"]]
                return {"ready": True, "example": relation, "locations": locations}
        claims = claims.filter(pk__gt=batch[-1])
    return {"ready": False, "example": None, "locations": []}


def selected_asset(args, *, require_fulltext=True):
    asset = assets(require_fulltext=require_fulltext).select_related("edition__active_catalog_revision").filter(
        edition_id=args["edition_id"], edition__active_catalog_revision__document_revision_id=args["document_revision_id"]
    ).first()
    if not asset or (args.get("work_id") and asset.edition.work_id != args["work_id"]):
        raise NotFound("这个版本的原文已更换或无法阅读，请重新查询馆藏。")
    return asset


def edition_reading(args):
    from catalog.services.document_outline import public_outline

    # Direct reader links remain usable during indexing, under the same active
    # revision, file checksum and access rules as the ordinary reader.
    asset = selected_asset(args, require_fulltext=False)
    offset, limit = args["offset"], args["limit"]
    if args["tool"] == "contents":
        nodes = public_outline(asset, access_statuses=ACCESS)
        keys = ("id", "parent_id", "level", "title", "pdf_page", "printed_label", "calibration_status")
        return {**book(asset), "page_count":asset.page_count,
                "outline_status":"available" if nodes else "no_visible_outline", "nodes":[{k:n[k] for k in keys if k in n} for n in nodes[offset:offset + limit]],
                "next_offset":offset + limit if len(nodes) > offset + limit else None}
    page = pages(require_fulltext=False).filter(document_revision_id=args["document_revision_id"], page_number=args["page"]).first()
    if page is None:
        raise NotFound("这个版本没有可读取的这一页。")
    end = min(len(page.text), offset + 1200)
    has_text = bool(page.text.strip())
    if not has_text or offset >= end:
        location = urlencode({"page": page.page_number, "revision": page.document_revision_id})
        return {**book(asset), "page": page.page_number, "passage": None, "next_offset": None,
                "text_length": len(page.text), "reason": "end_of_page" if has_text else "no_page_text",
                "guidance": "已到本页文字末尾。" if has_text else "这页还没有可引用的文字。可以打开 PDF 查看原页。",
                "reader_link": f"{settings.PUBLIC_WEB_URL.rstrip('/')}/reader/{asset.pk}?{location}"}
    return {"passage": excerpt(page, offset, end), "next_offset": end if end < len(page.text) else None}


class ToolQuery(serializers.Serializer):
    tool = serializers.ChoiceField(choices=["catalog", "search", "literal", "knowledge", "verify", "contents", "page", "editorial", "interpret"])
    kind = serializers.ChoiceField(choices=list(KINDS), required=False)
    entry_id = serializers.UUIDField(required=False)
    revision = serializers.RegexField(r"^[0-9a-f]{64}$", required=False)
    term = serializers.CharField(max_length=60, required=False)
    edition_id = serializers.UUIDField(required=False)
    document_revision_id = serializers.UUIDField(required=False)
    page = serializers.IntegerField(min_value=1, required=False)
    work_id = serializers.UUIDField(required=False)
    question = serializers.CharField(min_length=2, max_length=600, required=False)
    citation = serializers.CharField(max_length=1200, required=False)
    start = serializers.IntegerField(min_value=0, required=False)
    end = serializers.IntegerField(min_value=1, required=False)
    limit = serializers.IntegerField(default=8, min_value=1, max_value=20)
    offset = serializers.IntegerField(default=0, min_value=0, max_value=1000000)


class ReaderToolView(PrivateAccountResponses, APIView):
    authentication_classes = [ReaderGrantAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not request.query_params:
            return Response({"version": 1, "method": "GET", "parameter": "tool",
                             "tools": {"editorial": ["kind?", "work_id?", "entry_id?", "question?", "revision?", "offset", "limit"],
                                       "interpret": ["citation", "term?"], "catalog": ["offset", "limit"], "search": ["question", "work_id?", "edition_id?", "document_revision_id?", "limit"],
                                       "contents": ["edition_id", "document_revision_id", "offset", "limit"],
                                       "page": ["edition_id", "document_revision_id", "page", "offset"],
                                       "literal": ["question", "work_id?", "edition_id?", "document_revision_id?", "limit"],
                                       "knowledge": ["work_id", "offset", "limit"], "verify": ["citation", "start?", "end?"]},
                             "guidance": GUIDANCE})
        query = ToolQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        args = query.validated_data
        name, limit, offset = args["tool"], args["limit"], args["offset"]
        required = {"search": "question", "literal": "question", "knowledge": "work_id", "verify": "citation", "interpret": "citation"}.get(name)
        if required and required not in args:
            raise serializers.ValidationError({required: "请填写这项参数。"})
        selection = None
        if "start" in args or "end" in args:
            if name != "verify" or "start" not in args or "end" not in args:
                raise serializers.ValidationError("选取部分引文时，请用 verify 并同时填写 start 和 end。")
            selection = (args["start"], args["end"])
        if name == "editorial":
            return Response(read_editorial(args))
        if name == "interpret":
            return Response(inspect_citation(args["citation"], args.get("term", "")))
        if name in ("contents", "page"):
            needed = ["edition_id", "document_revision_id"] + (["page"] if name == "page" else [])
            if missing := [key for key in needed if key not in args]:
                raise serializers.ValidationError({key:"请填写这项参数。" for key in missing})
            return Response(edition_reading(args))
        if name == "catalog":
            docs = assets(require_fulltext=False).select_related("edition__active_catalog_revision").order_by("edition_id")
            subset = list(docs[offset:offset + limit + 1])
            return Response({"books": [{**book(asset), "fulltext_ready": asset.edition.active_catalog_revision.fulltext_ready} for asset in subset[:limit]],
                             "next_offset": offset + limit if len(subset) > limit else None})
        if name == "verify":
            return Response(validate(args["citation"], selection=selection))
        if name == "knowledge":
            return Response(knowledge(args["work_id"], limit, offset))
        asset = None
        if "edition_id" in args or "document_revision_id" in args:
            if "edition_id" not in args or "document_revision_id" not in args:
                raise serializers.ValidationError("限定版本时，请同时填写出版版本和正文修订编号。")
            asset = selected_asset(args, require_fulltext=False)
        work_id = asset.edition.work_id if asset else args.get("work_id")
        if name == "literal":
            page_filter = Q(document_revision_id=args["document_revision_id"]) if asset else None
            return Response(literal_passages(args["question"], limit, work_id, page_filter=page_filter, exact_asset=asset))
        try:
            found = find_passages(args["question"], limit, work_id, asset=asset)
            return Response(annotate_search(found, args["question"], args.get("term", "")))
        except LibraryScopeError as exc:
            raise serializers.ValidationError({"work_id": "找不到可供问答的作品。"}) from exc


class ReaderSchemaView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        # The descriptor is public. Every call carrying collection data requires a reader grant.
        def parameter(name, schema, description, required=False):
            return {"name": name, "in": "query", "schema": schema, "required": required, "description": description}
        parameters = [
            parameter("tool", {"type": "string", "enum": list(ToolQuery().fields["tool"].choices)},
                      "editorial 查馆方发布的栏目和正文，interpret 核对有歧义的引文，catalog 列馆藏，search 查问题，literal 找原句，contents 读目录，page 读指定原页，knowledge 读有出处的知识，verify 核对引文。", True),
            parameter("kind", {"type":"string", "enum":list(KINDS)}, "馆编栏目。tradition 是理论流派，topic 是主题，issue 是特别策划，scholar 是学者。"),
            parameter("entry_id", {"type":"string", "format":"uuid"}, "与 kind 一起使用，读取所选条目的正文。"),
            parameter("revision", {"type":"string"}, "读取馆编正文时带上检索返回的修订值，可核对条目是否已经改版。"),
            parameter("term", {"type":"string","maxLength":60}, "需要辨义的原文词语。仅在同一词语对应多个馆内义项时复核。"),
            parameter("edition_id", {"type":"string", "format":"uuid"}, "读目录或原页时填写馆藏返回的版本编号。"),
            parameter("document_revision_id", {"type":"string", "format":"uuid"}, "与出版版本编号一起使用，可将检索限定到同一版原文。"),
            parameter("page", {"type":"integer", "minimum":1}, "要读取的 PDF 页码。"),
            parameter("work_id", {"type": "string", "format": "uuid"}, "限定作品。读取知识时必填。"),
            parameter("question", {"type": "string", "minLength": 2, "maxLength": 600}, "检索的问题或要查找的原句。"),
            parameter("citation", {"type": "string"}, "verify 使用的引文编号，由检索工具返回。"),
            parameter("start", {"type": "integer", "minimum": 0}, "只引段中一句时，与 end 一起交给 verify。从原页开头计 Unicode 字符，第一个位置为 0。"),
            parameter("end", {"type": "integer", "minimum": 1}, "所选文字之后的第一个位置。核对通过后会返回这句话自己的引文编号和原页链接。"),
            parameter("limit", {"type": "integer", "minimum": 1, "maximum": 20, "default": 8}, "每次最多返回的条数。"),
            parameter("offset", {"type": "integer", "minimum": 0}, "翻页时使用上一次返回的 next_offset。"),
        ]
        path = reverse("library-reader-tools")
        quote = {"$ref": "#/components/schemas/SourceQuote"}
        result = {"type": "object", "properties": {
            "passage": {"oneOf": [quote, {"type": "null"}], "description": "本页可核对的文字。为空时请查看 reason。"},
            "reader_link": {"type": "string", "format": "uri", "description": "阅读本版 PDF 原页。引用文字请使用 passage 里的 citation。"},
            "text_length": {"type": "integer", "minimum": 0},
            "passages": {"type": "array", "items": quote, "description": "可逐字核对的正文。请为答案中的每个判断引用相应段落。"},
            "section_context": {"type": "array", "items": {"allOf": [quote, {
                "type": "object", "required": ["purpose"], "properties": {
                    "purpose": {"type": "string", "enum": ["heading", "opening", "signature", "title_attestation", "author_credit"]}
                }}]}, "description": "标题、开头、落款和题记各有出处。作序人的署名可查落款，被评述者的姓名和身份可查开头。请按所引原页写出姓名。"},
            "retrieval_sufficient": {"type": "boolean", "description": "为假时仍需核对正文，材料不足以作答时请说明缺口。"},
            "section_byline": {"type": "object", "description": "这一节的落款。说到作序人的身份时，请引用 signature_citation。书中转述的观点另查正文。",
                               "required": ["as_printed", "signature_citation"], "properties": {
                                   "as_printed": {"type": "string"}, "signature_citation": {"type": "string"},
                                   "name_in_question": {"type": "string"}, "author_credit_citation": {"type": "string"}}},
            "books": {"type":"array", "description":"读者可以打开的当前版本。fulltext_ready 表示这版已开放全文检索。", "items":{"type":"object","properties":{"title":{"type":"string"},"work_id":{"type":"string"},"edition_id":{"type":"string"},"document_revision_id":{"type":"string"},"fulltext_ready":{"type":"boolean"}}}},
            "candidate_books": {"type": "array", "items": {"type": "object"}, "description": "可能符合书名的作品，请读者选定后再查。"},
            "cross_book_readings": {"type":"array", "items":{"type":"object"}, "description":"馆方在同一栏目选读的不同作品。每段附馆方选段理由和可核对的原文。作品间的继承或批评须另有依据。"},
            "editorial_selections": {"type":"array", "items":{"type":"object"}, "description":"馆方在栏目中选读的本书原文，含选段理由与原页。"},
            "editorial": {"type":"array", "description":"馆方解释。可用 work_id 限定到与一部作品有关的栏目。注明栏目和 editorial_link。引用书中的话时请另查原页。",
                          "items":{"type":"object","properties":{"entry_id":{"type":"string"},"kind":{"type":"string"},"revision":{"type":"string"},
                              "source_kind":{"const":"library_editorial"},"title":{"type":"string"},"editorial_link":{"type":"string","format":"uri"},
                              "excerpt":{"type":"string"},"sections":{"type":"array","items":{"type":"object","properties":{"section":{"type":"string"},"text":{"type":"string"}}}}}}},
            "ambiguities":{"type":"array","items":{"type":"object"},"description":"同一处原文存在的候选读法。"},
            "attribution_review":{"type":"object","description":"可能有歧义的引文和原文依据。请据此向读者说明有哪些读法。"},
            "status":{"type":"string","description":"needs_context 表示这处引文需要结合上下文阅读，no_competing_reading 表示未检出竞争读法。"},
            "guidance": {"type": "string"},
            "reason": {"type": "string"},
        }, "additionalProperties": True}
        source_quote = {"type": "object", "required": ["document_revision_id", "page", "start", "end", "quote", "citation", "reader_link"],
            "properties": {"source_kind":{"const":"book_text"}, "source_label":{"const":"书中原文"}, "document_revision_id": {"type": "string", "format": "uuid"},
                           "page": {"type": "integer", "minimum": 1}, "start": {"type": "integer", "minimum": 0},
                           "end": {"type": "integer", "minimum": 1}, "quote": {"type": "string"},
                           "citation": {"type": "string", "description": "将这个值原样交给 verify，可再次核对当前可读的原文。"},
                           "reader_link": {"type": "string", "format": "uri", "description": "打开本版原页，定位这段引文。"}}}
        return Response({"openapi": "3.1.0", "info": {"title": "STL 馆藏只读工具", "version": "1.0.0"},
            "servers": [{"url": request.build_absolute_uri("/").rstrip("/")}],
            "paths": {path: {"get": {"operationId": "readLibrary", "summary": "查书目、馆藏原文和已发布知识",
                "description": GUIDANCE, "parameters": parameters, "security": [{"readerGrant": []}],
                "responses": {"200": {"description": "返回所选工具的结果。",
                    "content": {"application/json": {"schema": result}}},
                    "401": {"description": "请读者重新生成只读凭证。"}, "404": {"description": "来源已撤回或无法核实。"}}}}},
            "components": {"schemas": {"SourceQuote": source_quote}, "securitySchemes": {"readerGrant": {"type": "http", "scheme": "bearer"}}}})
