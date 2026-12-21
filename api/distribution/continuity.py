"""Pull the existing site's encrypted journal through the original Django services."""
import base64
import hashlib
import json
import os
import re
import stat
from types import SimpleNamespace
from uuid import UUID

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.db.models import BigIntegerField
from django.db.models.functions import Cast
from rest_framework.exceptions import PermissionDenied, ValidationError

from catalog.models import Edition
from catalog.services.workspace_edits import save_workspace_edits, workspace_edit_version
from ingestion.models import AuditEvent
from reading.serializers import AnnotationSerializer


ACTION = "continuity.applied"
EDITOR_FIELDS = {
    "work": {"title":600, "subtitle":600, "original_title":600, "uniform_title":600,
             "language":16, "original_language":32, "abstract":10000},
    "bibliography": {"publisher":300, "publication_place":200, "publication_year":0, "version_label":120,
                     "journal_title":300, "volume":40, "issue":40, "page_range":80},
}


def check_draft(actor, edition, sections):
    from catalog.services.field_locks import scoped_locks
    from catalog.workflow_serializers import WorkSectionSerializer, BibliographySectionSerializer
    from common.capabilities import has_capability, Capability
    if not all(has_capability(actor,c) for c in (Capability.EDIT_METADATA,Capability.ACCESS_BACK_OFFICE)):
        raise PermissionDenied("当前账户不能再编辑书目。")
    locked = set(scoped_locks(edition).values_list("field_name",flat=True))
    require(sections and set(sections)<=set(EDITOR_FIELDS))
    for step, values in sections.items():
        require(values and not locked.intersection(values) and set(values)<=set(EDITOR_FIELDS[step]))
        form = (WorkSectionSerializer if step=="work" else BibliographySectionSerializer)(data=values, partial=True)
        form.is_valid(raise_exception=True)
        require(form.validated_data==values and len(values.get("abstract",""))<=10000)


def require(ok):
    if not ok:
        raise ValidationError("原账号、文件、修订或操作不一致，已停止写入。")


@transaction.atomic
def apply_record(row, key, *, reading_only=False):
    """Return only after a successful transaction. A conflict must never advance the pull cursor."""
    actor_id, op, series, parent, created = (row[k] for k in ("actor", "operation", "series", "parent", "created"))
    blob = base64.b64decode(row["sealed"], validate=True)
    aad = json.dumps([actor_id, op, series, parent, created], separators=(",", ":")).encode()
    event = json.loads(AESGCM(key).decrypt(blob[:12], blob[12:], aad))
    if reading_only:
        require(event["kind"] in ("note", "reader"))
    body = event["body"]
    require(body["request_id"] == op)
    actor = get_user_model().objects.select_for_update().filter(pk=actor_id, is_active=True).first()
    if actor is None or event["generation"] != actor.token_version:
        raise PermissionDenied("原账户已变更，不能自动导入。")
    fingerprint = hashlib.sha256(blob).hexdigest()
    applied = AuditEvent.objects.filter(action=ACTION, actor=actor, request_id=op).first()
    if applied:
        require(applied.after["fingerprint"] == fingerprint)
        return False
    edition = Edition.objects.select_for_update().get(pk=event["edition"], work_id=event["work"])
    revision = edition.active_catalog_revision
    require(edition.state == "published" and revision and revision.status == "active" and
            str(revision.document_revision_id) == event["document"] and
            str(revision.reader_asset_id) == event["asset"])
    after = {"fingerprint": fingerprint}
    if event["kind"] == "reader":
        from .continuity_reader import apply_reader
        require(event["sha"] == revision.reader_asset.sha256 == revision.document_revision.source_checksum)
        apply_reader(actor,event,row,after)
    elif event["kind"] == "note":
        require(event["sha"] == revision.reader_asset.sha256 == revision.document_revision.source_checksum)
        require(series == f"note:{event['asset']}:{actor_id}:{op}" and not parent and body["asset"] == event["asset"])
        serializer = AnnotationSerializer(data=body, context={"request": SimpleNamespace(user=actor)})
        serializer.is_valid(raise_exception=True)
        serializer.save()
    else:
        require(event["kind"] == "draft" and series == f"draft:{event['work']}" and
                body["edition_id"] == event["edition"] and parent == body["edit_version"])
        check_draft(actor,edition,body["sections"])
        previous = AuditEvent.objects.filter(action=ACTION, object_id=str(edition.pk),
            object_type="continuity.draft", after__next_version=parent).first()
        expected = previous.after["applied_version"] if previous else parent
        save_workspace_edits(work_id=edition.work_id, edition_id=edition.pk, expected_version=expected,
            request_id=op, sections=body["sections"], confirmations=set(), suggestions=[], actor=actor)
        edition.refresh_from_db()
        after.update(next_version=hashlib.sha256(op.encode()).hexdigest(),
                     applied_version=workspace_edit_version(edition))
    AuditEvent.objects.create(actor=actor, action=ACTION, object_type="continuity." + event["kind"],
                              object_id=str(edition.pk), request_id=op, after=after)
    return True


def run_query(sql, params, *, account_id, database_id, token, transport=None):
    require(re.fullmatch("[0-9a-f]{32}", account_id) and token)
    endpoint = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/d1/database/{UUID(database_id)}/query"
    with httpx.Client(transport=transport, timeout=20, trust_env=False, follow_redirects=False) as client:
        data = client.post(endpoint, json={"sql":sql,"params":params},
            headers={"Authorization":"Bearer "+token}).raise_for_status().json()
    require(data["success"] is True and len(data["result"]) == 1 and data["result"][0]["success"] is True)
    return data["result"][0]["results"]


def pull_batch(*, account_id, database_id, token, key, transport=None, query_fn=None, reading_only=False):
    """One bounded, resumable read of an enrolled D1 database. No public sync route."""
    require(re.fullmatch("[0-9a-f]{32}", account_id) and token and len(key) == 32)
    database = str(UUID(database_id))
    # A draft conflict leaves the main cursor pinned. Keep reader operations in
    # order, including progress created by a save and notes edited after creation.
    action = "continuity.reading_cursor" if reading_only else "continuity.cursor"
    scan = AuditEvent.objects.filter(action__in={"continuity.cursor", action}, object_id=database, object_type="d1")
    previous = scan.order_by(Cast("after__seq", BigIntegerField()).desc()).values_list("after", flat=True).first()
    cursor = previous["seq"] if previous else 0
    condition = " AND (series GLOB 'reader:*' OR series GLOB 'note:*')" if reading_only else ""
    query = ("SELECT seq,actor,operation,series,parent,created,hex(sealed) AS ciphertext "
             f"FROM journal WHERE seq > ?{condition} ORDER BY seq LIMIT 25")
    rows = query_fn(query,[cursor]) if query_fn else run_query(account_id=account_id,database_id=database,token=token,
                                                          transport=transport,sql=query,params=[cursor])
    require(isinstance(rows, list) and len(rows) <= 25)
    count = 0
    for item in rows:
        require(type(item["seq"]) is int and item["seq"] > cursor)
        row = {**item, "sealed": base64.b64encode(bytes.fromhex(item["ciphertext"]))}
        with transaction.atomic():
            count += int(apply_record(row, key, reading_only=reading_only))
            cursor = row["seq"]
            # Store a receipt only when the target data has been saved, in the same transaction.
            AuditEvent.objects.get_or_create(action=action, object_id=database, object_type="d1",
                                             request_id=row["operation"], defaults={"after": {"seq": cursor}})
    return {"applied": count, "cursor": cursor, "received": len(rows)}


def managed_d1_token(config):
    """One private Wrangler profile. Never borrow credentials from the Celery environment."""
    import subprocess
    import tomllib
    from pathlib import Path
    home, node, cli = (Path(config[k]) for k in ("wrangler_home","node","wrangler_cli"))
    require("token" not in config and all(p.is_absolute() for p in (home,node,cli)))
    profile = home / ".config/.wrangler/config/default.toml"
    for path, directory in ((home,True),(profile,False)):
        info = path.lstat()
        require((stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
                and info.st_uid == os.geteuid() and not (info.st_mode & 0o077))
    require(profile.resolve() == home.resolve() / profile.relative_to(home))
    with profile.open("rb") as source:
        scopes = tomllib.load(source).get("scopes", [])
    require(set(scopes)=={"d1:write", "offline_access"})
    env = {"HOME":str(home), "XDG_CONFIG_HOME":str(home/".config"),
           "PATH":str(node.parent)+":/usr/bin:/bin", "CI":"true", "WRANGLER_SEND_METRICS":"false"}
    # The normal CLI refreshes expired OAuth grants. No token on argv or a task queue.
    result = subprocess.run([node,cli,"auth","token","--json"],cwd=home,env=env,
                            stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=25)
    require(result.returncode==0 and 0<len(result.stdout)<65536)
    data = json.loads(result.stdout)
    require(data.get("type")=="oauth" and isinstance(data.get("token"),str) and data["token"])
    return data["token"]


def run_pull(path, *, sync=False):
    """Mac worker only. A beat tick never carries credentials or a target chosen by its sender."""
    if not path:
        return {"state": "disabled"}
    import fcntl
    require(os.path.isabs(path))
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                and not (info.st_mode & 0o077) and 0 < info.st_size <= 8192)
        try:
            fcntl.flock(source, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"state": "busy"}
        config = json.loads(source.read(8193))
        require(config["target"] == str(connection.settings_dict["NAME"]))
        key = base64.b64decode(config["record_key"], validate=True)
        if sync:
            from .continuity_sync import synchronize
            from . import edge_budget as budget
            import time
            require(config["writer"]=="managed" and len(key)==32)
            result = {"state":"failed"}
            try:
                if "wrangler_home" in config:
                    config["token"] = managed_d1_token(config)
                result = synchronize(config,key)
                return result
            finally:
                # Only operational counters. No user, paths, payloads or exception strings.
                allowed = {"state","cursor","applied","received","grants","public","pdfs","reading_cursor"}
                budget.save("continuity-health.json", {"checked_at":int(time.time()),
                            **{k:v for k,v in result.items() if k in allowed}})
        require(config["writer"] == "cloudflare")
        result = pull_batch(account_id=config["account_id"], database_id=config["database_id"],
                            token=config["token"], key=key)
        return {"state": "applied" if result["received"] else "idle", **result}
