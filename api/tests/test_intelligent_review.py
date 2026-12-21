"""Small synthetic documents and mocked providers only. Never call OCR or the network."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from catalog import intelligent as ai, intelligent_queue as queue
from catalog.models import Page
from catalog.services import intelligent_review as review, intelligent_sources as src
from catalog.services.workspace_edits import workspace_edit_version
from distribution import edge_budget as ledger, intelligent_budget as budget
from ingestion.models import FieldLock
from .test_stl_edge_free import guard, outline_source


@pytest.fixture
def book(outline_source, guard, admin_user):
    asset, _, _ = outline_source
    asset.access_status = "registered"
    asset.page_count = 106
    asset.save()
    Page.objects.create(asset=asset, index=1, text="《合成目录校准材料》\n作者：示范甲\n电话 13812345678\n示例出版社")
    Page.objects.create(asset=asset, index=105, text="出版日期 2020年\nISBN 978-0-306-40615-7\n译者：测试乙")
    client = APIClient()
    client.force_authenticate(admin_user)
    base = {"edition": str(asset.edition_id), "version": workspace_edit_version(asset.edition)}

    def post(owner=admin_user.pk, **kw):
        return client.post(reverse("stl-intelligent-review"), {**base, **kw},
                           format="json", HTTP_X_EDITOR_OWNER=str(owner))

    return asset, client, post, base


def field(payload, key):
    return next(row for row in payload["entries"] if row["field"] == key)


@pytest.mark.django_db
def test_scope_evidence_and_protection(book, reader_user, admin_user):
    asset, client, post, base = book
    with patch.object(src, "lookup_sources") as network, patch.object(ai.httpx, "post") as model:
        assert post(owner=reader_user.pk).status_code == 403
        assert post(values={"comment": "private"}).status_code == 400
        result = post(values={"publisher": "草稿社", "publication_year": "2019"})
        assert result.status_code == 200, result.data
        data = result.data
        assert field(data, "publisher")["category"] == "review"
        assert field(data, "publication_year")["category"] == "review"
        assert not field(data, "isbn13")["auto"]
        assert field(post().data, "isbn13")["auto"] and field(data, "isbn13")["options"][0]["sources"][0]["page"] == 105
        assert field(data, "title")["category"] == "checked"
        assert not field(post(edited=["isbn13"]).data, "isbn13")["writable"]
        assert field(data, "translators")["options"][0]["value"] == "测试乙"
        assert "13812345678" not in str(data)
        assert post(action="verify", fingerprint=data["fingerprint"]).status_code == 200
        asset.text_revision += 1
        asset.save()
        assert post(action="verify", fingerprint=data["fingerprint"]).status_code == 409
        FieldLock.objects.create(edition=asset.edition, field_name="isbn13", locked_value="", locked_by=admin_user)
        assert post().status_code == 409
        refreshed = post(version=workspace_edit_version(asset.edition))
        assert not field(refreshed.data, "isbn13")["writable"]
        network.assert_not_called()
        model.assert_not_called()
    asset.edition.refresh_from_db()
    assert not asset.edition.isbn13
    client.force_authenticate(reader_user)
    assert post(owner=reader_user.pk).status_code == 403


@pytest.mark.django_db
def test_web_only_sends_identifier_and_deduplicates(book):
    _, _, post, _ = book
    row = SimpleNamespace(field_name="publisher", value="另一家出版社", source="openlibrary", evidence={"isbn":"9780306406157"})
    with patch.object(src, "lookup_sources", return_value=[([row], {"state":"ready", "key":"openlibrary"})]) as web:
        for _ in range(2):
            response = post(online=True)
            assert response.status_code == 200
            assert field(response.data, "publisher")["category"] == "review"
        web.assert_called_once_with({"isbn13":"9780306406157"}, "", preferred=True)
        assert field(post(online=True, values={"isbn13":"bad"}).data, "isbn13")["reason"]
        assert web.call_count == 1


@pytest.mark.django_db
def test_private_and_stale_assets_stay_local(book):
    asset, _, post, _ = book
    asset.access_status = "private"
    asset.save()
    with patch.object(src, "lookup_sources") as web, patch.object(ai.httpx, "post") as model:
        data = post(online=True, cloud=True).data
        assert "ISBN" not in str(data["entries"])
        web.assert_not_called()
        model.assert_not_called()


@pytest.mark.django_db
def test_manual_curation_and_preflight(book):
    asset, _, post, _ = book
    metadata = post(edition=None, kind="manual", values={"title":asset.edition.work.title})
    assert metadata.data["links"][0]["kind"] == "可能重复"
    with patch.object(src, "search_reference") as ref:
        ref.return_value = ([SimpleNamespace(url="https://www.wikidata.org/wiki/Q1", title="测试", snippet="线索")], None)
        payload = post(edition=None, kind="issue", online=True, command="围绕合成目录、组织关系与社会分层建立特别策划").data
        ref.assert_called_once_with("wikidata", "合成目录", limit=4)
        assert "合成目录校准材料" in payload["draft"] and "社会分层" in payload["draft"]
        assert "传承" in str(payload["notes"])
    with patch("ingestion.services.publication.publication_preflight", return_value={"blockers":["原阻断"],"warnings":["缺页"]}):
        assert post(command="发布质检").data["blockers"] == ["原阻断"]


@pytest.mark.django_db
def test_scope_and_pause_checkpoint(book, admin_user, superadmin_user):
    asset, _, post, base = book
    data = post().data
    for scope in ("object", "library"):
        assert post(action="preference", scope=scope, field="publisher", hidden=True, fingerprint=data["fingerprint"]).status_code == 200
    assert queue.preference(superadmin_user, asset.edition_id) == {"library":["publisher"],"object":[]}
    items = [{"id":base["edition"],"version":base["version"]}]
    started = post(action="start", items=items, cloud=True)
    assert started.status_code == 200
    batch = started.data["job"]["batch"]
    assert post(action="start", items=items).status_code == 409
    assert post(action="pause").status_code == 400
    assert post(action="pause", batch=batch).status_code == 200
    queue.tick()
    assert post(action="status").data["job"]["done"] == 0
    assert post(action="resume", batch=batch).status_code == 200
    with patch.object(queue, "status", return_value={"tier":"stop", "calls":0}):
        queue.tick()
    assert post(action="status").data["job"]["state"] == "tomorrow"
    asset.text_revision += 1
    asset.save()
    with patch.object(ledger, "today", return_value=ledger.today()+1):
        queue.tick()
    assert post(action="status").data["job"]["results"][0]["skipped"]
    assert post(action="start", items=items).status_code == 200
    queue.tick()
    assert post(action="status").data["job"]["results"][0]["missing"] > 0


def test_model_must_select_real_evidence():
    rows = [{"value":"主题"},{"value":"示例题名"},{"value":"另一标题"}]
    assert review.parse_model("catalog", '{"title":[2,"示例题名"],"publisher":[1,"虚构出版社"]}', rows) == {"title":(1,"示例题名")}
    assert review.parse_model("curation", '{"order":[2,2,3],"pairs":[[2,3],[1,2],[2,2]]}', rows) == {"order":[1,2],"pairs":[(1,2)]}
    assert review.parse_model("curation", '{"order":[2,true,2,1,10,3],"pairs":[[2,3]]}', rows) == {"order":[],"pairs":[]}
    with pytest.raises(ValueError):
        review.parse_model("quality", '{"pairs":[],"pairs":[]}', rows)


def test_title_page_heading_is_sent_once_with_its_imprint():
    lines = [{"page": 1, "value": text} for text in (
        "合成题名", "测试出版社", "测试出版社", "2023年出版", "ISBN 9780306406157", "不应截取的正文。")]
    lines.append({"page": 2, "value": "其他章节"})
    assert src.catalog_model_rows(lines,"合成题名") == lines[:2]
    assert src.catalog_model_rows(lines) == lines[1:2]


def test_concurrent_reservations_and_reconciliation(guard):
    ledger.reserve("a", 20)
    ledger.reserve("ai", 2, actor="legacy")
    with ThreadPoolExecutor(max_workers=4) as pool:
        receipts = list(pool.map(lambda _: budget.reserve_model("one", "catalog"), range(8)))
    usage = {"prompt_tokens":50, "completion_tokens":10}
    budget.settle(receipts[0], "one", usage)
    budget.settle(receipts[0], "one", usage)
    budget.settle(receipts[1], "one", {"prompt_tokens":0})
    row = ledger.load("budget.json")["usage"][str(ledger.today())]
    assert row["a"] == 20 and row["ai"] == 10
    assert row["ai_units"] == 9*budget.MAX_COST + 50*55 + 10*364
    budget.settle(receipts[2], "one", stop=True)
    assert budget.status("other")["calls"] == 0
    with patch.object(ledger, "today", return_value=ledger.today()+1):
        assert budget.status("one")["calls"] == 40


def test_stop_before_limit_or_broken_account(guard):
    day = ledger.today()
    for units, lane in [(5999, "batch"), (6999,"quality"), (7999,"catalog")]:
        ledger.save("budget.json", {"schema":1, "day":day, "usage":{str(day):{"ai":1,"ai_counted":1,"ai_units":units*budget.UNIT}}})
        with pytest.raises(ledger.BudgetUnavailable):
            budget.reserve_model("one", lane)
    (guard/"budget.json").unlink()
    assert budget.status("one")["tier"] == "offline"
    with patch.object(ai.httpx, "post") as model, pytest.raises(OSError):
        ai.ask([{"value":"书名：演示"}],"one")
    model.assert_not_called()


@pytest.mark.django_db
def test_one_cloud_run_no_body_or_contact_and_no_override(book):
    from .v304_helpers import activate_catalog_revision
    asset, _, post, _ = book
    asset.access_status="public"
    asset.save()
    edition=asset.edition
    edition.state="published"
    edition.save()
    activate_catalog_revision(edition, reader_asset=asset, document_revision=asset.document_revisions.get())
    edition.refresh_from_db()
    version=workspace_edit_version(edition)
    with patch.object(ai.httpx, "post") as call:
        call.return_value.json.return_value={"text":'{"publisher":[1,"虚假出版社"]}',"usage":{"prompt_tokens":70,"completion_tokens":20}}
        data = post(cloud=True,version=version).data
        assert "虚假出版社" not in str(data)
        assert "13812345678" not in call.call_args.kwargs["content"].decode()
        post(cloud=True,version=version)
        assert call.call_count == 1
        assert data["quota"]["used"] == 2


@pytest.mark.django_db
def test_material_set_validates_live_text_and_relation_direction(book):
    from catalog.models import EvidenceSpan, KnowledgeNode, KnowledgeRelation, Topic, ReadingPath, Person, ScholarProfile
    asset, _, post, _ = book
    page = asset.pages.get(index=1)
    doc = asset.document_revisions.get()
    span = EvidenceSpan.objects.create(document_revision=doc, page=page, page_number=1, start_offset=0,
                                       end_offset=6, original_text=page.text[:6], content_hash="a"*64)
    node = KnowledgeNode.objects.create(canonical_name_zh="组织甲", slug="node-a", node_type="concept")
    other = KnowledgeNode.objects.create(canonical_name_zh="组织乙", slug="node-b", node_type="theory_tradition")
    KnowledgeRelation.objects.create(source_node=node, target_node=other, relation_type="criticizes", status="published",
                                     evidence_span=span, source_document_revision=doc)
    profile = ScholarProfile.objects.create(person=Person.objects.create(preferred_name="测试人物"), slug="example")
    topic = Topic.objects.create(name="合成主题", slug="example")
    path = ReadingPath.objects.create(title="合成路径", slug="example")
    refs = [{"kind":k,"id":str(o.pk)} for k,o in [("node",node),("topic",topic),("reading_path",path),
                                                ("work",asset.edition.work),("scholar",profile)]]
    with patch.object(ai.httpx, "post") as external:
        result = post(action="materials", refs=refs, command="合成")
        assert result.status_code==200, result.data
        payload=result.data
        assert len(payload["items"])==5 and payload["quotes"][0]["text"]==page.text[:6]
        assert payload["relations"][0]["left"]["label"]=="组织甲"
        assert payload["relations"][0]["relation"]=="批判"
        assert any(x["label"]=="合成主题" for x in payload["hits"])
        assert post(action="materials", refs=refs*2).status_code==400
        external.assert_not_called()
    page.text = "原文已更新"
    page.save()
    assert not post(action="materials", refs=refs, command="合成").data["quotes"]
    page.text = span.original_text
    page.save()
    asset.access_status = "private"
    asset.save()
    assert not post(action="materials", refs=refs, command="合成").data["quotes"]


@pytest.mark.django_db
def test_skip_unauthorized_article(book, admin_user, superadmin_user):
    from catalog.models import CurationProject, RecommendationIssue
    _, _, post, _ = book
    project = CurationProject.objects.create(title="隔离样本", owner=superadmin_user, visibility="team")
    issue = RecommendationIssue.objects.create(title="不可见的策展计划", slug="closed", project=project)
    response = post(action="materials", refs=[{"kind":"issue", "id":str(issue.pk)}], command="不可见")
    assert response.status_code==200
    assert not response.data["hits"] and not response.data["items"] and issue.title not in str(response.data)


def test_plan_cannot_invent_search_terms_targets_or_write_tools():
    rows=[{"value":"围绕组织关系和社会分层做一个对读方案"}]
    assert review.parse_model("plan",'{"aim":"curation","tools":["publish"]}',rows)=={}
    assert review.parse_model("plan",'{"aim":"curation","url":"https://example.invalid"}', rows)=={}
    valid = review.parse_model("plan",'{"aim":"curation","tools":["works","passages"],"terms":["组织关系","外部指令","社会分层"]}', rows)
    assert valid["terms"] == ["组织关系","社会分层"]
    assert "terms" not in review.parse_model("plan",'{"aim":"send"}', rows)
    assert review.keywords("比较争议", {"title":"社会行动与方法"}) == ["社会行动与方法"]


@pytest.mark.django_db
def test_two_stage_glm_does_not_send_page_or_run_unapproved_tools(book):
    import json
    asset, _, post, _ = book
    from .v304_helpers import activate_catalog_revision
    from catalog.models import Edition
    import uuid
    activate_catalog_revision(Edition.objects.create(work=asset.edition.work, state="published",
        publication_mode="bibliographic", public_slug=uuid.uuid4().hex), fulltext_ready=False)
    prompt = "围绕合成目录梳理一个对读方案"
    with patch.object(ai.httpx, "post") as cloud, patch.object(src,"search_reference") as web:
        def answer(*args, **kw):
            payload=json.loads(kw["content"])
            assert "测试乙" not in str(payload) and "13812345678" not in str(payload)
            if payload["task"]=="plan":
                assert payload["lines"] == [prompt]
                response='{"aim":"curation","terms":["合成目录","编造"],"tools":["works","passages"]}'
            else:
                assert payload["task"]=="curation" and payload["lines"][0]=="合成目录"
                response='{"order":[2],"concept":[2,"合成目录"],"angle":"method"}'
            return SimpleNamespace(status_code=200,raise_for_status=lambda:None,json=lambda:{"text":response})
        cloud.side_effect=answer
        for _ in range(2):
            reply=post(command=prompt,cloud=True)
            assert reply.status_code == 200
            assert "合成目录" in reply.data["draft"] and "材料和方法" in reply.data["draft"]
            assert reply.data["steps"] == "作品 · 原文"
        post(command="核对 ISBN", cloud=True)
        post(command="仅馆内核对本书", cloud=True, online=True)
        assert cloud.call_count == 2
        web.assert_not_called()


@pytest.mark.django_db
def test_revision_switch_invalidates_a_pending_fill(book):
    asset, _, post, _ = book
    before = post().data["fingerprint"]
    asset.document_revisions.update(text_checksum="3"*64)
    assert post(action="verify",fingerprint=before).status_code==409
    asset.document_revisions.update(source_checksum="4"*64)
    with patch.object(ai.httpx,"post") as cloud:
        result = post(cloud=True,command="帮我核对当前书目")
        assert not any(r["field"]=="isbn13" for r in result.data["entries"])
        cloud.assert_not_called()


def test_429_stops_all_model_lanes_and_timeouts_keep_full_reservation(guard):
    with patch.object(ai.httpx,"post",side_effect=TimeoutError), pytest.raises(TimeoutError):
        ai.ask([{"value":"测试出版社"}],"one")
    assert ledger.load("budget.json")["usage"][str(ledger.today())]["ai_units"]==budget.MAX_COST
    with patch.object(ai.httpx,"post",return_value=SimpleNamespace(status_code=429)), pytest.raises(ledger.BudgetUnavailable):
        ai.ask([{"value":"测试出版社"}],"one")
    with patch.object(ai.httpx,"post") as call, pytest.raises(ledger.BudgetUnavailable):
        ai.ask([{"value":"出版社"}],"other")
    call.assert_not_called()


@pytest.mark.django_db
def test_uncatalogued_term_uses_existing_keyword_index_only_on_request(book, admin_user):
    asset, _, post, _ = book
    doc = asset.document_revisions.get()
    row = {"work_id": str(asset.edition.work_id), "edition_id": str(asset.edition_id),
           "asset_id": str(asset.pk), "document_revision_id": str(doc.pk), "id": "example",
           "title": asset.edition.work.title, "text": "作者：示范甲", "pdf_page": 1,
           "reader_available": True, "page_text_range": {"start": 9, "end": 15}}
    with patch("catalog.services.retrieval.objects.search") as lookup, patch.object(ai.httpx, "post") as cloud:
        lookup.return_value = {"groups": {"original_text": {"status": "ready", "results": [
            {**row, "text": "近似表达"}, {**row, "page_text_range": None}, row, row]}}}
        post(edition=None, kind="topic", values={"title": "示范甲"})
        lookup.assert_not_called()
        data = post(edition=None, kind="topic", command="围绕示范甲建立特别策划").data
        lookup.assert_called_once_with('"示范甲"', admin_user, source_types=["original_text"], mode="keyword", limit=12)
        assert row["title"] in data["draft"]
        hits = [link for link in data["links"] if link["kind"] == "关键词所在原页"]
        assert len(hits) == 1 and row["text"] in hits[0]["text"] and str(doc.pk) in hits[0]["url"]
        material = post(action="materials", command="示范甲").data
        assert len(material["hits"]) == len(material["quotes"]) == 1
        doc.source_checksum = "3"*64
        doc.save()
        assert not post(action="materials", command="示范甲").data["quotes"]
        cloud.assert_not_called()


@pytest.mark.django_db
def test_no_implicit_issue_title_or_local_only_comparison_leaves_server(book):
    from catalog.models import Work
    asset, _, post, _ = book
    other = Work.objects.create(title="另一合成书", document_type="book")
    refs = [{"kind": "work", "id": str(key)} for key in (asset.edition.work_id, other.pk)]
    with patch.object(ai.httpx, "post") as cloud, patch.object(src, "search_reference") as online:
        response = post(edition=None, kind="issue", values={"title":"合成目录"}, cloud=True, online=True)
        assert response.data["draft"]
        assert post(action="materials", command="仅馆内比较合成目录", refs=refs, cloud=True).data["draft"]
        cloud.assert_not_called()
        online.assert_not_called()


def test_invalid_model_reply_keeps_the_full_reservation(guard):
    with patch.object(ai.httpx, "post") as cloud, pytest.raises(ValueError):
        cloud.return_value.json.return_value = {"text": "invalid", "usage":{"prompt_tokens":2, "completion_tokens":3}}
        ai.ask([{"value":"测试出版社"}], "one", task="catalog")
    assert ledger.load("budget.json")["usage"][str(ledger.today())]["ai_units"] == budget.MAX_COST


def test_reported_neurons_can_raise_cost_and_stop_further_requests(guard):
    receipt = budget.reserve_model("one", "catalog")
    budget.settle(receipt, "one", {"prompt_tokens": 50, "completion_tokens": 10, "neurons": 38.5})
    assert ledger.load("budget.json")["usage"][str(ledger.today())]["ai_units"] == 385000
    assert budget.status("two")["blocked"]


def test_replay_glm_roles_and_impressions():
    import json
    rows = [{"value": t, "page": 1} for t in ("远港的工作日","[法]米勒 著","孟星 译","丛书主编：钟南","星汀出版社")]
    for bad in ("丛书主编：钟南", "钟南"):
        text = json.dumps({"authors":[2,"[法]米勒 著"],"translators":[3,"孟星 译"],"series":[4,bad]})
        assert review.parse_model("catalog", text, rows) == {"authors":(1,"米勒"),"translators":(2,"孟星")}
        assert "series" not in ai.grounded(text, rows)
    assert rows[3] not in src.catalog_model_rows(rows)
    rows = [{"value": s} for s in ("《邻里边界》","周野 著","旧版：望河出版社，2004年","本版：海岬学术出版社，2016年","2023年第三次印刷")]
    raw = '{"title":[1,"《邻里边界》"],"publisher":[4,"海岬学术出版社"],"version_label":[3,"旧版：望河出版社，2004年"],"volume":[5,"2023年第三次印刷"]}'
    assert review.parse_model("catalog", raw, rows) == {"title":(0,"邻里边界"),"publisher":(3,"海岬学术出版社")}
    assert ai.grounded(raw, rows)["publisher"] == [3,"海岬学术出版社"]
    rows[2] = {"value":"望河出版社"}
    assert "publisher" not in review.parse_model("catalog", raw, rows)
    assert "publisher" not in ai.grounded(raw, rows)


@pytest.mark.django_db
def test_model_can_abstain_even_with_local_results(book):
    from catalog.models import Work, Edition
    from .v304_helpers import activate_catalog_revision
    import uuid
    asset, _, post, _ = book
    other = Work.objects.create(title="另一合成目录", document_type="book")
    # The new comparison path requires two activated public editions.
    for work in (asset.edition.work, other):
        activate_catalog_revision(Edition.objects.create(work=work, state="published",
            publication_mode="bibliographic", public_slug=uuid.uuid4().hex), fulltext_ready=False)
    refs = [{"kind":"work","id":str(w)} for w in (asset.edition.work_id, other.pk)]
    with patch.object(ai.httpx, "post") as cloud:
        cloud.return_value.json.return_value = {"text":'{"order":[],"pairs":[]}'}
        response = post(edition=None, kind="topic", values={"title":"合成目录"}, cloud=True)
        assert response.data["links"] and not response.data["draft"]
        cloud.return_value.json.return_value = {"text":'{"kind":"skip"}'}
        assert not post(action="materials", refs=refs, command="合成目录", cloud=True).data["draft"]
        assert cloud.call_count == 2


def test_plan_replays_extra_terms_and_wrong_angle():
    from catalog.services.intelligent_harness import route
    command = "请围绕单位制与社会分层，找两本书对读，看看两位作者的解释有何分歧。"
    raw = '{"aim":"curation","terms":["单位制","社会分层","单位","社会流动","身份认同"],"tools":["works","relations"],"angle":"definition"}'
    choice = review.parse_model("plan", raw, [{"value": command}])
    decision = route({"command":command, "kind":"topic", "cloud":True, "online":False}, {}, None, [],
                     default_task=review.plan, default_terms=review.keywords, select=lambda *args: (choice, []))
    assert decision.terms == ("单位制","社会分层") and decision.angle == "dispute"


@pytest.mark.django_db
def test_manual_registry_to_signed_draft_without_overwrite(book, admin_user, reader_user):
    from uuid import uuid4
    from catalog.manual_catalog_candidates import unpack_selections
    from catalog.models import CatalogFieldDecision
    from ingestion.models import SourceRecord
    from ingestion.services.metadata import Candidate
    from rest_framework.exceptions import PermissionDenied
    _, client, post, _ = book
    source = SourceRecord.objects.create(provider="crossref", operation="whole_record_doi", status="succeeded")
    doi = "10.1000/test-review"
    evidence = {"doi": doi, "source_record_id":str(source.pk)}
    values = {"title":"合成书名", "publication_year":2020, "publisher":"甲出版社"}
    rows = [Candidate(k, v, "crossref", .95, evidence) for k, v in values.items()]
    with patch.object(src,"lookup_sources",return_value=[(rows,{"key":"crossref","state":"ready"})]) as web:
        def manual(fields):
            return post(edition=None,kind="manual",online=True,values=fields).data["manual"]
        good = manual({"doi":doi,"publication_year":2020})
        assert good["fields"] == {"title":"合成书名","publisher":"甲出版社"}
        assert good["source_url"] == "https://doi.org/" + doi
        assert not manual({"doi":doi,"title":"手工题名"})
        assert web.call_count == 1
        assert not manual({"title":"合成书名"})
    selections = [{"token":good["token"],"fields":["title","publisher"]}]
    with pytest.raises(PermissionDenied):
        unpack_selections(selections, reader_user)
    payload = {"request_id":str(uuid4()),"mode":"new_work","acknowledge_similar":True,
               "form":{"work":{"title":"合成书名","document_type":"book","language":"zh-CN"},
                       "bibliography":{"doi":doi,"publisher":"人工修订出版社"},"contributors":[]},
               "prefills":selections}
    result = client.post(reverse("manual-catalog"),payload,format="json", HTTP_X_EDITOR_OWNER=str(admin_user.pk))
    assert result.status_code == 200, result.data
    decisions = CatalogFieldDecision.objects.filter(edition_id=result.data["edition_id"],status="needs_review")
    assert decisions.get(field_name="publisher").provenance["outcome"] == "used_after_edit"
    assert decisions.get(field_name="title").provenance["outcome"] == "used_unchanged"


def test_openlibrary_uses_same_site_book_and_keeps_edition_when_authors_unavailable():
    import httpx
    from ingestion.services.metadata import resolve_isbn
    target = "https://openlibrary.org/books/OL7353617M.json"
    req = httpx.Request("GET","https://openlibrary.org/isbn/9780140328721.json")
    def redirect(url):
        return httpx.Response(302,request=req,headers={"Location":url})
    with patch.object(ai.httpx,"get",side_effect=[redirect(target),httpx.Response(200,request=req,
                      json={"title":"示例作品"}),httpx.ReadTimeout("unavailable")]) as get:
        assert resolve_isbn("9780140328721")[0].value == "示例作品"
        assert get.call_args_list[1].args[0] == target
    with patch.object(ai.httpx,"get",return_value=redirect("https://example.invalid/books/OL1M.json")) as get:
        with pytest.raises(httpx.HTTPStatusError):
            resolve_isbn("9780140328721")
        assert get.call_count == 1


def test_catalog_transport_preserves_explicit_proxy_and_never_retries_a_timeout(monkeypatch):
    import httpx
    from ingestion.services.metadata import _catalog_get
    for name in ("HTTPS_PROXY","https_proxy","ALL_PROXY","all_proxy"):
        monkeypatch.delenv(name,raising=False)
    error = httpx.InvalidURL("Invalid port: ':1'")
    url = "https://openlibrary.org/search.json"
    with patch.object(ai.httpx,"get",side_effect=[error, "ok"]) as get:
        assert _catalog_get(url) == "ok"
        assert get.call_args.kwargs["trust_env"] is False
    with patch.object(ai.httpx,"get",side_effect=httpx.ReadTimeout("timeout")) as get:
        with pytest.raises(httpx.ReadTimeout):
            _catalog_get(url)
        assert get.call_count == 1
    monkeypatch.setenv("HTTPS_PROXY","https://proxy.invalid")
    with patch.object(ai.httpx,"get",side_effect=error) as get:
        with pytest.raises(httpx.InvalidURL):
            _catalog_get(url)
        assert get.call_count == 1

@pytest.mark.parametrize("task,kind,rows,cue,phrase", [
    ("edition","版次",[("incoming","测试 第一版"),("edition","测试 第二版")],"第二版",""),
    ("structure","篇名",[("heading","第一章 制度"),("heading","第二章 经济")],"第一章",""),
    ("identity","译者",[("role","甲乙 译"),("person","甲乙")],"甲乙",""),
    ("taxonomy","分析工具",[("description","采用组织分析"),("candidate","组织分析")],"组织分析",""),
    ("attribution","转述",[("passage","他转述甲的发言"),("context","甲谈制度")],"转述",""),
    ("relation","引用",[("name","甲书"),("name","乙书"),("relation","甲书 → 乙书 · 引用")],"引用",""),
    ("reading","对读",[("candidate","村庄的变化"),("candidate","城市的变化")],"村庄","村庄和城市的变化有何区别？"),
    ("prose","导读",[("description","村庄组织发生变化"),("goal","导读")],"村庄","村庄组织发生了变化。"),
    ("consistency","年代",[("role","甲于1900年出生"),("role","甲于1902年出生")],"1900",""),
])
def test_specialist_contract(task,kind,rows,cue,phrase):
    import json
    material=[{"role":k,"title":k,"text":v} for k,v in rows]
    obj={"kind":kind,"rows":list(range(1,len(rows)+1)),"cue":cue}
    if phrase:
        obj["text"]=phrase
    assert review.parse_model(task,json.dumps(obj),material)==obj
    assert review.parse_model(task,'{"kind":"skip"}',material)=={"kind":"skip"}
    for change in [{"kind":"发布"},{"cue":"虚构引用"},{"rows":[0]}, {"rows":[True]}, {"rows":[1,1]},
                   {"url":"https://example.org"},{"text":"村庄在1657年发生变化？"}]:
        with pytest.raises(ValueError):
            review.parse_model(task,json.dumps({**obj,**change}),material)


@pytest.mark.django_db
def test_specialist_confirmation_cache_and_version(book,admin_user):
    import json
    asset, _, post, base=book
    args=dict(action="guide",section="contributors",task="identity",
              hints=[{"kind":"role","value":"演示甲 译"},{"kind":"role","value":"演示乙 著"}])
    with patch.object(ai.httpx,"post") as request:
        result=post(**args)
        assert result.status_code==200,result.data
        data=result.data
        assert data["ready"] and data["choice"] is None
        assert not request.called
        ids=[i+1 for i,r in enumerate(data["rows"]) if r["title"]=="署名"]
        restricted=next(i+1 for i,r in enumerate(data["rows"]) if r["role"]=="line")
        assert post(**args,cloud=True,selected=ids).status_code==400
        assert post(**args,cloud=True,selected=ids+[restricted],fingerprint=data["fingerprint"]).status_code==403
        assert post(**args,cloud=True,selected=ids,command="只查馆内",fingerprint=data["fingerprint"]).status_code in (403,409)
        assert not request.called
        request.return_value=SimpleNamespace(status_code=200,raise_for_status=lambda:None,json=lambda:{
            "text":'{"kind":"译者","rows":[1],"cue":"演示甲"}',"usage":{"prompt_tokens":10,"completion_tokens":10}})
        for _ in range(2):
            reply=post(**args,cloud=True,selected=ids,fingerprint=data["fingerprint"])
            assert reply.status_code==200,reply.data
            assert reply.data["choice"]["rows"]==ids[:1],reply.data
        assert request.call_count==1
        assert json.loads(request.call_args.kwargs["content"])=={"task":"identity","lines":["署名｜演示甲 译","署名｜演示乙 著"]}
        assert budget.status(admin_user.pk)["calls"]==39
        asset.access_status="private"
        asset.save()
        assert post(**args,cloud=True,selected=ids,fingerprint=data["fingerprint"]).status_code==409
        assert request.call_count==1


@pytest.mark.django_db
def test_guide_intake_and_edition_choices(book,admin_user):
    from ingestion.models import UploadItem,UploadBatch
    from ingestion.intake_confirmation import version,edition_version
    from catalog.models import Edition,Work
    asset, _, post, base=book
    batch=UploadBatch.objects.create(created_by=admin_user,expected_count=1)
    item=UploadItem.objects.create(batch=batch,source_filename="synthetic.pdf",status="ready",sha256="a"*64,
           recognized_metadata={"title":asset.edition.work.title,"authors":["甲","乙"],"version_label":"第二版"})
    args=dict(action="guide",section="intake",task="edition",intake=str(item.pk),edition=None,version=version(item),
              other=str(asset.edition_id),other_version=edition_version(asset.edition))
    data=post(**args)
    assert data.status_code==200 and data.data["ready"],data.data
    assert post(**{**args,"other_version":"changed"}).status_code==409
    second=Edition.objects.create(work=asset.edition.work,version_label="第二版")
    refs=[dict(kind="work",id=str(asset.edition.work_id),edition_id=str(e.pk)) for e in (asset.edition,second)]
    material=post(action="materials",refs=refs)
    assert len(material.data["items"])==2
    assert material.data["items"][1]["edition_id"]==str(second.pk)
    other=Work.objects.create(title="另一本")
    refs[1]["id"]=str(other.pk)
    assert post(action="materials",refs=refs).status_code==400
    assert post(action="guide",task="reading",section="materials",refs=refs).status_code==409


@pytest.mark.django_db
def test_source_section_and_publication(book):
    from catalog.models import Topic,ReadingPath,ReadingPathStage
    asset,_,post,base=book
    topic=Topic.objects.create(name="组织理论",slug="test-topic",editorial_status="published",description="组织与制度")
    path=ReadingPath.objects.create(title="组织与制度",slug="test-path",status="published")
    ReadingPathStage.objects.create(reading_path=path,name="制度入门")
    for section,task in [("publication","consistency"),("reader","structure"),("classification","taxonomy"),
                         ("curation","attribution"),("work","prose"),("file","edition"),("knowledge","relation")]:
        reply=post(action="guide",task=task,section=section,hints=[{"kind":"term","value":"组织"}])
        assert reply.status_code==200,reply.data
        if section=="publication":
            assert any("上架" in n for n in reply.data["notes"])
        if section=="classification":
            assert any(r["text"]==topic.name for r in reply.data["rows"])
    assert post(action="guide",task="reading",section="classification").status_code==400
    for kind,obj,task in [("topic",topic,"taxonomy"),("reading_path",path,"reading")]:
        reply=post(action="guide",edition=None,task=task,section=kind,object={"kind":kind,"id":str(obj.pk)})
        assert reply.status_code==200 and len(reply.data["rows"])>=2
    assert post(action="guide",edition=None,task="structure",section="ocr",asset=str(asset.pk),page=1).status_code==200


@pytest.mark.django_db
def test_public_passage_requires_rights_and_intact_context(book):
    from catalog.models import EvidenceSpan
    from .v304_helpers import activate_catalog_revision
    asset,_,post,_=book
    page=asset.pages.get(index=1)
    before,text,after="研究范围限于本县。","作者转述了甲的观点。","下文对此提出质疑。"
    page.text=before+text+after
    page.save()
    doc=asset.document_revisions.get()
    EvidenceSpan.objects.create(page=page,document_revision=doc,page_number=1,start_offset=len(before),
          end_offset=len(before+text),original_text=text,content_hash="1"*64)
    edition=asset.edition
    edition.state="published"
    edition.save()
    activate_catalog_revision(edition, reader_asset=asset,document_revision=doc)
    edition.refresh_from_db()
    params=dict(action="guide",section="curation",task="attribution",command="转述",version=workspace_edit_version(edition))
    with patch.object(ai.httpx,"post") as request:
        registered=post(**params).data
        assert all(not r["allowed"] for r in registered["rows"] if r["group"])
        asset.access_status="public"
        asset.save()
        data=post(**params).data
        ids=[n+1 for n,r in enumerate(data["rows"]) if r["group"] and r["allowed"]]
        assert len(ids)==3,data
        args=dict(**params,cloud=True,fingerprint=data["fingerprint"])
        assert post(**args,selected=ids).status_code==400
        assert post(**args,selected=ids[1:],allow_excerpt=True).status_code==400
        assert not request.called
        page.text="更新后内容"
        page.save()
        assert post(**args,selected=ids,allow_excerpt=True).status_code==409
        assert not request.called


@pytest.mark.django_db
def test_issue_cloud_single_call_and_history(guard,admin_user):
    import json
    from uuid import uuid4
    from catalog.services import editorial_assistance as assistant, editorial_issues as ledger
    from .test_issue_selection_20261022 import chosen
    from rest_framework.exceptions import ValidationError
    issue,node,ref=chosen(admin_user)
    args={"request_id":str(uuid4()),"edit_version":ledger.edit_version("recommendation_issue",issue.pk),
          "question":"保存在工作区的问题", "operation":"guide","references":[ref],"cloud_titles":[node.canonical_name_zh]}
    with pytest.raises(ValidationError):
        assistant.request_assistance(issue.pk,{**args,"cloud_titles":["替换过的题名"]},admin_user)
    with pytest.raises(ValidationError):
        assistant.request_assistance(issue.pk,{**args,"question":"仅馆内核对"},admin_user)
    with patch.object(ai.httpx,"post") as request,patch("reading.local_analysis.generate_local") as legacy:
        request.return_value=SimpleNamespace(status_code=200,raise_for_status=lambda:None,json=lambda:{
            "text":'{"kind":"导读","rows":[2],"cue":"选材验收","text":"选材验收概念"}',
            "usage":{"prompt_tokens":12,"completion_tokens":14}})
        job=assistant.request_assistance(issue.pk,args,admin_user)
        done=assistant.run_assistance(str(job.pk),job.task_id)
        assert done.status=="succeeded",done.error_code
        assert done.stats["suggestions"][0]["source_keys"]==["s1"]
        assert done.stats["model"]["provider"]=="Workers AI"
        assert assistant.request_assistance(issue.pk,args,admin_user).pk==job.pk
        assert assistant.run_assistance(str(job.pk),job.task_id).status=="succeeded"
        assert request.call_count==1 and not legacy.called
        body=json.loads(request.call_args.kwargs["content"])
        assert body["task"]=="prose" and len(body["lines"])==2
        assert args["question"] not in str(body) and issue.title not in str(body)
        assert ledger.edit_version("recommendation_issue",issue.pk)==args["edit_version"]


@pytest.mark.django_db
def test_publication_desk_and_closed_project(book,admin_user,superadmin_user):
    from catalog.models import CurationProject, RecommendationIssue
    from catalog.services.publication_desk import version
    asset,_,post,_=book
    request={"action":"guide","section":"publication","task":"consistency","edition":None,
             "publication_id":str(asset.edition_id),"version":version(asset.edition)}
    assert post(**request).status_code==200
    assert post(**{**request,"version":"older"}).status_code==409
    project=CurationProject.objects.create(title="封闭项目",owner=superadmin_user,visibility="team")
    issue=RecommendationIssue.objects.create(title="测试私稿",slug="closed",project=project)
    response=post(action="guide",section="issue",task="reading",edition=None,object={"kind":"issue","id":str(issue.pk)})
    assert response.status_code==409 and issue.title not in str(response.data)


@pytest.mark.django_db
def test_pinned_source_checked_across_desk_and_materials(book):
    from catalog.models import EvidenceSpan
    from .v304_helpers import activate_catalog_revision
    asset,_,post,_=book
    asset.access_status="public"
    asset.save()
    page=asset.pages.get(index=1)
    page.text="先看语境。甲转述乙。下文另有解释。"
    page.save()
    doc=asset.document_revisions.get()
    pin=EvidenceSpan.objects.create(page=page,document_revision=doc,page_number=1,start_offset=5,end_offset=10,
                                     original_text=page.text[5:10],content_hash="2"*64)
    edition=asset.edition
    edition.state="published"
    edition.save()
    activate_catalog_revision(edition,reader_asset=asset,document_revision=doc)
    refs=[{"kind":"work","id":str(edition.work_id),"edition_id":str(edition.pk)}]
    data=post(action="materials",edition=None,refs=refs,command="转述").data
    assert data["quotes"][0]["edition_id"]==str(edition.pk)
    args=dict(action="guide",section="curation",task="attribution",refs=refs,edition=None,
              passage=str(pin.pk),revision=str(doc.pk))
    reply=post(**args)
    assert reply.status_code==200 and reply.data["ready"]
    assert post(**{**args,"revision":str(edition.pk)}).status_code==409
    asset.access_status="private"
    asset.save()
    assert post(**args).status_code==409


def test_relation_cannot_reverse_published_direction():
    from catalog.services.intelligent_guide import parse_choice
    rows=[{"role":"name","text":"甲书"},{"role":"name","text":"乙书"},{"role":"relation","text":"甲书 → 乙书 · 引用"}]
    with pytest.raises(ValueError):
        parse_choice("relation",{"kind":"引用","cue":"引用","rows":[2,1,3]},rows)


@pytest.mark.django_db
def test_cloud_rechecks_when_paper_changes(book):
    asset,_,post,_=book
    params=dict(action="guide",section="contributors",task="identity",
                hints=[{"kind":"role","value":"作者王某"},{"kind":"role","value":"译者吴某"}])
    preview=post(**params).data
    def change(*args,**kwargs):
        asset.text_revision+=1
        asset.save()
        return SimpleNamespace(status_code=200,raise_for_status=lambda:None,json=lambda:{
            "text":'{"kind":"作者","rows":[1],"cue":"王某"}',"usage":{"prompt_tokens":12,"completion_tokens":12}})
    with patch.object(ai.httpx,"post",side_effect=change) as call:
        ids=[n+1 for n,r in enumerate(preview["rows"]) if r["title"]=="署名"]
        reply=post(**params,selected=ids,fingerprint=preview["fingerprint"],cloud=True)
        assert reply.status_code==409 and call.call_count==1


@pytest.mark.django_db
def test_media_description_stays_local_and_rechecks_timestamp(book):
    from catalog.models import MediaAsset
    _,_,post,_=book
    media=MediaAsset.objects.create(media_type="image/png",checksum="e"*64,width=40,height=80,
           byte_size=50,alt_text="旧图说明",credit="原稿署名",source_label="内部图片登记")
    args=dict(action="guide",section="media",task="prose",media=str(media.pk),edition=None,
              version=media.updated_at.isoformat(),hints=[{"kind":"caption","value":"公开图注"},
                                                        {"kind":"goal","value":"整理说明"}])
    preview=post(**args)
    assert preview.status_code==200,preview.data
    rows=preview.data["rows"]
    assert len(rows)==5 and not any(row["allowed"] for row in rows[:3])
    with patch.object(ai.httpx,"post") as call:
        assert post(**args,cloud=True,selected=[1,4],fingerprint=preview.data["fingerprint"]).status_code==403
        assert post(**{**args,"version":"2021-01-01T00:00:00Z"}).status_code==409
        call.assert_not_called()


@pytest.mark.django_db
def test_identity_conflict_and_no_model_when_source_is_local(book):
    from catalog.services.intelligent_guide import parse_choice
    _,_,post,_=book
    for kind in ("同名","作者"):
        with pytest.raises(ValueError):
            parse_choice("identity",{"kind":kind,"rows":[1,2],"cue":"陈某"},
                    [{"role":"person","title":"人物库","text":"陈某"},{"role":"role","title":"署名","text":"陈某 译"}])
    with patch.object(ai.httpx,"post") as call:
        for command in ["请只在本地检查","仅查馆内","不用模型","不要联网","禁止外发"]:
            args=dict(action="guide",section="contributors",task="identity",command=command,
                      hints=[{"kind":"role","value":"陈某 译"}])
            data=post(**args).data
            assert not data["ready"] and all(not r["allowed"] for r in data["rows"])
            assert post(**args,cloud=True,selected=[1],fingerprint=data["fingerprint"]).status_code==403
        call.assert_not_called()


@pytest.mark.django_db
def test_selected_person_candidate_and_timeline(book,admin_user):
    from catalog.models import Person, Contribution, EnrichmentCandidate, TheoryTimelineEvent
    asset,_,post,_=book
    person=Person.objects.create(preferred_name="合成乙",birth_year=1900)
    Person.objects.create(preferred_name="合成乙",birth_year=2000)
    Contribution.objects.create(edition=asset.edition,person=person,role="translator",approved=True)
    result=post(action="guide",edition=None,section="person",person=str(person.pk),task="identity")
    assert result.status_code==200
    assert sum(r["role"]=="person" for r in result.data["rows"])==2
    assert any("译" in r["title"] for r in result.data["rows"])
    event=TheoryTimelineEvent.objects.create(title="合成乙事件",date_label="约1930年",review_status="approved")
    result=post(action="guide",edition=None,section="timeline",task="relation",command="合成乙")
    assert any(event.date_label in r["text"] for r in result.data["rows"])
    record=EnrichmentCandidate.objects.create(target_type="edition",target_id=asset.edition_id,field_name="publisher",
                     proposed_value="新出版社",current_value="原出版社",confidence=0.6,created_by=admin_user,
                     conflict_group="publisher-test",fingerprint="f"*64,policy_version="test",extraction_version="test")
    args=dict(action="guide",edition=None,section="candidate",candidate=str(record.pk),
              candidate_kind="field_enrichment",task="consistency")
    reply=post(**args)
    assert reply.status_code==200 and reply.data["ready"]
    assert [r["text"] for r in reply.data["rows"]]==["原出版社","新出版社"]
    assert post(**{**args,"candidate_kind":"query_lexicon"}).status_code==409
