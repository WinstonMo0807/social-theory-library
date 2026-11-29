"""Export a read-only, revision-pinned document spine manifest.

The manifest is a transport and audit artifact.  It never prepares a missing
structure, changes a revision, or writes to the catalog database.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tempfile

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from catalog.models import DocumentNodeSegment, Edition
from catalog.services.knowledge_sources import current_structure


STRUCTURAL_KINDS = {
    "document",
    "part",
    "chapter",
    "section",
    "preface",
    "appendix",
    "references",
}


def _digest_rows(rows):
    digest = hashlib.sha256()
    count = 0
    for row in rows:
        digest.update("|".join(str(value or "") for value in row).encode("utf-8"))
        digest.update(b"\n")
        count += 1
    return count, digest.hexdigest()


def _segment_payload(segment):
    page = segment.page
    return {
        "id": str(segment.pk),
        "page_id": str(page.pk),
        "page_number": page.page_number,
        "printed_label": page.printed_label,
        "start": segment.start,
        "end": segment.end,
        "content_hash": segment.content_hash,
    }


def _node_payload(node):
    return {
        "id": str(node.pk),
        "parent_id": str(node.parent_id) if node.parent_id else None,
        "kind": node.kind,
        "order": node.order,
        "title": node.title,
        "content_hash": node.content_hash,
        "source": node.source,
        "segments": [_segment_payload(segment) for segment in node.segments.select_related("page").all()],
    }


def _edition_manifest(edition):
    catalog_revision = edition.active_catalog_revision
    asset = catalog_revision.reader_asset if catalog_revision else None
    revision = catalog_revision.document_revision if catalog_revision else None
    structure = current_structure(revision) if revision else None
    base = {
        "edition_id": str(edition.pk),
        "work_id": str(edition.work_id),
        "title": edition.work.title,
        "version_label": edition.version_label,
        "publication_state": edition.state,
        "catalog_revision_id": str(catalog_revision.pk) if catalog_revision else None,
        "document_revision_id": str(revision.pk) if revision else None,
        "asset_id": str(asset.pk) if asset else None,
        "source_checksum": revision.source_checksum if revision else None,
        "text_checksum": revision.text_checksum if revision else None,
        "asset_sha256": asset.sha256 if asset else None,
        "page_count": asset.page_count if asset else 0,
    }
    if not structure:
        return {**base, "status": "structure_missing", "structure": None}

    nodes = structure.nodes.all().order_by("order")
    structural_nodes = [node for node in nodes if node.kind in STRUCTURAL_KINDS]
    leaf_rows = nodes.filter(children__isnull=True).values_list("id", "order", "kind", "content_hash")
    segment_rows = DocumentNodeSegment.objects.filter(node__structure=structure).values_list(
        "node_id", "order", "page_id", "start", "end", "content_hash"
    ).order_by("node__order", "order")
    leaf_count, leaf_digest = _digest_rows(leaf_rows.iterator(chunk_size=1000))
    segment_count, segment_digest = _digest_rows(segment_rows.iterator(chunk_size=2000))
    kinds = {}
    for node in nodes:
        kinds[node.kind] = kinds.get(node.kind, 0) + 1
    coverage = dict(structure.coverage or {})
    return {
        **base,
        "status": "ready" if coverage.get("structure_status") == "mapped" else "needs_structure_review",
        "structure": {
            "id": str(structure.pk),
            "parser": structure.parser,
            "parser_version": structure.parser_version,
            "input_hash": structure.input_hash,
            "coverage": coverage,
            "node_count": sum(kinds.values()),
            "node_counts": kinds,
            "leaf_count": leaf_count,
            "leaf_digest": leaf_digest,
            "segment_count": segment_count,
            "segment_digest": segment_digest,
            "structural_nodes": [_node_payload(node) for node in structural_nodes],
        },
    }


class Command(BaseCommand):
    help = "导出只读、修订固定的文档原生树 spine_manifest，不准备结构也不写目录。"

    def add_arguments(self, parser):
        parser.add_argument("--output", required=True, help="manifest JSON 输出路径。")
        parser.add_argument("--edition-id", action="append", default=[], help="只导出指定版本，可重复。")
        parser.add_argument("--limit", type=int, default=0, help="按书名排序后最多导出多少版本。")

    def handle(self, *args, **options):
        output = Path(options["output"]).expanduser()
        if output.exists() and output.is_dir():
            raise CommandError("--output 必须是文件路径。")
        if options["limit"] < 0:
            raise CommandError("--limit 不能为负数。")
        edition_ids = {str(value) for value in options["edition_id"] if str(value).strip()}
        queryset = Edition.objects.filter(state="published").select_related(
            "work", "active_catalog_revision__reader_asset", "active_catalog_revision__document_revision"
        ).order_by("work__title", "pk")
        if edition_ids:
            queryset = queryset.filter(pk__in=edition_ids)
        if options["limit"]:
            queryset = queryset[: options["limit"]]

        # SET TRANSACTION READ ONLY is a guard against accidental writes in a
        # command that is intentionally allowed to run against a live catalog.
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
            editions = [_edition_manifest(edition) for edition in queryset]

        manifest = {
            "schema": "stl.spine_manifest.v1",
            "read_only": True,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "scope": {"edition_count": len(editions), "edition_ids": [row["edition_id"] for row in editions]},
            "editions": editions,
        }
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=output.parent, delete=False) as stream:
            json.dump(manifest, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            temporary = Path(stream.name)
        temporary.replace(output)
        counts = {"ready": 0, "needs_structure_review": 0, "structure_missing": 0}
        for row in editions:
            counts[row["status"]] = counts.get(row["status"], 0) + 1
        self.stdout.write(json.dumps({"output": str(output), "editions": len(editions), "statuses": counts}, ensure_ascii=False))
