from unittest.mock import patch

import pytest
from django.core import signing
from rest_framework.test import APIClient
from catalog.models import RevisionPage
from catalog.services.knowledge_sources import digest
from reading.external_library import GRANT
from tests.test_library_assistant import create_source_work


BASE = "/api/reading/library-tools/v1/"


def grant(reader_client):
    response = reader_client.post(BASE + "access/")
    assert response.status_code == 200 and "no-store" in response["Cache-Control"]
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer " + response.data["token"])
    return client


@pytest.mark.django_db
def test_scoped_read_only_grant_and_revocation(reader_client, reader_user):
    tool = grant(reader_client)
    assert tool.get(BASE).status_code == 200
    assert tool.post(BASE, {"tool": "catalog"}).status_code == 405
    assert tool.post(BASE + "access/").status_code == 401
    assert tool.get("/api/reading/library-conversations/").status_code == 401
    assert APIClient().get(BASE).status_code == 401
    reader_user.token_version += 1
    reader_user.save(update_fields=["token_version"])
    assert tool.get(BASE).status_code == 401


@pytest.mark.django_db
def test_expired_grant(reader_user):
    with patch("django.core.signing.time.time", return_value=100):
        token = signing.dumps([str(reader_user.pk), reader_user.token_version], salt=GRANT)
    assert APIClient().get(BASE, HTTP_AUTHORIZATION="Bearer " + token).status_code == 401


@pytest.mark.django_db
def test_quote_resolution_and_withdrawal(reader_client):
    work, edition, asset = create_source_work()
    asset.validation_status = "valid"
    asset.save(update_fields=["validation_status"])
    txt = "文章先转述了甲的说法，再提出不同的解释。"
    page = RevisionPage.objects.create(document_revision=asset.document_revisions.get(), page_number=3,
                                      text=txt, content_hash=digest(txt), printed_label="1", text_source="native")
    tool = grant(reader_client)
    assert tool.get(BASE, {"tool": "catalog"}).data["books"][0]["work_id"] == str(work.pk)
    args = {"tool": "literal", "question": "甲的说法", "work_id": str(work.pk)}
    row = tool.get(BASE, args).data["passages"][0]
    from urllib.parse import parse_qs, urlsplit
    from uuid import uuid4
    href = urlsplit(row["reader_url"])
    query = parse_qs(href.query)
    from django.conf import settings
    assert row["reader_link"] == settings.PUBLIC_WEB_URL.rstrip("/") + row["reader_url"]
    assert href.path == f"/reader/{asset.pk}"
    assert query == {"page":["3"], "revision":[str(page.document_revision_id)], "citation":[row["citation"]]}
    focus_path = f"/api/reading/quotes/{asset.pk}/focus/"
    focus = reader_client.get(focus_path, {"citation":row["citation"]})
    assert focus.status_code == 200 and focus.data["text"] == row["quote"]
    assert (focus.data["start"], focus.data["end"]) == (row["start"], row["end"])
    verify_args = {"tool": "verify", "citation": row["citation"]}
    left = txt.index("甲的说法")
    right = left + len("甲的说法")
    short = tool.get(BASE, {**verify_args, "start": left, "end": right}).data
    assert short["quote"] == "甲的说法"
    assert reader_client.get(focus_path, {"citation": short["citation"]}).data["text"] == short["quote"]
    assert tool.get(BASE, {**verify_args, "citation": short["citation"], "start": left, "end": right+1}).status_code == 400
    assert tool.get(BASE, {**verify_args, "start": right, "end": left}).status_code == 400
    assert tool.get(BASE, {**verify_args, "start": left}).status_code == 400
    assert focus.data["document_revision_id"] == row["document_revision_id"] and focus.data["bbox"] == []
    assert APIClient().get(focus_path, {"citation":row["citation"]}).status_code == 401
    assert reader_client.get(f"/api/reading/quotes/{uuid4()}/focus/", {"citation":row["citation"]}).status_code == 404
    assert row["quote"] == txt[row["start"]:row["end"]] and row["page"] == page.page_number
    assert tool.get(BASE, {"tool": "verify", "citation": row["citation"]}).data == row
    assert tool.get(BASE, {"tool": "verify", "citation": row["citation"] + "x"}).status_code == 404
    assert tool.get(BASE, {"tool": "knowledge", "work_id": str(work.pk)}).data["wiki"] == []
    # The same published file and revision stay readable while search rebuilds.
    pub = asset.edition.active_catalog_revision
    pub.fulltext_ready = False
    pub.save(update_fields=["fulltext_ready"])
    exact = {"tool":"page", "edition_id":row["edition_id"], "document_revision_id":row["document_revision_id"], "page":row["page"]}
    current = next(b for b in tool.get(BASE, {"tool":"catalog","limit":20}).data["books"] if b["edition_id"] == row["edition_id"])
    assert not current["fulltext_ready"]
    knowledge = tool.get(BASE, {"tool":"knowledge", "work_id":str(work.pk)}).data
    assert knowledge["reason"] == "work_index_pending" and knowledge["assertions"] == knowledge["wiki"] == []
    chosen = {"edition_id":row["edition_id"], "document_revision_id":row["document_revision_id"]}
    assert tool.get(BASE, {**chosen, "tool":"search", "question":"如何理解这段话？"}).data["reason"] == "work_index_pending"
    assert tool.get(BASE, {**chosen, "tool":"literal", "question":row["quote"][:4]}).data["passages"]
    assert tool.get(BASE, exact).data["passage"]["document_revision_id"] == row["document_revision_id"]
    assert tool.get(BASE, {"tool":"verify", "citation":row["citation"]}).data == row
    found = tool.get(BASE, args).data["passages"][0]
    assert all(found[key] == row[key] for key in ("quote", "document_revision_id", "page", "start", "end"))
    assert tool.get(BASE, {"tool":"literal", "question":"甲的说法"}).data["passages"][0]["document_revision_id"] == row["document_revision_id"]
    asset.access_status = "private"
    asset.save(update_fields=["access_status"])
    assert tool.get(BASE, {"tool":"knowledge", "work_id":str(work.pk)}).status_code == 404
    assert tool.get(BASE, exact).status_code == 404
    assert reader_client.get(focus_path, {"citation":row["citation"]}).status_code == 404
    assert tool.get(BASE, {"tool": "verify", "citation": short["citation"]}).status_code == 404
    assert tool.get(BASE, {"tool": "verify", "citation": row["citation"]}).status_code == 404
    assert tool.get(BASE, args).data["passages"] == []


@pytest.mark.django_db
def test_published_wiki_cross_book_references_and_attribution(reader_client):
    from catalog import models as m
    from catalog.services.knowledge_sources import create_anchor
    entity = m.Entity.objects.create(kind="concept", status="published", label="测试概念")
    statements = []
    for index in (1, 2):
        work, edition, asset = create_source_work(index)
        m.Asset.objects.filter(pk=asset.pk).update(validation_status="valid")
        revision = asset.document_revisions.get()
        text = f"第{index}个案例转述了同一概念。"
        page = m.RevisionPage.objects.create(document_revision=revision, page_number=1, text=text,
                                             content_hash=digest(text), text_source="native")
        anchor = create_anchor(revision, [{"page_number": 1, "start": 0, "end": len(page.text)}])
        statement = m.Assertion.objects.create(text="作者在这里转述文献观点。", predicate="references",
                                               expression="reported_claim", status="published")
        m.AssertionParticipant.objects.create(assertion=statement, role="subject", entity=entity)
        m.AssertionEvidence.objects.create(assertion=statement, anchor=anchor, stance="context")
        m.AssertionSource.objects.create(assertion=statement, work=work, edition=edition, document_revision=revision,
                                         expression="reported_claim")
        statements.append((work, asset, statement))
    work, _, first = statements[0]
    _, other_asset, second = statements[1]
    m.KnowledgePage.objects.create(work=work, title="条目", slug="reader-tools-wiki", status="published", body_blocks=[
        {"type": "analysis", "text": "编者对原句的说明。", "references": [{"type": "assertion", "id": str(first.pk)}]}])
    client = grant(reader_client)
    args = {"tool": "knowledge", "work_id": str(work.pk)}
    data = client.get(BASE, args).data
    assert data["wiki"][0]["text"] == "编者对原句的说明。"
    assert data["assertions"][0]["sources"][0]["expression"] == "reported_claim"
    from reading.external_library import published_work_relation_probe, assets
    scope = assets().values_list("edition__active_catalog_revision__document_revision_id", flat=True)
    assert not published_work_relation_probe(scope)["ready"]
    edge = data["shared_entity_contexts"][0]
    assert edge["source_assertion_ids"] == [str(first.pk)] and edge["other"]["id"] == str(second.pk)
    original = edge["other"]["evidence"][0]
    assert client.get(BASE, {"tool": "verify", "citation": original["citation"]}).data["quote"] == original["quote"]
    m.Asset.objects.filter(pk=other_asset.pk).update(access_status="restricted")
    assert client.get(BASE, args).data["shared_entity_contexts"] == []
    assert client.get(BASE, {"tool": "verify", "citation": original["citation"]}).status_code == 404


def test_machine_readable_descriptor_exposes_only_read_operations(api_client):
    schema = api_client.get(BASE + "openapi.json").data
    assert list(schema["paths"]) == [BASE]
    assert list(schema["paths"][BASE]) == ["get"]
    assert schema["paths"][BASE]["get"]["security"] == [{"readerGrant": []}]
    get = schema["paths"][BASE]["get"]
    fields = get["responses"]["200"]["content"]["application/json"]["schema"]["properties"]
    quote_ref, context = fields["section_context"]["items"]["allOf"]
    assert fields["passages"]["items"] == quote_ref == {"$ref": "#/components/schemas/SourceQuote"}
    assert "signature" in context["properties"]["purpose"]["enum"]
    assert {"quote", "document_revision_id", "citation", "reader_link"} <= set(schema["components"]["schemas"]["SourceQuote"]["required"])


@pytest.mark.django_db
def test_curator_uses_a_mention_as_a_lead_without_claiming_affiliation():
    from catalog import models as m
    from catalog.services.field_assistant.theory_evidence import theory_evidence
    _, edition, asset = create_source_work()
    node = m.KnowledgeNode.objects.create(canonical_name_zh="测试理论", node_type="theory_tradition", slug="test-theory", status="published")
    revision = asset.document_revisions.get()
    text = "文中批评了测试理论的界定。"
    m.RevisionPage.objects.create(document_revision=revision, page_number=1, text=text, text_source="native", content_hash=digest(text))
    result = theory_evidence(edition, {"abstract": "评述测试理论"})
    assert result[0]["name"] == node.canonical_name_zh and result[0]["quote"] == text
    assert result[0]["basis"] == "mention" and not result[0]["reviewed"] and not result[0]["speaker"]
    assert theory_evidence(edition, {"authors": ["测试理论"]}) == []

@pytest.mark.django_db
def test_topic_search_with_incomplete_index_returns_distinct_verified_mentions(reader_client):
    from reading.library_retrieval import LibraryRetrievalResult
    for i in (1, 2):
        _, _, asset = create_source_work(i)
        asset.validation_status = "valid"
        asset.save(update_fields=["validation_status"])
        for page_no in (1, 2):
            text = f"第{page_no}节讨论社会流动。"
            RevisionPage.objects.create(document_revision=asset.document_revisions.get(), page_number=page_no,
                                        text=text, content_hash=digest(text), text_source="native")
    tool = grant(reader_client)
    empty = LibraryRetrievalResult((), False, "no_library_evidence", {})
    with patch("reading.external_library.LibraryRetrievalService.retrieve", return_value=empty):
        result = tool.get(BASE, {"tool":"search", "question":"书库中哪些文献讨论社会流动？请给出原文出处。"}).data
        assert result["match"] == "literal" and result["phrase"] == "社会流动"
        assert not result["retrieval_sufficient"]
        assert len({r["work_id"] for r in result["passages"]}) == len(result["passages"]) == 2
        for row in result["passages"]:
            assert tool.get(BASE, {"tool":"verify", "citation":row["citation"]}).data == row
        assert not tool.get(BASE, {"tool":"search", "question":"社会流动是否一定带来平等？"}).data["passages"]


@pytest.mark.django_db
def test_wiki_citations_survive_assertion_pagination_and_withdrawal(reader_client):
    from catalog import models as m
    from catalog.services.knowledge_sources import create_anchor

    work, edition, asset = create_source_work()
    m.Asset.objects.filter(pk=asset.pk).update(validation_status="valid")
    revision = asset.document_revisions.get()
    text = "这段话保留了双方的观点。"
    m.RevisionPage.objects.create(document_revision=revision, page_number=1, text=text,
                                  content_hash=digest(text), text_source="native")
    anchor = create_anchor(revision, [{"page_number": 1, "start": 0, "end": len(text)}])
    statements = []
    for claim in ["第一项。", "第二项。"]:
        statement = m.Assertion.objects.create(text=claim, predicate="references", expression="reported_claim",
                                               status="published")
        m.AssertionSource.objects.create(assertion=statement, work=work, edition=edition, document_revision=revision,
                                         expression="reported_claim")
        m.AssertionEvidence.objects.create(assertion=statement, anchor=anchor, stance="context")
        statements.append(statement)
    statements.sort(key=lambda item: str(item.pk), reverse=True)
    m.KnowledgePage.objects.create(work=work, title="对读", slug="two-citations", status="published", body_blocks=[
        {"type": "analysis", "text": "对照两项原文。", "references": [{"type": "assertion", "id": str(s.pk)} for s in statements]}])
    client = grant(reader_client)
    args = {"tool": "knowledge", "work_id": str(work.pk), "limit": 1}
    first = client.get(BASE, args).data
    second = client.get(BASE, {**args, "offset": first["next_offset"]}).data
    assert not first["wiki"] and len(second["wiki"]) == 1
    citations = second["wiki"][0]["cited_assertions"]
    assert [s["id"] for s in citations] == [str(s.pk) for s in statements]
    for row in citations:
        quote = client.get(BASE, {"tool": "verify", "citation": row["evidence"][0]["citation"]}).data
        assert quote["quote"] == text
    m.Assertion.objects.filter(pk=statements[1].pk).update(status="draft")
    assert not client.get(BASE, args).data["wiki"]


@pytest.mark.django_db
def test_reader_receives_condition_and_direction_only_for_an_explicit_relation(reader_client):
    from catalog import models as m
    from catalog.services.knowledge_sources import create_anchor

    left, edition, asset = create_source_work(30)
    right, _, other = create_source_work(31)
    m.Asset.objects.filter(pk__in=[asset.pk, other.pk]).update(validation_status="valid")
    revision = asset.document_revisions.get()
    text = "只就第二次调查而言，甲书修正了乙书的结论。"
    m.RevisionPage.objects.create(document_revision=revision, page_number=1, text=text, text_source="native", content_hash=digest(text))
    anchor = create_anchor(revision, [{"page_number":1, "start":0, "end":len(text)}])
    claim = m.Assertion.objects.create(text="甲书修正乙书的结论。", predicate="revises", direction="directed",
                                       conditions={"scope":"只就第二次调查而言"}, status="published")
    m.AssertionSource.objects.create(assertion=claim, work=left, edition=edition, document_revision=revision)
    m.AssertionEvidence.objects.create(assertion=claim, anchor=anchor, stance="qualifies")
    m.AssertionParticipant.objects.create(assertion=claim, role="subject", work=left)
    m.AssertionParticipant.objects.create(assertion=claim, role="object", work=right)
    client = grant(reader_client)
    query = {"tool":"knowledge", "work_id":str(left.pk)}
    result = client.get(BASE, query).data
    assert result["assertions"][0]["conditions"] == claim.conditions
    assert result["assertions"][0]["evidence"][0]["stance"] == "qualifies"
    assert result["stated_work_relations"] == [{"assertion_id":str(claim.pk), "subject_work_id":str(left.pk),
        "object_work_id":str(right.pk), "predicate":"revises", "direction":"directed"}]
    assert client.get(BASE, {**query, "work_id":str(right.pk)}).data["stated_work_relations"] == result["stated_work_relations"]
    from reading.external_library import published_work_relation_probe, assets
    scope = assets().values_list("edition__active_catalog_revision__document_revision_id", flat=True)
    checked = published_work_relation_probe(scope)
    assert checked["ready"] and checked["example"] == result["stated_work_relations"][0]
    assert checked["locations"] == [{"document_revision_id":str(revision.pk), "page":1, "start":0, "end":len(text)}]
    m.Asset.objects.filter(pk=other.pk).update(access_status="restricted")
    assert not client.get(BASE, query).data["stated_work_relations"]
    assert not published_work_relation_probe(scope)["ready"]


@pytest.mark.django_db
def test_reader_opens_current_edition_and_page_using_catalog_identifiers(reader_client):
    from uuid import uuid4
    _, _, asset = create_source_work(1)
    asset.validation_status = "valid"
    asset.save(update_fields=["validation_status"])
    tool = grant(reader_client)
    row = tool.get(BASE, {"tool":"catalog"}).data["books"][0]
    params = {key:row[key] for key in ("edition_id","document_revision_id")}
    assert tool.get(BASE, {"tool":"contents", **params}).data["page_count"] == asset.page_count
    pg = RevisionPage.objects.filter(document_revision_id=params["document_revision_id"]).exclude(text="").first()
    if not pg:
        pg = RevisionPage.objects.create(document_revision_id=params["document_revision_id"], page_number=1, text="原文例句。",content_hash=digest("原文例句。"))
    chunk = tool.get(BASE, {"tool":"page", "page":pg.page_number, **params}).data["passage"]
    assert chunk["quote"] == pg.text[:1200]
    page_args = {**params, "tool": "page", "page": pg.page_number}
    exhausted = tool.get(BASE, {**page_args, "offset": len(pg.text)}).data
    assert exhausted["passage"] is None and exhausted["reason"] == "end_of_page"
    assert exhausted["text_length"] == len(pg.text) and "citation" not in exhausted["reader_link"]
    blank = RevisionPage.objects.create(document_revision=pg.document_revision, page_number=asset.page_count,
                                        text="", content_hash=digest(""))
    empty = tool.get(BASE, {**page_args, "page":blank.page_number}).data
    assert empty["reason"] == "no_page_text" and empty["passage"] is None and empty["text_length"] == 0
    assert f"/reader/{asset.pk}?page={blank.page_number}&revision={pg.document_revision_id}" in empty["reader_link"]
    assert tool.get(BASE, {"tool":"verify","citation":chunk["citation"]}).data == chunk
    assert tool.get(BASE, {"tool":"contents", **params, "document_revision_id":uuid4()}).status_code == 404
    assert tool.get(BASE, {"tool":"page", **params}).status_code == 400
    result = tool.get(BASE, {"tool":"search","question":"只依据序言，应该怎样理解当地人的说法？"}).data
    assert result["reason"] == "work_scope_needed" and result["passages"] == []


def test_title_in_a_cross_book_question_does_not_narrow_the_other_works():
    from reading.external_library import named_work_scope, question_phrases

    assert named_work_scope("哪些作品与《某部作品》讨论同一个问题？") == (None, None)
    assert question_phrases("作者说的 vicarious consumption 在这里是什么意思？") == ["vicarious consumption"]
    assert question_phrases("这种现象是否都会发生？") == []


def test_section_source_bounds_stop_at_a_sibling_and_exclude_uncalibrated_headings():
    from reading.external_library import section_pages
    nodes = [{"title":"序言","pdf_page":3,"level":1,"calibration_status":"confirmed"},
             {"title":"研究说明","pdf_page":4,"level":2},
             {"title":"第一章","pdf_page":7,"level":1,"source":"pdf_bookmark"}]
    assert section_pages(nodes, "序言", 90) == (3,6)
    assert section_pages(nodes, "第二章", 90) is None
    assert section_pages([{**nodes[0],"calibration_status":"pending"}], "序言", 90) is None
    assert section_pages(nodes+[nodes[0]], "序言", 90) is None
    assert section_pages([{"title":"Chapter 10","pdf_page":5,"source":"pdf_bookmark"}], "Chapter 1", 90) is None
    assert section_pages([nodes[0], {**nodes[2],"source":"automatic"}], "序言", 90) is None


@pytest.mark.django_db
def test_verified_chapter_is_searched_before_applying_result_limit(reader_client):
    from types import SimpleNamespace
    work, _, asset = create_source_work()
    asset.validation_status = "valid"
    asset.page_count = 12
    asset.save(update_fields=["validation_status", "page_count"])
    revision = asset.document_revisions.get()
    for number in (1, 4, 6, 9):
        text = f"第 {number} 页原文有共同利益一词。"
        RevisionPage.objects.update_or_create(document_revision=revision, page_number=number,
            defaults={"text":text, "content_hash":digest(text), "text_source":"native"})
    nodes = [{"title":title, "pdf_page":number, "level":1, "calibration_status":"confirmed"}
             for title,number in (("第一章",1),("第二章",6),("第三章",9))]
    with patch("catalog.services.document_outline.public_outline",return_value=nodes), patch(
        "reading.external_library.LibraryRetrievalService.retrieve",
        return_value=SimpleNamespace(evidence=[], sufficient=False, insufficiency_reason="no_hits")
    ):
        tool = grant(reader_client)
        result = tool.get(BASE, {"tool":"search", "work_id":str(work.pk), "question":"第二章怎样使用“共同利益”一词？","limit":1}).data
    assert result["retrieval_sufficient"] is False
    assert [r["page"] for r in result["passages"]] == [6]
    hit = result["passages"][0]
    assert tool.get(BASE, {"tool":"verify", "citation":hit["citation"]}).data == hit


@pytest.mark.django_db
def test_partial_model_context_cannot_qualify_a_full_answer(reader_client):
    from types import SimpleNamespace
    work, _, asset = create_source_work()
    asset.validation_status = "valid"
    asset.save(update_fields=["validation_status"])
    revision = asset.document_revisions.get()
    passages = ["第一种情况成立。", "换一个地区，条件不再满足。"]
    evidence = []
    for number,text in enumerate(passages,1):
        RevisionPage.objects.update_or_create(document_revision=revision,page_number=number,
              defaults={"text":text,"content_hash":digest(text),"text_source":"native"})
        evidence.append(SimpleNamespace(asset_id=asset.pk,page_index=number,original_passage=text,
                         retrieval_provenance={"document_revision_id":str(revision.pk)}))
    client = grant(reader_client)
    with patch("reading.external_library.LibraryRetrievalService.retrieve",return_value=SimpleNamespace(evidence=evidence,sufficient=True)):
        params = {"tool":"search","work_id":str(work.pk),"question":"为什么这些条件只在一个地区成立？"}
        assert not client.get(BASE,{**params,"limit":1}).data["retrieval_sufficient"]
        assert client.get(BASE,{**params,"limit":2}).data["retrieval_sufficient"]
        collection = {k:v for k,v in params.items() if k != "work_id"}
        suggested = client.get(BASE, {**collection, "limit":2}).data
        assert len(suggested["passages"]) == 2 and not suggested["retrieval_sufficient"]
        assert suggested["reason"] == "source_scope_unconfirmed"
        wrong_author = client.get(BASE, {**params,"question":"Explain this from Smith’s account.","limit":2}).data
        assert wrong_author["reason"] == "author_source_unconfirmed" and not wrong_author["retrieval_sufficient"]
        literal = client.get(BASE, {**collection,"question":"逐字查找：第一种情况成立。","limit":2}).data
        assert literal["retrieval_sufficient"]
        evidence[1].retrieval_provenance = {}
        assert not client.get(BASE,{**params,"limit":2}).data["retrieval_sufficient"]

@pytest.mark.django_db
def test_reader_disambiguates_repeated_text_and_marks_upstream_truncation(reader_client):
    from types import SimpleNamespace
    work, _, asset = create_source_work()
    asset.validation_status = "valid"
    asset.save(update_fields=["validation_status"])
    rev = asset.document_revisions.get()
    part = "这个结论只在当时成立。"
    text = part + "换一个地区。" + part
    RevisionPage.objects.update_or_create(document_revision=rev,page_number=1,
        defaults={"text":text,"content_hash":digest(text),"text_source":"native"})
    start = text.rindex(part)
    info = {"document_revision_id":str(rev.pk),"source_offsets":[start, len(text)]}
    hit = SimpleNamespace(asset_id=asset.pk,page_index=1,original_passage=part,retrieval_provenance=info)
    params = {"tool":"search","work_id":str(work.pk),"question":"这个结论适用的条件是什么？"}
    client = grant(reader_client)
    with patch("reading.external_library.LibraryRetrievalService.retrieve",return_value=SimpleNamespace(evidence=[hit],sufficient=True,insufficiency_reason="")):
        result = client.get(BASE,params).data
        assert result["retrieval_sufficient"] and result["passages"][0]["start"]==start
        info["excerpt_truncated"] = True
        assert not client.get(BASE,params).data["retrieval_sufficient"]
        info["source_offsets"] = [1, len(part)+1]
        assert not client.get(BASE,params).data["passages"]


@pytest.mark.django_db
def test_search_and_literal_honor_the_selected_revision(reader_client):
    from types import SimpleNamespace
    from uuid import uuid4

    work, _, asset = create_source_work()
    asset.validation_status = "valid"
    asset.save(update_fields=["validation_status"])
    rev = asset.document_revisions.get()
    text = "这次调查只记录了春季的通行情况。"
    RevisionPage.objects.update_or_create(document_revision=rev,page_number=1,
        defaults={"text":text,"content_hash":digest(text),"text_source":"native"})
    client = grant(reader_client)
    params = {"edition_id":str(asset.edition_id),"document_revision_id":str(rev.pk),"question":"春季","limit":1}
    for tool in ["literal","search"]:
        assert client.get(BASE,{**params,"tool":tool,"document_revision_id":str(uuid4())}).status_code == 404
        assert client.get(BASE,{**params,"tool":tool,"work_id":str(uuid4())}).status_code == 404
        assert client.get(BASE,{"tool":tool,"edition_id":str(asset.edition_id),"question":"春季"}).status_code == 400
    assert client.get(BASE,{**params,"tool":"literal"}).data["passages"][0]["document_revision_id"]==str(rev.pk)
    hit = SimpleNamespace(asset_id=asset.pk,page_index=1,original_passage=text,
                          retrieval_provenance={"document_revision_id":str(rev.pk)})
    with patch("reading.external_library.LibraryRetrievalService.retrieve",return_value=SimpleNamespace(
               sufficient=True,evidence=[hit],insufficiency_reason="")) as retrieve:
        answer = client.get(BASE,{**params,"tool":"search"}).data
        assert answer["retrieval_sufficient"] and answer["passages"][0]["work_id"]==str(work.pk)
        assert retrieve.call_args.kwargs["resolved_scope"].asset_id == str(asset.pk)


@pytest.mark.django_db
def test_published_preface_with_a_missing_catalog_entry_keeps_its_signed_bounds(reader_client):
    from catalog import models as m
    from catalog.services.knowledge_sources import digest
    from types import SimpleNamespace

    work, _, asset = create_source_work(42)
    asset.validation_status = "valid"
    asset.page_count = 5
    asset.save(update_fields=["validation_status", "page_count"])
    revision = asset.document_revisions.get()
    for number, body in [(1, "书名页"), (2, "序言\n\n水运工程有两次实地观察。"),
                         (3, "调查受制于季节。\n\n刘青\n2020年2月1日"),
                         (4, "第一章 田野调查\n\n本章再次讨论水运。")]:
        m.RevisionPage.objects.create(document_revision=revision, page_number=number, text=body,
                                      text_source="native", content_hash=digest(body))
    tool = grant(reader_client)
    with patch("reading.external_library.LibraryRetrievalService.retrieve",
               return_value=SimpleNamespace(evidence=[], sufficient=False, insufficiency_reason="no_library_evidence")):
        data = tool.get(BASE, {"tool": "search", "work_id": str(work.pk), "question": "序言中水运工程怎么调查？"}).data
        assert data["section_pages"] == [2, 3]
        assert not data["retrieval_sufficient"]
        assert all(s["page"] in (2, 3) for s in data["passages"])
        assert [item["purpose"] for item in data["section_context"]] == ["heading", "opening", "signature"]
        assert data["section_context"][1]["quote"] == "水运工程有两次实地观察。"
        assert data["section_context"][-1]["quote"].startswith("刘青")
        signature = data["section_byline"]
        assert signature == {"as_printed": "刘青", "signature_citation": data["section_context"][-1]["citation"]}
        assert tool.get(BASE, {"tool":"verify", "citation":signature["signature_citation"]}).data["page"] == 3
        confirmed = {"passages": data["passages"], "retrieval_sufficient": True, "match":"indexed"}
        with patch("reading.external_library.retrieve_passages", return_value=confirmed):
            indexed = tool.get(BASE, {"tool": "search", "work_id": str(work.pk), "question": "序言中水运工程怎么调查？"}).data
            assert indexed["retrieval_sufficient"] and indexed["passages"] == confirmed["passages"]
            assert indexed["section_byline"]["as_printed"] == signature["as_printed"]
        for s in data["passages"] + data["section_context"]:
            assert tool.get(BASE, {"tool":"verify", "citation":s["citation"]}).data["quote"] == s["quote"]
        unknown = tool.get(BASE, {"tool":"search", "question":"序言中水运工程怎么调查？"})
        assert unknown.data["reason"] == "work_scope_needed"
    asset.access_status = "private"
    asset.save(update_fields=["access_status"])
    assert tool.get(BASE, {"tool":"verify", "citation":data["section_context"][-1]["citation"]}).status_code == 404


@pytest.mark.django_db
def test_cutover_compares_each_active_source_even_if_catalog_size_is_the_same(reader_client):
    from catalog.services.social_science_acceptance import compare_source_manifest
    from uuid import uuid4

    _, edition, asset = create_source_work()
    rev = edition.active_catalog_revision
    expected = {str(edition.pk): [str(rev.pk), str(rev.document_revision_id),
                                  rev.document_revision.text_checksum, asset.access_status]}
    assert compare_source_manifest([edition], expected)["ready"]
    expected[str(edition.pk)][1] = str(uuid4())
    expected[str(edition.pk)][2] = "0" * 64
    result = compare_source_manifest([edition], expected)
    assert not result["ready"] and result["matching"] == 0
    assert result["different"][str(edition.pk)] == ["document_revision", "text_checksum"]
    assert compare_source_manifest([], expected)["missing"] == [str(edition.pk)]
