"""Prepare synthetic controls around selected public/registered cloned sources.

Run only after A restores/migrates the isolated stl_candidate database. No
publication, source text edit, password reuse, queue launch or model call.
"""
import argparse
import json
import os
from pathlib import Path
import sys
from uuid import NAMESPACE_URL, uuid5

ROOT = Path(__file__).resolve().parents[2]
LAB = Path.home() / ".local/share/stl/mac-intelligence-20261117/lab"


def stable(value):
    return uuid5(NAMESPACE_URL, "stl-candidate-20261117:" + value)


def private_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open("w", encoding="utf-8") as out:
        os.chmod(path, 0o600)
        json.dump(value, out, ensure_ascii=False, indent=2, default=str)


def prepare(work_ids, model_manifest):
    sys.path.insert(0, str(ROOT / "api"))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()
    from django.conf import settings
    if (os.environ.get("STL_CANDIDATE") != "mac-intelligence-20261117"
            or str(settings.DATABASES["default"]["NAME"]) != "stl_candidate"
            or not getattr(settings, "MAC_INTELLIGENCE_ENABLED", False)):
        raise ValueError("仅允许A明确恢复的隔离stl_candidate库。")
    if not 1 <= len(set(work_ids)) <= 3:
        raise ValueError("限定1–3本明确授权的真实公开作品。")
    manifest = json.loads(Path(model_manifest).read_text(encoding="utf-8"))
    generation = manifest["models"]["generation"]
    from django.contrib.auth import get_user_model
    from django.db import transaction
    from catalog import models as m
    from catalog.relation_source_anchor import valid_locator
    from catalog.services import content_placements as placements
    from catalog.services.knowledge_sources import snapshot_revision, require_revision_access
    from catalog.services.document_intelligence import document_text_checksum
    from catalog.services.publication_eligibility import public_editions
    from domain import authorized_spans
    source_rows, unavailable = [], []
    for work_id in sorted(set(work_ids)):
        editions = public_editions(require_fulltext=True).filter(work_id=work_id).order_by("-is_primary", "id")
        selected = None
        for edition in editions:
            publication = edition.active_catalog_revision
            revision = publication.document_revision
            if not revision or revision.asset.access_status not in {"public", "registered"}:
                continue
            current_text_hash = document_text_checksum(revision.asset)
            if revision.text_checksum != current_text_hash:
                unavailable.append({"work_id": str(work_id), "title": edition.work.title,
                    "revision_id": str(revision.pk), "reason": "current_page_text_checksum_mismatch",
                    "stored_text_checksum": revision.text_checksum, "current_text_checksum": current_text_hash})
                continue
            spans = authorized_spans().filter(document_revision=revision).order_by("page_number", "start_offset")[:200]
            span = next((value for value in spans if valid_locator(value, revision.pk) and value.original_text.strip()), None)
            if span:
                selected = edition, revision, span
                break
        if selected is None:
            if not any(row["work_id"] == str(work_id) for row in unavailable):
                unavailable.append({"work_id": str(work_id), "reason": "no_current_authorized_valid_span"})
            continue
        source_rows.append(selected)
    if not source_rows:
        raise ValueError("本次没有可核查来源；未创建账号或控制条目。")
    with transaction.atomic():
        users = get_user_model().objects
        actor, created = users.get_or_create(username="stl-candidate-hermes-20261117", defaults={
            "email": "stl-candidate-20261117@invalid.local", "display_name": "STL隔离验收账号", "role": "admin", "is_staff": True})
        if not created and (actor.email != "stl-candidate-20261117@invalid.local" or actor.role != "admin" or actor.has_usable_password()):
            raise ValueError("候选账号名已被其他身份使用，不修改它。")
        if created:
            actor.set_unusable_password()
            actor.save(update_fields=["password"])
        sources = []
        for edition, revision, span in source_rows:
            require_revision_access(revision, actor, editorial=True)
            # Capture unchanged authoritative Page text, not a generated fixture.
            snapshot_revision(revision)
            node, _ = m.KnowledgeNode.objects.get_or_create(pk=stable("node:" + str(edition.work_id)), defaults={
                "node_type": "concept", "canonical_name_zh": "[合成验收控制] " + edition.work.title[:180],
                "slug": "candidate-control-" + str(edition.work_id), "status": "draft"})
            m.WorkNodeRelation.objects.get_or_create(work=edition.work, node=node, defaults={
                "role": "general_mention", "source": "synthetic acceptance control; not scholarly relation", "created_by": actor})
            current = placements.read("node", node.pk, actor=actor)
            item_id = str(stable("human-control:" + str(node.pk)))
            if not any(row["id"] == item_id for row in current["items"]):
                placements.command("node", node.pk, {"action": "add", "request_id": str(stable("human-add:" + str(node.pk))),
                    "expected_revision": current["expected_revision"], "item": {"id": item_id,
                        "target": {"type": "span", "id": str(span.pk), "document_revision_id": str(revision.pk)},
                        "local_text": "合成权限/冲突控制；不作为学术内容或金标准。",
                        "concept_usage": {"term": span.original_text.strip()[:16], "usage_type": "other", "review_status": "candidate",
                            "interpretation": "合成控制条目，用于检验机器不得覆盖无机器回执的人工资料。"}}}, actor)
            sources.append({"title": edition.work.title, "work_id": str(edition.work_id), "edition_id": str(edition.pk),
                "asset_id": str(revision.asset_id), "document_revision_id": str(revision.pk), "source_text_hash": revision.text_checksum,
                "access_status": revision.asset.access_status,
                "node_id": str(node.pk), "control_item_id": item_id, "control_is_synthetic": True,
                "example_span_id": str(span.pk), "page_number": span.page_number})
    config = {"contract_version": "stl.mac-intelligence.v1", "mcp_url": "http://127.0.0.1:18932/mcp",
        "actor_id": actor.pk, "token_version": actor.token_version, "work_scope": "selected", "allowed_work_ids": [row["work_id"] for row in sources],
        "required_sections": ["bibliography", "contributors", "summary", "classification", "knowledge", "scholars", "relations", "evidence", "reading_paths", "media", "editorial"],
        "model_api_url": "http://127.0.0.1:8093/v1", "model": generation["backend_id"], "model_artifact": generation["artifact_id"],
        "allowed_model_artifacts": [generation["artifact_id"]],
        "hermes_source": str(Path.home() / ".hermes/hermes-agent"),
        "hermes_python": str(Path.home() / ".hermes/tools/python-3.14.9+20261021-darwin-arm64/bin/python3"),
        "hermes_revision": "3b421578588243f920886e6fe79a6faa87ea026e"}
    private_json(LAB / "mcp-config.json", config)
    private_json(LAB / "c-sources.json", {"sources": sources, "unavailable_sources": unavailable,
        "source_text_changed": False, "controls": "synthetic_not_gold"})
    return {"config_path": str(LAB / "mcp-config.json"), "source_manifest": str(LAB / "c-sources.json"),
        "work_count": len(sources), "unavailable_sources": unavailable, "published": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-id", action="append", required=True)
    parser.add_argument("--model-manifest", required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args.work_id, args.model_manifest), ensure_ascii=False))
