"""Isolated drafts, private ledger, no live provider, OCR or scheduler."""
from unittest.mock import patch
from uuid import uuid4

import pytest

from catalog import intelligent_queue as queue
from catalog.models import IntelligentStep
from catalog.services.intelligent_batch import finalize
from catalog.services.intelligent_review import Changed
from catalog.services.workspace_edits import workspace_edit_version
from distribution import edge_budget as ledger
from .test_intelligent_review import book, guard, outline_source
from .test_intelligent_tasks import call

pytestmark = pytest.mark.django_db


def start(book, **options):
    _, _, post, base = book
    result = post(action="start", items=[{"id": base["edition"], "version": base["version"]}], **options)
    assert result.status_code == 200, result.data
    return result.data["job"]["batch"]


def job(book):
    return book[2](action="status").data["job"]


def test_batch_scope_ownership_and_task_resume(book, call, superadmin_user):
    asset, _, post, base = book
    assert post(action="list", selected_editions=[str(uuid4())]).data["choices"] == []
    assert post(action="list", selected_editions=[base["edition"]]).data["choices"][0]["work"] == str(asset.edition.work_id)
    assert post(action="list", selected_editions=[str(uuid4()) for _ in range(21)]).status_code == 400
    first = start(book)
    assert post(action="cancel", batch=first).data["job"] is None
    second = start(book)
    for action in ("pause", "resume", "cancel", "resume_local"):
        assert post(action=action, batch=first).status_code == 409
        assert post(action=action).status_code == 400
    assert job(book)["batch"] == second
    queue.tick()
    receipt = job(book)
    assert receipt["state"] == "complete" and receipt["done"] == 1
    root = receipt["step"]
    call("continue_batch", 404, step=root, user=superadmin_user)
    step = call("continue_batch", step=root)["step"]
    assert step["batch"]["size"] == 1 and step["records"][0]["reason"]
    assert "file" not in step["records"][0]
    judged = call("review_record", step=root, index=0, verdict="disputed", comment="核对版次")["step"]
    fork = call("fork", step=judged["id"], goal="另一个问题")["step"]
    assert call("continue_batch", step=root)["step"]["id"] == judged["id"]
    assert {r["id"] for r in call("history", heads=True)["history"]} == {fork["id"], judged["id"]}
    assert len(call("history")["history"]) == 3
    assert post(action="cancel", batch=second).status_code == 409
    start(book)
    assert call("continue_batch", step=root)["step"]["disputed"] == 1


def test_quota_pause_and_local_fallback_without_external_calls(book, call):
    _, _, post, _ = book
    token = start(book, cloud=True, online=True)
    with patch.object(queue, "status", return_value={"tier": "stop", "calls": 0}), patch.object(queue, "review") as run:
        queue.tick()
        assert job(book)["state"] == "tomorrow" and not run.called
    response = post(action="resume_local", batch=token, online=True, cloud=True)
    assert response.data["job"]["local"]
    with patch.object(queue, "status") as budget, patch.object(queue, "review", wraps=queue.review) as run:
        queue.tick()
        assert not budget.called
        assert run.call_args.args[0]["cloud"] is run.call_args.args[0]["online"] is False
    assert job(book)["state"] == "complete"


def test_work_in_flight_must_not_advance_a_restarted_generation(book):
    _, _, post, _ = book
    token = start(book)

    def change(*args, **kw):
        post(action="pause", batch=token)
        post(action="resume", batch=token)
        return {"links": [], "entries": [], "notes": []}

    with patch.object(queue, "review", change):
        queue.tick()
    assert job(book)["done"] == 0
    assert not IntelligentStep.objects.exists()
    queue.tick()
    assert job(book)["done"] == 1


def test_link_repair_after_spool_failure_and_no_replay(book, admin_user):
    start(book)
    original = ledger.save

    def interrupted(path, data):
        if data.get("step"):
            raise OSError("interrupted")
        original(path, data)

    with patch.object(ledger, "save", interrupted), pytest.raises(OSError):
        queue.tick()
    step = IntelligentStep.objects.get()
    assert job(book)["step"] == str(step.pk)
    assert job(book)["step"] == str(step.pk)
    assert IntelligentStep.objects.count() == 1
    raw = queue.read("review-queue-" + queue.identifier(admin_user) + ".json")
    raw.pop("step")
    raw["results"][0]["review"] = 900
    with pytest.raises(Changed):
        finalize(raw)


def test_new_file_blocks_confirmation_even_without_metadata_changes(book, call):
    asset, _, _, _ = book
    start(book)
    queue.tick()
    root = job(book)["step"]
    row = call("resume", step=root)["step"]["records"][0]
    edit = dict(work_id=row["id"], edition_id=row["edition_id"], field="publication_place",
                value="上海", version=row["version"])
    preview = call("preview_batch_changes", step=root, patches=[edit])["step"]
    old = asset.edition.publication_place
    asset.text_revision += 1
    asset.save(update_fields=["text_revision"])
    assert workspace_edit_version(asset.edition) == row["version"]
    assert call("resume", step=preview["id"])["step"]["records"][0]["changed"]
    call("commit_changes", 409, step=preview["id"], confirm=preview["confirmation"], manual=True)
    asset.edition.refresh_from_db()
    assert asset.edition.publication_place == old
    call("review_record", 409, step=preview["id"], index=0, verdict="confirmed", comment="旧版本")
    pending = call("review_record", step=preview["id"], index=0, verdict="pending", comment="核对新版本")["step"]
    assert not pending["phase"] and not pending["confirmation"] and not pending["patches"]
    assert not pending["records"][0]["changed"] and not pending["records"][0].get("reason")
    assert pending["records"][0]["can_compare"]
    assert call("compare_record", step=pending["id"], index=0)["comparison"]["rows"]


def test_old_queue_private_and_missing_source(book, admin_user, call):
    asset, _, post, base = book
    token = start(book)
    path = "review-queue-" + queue.identifier(admin_user) + ".json"
    legacy = ledger.load(path)
    legacy.pop("batch")
    legacy["items"][0].pop("work")
    legacy["items"][0].pop("file")
    ledger.save(path, legacy)
    new = job(book)["batch"]
    assert new and new != token and job(book)["batch"] == new
    asset.access_status = "private"
    asset.save()
    assert not post(action="list", selected_editions=[base["edition"]]).data["choices"]
    queue.tick()
    row = call("resume", step=job(book)["step"])["step"]["records"][0]
    assert row["changed"] and row["edition_id"] == base["edition"]
    assert row["unavailable"] and not row["can_compare"]
    call("review_record", 409, step=job(book)["step"], index=0, verdict="pending", comment="文件不可读")


@pytest.mark.parametrize("replaced", [False, True])
def test_upgrade_completed_queue_requires_original_file_stamp(book, admin_user, call, replaced):
    asset, _, _, _ = book
    start(book)
    # Simulate a completed queue from before task history and separate file hashes.
    path = "review-queue-" + queue.identifier(admin_user) + ".json"
    legacy = ledger.load(path)
    legacy.pop("batch")
    item = legacy["items"][0]
    item.pop("file")
    work = item.pop("work")
    legacy.update(state="complete", position=1, results=[{
        "work": work, "edition": item["edition"], "review": 1, "fields": ["version_label"],
    }])
    ledger.save(path, legacy)
    if replaced:
        asset.text_revision += 1
        asset.save(update_fields=["text_revision"])
    step = job(book)["step"]
    row = call("continue_batch", step=step)["step"]["records"][0]
    assert row["changed"] is replaced and row["can_compare"] is not replaced
    if replaced:
        assert "fields" not in row
        call("review_record", 409, step=step, index=0, verdict="confirmed", comment="旧核对")
    else:
        assert call("compare_record", step=step, index=0)["comparison"]["rows"]


def test_inline_evidence_never_sends_or_stores_page_text(book, call, superadmin_user):
    asset, _, _, _ = book
    start(book)
    queue.tick()
    root = job(book)["step"]
    call("compare_record", 404, step=root, index=0, user=superadmin_user)
    call("compare_record", 400, step=root, index=0, cloud=True)
    call("compare_record", 409, step=root, index=9)
    with patch("catalog.services.intelligent_sources.registry") as registry, patch("catalog.intelligent.analyze") as model:
        result = call("compare_record", step=root, index=0)["comparison"]
        registry.assert_not_called()
        model.assert_not_called()
    assert 0 < len(result["rows"]) <= 6
    assert any(o["page"] == 105 for row in result["rows"] for o in row["options"])
    assert "quote" not in str(result) and "13812345678" not in str(result)
    assert IntelligentStep.objects.count() == 1
    assert "示例出版社" not in str(IntelligentStep.objects.get().state)
    asset.text_revision += 1
    asset.save()
    call("compare_record", 409, step=root, index=0)


def test_clear_result_is_archived_without_pending_records(book, call):
    start(book)
    with patch.object(queue, "review", return_value={"links": [], "entries": [], "notes": []}):
        queue.tick()
    step = call("continue_batch", step=job(book)["step"])["step"]
    assert step["batch"] == {"size": 1, "clear": 1, "unavailable": 0, "urgent": 0, "optional": 0}
    assert not step["records"]
    assert IntelligentStep.objects.get().state["batch"]["clear"] == [book[3]["edition"]]
