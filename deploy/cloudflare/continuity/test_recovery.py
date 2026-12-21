"""Run with api/tests/conftest.py in an isolated Django test database only."""
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
from unittest.mock import patch
from uuid import uuid4

import pytest
import fitz
import httpx
from cryptography.exceptions import InvalidTag
from django.db import connection, transaction
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from catalog.models import Asset, Edition, EditorialRevision, Page, Work
from catalog.services.work_editor import WorkflowEditConflict
from ingestion.models import AuditEvent
from reading.models import Annotation, Bookmark
from reading.services import decrypt_private_text, encrypt_private_text
from distribution.continuity_snapshot import prepare_reader
from tests.conftest import api_client, reader_user, admin_user, isolated_default_cache  # noqa: F401
from tests.v304_helpers import activate_catalog_revision
from tests.test_workspace_edits_v306 import setup_workspace
from distribution.continuity import apply_record, pull_batch, ACTION
from distribution.tasks import recover_continuity
from distribution import edge, edge_budget


def account(user, client):
    client.force_authenticate(user)
    profile = client.get("/api/auth/me/").json()
    assert profile["id"] == user.pk
    token = AccessToken.for_user(user)
    return {"id": str(user.pk), "cookie": str(token), "generation": user.token_version,
            "expires": token["exp"], "profile": {k: profile.get(k) for k in
                ("id", "role", "access_level", "display_name", "capabilities")}}


def enrolment(settings, user):
    settings.JWT_COOKIE_AUTH_ENABLED = True
    settings.JWT_RETURN_TOKENS_IN_BODY = False
    settings.SESSION_COOKIE_SECURE = True
    settings.ALLOWED_HOSTS = ["books.winstonmo.com", "testserver"]
    password = secrets.token_urlsafe(24)
    user.set_password(password)
    user.save(update_fields=["password"])
    c = APIClient(enforce_csrf_checks=True)
    url = "/api/auth/login/"
    host = dict(secure=True, HTTP_HOST="books.winstonmo.com", HTTP_ORIGIN="https://books.winstonmo.com")
    assert not c.get(url).json().get("passkey_enrollment")
    entry = c.get(url, **host)
    assert entry.json()["passkey_enrollment"]
    data = {"email": user.email, "password": password, "remember_me": True}
    def login():
        return c.post(url, data, format="json", HTTP_X_CSRFTOKEN=c.cookies["csrftoken"].value, **host)
    ordinary = login()
    assert ordinary.status_code == 200 and "__Host-stl_bind" not in ordinary.cookies
    data["bind_passkey"] = True
    with patch("accounts.views.time") as clock:
        clock.time.return_value = 1_600_000_000
        expired = login()
    result = login()
    assert result.status_code == 200 and result.json()["user"]["id"] == user.pk
    assert set(result.json()) == {"user", "session"}
    ticket = result.cookies["__Host-stl_bind"]
    assert ticket["httponly"] and ticket["secure"] and ticket["samesite"] == "Strict"
    assert ticket["max-age"] == 120 and not ticket["domain"] and ticket["path"] == "/"
    return {"entry": entry.json(), "data": data, "result": result.json(), "bind": ticket.value,
            "old_access": expired.cookies[settings.JWT_ACCESS_COOKIE_NAME].value, "expired": expired.cookies["__Host-stl_bind"].value,
            "access": result.cookies[settings.JWT_ACCESS_COOKIE_NAME].value}


@pytest.mark.django_db
def test_enrolment_original_cookie_pair(settings, admin_user):
    settings.STL_PASSKEY_ENROLLMENT_KEY = secrets.token_hex(32)
    settings.JWT_ACCESS_COOKIE_NAME = "stl4_preview_access"
    settings.JWT_REFRESH_COOKIE_NAME = "stl4_preview_refresh"
    proof = enrolment(settings, admin_user)
    assert proof["bind"].split(".")[-2] == hashlib.sha256(proof["access"].encode()).hexdigest()
    settings.JWT_REFRESH_COOKIE_NAME = "stl_refresh"
    entry = APIClient().get("/api/auth/login/", secure=True, HTTP_HOST="books.winstonmo.com")
    assert entry.status_code == 200 and "passkey_enrollment" not in entry.json()


@pytest.mark.django_db
def test_detached_writes(api_client, reader_user, admin_user, settings, tmp_path, monkeypatch):
    content = ["合成原文", "第二页"]
    with fitz.open() as pdf:
        for text in content:
            sheet = pdf.new_page(width=595, height=842)
            sheet.insert_text((80, 120), text, fontname="china-s", fontsize=20)
        raw = pdf.tobytes()
    digest = hashlib.sha256(raw).hexdigest()
    book = Work.objects.create(title="断源验证合成材料", document_type="book")
    edition = Edition.objects.create(work=book, state="published", is_primary=True, public_slug=uuid4().hex)
    asset = Asset.objects.create(edition=edition, kind="normalized", status="ready",
        validation_status="valid", file="synthetic/continuity.pdf", sha256=digest,
        access_status="registered", page_count=2, is_current=True, byte_size=len(raw))
    page, second = [Page.objects.create(asset=asset, index=i, text=t, width=595, height=842)
                    for i, t in enumerate(content, 1)]
    activate_catalog_revision(edition, reader_asset=asset)
    settings.STL_EDGE_STATE = str(tmp_path)
    assert edge.continuity_copies({}, {}, {}) == {}
    settings.STL_CONTINUITY_PINS = True
    edge_budget.save("continuity-pins.json", {str(asset.pk): "0" * 64})
    with pytest.raises(edge_budget.BudgetUnavailable):
        edge.continuity_copies({}, {}, {})
    edge_budget.save("continuity-pins.json", {str(asset.pk): digest})
    assert edge.continuity_copies({}, {}, {}) == {digest: asset}
    with monkeypatch.context() as ctx:
        ctx.setattr(edge_budget, "OFFLINE_BYTES", len(raw) - 1)
        with pytest.raises(edge_budget.BudgetUnavailable):
            edge.continuity_copies({}, {}, {})
    edition, base, _ = setup_workspace(api_client, admin_user, asset.edition)
    state = api_client.get(f"{base}?edition={edition.pk}").json()
    api_client.force_authenticate(reader_user)
    path = f"/api/catalog/works/{edition.public_slug}/"
    guest = APIClient().get(path)
    assert guest.status_code == 200 and guest.json()["edition"]["access_state"] == "registered"
    assert not guest.json()["edition"]["readable_asset"]
    entry = api_client.get(path).json()["edition"]["readable_asset"]
    assert entry["id"] == str(asset.pk)
    manifest = api_client.get(f"/api/catalog/assets/{asset.pk}/manifest/").json()
    pages = [api_client.get(f"/api/catalog/assets/{asset.pk}/pages/{n}/").json() for n in (1, 2)]
    key = secrets.token_bytes(32)
    settings.STL_PASSKEY_ENROLLMENT_KEY = secrets.token_hex(32)
    auth = enrolment(settings, reader_user)
    staff = enrolment(settings, admin_user)
    previous = Annotation.objects.create(user=reader_user, asset=asset, page=second, kind="note",
        quote="第二页", selector={"type": "TextQuoteSelector", "page_index": 2, "exact": "第二页", "bboxes": []},
        body_ciphertext=encrypt_private_text("原有合成笔记"), asset_sha256=digest,
        tags_ciphertext=encrypt_private_text('["既有标签"]'))
    mark = Bookmark.objects.create(user=reader_user, asset=asset, page=second, label="第二页书签")
    reader_history = prepare_reader(reader_user, asset.pk, key)
    assert reader_history["note_ids"] == [str(previous.pk)]
    assert "原有合成笔记".encode() not in base64.b64decode(reader_history["sealed"])
    with pytest.raises(PermissionDenied), transaction.atomic():
        type(reader_user).objects.filter(pk=reader_user.pk).update(is_active=False)
        prepare_reader(reader_user, asset.pk, key)
    params = {
        "enrol": auth, "staff": staff, "enrollKey": settings.STL_PASSKEY_ENROLLMENT_KEY,
        "reader": dict(account(reader_user, api_client), history=reader_history),
        "editor": dict(account(admin_user, api_client), history=prepare_reader(admin_user, asset.pk, key)),
        "key": base64.b64encode(key).decode(), "workspace": state,
        "config": api_client.get("/api/catalog/site-config/").json(),
        "pdf": base64.b64encode(raw).decode(), "pages": pages, "published": guest.json(),
        "source": {"asset": str(asset.pk), "sha": digest,
                   "manifest": manifest, "size": len(raw), "entry": entry,
                   "document": str(edition.active_catalog_revision.document_revision_id),
                   "pages": [str(page.pk), str(second.pk)]},
    }
    result = subprocess.run(["node", str(Path(__file__).with_name("records-check.cjs"))],
        input=json.dumps(params), capture_output=True, text=True, timeout=75,
        env={k: os.environ[k] for k in ("WEB", "PATH", "HOME", "NODE_PATH") if k in os.environ})
    assert result.returncode == 0, result.stderr[:1200]
    rows = json.loads(result.stdout)
    # ON CONFLICT DO NOTHING can consume an SQLite sequence number on a retry.
    assert len(rows) == 5 and all(a["seq"] < b["seq"] for a, b in zip(rows, rows[1:]))
    assert Annotation.objects.count() == 1
    with pytest.raises(InvalidTag):
        apply_record({**rows[0], "actor": str(admin_user.pk)}, key)
    with pytest.raises(PermissionDenied), transaction.atomic():
        reader_user.is_active = False
        reader_user.save(update_fields=["is_active"])
        apply_record(rows[0], key)
    with pytest.raises(ValidationError), transaction.atomic():
        edition.state = "draft"
        edition.save(update_fields=["state"])
        apply_record(rows[0], key)
    with pytest.raises(RuntimeError), transaction.atomic():
        assert apply_record(rows[0], key)
        raise RuntimeError("interrupted before commit")
    assert Annotation.objects.count() == 1
    with pytest.raises(WorkflowEditConflict):
        apply_record(rows[2], key)
    # Simulate D1 transport only. The sealed rows above are from workerd and the actual site.
    cursors = []
    def reply(request):
        query = json.loads(request.content)
        assert request.url.host == "api.cloudflare.com" and query["sql"].startswith("SELECT ")
        cursor = query["params"][0]
        cursors.append(cursor)
        results = [{**row, "ciphertext": base64.b64decode(row["sealed"]).hex()}
                   for row in rows if row["seq"] > cursor]
        if len(cursors) == 1:
            results[2]["actor"] = str(reader_user.pk)
        return httpx.Response(200, json={"success": True, "result": [{"success": True, "results": results}]})
    options = dict(account_id="0"*32, database_id=str(uuid4()), token=secrets.token_hex(), key=key,
                   transport=httpx.MockTransport(reply))
    with pytest.raises(InvalidTag):
        pull_batch(**options)
    assert AuditEvent.objects.filter(action=ACTION).count() == 2
    with pytest.raises(WorkflowEditConflict), transaction.atomic():
        work = edition.work
        work.title = "馆内并发修改"
        work.save(update_fields=["title", "updated_at"])
        pull_batch(**options)
    assert recover_continuity.run() == {"state": "disabled"}
    private = tmp_path / "pull.json"
    settings.STL_CONTINUITY_PULL_FILE = str(private)
    config = {k: options[k] for k in ("account_id", "database_id", "token")}
    config.update(record_key=params["key"], target=str(connection.settings_dict["NAME"]), writer="cloudflare")
    private.touch(mode=0o600)
    private.write_text(json.dumps(config))
    with private.open() as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert recover_continuity.run() == {"state": "busy"}
    private.chmod(0o640)
    with pytest.raises(RuntimeError, match="ValidationError"):
        recover_continuity.run()
    private.chmod(0o600)
    client = httpx.Client
    def offline(request):
        raise httpx.ConnectError(config["token"])
    endpoint = httpx.MockTransport(offline)
    monkeypatch.setattr(httpx, "Client", lambda **opts: client(**{**opts, "transport": endpoint}))
    with pytest.raises(RuntimeError, match="ConnectError") as exc:
        recover_continuity.run()
    assert config["token"] not in str(exc.value)
    assert AuditEvent.objects.filter(action=ACTION).count() == 2
    endpoint = options["transport"]
    assert recover_continuity.apply(throw=True).get() == {
        "state": "applied", "applied": 3, "received": 3, "cursor": rows[-1]["seq"]}
    assert recover_continuity.apply(throw=True).get()["state"] == "idle"
    assert cursors == [0, rows[1]["seq"], rows[1]["seq"], rows[-1]["seq"]]
    assert not any(apply_record(r, key) for r in rows)
    note = Annotation.objects.get(user=reader_user, page=page, pk=rows[0]["operation"])
    selected = Annotation.objects.get(user=reader_user, page=page, pk=rows[4]["operation"])
    assert decrypt_private_text(selected.body_ciphertext) == "浏览器合成笔记" and selected.quote
    assert decrypt_private_text(note.body_ciphertext) == "合成笔记"
    assert json.loads(decrypt_private_text(note.tags_ciphertext)) == ["合成标签"]
    assert note.selector["bboxes"] == [[1, 2, 3, 4]]
    assert AuditEvent.objects.filter(action=ACTION).count() == 5
    assert Annotation.objects.count() == 3
    previous.refresh_from_db()
    assert decrypt_private_text(previous.body_ciphertext) == "原有合成笔记"
    assert Bookmark.objects.get(pk=mark.pk).label == "第二页书签"
    draft = EditorialRevision.objects.get(target_id=edition.work_id, status="draft")
    assert draft.patch["abstract"] == "合成简介丙" and draft.created_by_id == admin_user.pk
    edition.refresh_from_db()
    assert not edition.work.abstract
    assert not edition.active_catalog_revision.snapshot["work"].get("abstract")
