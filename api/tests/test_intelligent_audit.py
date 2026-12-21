"""Only synthetic pages and synthetic subjects, with no network or model access."""
from unittest.mock import patch
from uuid import uuid4

import pytest

from catalog.models import IntelligentStep, KnowledgeNode, KnowledgeRelation, Work
from catalog.services.intelligent_audit import coverage
from tests.test_intelligent_citations import article, book, guard, outline_source, TITLE, QUOTE
from tests.test_intelligent_tasks import call

pytestmark = pytest.mark.django_db


def new_task(call, *refs):
    return call("save_task_checkpoint", section="materials", goal="核对集市与交往", records=list(refs))["step"]["id"]


def test_collection_audit_revalidates_exact_edition(article, call, superadmin_user):
    _, _, span, asset, _ = article
    root = new_task(call)
    hit = {"id": str(span.pk), "work": str(asset.edition.work_id), "edition_id": str(asset.edition_id),
           "revision": str(span.document_revision_id), "page": 1, "text": QUOTE}
    args = dict(query="桥头", step=root, request_id=str(uuid4()))
    with patch("catalog.services.intelligent_materials.indexed_passages", return_value=[hit]) as lookup:
        result = call("audit_collection", **args)
        replay = call("audit_collection", **args)
        assert replay["replayed"] and replay["summary"] == result["summary"] and lookup.call_count == 1
    row = result["summary"]["coverage"][0]
    assert row["catalog"] == 0 and row["text"] == 1 and row["books"] == 0
    lead, = row["leads"]
    assert lead["label"] == TITLE and lead["page"] == 1 and not lead["added"]
    pk = result["step"]["id"]
    assert QUOTE not in str(IntelligentStep.objects.get(pk=pk).state)
    call("add_discovery", 404, step=pk, source_key=lead["key"], user=superadmin_user)
    call("add_discovery", 409, step=pk, source_key="a"*64)
    added = call("add_discovery", step=pk, source_key=lead["key"])
    assert added["step"]["records"][0]["edition_id"] == hit["edition_id"]
    assert added["summary"]["coverage"][0]["leads"][0]["added"]
    call("add_discovery", 409, step=added["step"]["id"], source_key=lead["key"])
    asset.access_status = "private"
    asset.save()
    assert not call("summarize", step=pk)["summary"]["coverage"][0]["leads"]
    assert coverage(IntelligentStep.objects.get(pk=pk).state)[0]["outdated"] == 1
    assert not call("audit_collection", **args)["summary"]["coverage"][0]["leads"]


def test_lookup_failure_and_old_searches_are_not_claims(call):
    root = new_task(call)
    call("audit_collection", 400, query="甲", step=root)
    with patch("catalog.services.retrieval.objects.search", side_effect=TimeoutError):
        row = call("audit_collection", step=root, query="学派")["summary"]["coverage"][0]
    assert row["limited"] and not row["leads"]
    old, = coverage({"records": [], "searches": [{"query":"旧词", "method":"search_collection", "count":2}]})
    assert old["books"] is None and old["text"] is None and not old["leads"]


def test_relation_check_is_not_a_public_edit(article, call):
    _, _, span, asset, _ = article
    nodes = [KnowledgeNode.objects.create(node_type="concept", canonical_name_zh=n, slug=str(i),
             canonical_name_en="Social exchange" if i == 0 else "", status="published")
             for i, n in enumerate(["交往", "相遇"])]
    link = KnowledgeRelation.objects.create(source_node=nodes[0], target_node=nodes[1],
        relation_type="criticizes", direction="directed", status="published", evidence_span=span,
        source_document_revision=span.document_revision)
    root = new_task(call, {"kind":"node", "id":str(nodes[0].pk)})
    data = call("summarize", step=root)["summary"]
    assert "Social exchange" in data["aliases"]
    relation, = data["relations"]
    assert relation["direction"] == "directed" and relation["proof"]["excerpt"] == QUOTE
    assert "雨季" in relation["proof"]["after"]
    key = relation["proof"]["key"]
    args = dict(source_key=key, comment="仅有受访者回忆，不能据此判断批评。", stance="limits")
    call("review_source", 400, step=root, **args, cloud=True)
    saved = call("review_source", step=root, **args)
    pk = saved["step"]["id"]
    stored = IntelligentStep.objects.get(pk=pk).state
    assert QUOTE not in str(stored) and stored["judgments"][key]["page"] == 1
    assert call("summarize", step=pk)["summary"]["relations"][0]["proof"]["judgment"]["stance"] == "limits"
    fork = call("fork", step=pk, goal="另一个问题")["step"]
    assert not call("summarize", step=fork["id"])["summary"]["relations"][0]["proof"]["judgment"]
    link.refresh_from_db()
    assert link.status == "published" and link.relation_type == "criticizes"
    link.source_node, link.target_node = nodes[1], nodes[0]
    link.save()
    call("review_source", 409, step=pk, **args)
    assert not call("summarize", step=pk)["summary"]["relations"][0]["proof"]["judgment"]
    asset.access_status = "private"
    asset.save()
    assert "proof" not in call("summarize", step=pk)["summary"]["relations"][0]


def test_citation_judgment_invalid_after_context_change(article, call):
    _, issue, span, _, version = article
    ref = {"id":str(issue.pk), "kind":"issue"}
    root = new_task(call, ref)
    c = dict(action="citations", object=ref, version=version, citations=[dict(title=TITLE,quote=QUOTE)])
    c["fingerprint"] = call("verify_citation", citation=c)["fingerprint"]
    saved = call("save_evidence", step=root, citation=c)["step"]
    row = saved["evidence"][0]
    assert "雨季" in row["after"]
    args = dict(source_key=row["key"], stance="unclear", comment="只谈到了一个季节")
    reviewed = call("review_source", step=saved["id"], **args)["step"]
    assert reviewed["evidence"][0]["judgment"]["comment"] == args["comment"]
    assert QUOTE not in str(IntelligentStep.objects.get(pk=reviewed["id"]).state)
    span.page.text += "后来改变了说法。"
    span.page.save()
    call("review_source", 409, step=reviewed["id"], **args)
    entry = call("resume", step=reviewed["id"])["step"]["evidence"][0]
    assert entry["recheck"] and "url" not in entry and "judgment" not in entry


def test_path_order_must_match_confirmed_versions(call):
    pair = [Work.objects.create(title=name, document_type="book") for name in ("渡口", "集市")]
    pk = new_task(call, *[dict(kind="work", id=str(row.pk)) for row in pair])
    for i in range(2):
        pk = call("review_record", step=pk, index=i, verdict="confirmed", comment="理由"+str(i))["step"]["id"]
    call("order_route", 409, step=pk, order=[0,0])
    saved = call("order_route", step=pk, order=[1,0])
    assert [r["why"] for r in saved["summary"]["route"]] == ["理由1","理由0"]
    pk = saved["step"]["id"]
    assert call("summarize", step=pk)["summary"]["route"][0]["label"] == "集市"
    pair[1].title = "集市改版"
    pair[1].save()
    call("order_route", 409, step=pk, order=[0,1])



@pytest.mark.parametrize("field,text,expected", [
    ("dates", "生于1956，卒于1923", "出生年晚于"),
    ("edition", "把第七次印刷填为第七版。", "印刷次数"),
    ("description", "向量相似，未查到引文或其他材料。", "相似性"),
    ("argument", "只见二手转引，原出处不详。", "转引来源"),
])
def test_contradictions_are_local_before_model(field, text, expected):
    from catalog.services.intelligent_frame import Frame, include_frame, edition_warning
    from catalog.services.intelligent_guide import Sources

    src = Sources()
    src.task = "identity"
    frame = Frame(data={"section":"scholar", "facts":[{"field":field,"value":text}], "dirty":True,"total":0})
    frame.is_valid(raise_exception=True)
    include_frame(src, {"frame":frame.validated_data})
    assert src.local and any(expected in s for s in src.notes)
    assert not any(r["allowed"] for r in src.rows)
    assert not edition_warning("第 2 版，第 7 次印刷")


def test_no_wrong_field_is_released_even_when_another_slot_is_valid(admin_user, guard, monkeypatch):
    from catalog import intelligent
    from catalog.management.commands.intelligent_trial import run_case

    admin_user.username = "stl-test-admin"
    admin_user.save()
    def answer(url, content, **kwargs):
        assert b"detail" not in content
        return intelligent.httpx.Response(200, request=intelligent.httpx.Request("POST", url),
            json={"call":{"name":"get_page_context", "id":"a", "type":"toolCall", "arguments":{"slot":0}}})
    monkeypatch.setattr(intelligent.httpx,"post", answer)
    for route in ("A","B"):
        result = run_case(admin_user,route,["node","核对继承依据",["误选内容","依据"],1,"缺证"])
        assert not result["field_match"] and result["decision"] is None and len(result["usage"]) == 1


def test_no_printing_as_edition(call, api_client, admin_user):
    from tests.test_workspace_edits_v306 import setup_workspace

    ed, _, _ = setup_workspace(api_client, admin_user)
    root = new_task(call, dict(kind="work", id=str(ed.work_id), edition_id=str(ed.pk)))
    row = call("resume", step=root)["step"]["records"][0]
    edit = dict(edition_id=str(ed.pk), work_id=str(ed.work_id), version=row["version"],
                field="version_label", value="第 7 次印刷")
    call("preview_batch_changes", 400, step=root, patches=[edit])
    assert not IntelligentStep.objects.filter(parent_id=root).exists()


def test_draft_revision_invalidates_prior_citation(article, call, monkeypatch):
    _, issue, _, _, version = article
    ref = {"id":str(issue.pk), "kind":"issue"}
    root = new_task(call, ref)
    c = dict(action="citations", object=ref, version=version, citations=[dict(title=TITLE,quote=QUOTE)])
    c["fingerprint"] = call("verify_citation", citation=c)["fingerprint"]
    saved = call("save_evidence", step=root, citation=c)["step"]
    monkeypatch.setattr("catalog.services.editorial_issues.edit_version", lambda *args:"new")
    view = call("resume", step=saved["id"])["step"]["evidence"][0]
    assert view["recheck"] and "excerpt" not in view
    call("review_source", 409, step=saved["id"], source_key=saved["evidence"][0]["key"],
         stance="supports", comment="旧文稿")



def test_unverified_alias_is_not_an_authority_match(admin_user):
    from catalog.services.intelligent_materials import find

    node = KnowledgeNode.objects.create(node_type="concept", canonical_name_zh="社区生活",
                                        slug="alias-proof", status="published")
    alias = node.aliases.create(alias="待查用名")
    node.aliases.create(alias="另有定名", is_verified=True)
    assert not find(["待查用名"], admin_user)
    alias.is_verified = True
    alias.save()
    assert [r["id"] for r in find(["待查用名"], admin_user)] == [str(node.pk)]


@pytest.mark.parametrize("kind", ["scholar", "topic"])
def test_draft_quote_picker_reads_only_the_published_sources(kind, api_client, admin_user, reader_user):
    from catalog.models import Topic
    from catalog.services import shared_curation
    from tests.test_scholar_draft_evidence_20261109 import draft_with_quote
    from tests.test_v307_shared_curation import data_for, source_fixture

    if kind == "scholar":
        parent, item = draft_with_quote(admin_user)
    else:
        parent = Topic.objects.create(name="未发表的主题", slug="unpublished-topic", editorial_status="draft")
        span, _ = source_fixture()
        saved = shared_curation.save_curation(kind, parent.pk, data_for(span), admin_user)
        shared_curation.publish_curation(kind, parent.pk, saved["edit_version"], admin_user)
        item = saved["items"][0]
    # The latest working copy removed the quote. Only its previously published version is eligible.
    version = shared_curation.curation_payload(kind, parent.pk)["edit_version"]
    shared_curation.save_curation(kind, parent.pk, {"edit_version":version, "items":[]}, admin_user)
    public = f"/api/catalog/evidence-curation/{kind}/{parent.pk}/"
    preview = f"/api/catalog/admin/evidence-curation/{kind}/{parent.pk}/published/"
    assert api_client.get(public).status_code == 404
    assert api_client.get(preview).status_code in (401, 403)
    api_client.force_authenticate(reader_user)
    assert api_client.get(preview).status_code == 403
    api_client.force_authenticate(admin_user)
    assert api_client.get(preview, HTTP_X_EDITOR_OWNER=str(reader_user.pk)).status_code == 403
    result = api_client.get(preview)
    assert result.status_code == 200 and result["Cache-Control"] == "private, no-store"
    assert [r["id"] for r in result.data["items"]] == [item["id"]]
    assert "edit_version" not in result.data
    assert api_client.post(preview, {}, format="json").status_code == 405
    assert api_client.get(public).status_code == 404
    parent.refresh_from_db()
    assert parent.editorial_status == "draft"
