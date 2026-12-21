"""Resumable, read-only corpus checks. Receipts live in the Mac account, outside the catalog."""

from contextlib import contextmanager
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile
from time import monotonic
from uuid import UUID

from django.conf import settings
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from catalog import models as m
from catalog.discovery_index_models import DiscoveryDocument
from catalog.services import operations_knowledge as kb
from catalog.services.discovery_projection import DiscoveryIndexError
from catalog.services.operations_checks import keyword_hits
from catalog.services.editorial_issues import EditConflict
from catalog.services.knowledge_sources import digest
from common.capabilities import Capability, has_capability


METHOD = "literal_page_order_verified_in_engine_then_keyword"


def storage(user):
    if not all(has_capability(user, c) for c in (Capability.VIEW_SYSTEM_STATUS, Capability.VIEW_EVIDENCE)):
        raise PermissionDenied
    db = settings.DATABASES["default"]
    identity = digest([str(db.get(k, "")) for k in ("ENGINE", "NAME", "HOST", "PORT")] + [str(user.pk)])
    return Path.home() / "Library/Application Support/STL/operations/checks" / identity


@contextmanager
def locked(folder):
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (folder / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def save(path, obj):
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def read(path):
    return json.loads(path.read_text()) if path.exists() else None


def current_plan():
    gen = kb.active_generation()
    if not gen:
        raise ValidationError("还没有生效的索引。")
    from catalog.services.publication_eligibility import public_editions

    entries = []
    # Include listed books without searchable text. Missing sources are visible failures.
    for ed in public_editions().order_by("work__title", "pk"):
        rev = ed.active_catalog_revision
        entries.append(
            {
                "id": str(ed.pk),
                "title": ed.work.title,
                "catalog": str(rev.pk),
                "revision": str(rev.document_revision_id or ""),
            }
        )
    return str(gen.pk), entries


def check_one(entry, generation, user):
    start = monotonic()
    details = {
        "edition": entry["id"],
        "title": entry["title"],
        "revision": entry["revision"],
        "catalog": entry["catalog"],
    }

    def end(state, note, **more):
        return dict(details, state=state, note=note, ms=round((monotonic() - start) * 1000), **more)

    gen = kb.active_generation()
    if not gen or str(gen.pk) != generation:
        return end("changed", "生效索引已变化，请重新开始本次抽查。")
    ed = (
        kb.source_queryset("edition", kb.viewer_access_statuses(authenticated=True, staff=True))
        .filter(pk=entry["id"])
        .first()
    )
    if not ed:
        return end("missing", "当前版本缺少可检索的正文。")
    rev = ed.active_catalog_revision.document_revision
    kb.require_revision_access(rev, user, editorial=True)
    if str(rev.pk) != entry["revision"] or str(ed.active_catalog_revision_id) != entry["catalog"]:
        return end("changed", "书目或正文修订已变化。")
    header = kb.source_header("edition", ed)
    docs = DiscoveryDocument.objects.filter(
        generation=gen,
        edition=ed,
        document_revision=rev,
        source_revision=header["source_revision"],
        source_type="edition",
        channel="passages",
        keyword_ready=True,
    )
    # A stable interior-page sample, scoped to this revision. The exact phrase must also occur on its source page.
    sample = None
    for window in (docs.filter(payload__page_index__gte=8), docs):
        for doc in window.order_by("payload__page_index", "start_offset", "pk")[:24]:
            page = doc.payload.get("pdf_page") or doc.payload.get("page_index")
            if not page:
                continue
            source = (
                m.Page.objects.filter(asset_id=rev.asset_id, index=page)
                .values_list("text", flat=True)
                .first()
                or ""
            )
            for part in re.findall(r"[\u3400-\u9fff]{6,18}|[A-Za-z][A-Za-z -]{12,35}", doc.text):
                phrase = part.strip()
                if len(phrase) >= 6 and phrase in source:
                    sample = (doc, page, phrase)
                    break
            if sample:
                break
        if sample:
            break
    if not sample:
        return end("unverified", "未找到可逐字核对的抽样片段。")
    doc, page, phrase = sample
    try:
        hits = keyword_hits(gen, header, phrase)
    except DiscoveryIndexError:
        return end("unavailable", "检索引擎没有响应。", page=page)
    ranks = {
        str(h.get("id")): i
        for i, h in enumerate(hits, 1)
        if h.get("source_revision") == header["source_revision"]
    }
    rank = ranks.get(str(doc.pk))
    facts = dict(
        query=phrase,
        page=page,
        passage=str(doc.pk),
        source_revision=header["source_revision"],
        rank=rank,
    )
    if rank:
        return end("passed", f"PDF 第 {page} 页 · 原句逐字吻合 · 关键词命中第 {rank} 条", **facts)
    return end("miss", f"PDF 第 {page} 页原句吻合，前十条结果中没有这个片段。", **facts)


def sample_op(d, user, folder=None):
    root = storage(user)
    root = folder or root
    current = root / "latest.json"
    expected = str(d.get("run", ""))
    op = d.get("mode", "read")
    with locked(root):
        pointer = read(current)
        receipt = read(root / (str(UUID(pointer["id"])) + ".json")) if pointer else None
        if op == "start":
            new = str(UUID(d["request"]))
            if receipt and receipt["id"] == new:
                return present(receipt, d)
            if (receipt or {}).get("id", "") != expected:
                raise EditConflict()
            if (
                receipt
                and receipt.get("method") == METHOD
                and len(receipt["results"]) < len(receipt["manifest"])
            ):
                raise EditConflict("上次抽查尚未结束。")
            generation, manifest = current_plan()
            receipt = {
                "id": new,
                "method": METHOD,
                "started": timezone.now().isoformat(),
                "generation": generation,
                "manifest": manifest,
                "results": [],
            }
            save(root / (new + ".json"), receipt)
            save(current, {"id": new})
        elif op == "next":
            if not receipt or receipt.get("method") != METHOD or expected != receipt["id"]:
                raise EditConflict()
            n = len(receipt["results"])
            if n == int(d["offset"]) and n < len(receipt["manifest"]):
                item = check_one(receipt["manifest"][n], receipt["generation"], user)
                receipt["results"].append(item)
                save(root / (expected + ".json"), receipt)
        elif op != "read":
            raise ValidationError("未知的抽查操作。")
    return present(receipt, d)


def present(receipt, d):
    rows = (receipt or {}).get("results", [])
    n = len(rows)
    total = len((receipt or {}).get("manifest", []))
    passed = sum(x["state"] == "passed" for x in rows)
    selected = rows if d.get("filter") != "issues" else [x for x in rows if x["state"] != "passed"]
    selected = list(reversed(selected))
    page = max(1, min(int(d.get("page", 1)), max(1, (len(selected) + kb.SIZE - 1) // kb.SIZE)))
    groups = [
        kb.group(
            "逐书结果",
            [
                kb.row(
                    x["title"],
                    x["note"] + (" · 查询词“" + x["query"] + "”" if x.get("query") else ""),
                    badge="通过" if x["state"] == "passed" else "需核对",
                    link=kb.target("passage", x["passage"])
                    if x.get("passage")
                    else kb.target("edition", x["edition"]),
                )
                for x in selected[(page - 1) * kb.SIZE : page * kb.SIZE]
            ],
            "尚无符合条件的抽查记录。",
        )
    ]
    if receipt:
        groups.append(
            kb.group(
                "本次抽查",
                [
                    kb.row("开始时间", kb.moment(datetime.fromisoformat(receipt["started"]))),
                    kb.row("索引代次", receipt["generation"]),
                ],
            )
        )
    b = kb.board(
        "逐书检索抽查",
        "每个上架版本抽取一处原文，核对 PDF 原页，并检查关键词检索前十条是否包含同一片段。离开本页可稍后继续。",
        metrics=[
            kb.metric("已查版本", f"{n} / {total}" if receipt else "尚未开始"),
            kb.metric("通过", passed),
            kb.metric("需核对", n - passed),
        ],
        filters=[kb.metric("全部", ""), kb.metric("需核对", "issues")],
        groups=groups,
        total=len(selected),
        page=page,
    )
    b["sample"] = {
        "run": receipt["id"] if receipt else "",
        "checked": n,
        "total": total,
        "needsRestart": bool(receipt and receipt.get("method") != METHOD),
    }
    return b
