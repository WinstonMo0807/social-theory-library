from uuid import uuid4

import pytest
from tests.test_intelligent_citations import (
    article as article,
    book as book,
    outline_source as outline_source,
    guard as guard,
)
from django.urls import reverse

from catalog.models import Work, IntelligentStep
from catalog.services.intelligent_skills import SKILLS, select, load
from tests.test_workspace_edits_v306 import setup_workspace

pytestmark = pytest.mark.django_db


@pytest.fixture
def call(api_client, admin_user):
    def run(tool, code=200, user=admin_user, **kwargs):
        api_client.force_authenticate(user)
        res = api_client.post(
            reverse("stl-intelligent-tasks"),
            {"tool": tool, "request_id": str(uuid4()), **kwargs},
            format="json",
            HTTP_X_EDITOR_OWNER=str(user.pk),
        )
        assert res.status_code == code, (res.status_code, res.data)
        return res.data

    return run


def test_areas():
    assert len(SKILLS) == 10
    assert all(load(k)["steps"] and len(load(k)["version"]) == 16 for k in SKILLS)
    assert select("scholar", "", "学者身份")[0]["id"] == "scholar-disambiguation"
    assert len(select("issue", "reading", "辨析概念、查缺和分类、查原文、对读")) == 3
    with pytest.raises(ValueError):
        load("../../settings")


def test_private_tree_and_recovery(call, reader_user, superadmin_user):
    refs = [
        {"kind": "work", "id": str(Work.objects.create(title=f"文集{i}", document_type="book").pk)}
        for i in range(21)
    ]
    body = dict(
        section="work", goal="归类", criteria="按版本", records=refs + refs[:1], request_id=str(uuid4())
    )
    root = call("save_task_checkpoint", **body)["step"]
    assert root["total"] == 21 and len(root["records"]) == 20
    assert call("save_task_checkpoint", **body)["replayed"]
    call("save_task_checkpoint", 409, **{**body, "criteria": "另一标准"})
    call("resume", 404, user=superadmin_user, step=root["id"])
    call("history", 403, user=reader_user)
    call("history", 400, external_url="x")
    call("publish", 400)
    last = call("resume", step=root["id"], offset=20)["step"]["records"]
    assert last[0]["id"] == refs[-1]["id"]
    op = dict(step=root["id"], index=20, verdict="disputed", comment="年份有异")
    one = call("review_record", **op)["step"]
    call("review_record", 409, **op)
    two = call("fork", step=one["id"], criteria="按原著")["step"]
    assert two["disputed"] == 0 and two["parent"] == one["id"]
    assert call("resume", step=one["id"], offset=20)["step"]["records"][0]["comment"] == "年份有异"
    search = call("search_collection", step=two["id"], query="文集")["step"]
    assert search["searches"][-1]["incomplete"] and search["searches"][-1]["count"] > 0
    assert len(call("history")["history"]) == 4
    assert len(call("get_page_context", records=refs[:2])["records"]) == 2
    call("get_scholar_profile", 400, records=refs[:1])


def draft(api_client, admin_user):
    e, _, p = setup_workspace(api_client, admin_user)
    return (
        e,
        dict(kind="work", id=str(e.work_id), edition_id=str(e.pk)),
        dict(
            work_id=str(e.work_id),
            edition_id=str(e.pk),
            version=p["edit_version"],
            field="publication_place",
            value="上海",
        ),
    )


def test_preview_confirm_undo(call, api_client, admin_user):
    e, r, p = draft(api_client, admin_user)
    old = e.publication_place
    first = call("save_task_checkpoint", goal="整理书目", section="work", records=[r])["step"]
    assert call("get_book_metadata", records=[r])["records"][0]["editions"][0]["id"] == r["edition_id"]
    call("propose_metadata_patch", 400, step=first["id"], patches=[{**p, "field": "title"}])
    call("propose_metadata_patch", 409, step=first["id"], patches=[{**p, "work_id": str(uuid4())}])
    preview = call("propose_metadata_patch", step=first["id"], patches=[p])["step"]
    e.refresh_from_db()
    assert e.publication_place == old
    payload = dict(step=preview["id"], confirm=preview["confirmation"])
    call("commit_changes", 403, **payload)
    call("commit_changes", 409, step=preview["id"], confirm="wrong", manual=True)
    committed = call("commit_changes", **payload, manual=True)["step"]
    e.refresh_from_db()
    assert e.publication_place == "上海"
    verified = call("verify_changes", step=committed["id"])["step"]
    assert verified["phase"] == "committed"
    undone = call("rollback_changes", step=verified["id"], confirm=verified["confirmation"], manual=True)[
        "step"
    ]
    assert call("verify_changes", step=undone["id"])["step"]["phase"] == "rolled_back"
    e.refresh_from_db()
    assert e.publication_place == old


def test_batch_abort_on_late_context_change(call, api_client, admin_user):
    items = sorted([draft(api_client, admin_user) for _ in range(2)], key=lambda t: t[1]["id"])
    root = call("save_task_checkpoint", goal="批量整理", section="work", records=[r for _, r, _ in items])[
        "step"
    ]
    preview = call("preview_batch_changes", step=root["id"], patches=[p for _, _, p in items])["step"]
    first, second = [e for e, _, _ in items]
    old = first.publication_place
    second.publication_place = "北京"
    second.save()
    call("commit_changes", 409, step=preview["id"], confirm=preview["confirmation"], manual=True)
    first.refresh_from_db()
    assert first.publication_place == old and IntelligentStep.objects.count() == 2
    fresh = call("resume", step=preview["id"])["step"]
    assert fresh["records"][1]["changed"]
    call("review_record", 409, step=preview["id"], index=1, verdict="confirmed", comment="确认")


def test_citation_keeps_reference_only(article, call):
    from tests.test_intelligent_citations import TITLE, QUOTE

    _, issue, span, _, version = article
    obj = {"kind": "issue", "id": str(issue.pk)}
    c = dict(action="citations", object=obj, version=version, citations=[dict(title=TITLE, quote=QUOTE)])
    root = call("save_task_checkpoint", goal="核对原文", section="issue", records=[obj])["step"]
    found = call("verify_citation", citation=c)
    call("save_evidence", 400, citation=c, step=root["id"])
    call("verify_citation", 400, citation={**c, "cloud": True})
    c.update(fingerprint=found["fingerprint"])
    saved = call("save_evidence", citation=c, step=root["id"])["step"]
    assert saved["evidence"][0]["id"] == str(span.pk)
    assert saved["evidence"][0]["url"].startswith("/reader/")
    span.is_stale = True
    span.save()
    assert "url" not in call("resume", step=saved["id"])["step"]["evidence"][0]
    assert QUOTE not in str(IntelligentStep.objects.get(pk=saved["id"]).state)
    assert call("fork", step=saved["id"], goal="查转引")["step"]["evidence"][0]["recheck"]


def test_draft_consent_and_freshness(article, book, monkeypatch):
    from tests.test_intelligent_citations import TITLE, activate_catalog_revision, Edition
    from catalog.services import intelligent_guide

    b = Edition.objects.create(
        work=Work.objects.create(title="雨季的渡口", document_type="book"), state="published"
    )
    activate_catalog_revision(b, fulltext_ready=False)
    post = book[2]
    args = dict(
        edition=None,
        action="guide",
        section="reading_path",
        task="reading",
        instruction=f"对读《{TITLE}》和《雨季的渡口》",
    )
    f = dict(
        section="reading_path",
        dirty=True,
        total=0,
        facts=[
            dict(field="question", value="两地的集市有什么不同？"),
            dict(field="description", value="编辑的私人观察"),
        ],
    )
    calls = []
    monkeypatch.setattr(
        intelligent_guide, "model", lambda task, rows, *a: (calls.append([r["text"] for r in rows]) or {}, [])
    )
    data = post(**args, frame=f).data
    assert data["ready"] and not any(r["text"].startswith("比较《") for r in data["rows"])
    selected = [i for i, r in enumerate(data["rows"], 1) if r["allowed"]]
    assert selected[0] == 1 and 2 not in selected
    payload = dict(**args, cloud=True, frame=f, fingerprint=data["fingerprint"], selected=selected)
    assert post(**{**payload, "selected": selected[1:]}).status_code == 400
    assert post(**payload).status_code == 403
    assert post(**{**payload, "selected": selected + [2]}, allow_question=True).status_code == 403
    assert post(**{**payload, "frame": {**f, "dirty": False}}, allow_question=True).status_code == 409
    assert not calls
    assert post(**payload, allow_question=True).status_code == 200
    assert calls == [[r["text"] for r in data["rows"] if r["allowed"]]]
    f["facts"][0]["partial"] = True
    assert not post(**args, frame=f).data["rows"][0]["allowed"]


def test_request_version_and_published_guard(call, article):
    e = article[3].edition
    r = dict(kind="work", id=str(e.work_id), edition_id=str(e.pk))
    call("save_task_checkpoint", 409, goal="书目", section="work", records=[{**r, "version": "stale"}])
    root = call("save_task_checkpoint", goal="书目", section="work", records=[r])["step"]
    call(
        "preview_batch_changes",
        403,
        step=root["id"],
        patches=[
            dict(
                work_id=r["id"],
                edition_id=r["edition_id"],
                field="series",
                value="书系",
                version=root["records"][0]["version"],
            )
        ],
    )


def test_native_quota_cutover_and_tool_gate(call, admin_user, guard, monkeypatch):
    import json
    from django.core.management.base import CommandError
    from catalog.management.commands.intelligent_trial import run_case
    from catalog import intelligent
    from distribution import edge_budget as ledger
    from distribution.intelligent_budget import status

    admin_user.username = "stl-test-admin"
    admin_user.save()
    root = call("save_task_checkpoint", section="work", goal="仅本地")["step"]
    case = ["work", "核对0版次 1其他", ["印次", "未选材料"], 0, "复核"]
    calls = []
    tool = {"id": "call_1", "name": "get_page_context", "type": "toolCall", "arguments": {"slot": 0}}

    def send(url, content, headers, **kwargs):
        assert headers["X-STL-Signature"] and b"password" not in content
        payload = json.loads(content)
        calls.append(payload)
        if len(calls) == 3:
            # Another in-flight request consumes the remaining shared Neurons mid-pair.
            from distribution import intelligent_budget as quota
            with ledger.lock("budget"):
                state=ledger.load("budget.json")
                state["usage"][str(ledger.today())]["ai_units"]=quota.DIALOG_LIMIT
                ledger.save("budget.json",state)
        reply = {"call": tool} if "detail" not in payload else {"decision": "复核"}
        return intelligent.httpx.Response(200, json=reply, request=intelligent.httpx.Request("POST", url))

    monkeypatch.setattr(intelligent.httpx, "post", send)
    assert run_case(admin_user, "A", case)["decision_match"]
    assert "detail" not in calls[0] and calls[1]["detail"] == "印次"
    assert status(admin_user.pk)["calls"] == 40 and status(admin_user.pk,"dialog")["calls"] > 0
    with pytest.raises(ledger.BudgetUnavailable):
        run_case(admin_user, "B", case)
    assert len(calls) == 3 and not status(admin_user.pk)["calls"]
    assert call("resume", step=root["id"])["step"]["goal"] == "仅本地"
    with pytest.raises(CommandError):
        run_case(admin_user, "other", case)


def test_reject_native_write(admin_user, guard, monkeypatch):
    from django.core.management.base import CommandError
    from catalog.management.commands.intelligent_trial import run_case
    from catalog import intelligent

    admin_user.username = "stl-test-admin"
    admin_user.save()

    def send(url, **kw):
        return intelligent.httpx.Response(
            200,
            json={
                "call": {
                    "name": "commit_changes",
                    "arguments": {"slot": 0},
                    "id": "call_1",
                    "type": "toolCall",
                }
            },
            request=intelligent.httpx.Request("POST", url),
        )

    monkeypatch.setattr(intelligent.httpx, "post", send)
    with pytest.raises(CommandError):
        run_case(admin_user, "B", ["issue", "核对引文", ["例句", "出处"], 1, "缺证"])


def test_memory_and_coverage_require_current_version(call, admin_user):
    from catalog.models import CurationProject, RecommendationIssueItem
    from tests.test_issue_workbench_20261022 import new_issue

    work = Work.objects.create(title="馆藏线索", document_type="book")
    project = CurationProject.objects.create(owner=admin_user, title="旧项目")
    issue = new_issue(admin_user)
    issue.project = project
    issue.save()
    RecommendationIssueItem.objects.create(issue=issue, linked_work=work)
    params = dict(
        goal="查缺补漏", section="work", criteria="只看原作", records=[dict(kind="work", id=str(work.pk))]
    )
    first = call("save_task_checkpoint", **params)["step"]
    found = call("search_collection", step=first["id"], query="不存在的题名")["step"]
    ok = call("review_record", step=found["id"], index=0, verdict="confirmed", comment="先读初版")["step"]
    memory = call("summarize", step=ok["id"])["summary"]
    assert memory["coverage"][0]["catalog"] == 0 and memory["coverage"][0]["text"] is None
    assert memory["projects"][0]["issue__project__title"] == "旧项目"
    assert memory["route"][0]["why"] == "先读初版"
    again = call("save_task_checkpoint", **params)["step"]
    assert call("summarize", step=again["id"])["summary"]["prior"][0]["comment"] == "先读初版"
    changed = call("fork", step=again["id"], criteria="按译本")["step"]
    assert not call("summarize", step=changed["id"])["summary"]["prior"]
    work.title = "馆藏线索增订"
    work.save()
    assert not call("summarize", step=ok["id"])["summary"]["route"]
    assert not call("summarize", step=again["id"])["summary"]["prior"]


def test_publication_identity(call, api_client, admin_user):
    from catalog.services.publication_desk import version

    e, ref, _ = draft(api_client, admin_user)
    args = dict(section="publication", goal="发布检查", publication=ref["edition_id"])
    call("save_task_checkpoint", 409, **args, publication_version="stale")
    record = call("save_task_checkpoint", **args, publication_version=version(e))["step"]["records"][0]
    assert record["id"] == ref["id"] and record["edition_id"] == ref["edition_id"]


def test_already_locked_draft_is_not_editable(call, api_client, admin_user):
    from ingestion.models import FieldLock
    from catalog.services.workspace_edits import workspace_edit_version

    e, r, p = draft(api_client, admin_user)
    FieldLock.objects.create(edition=e, field_name=p["field"], locked_by=admin_user, locked_value="人工记录")
    p["version"] = workspace_edit_version(e)
    root = call("save_task_checkpoint", goal="核对锁", section="work", records=[r])["step"]
    call("preview_batch_changes", 403, step=root["id"], patches=[p])
    assert FieldLock.objects.filter(edition=e, field_name=p["field"]).exists()
