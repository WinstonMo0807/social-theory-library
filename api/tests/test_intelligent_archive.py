"""Private local journal, isolated postgres and existing synthetic editorial fixtures."""
from datetime import timedelta
import json
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest
from django.utils import timezone
from django.urls import reverse
from rest_framework.exceptions import PermissionDenied, NotFound, ValidationError

from catalog import intelligent as ai, intelligent_queue as queue
from catalog.models import IntelligentInteraction as Row, IntelligentAttempt as Attempt
from catalog.services import intelligent_archive as archive, intelligent_capture as cap
from distribution.intelligent_monitor import query
from ingestion.models import AuditEvent
from .test_intelligent_answers import ref
from .test_intelligent_full_answer import api, ask, pair, transport
from .test_intelligent_batch import book, start, guard, outline_source
from .test_intelligent_entry import api as entry, BOOK, src
from .test_intelligent_tasks import call

pytestmark = pytest.mark.django_db


@pytest.fixture
def active(settings):
    settings.STL_ARCHIVE_ENABLED = True
    settings.STL_ARCHIVE_NOTICE = "test-v1"
    settings.STL_ARCHIVE_DAYS = 30
    settings.STL_ARCHIVE_MAX_BYTES = 100_000_000


def browse(actor, kind="list", **data):
    return query(actor, {"kind":kind, "version":1, **data})


def test_disabled_requires_notice_and_policy(call, settings):
    settings.STL_ARCHIVE_ENABLED = True
    settings.STL_ARCHIVE_NOTICE = ""
    call("save_task_checkpoint", section="work", goal="未开启")
    assert not Row.objects.exists()


def test_tasks_permissions_replay_expiry(active, call, admin_user, superadmin_user, reader_user):
    rid = str(uuid4())
    req = dict(request_id=rid, section="work", goal="测试中文查找", criteria="版本")
    result = call("save_task_checkpoint", **req)
    call("save_task_checkpoint", **req)
    assert Row.objects.count() == 1
    item = Row.objects.get()
    assert str(item.step_id) == result["step"]["id"]
    fork = call("fork", step=str(item.step_id))
    child = Row.objects.get(step_id=fork["step"]["id"])
    assert child.parent_id == item.pk and child.conversation == item.conversation
    assert len(browse(admin_user, q="中文查找")["items"]) == 2
    assert not browse(admin_user, q="陌生")["items"]
    assert browse(superadmin_user, "detail", id=str(item.pk))["id"] == str(item.pk)
    with pytest.raises(PermissionDenied):
        browse(reader_user, "detail", id=str(item.pk))
    with pytest.raises(PermissionDenied):
        archive.hide(admin_user, item.pk)
    archive.hide(superadmin_user, item.pk)
    with pytest.raises(NotFound):
        browse(admin_user, "detail", id=str(item.pk))
    archive.hide(superadmin_user, item.pk, restore=True)
    assert "测试中文查找" in browse(admin_user, "export", id=str(item.pk))["body"]
    assert "中文查找" not in str(list(AuditEvent.objects.values("after")))
    Row.objects.filter(pk=item.pk).update(expires_at=timezone.now())
    with pytest.raises(NotFound):
        browse(admin_user, "export", id=str(item.pk))


def test_answer_and_attempt(active, api, pair, admin_user, superadmin_user):
    q = "集市研究和渡口研究有哪些不同？"
    args = dict(object=ref(pair[0],"node"))
    res = ask(api, q, **args)
    text = "集市研究关注季节变化。[1]\n\n"+"渡口研究关注日常交往。[2]"*9
    with transport(text) as post:
        reply = ask(api, q, **args, cloud=True, fingerprint=res["fingerprint"])
        ask(api, "继续说", **args, prior=reply["prompt_ref"])
        assert post.call_count == 1
    attempt = Attempt.objects.get()
    row = attempt.interaction
    assert row.submitted["question"] == q and row.visible["response"]["text"] == text
    assert "prompt_ref" not in row.visible and attempt.prompt == 330 and attempt.completion == 310
    assert attempt.neurons is None and attempt.settled_units == 330*55+310*364
    assert attempt.settlement == "metered" and attempt.evidence == res["public_lines"]
    assert Row.objects.get(parent_id=row.pk).conversation == row.conversation
    page = browse(admin_user, model=attempt.model)
    assert len(page["items"]) == 1 and q not in str(page)
    body = json.loads(browse(superadmin_user, "detail", id=str(row.pk))["body"])
    assert body["visible"]["response"]["text"] == text
    assert browse(admin_user, "snapshot")["activity"]["rows"][0]["archived"]["attempts"] == 1
    pair[0].status = "archived"
    pair[0].save()
    assert not browse(admin_user, q="集市研究")["items"]
    with pytest.raises(NotFound):
        browse(superadmin_user, "export", id=str(row.pk))


def test_timeout_keeps_reservation(active, api, pair):
    q = "集市研究和渡口研究有哪些不同？"
    args = dict(object=ref(pair[0],"node"))
    res = ask(api, q, **args)
    with patch.object(ai.httpx, "post", side_effect=httpx.ReadTimeout("synthetic")) as post:
        ask(api, q, **args, cloud=True, fingerprint=res["fingerprint"])
    a = Attempt.objects.get()
    assert a.status == "timeout" and a.settlement == "reserved" and a.interaction.status == "partial"
    assert post.call_count == 1


def test_batch_review_and_edition_revoke(active, book, admin_user):
    asset, client, post, base = book
    assert post(values={"publisher":"合成版"}).status_code == 200
    url = reverse("stl-intelligent", kwargs={"edition_id":asset.edition_id})
    assert client.post(url, {"version":base["version"], "action":"preview"}, format="json",
                       HTTP_X_EDITOR_OWNER=str(admin_user.pk)).status_code == 200
    item = Row.objects.get(source="edition")
    assert json.loads(browse(admin_user, "detail", id=str(item.pk))["body"])["visible"]["lines"]
    batch = start(book)
    post(action="cancel",batch=batch)
    assert Row.objects.get(operation="cancel").status == "cancelled"
    batch = start(book)
    queue.tick()
    assert Row.objects.get(source="queue").visible["entries"]
    asset.access_status="restricted"
    asset.save()
    with pytest.raises(NotFound):
        browse(admin_user,"detail",id=str(item.pk))


def test_entry_secret_filter_and_no_duplicate_business_call(active, entry, settings):
    with patch.object(src,"collect",return_value=([BOOK],[],[])) as fetch:
        assert entry()["fields"]
        assert fetch.call_count == 1
    assert "ticket" not in Row.objects.get().visible
    result = cap.safe(dict(token="secret", cookie="secret", password="secret", reasoning="secret",
                           key="Bearer abcdef", answer="合成回答", details={"api_key":"secret"}))
    assert "secret" not in str(result) and "abcdef" not in str(result)
    settings.STL_ARCHIVE_MAX_BYTES=1
    assert entry()["fields"] and Row.objects.count() == 1


def test_gap_repair_is_not_a_model_retry(active, call, admin_user, superadmin_user):
    with patch.object(cap, "safe", side_effect=[{"goal":"任务"},ValueError()]):
        result = call("save_task_checkpoint",section="work",goal="任务")
    row = Row.objects.get()
    assert row.status=="pending"
    with pytest.raises(NotFound):
        browse(admin_user, "export", id=str(row.pk))
    Row.objects.update(created_at=timezone.now()-timedelta(minutes=20))
    assert archive.reconcile(superadmin_user)==1
    row.refresh_from_db()
    assert str(row.step_id)==result["step"]["id"] and row.status=="unknown" and not row.visible


def test_cursor_scope_and_revocation(active, admin_user, superadmin_user, reader_user):
    rows = [Row(owner=superadmin_user, source="review", category="问答", operation="answer",
                policy="v1", status="completed", bindings={"access":{"steps":[],"refs":{}}},
                expires_at=timezone.now()+timedelta(days=1)) for i in range(22)]
    Row.objects.bulk_create(rows)
    assert not browse(admin_user)["items"]
    with pytest.raises(NotFound):
        browse(admin_user,"detail",id=str(rows[0].pk))
    page = browse(superadmin_user)
    assert len(page["items"])==20 and len(browse(superadmin_user,cursor=page["cursor"])["items"])==2
    with pytest.raises(ValidationError):
        browse(admin_user,cursor=page["cursor"])
    with pytest.raises(ValidationError):
        browse(superadmin_user,cursor=page["cursor"],q="新条件")
    superadmin_user.is_active=False
    with pytest.raises(PermissionDenied):
        browse(superadmin_user)


def test_draft_receipts_are_scoped_and_reversible(active, api, pair, api_client, admin_user, superadmin_user, settings):
    args = dict(object=ref(pair[0],"node"))
    question = "集市研究和渡口研究有哪些不同？"
    original = ask(api, question, **args)
    assert "archive_ref" not in original
    api_client.credentials(HTTP_X_STL_ARCHIVE_VERSION="1")
    res = ask(api, question, **args)
    ref_id = res["archive_ref"]
    body = dict(action="draft_event", request_id=str(uuid4()), interaction=ref_id,
                change="insert", edits=[dict(field="简介",value="修改后的文字")])
    def send(user, **extra):
        api_client.force_authenticate(user)
        return api_client.post(reverse("stl-intelligent-review"), {**body,**extra}, format="json",
                               HTTP_X_EDITOR_OWNER=str(user.pk))
    assert send(superadmin_user).status_code == 404
    for _ in range(2):
        assert send(admin_user).status_code == 200
    assert send(admin_user, change="undo").status_code == 400
    assert send(admin_user, change="undo",request_id=str(uuid4())).status_code == 200
    assert Row.objects.filter(source="draft",parent_id=ref_id).count()==2
    assert len(browse(admin_user,q="修改后的文字")["items"])==2
    archive.hide(superadmin_user,ref_id)
    assert not browse(admin_user,q="修改后的文字")["items"]
    settings.STL_ARCHIVE_ENABLED=False
    assert send(admin_user).status_code == 404


def test_editorial_worker_visible_result(active, guard, admin_user):
    from .test_intelligent_review import test_issue_cloud_single_call_and_history
    test_issue_cloud_single_call_and_history(guard, admin_user)
    job = Row.objects.get(source="editorial", operation="generate")
    request = Row.objects.get(source="editorial", operation="request")
    assert job.conversation == request.conversation and job.attempts.count() == 1
    assert job.status == "completed" and job.visible["suggestions"]
    assert "保存在工作区的问题" in browse(admin_user, "detail", id=str(job.pk))["body"]


def test_replaced_source_access_removed(active, book, admin_user):
    asset, _, post, _ = book
    assert post().status_code == 200
    row = Row.objects.get()
    assert row.bindings["files"][str(asset.pk)][0] == asset.sha256
    assert browse(admin_user,"detail",id=str(row.pk))
    asset.text_revision += 1
    asset.save()
    with pytest.raises(NotFound):
        browse(admin_user,"detail",id=str(row.pk))
    assert not browse(admin_user)["items"]


def test_policy_removal_and_inherited_source_revocation(active, admin_user, pair, settings):
    with cap.scope("review"):
        cap.accepted(admin_user, {"action":"answer", "object":ref(pair[0],"node")})
        cap.finish({"prompt_ref":"synthetic-reference"}, "completed")
    with cap.scope("review"):
        cap.accepted(admin_user, {"action":"answer","prior":"synthetic-reference"})
        key = cap.finish({"text":"合成续答"}, "completed")
    assert browse(admin_user, "detail", id=key)
    settings.STL_ARCHIVE_NOTICE = ""
    with pytest.raises(PermissionDenied):
        browse(admin_user, "detail", id=key)
    settings.STL_ARCHIVE_NOTICE = "test-v1"
    pair[0].status = "archived"
    pair[0].save()
    assert not browse(admin_user, q="合成续答")["items"]
    with pytest.raises(NotFound):
        browse(admin_user, "export", id=key)


def test_hidden_page_cannot_eclipse_older_visible_record(active, admin_user):
    with cap.scope("review"):
        cap.accepted(admin_user, {"action":"answer"})
        key = cap.finish({"text":"早期回答"}, "completed")
    Row.objects.bulk_create([Row(owner=admin_user, source="review", category="问答", operation="answer",
                                 policy="v1", expires_at=timezone.now()+timedelta(days=1))
                             for _ in range(20)])
    page = browse(admin_user)
    assert [item["id"] for item in page["items"]] == [key]
    assert not page["cursor"]


def test_encrypted_final_write_recovery(active, admin_user, superadmin_user, settings, tmp_path,
                                        django_capture_on_commit_callbacks):
    from cryptography.fernet import Fernet
    from django.db import OperationalError
    from catalog.services import intelligent_recovery as recovery
    root = tmp_path.resolve() / "pending"
    root.mkdir(mode=0o700)
    settings.STL_ARCHIVE_OUTBOX = str(root)
    settings.PRIVATE_DATA_ENCRYPTION_KEY = Fernet.generate_key().decode()
    with cap.scope("review"):
        cap.accepted(admin_user, {"action":"answer","question":"合成问题"})
        with patch.object(Row, "save", side_effect=OperationalError()):
            assert cap.finish({"text":"合成答复"}, "completed") is None
    row = Row.objects.get()
    assert row.status == "pending"
    path, = root.iterdir()
    assert path.stat().st_mode & 0o777 == 0o600
    assert "合成答复".encode() not in path.read_bytes()
    assert not recovery.recover(admin_user)
    settings.STL_ARCHIVE_ENABLED = False
    assert not recovery.recover(superadmin_user)
    settings.STL_ARCHIVE_ENABLED = True
    blob = path.read_bytes()
    path.write_bytes(b"bad")
    assert not recovery.recover(superadmin_user)
    path.write_bytes(blob)
    with django_capture_on_commit_callbacks(execute=True):
        assert archive.reconcile(superadmin_user) == 1
    assert not path.exists() and archive.reconcile(superadmin_user) == 0
    assert "合成答复" in browse(admin_user, "detail", id=str(row.pk))["body"]
    assert AuditEvent.objects.filter(action="intelligent.archive.recover").count() == 1
    assert Attempt.objects.count() == 0
    with patch.object(recovery, "LIMIT", 0):
        recovery.stage(row)
        assert not any(root.iterdir())
    root.chmod(0o755)
    with pytest.raises(PermissionError):
        recovery.stage(row)
    root.chmod(0o700)
    settings.MEDIA_ROOT = root.parent
    with pytest.raises(PermissionError):
        recovery.stage(row)
