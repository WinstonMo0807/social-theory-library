"""Export a read-only boundary ledger for the social-science candidate corpus.

The ledger is deliberately evidence-first. It records the current immutable
revision, exact structural ranges, parentage, and unresolved outline material
without silently repairing an ambiguous chapter boundary.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tempfile

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from catalog.models import DocumentNodeSegment, DocumentRevision, Edition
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


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def _range(node):
    segments = list(node.segments.select_related("page").order_by("page__page_number", "start", "order"))
    if not segments:
        return {"first": None, "last": None, "segments": 0, "exact_ranges": []}
    return {
        "first": {"page": segments[0].page.page_number, "start": segments[0].start, "end": segments[0].end,
                  "page_sha256": hashlib.sha256(segments[0].page.text.encode()).hexdigest()},
        "last": {"page": segments[-1].page.page_number, "start": segments[-1].start, "end": segments[-1].end,
                 "page_sha256": hashlib.sha256(segments[-1].page.text.encode()).hexdigest()},
        "segments": len(segments),
        "exact_ranges": [{"page": s.page.page_number, "start": s.start, "end": s.end,
                          "content_hash": s.content_hash} for s in segments],
    }


def _edition_row(row):
    revision = DocumentRevision.objects.filter(pk=row["revision"]).select_related("asset").first()
    if revision is None:
        return {**row, "status": "revision_missing", "boundary_status": "review_required"}
    structure = current_structure(revision)
    if structure is None:
        return {**row, "revision_number": revision.revision, "source_checksum_current": revision.source_checksum,
                "status": "structure_missing", "boundary_status": "review_required"}
    coverage = dict(structure.coverage or {})
    nodes = []
    anomalies = []
    structural = list(structure.nodes.filter(kind__in=STRUCTURAL_KINDS).order_by("order", "pk"))
    seen_orders = set()
    for node in structural:
        if node.order in seen_orders:
            anomalies.append({"code": "duplicate_structural_order", "node_id": str(node.pk), "order": node.order})
        seen_orders.add(node.order)
        if node.parent_id and node.parent.kind == "section" and node.kind == "chapter":
            anomalies.append({"code": "chapter_under_section", "node_id": str(node.pk), "parent_id": str(node.parent_id)})
        ranges = _range(node)
        if not ranges["segments"]:
            anomalies.append({"code": "structural_node_without_source_range", "node_id": str(node.pk)})
        nodes.append({"id": str(node.pk), "parent_id": str(node.parent_id) if node.parent_id else None,
                      "kind": node.kind, "order": node.order, "title": node.title,
                      "source": node.source, "range": ranges})
    unresolved = coverage.get("unmapped_headings") or []
    unresolved_ranges = coverage.get("unmatched_ranges") or []
    if unresolved:
        anomalies.append({"code": "unmapped_headings", "count": len(unresolved)})
    if unresolved_ranges:
        anomalies.append({"code": "unmatched_source_ranges", "count": len(unresolved_ranges)})
    boundary_status = "ready" if coverage.get("structure_status") == "mapped" and not anomalies else "review_required"
    return {
        **row,
        "revision_number": revision.revision,
        "source_checksum_current": revision.source_checksum,
        "text_checksum_current": revision.text_checksum,
        "structure_id": str(structure.pk),
        "parser": structure.parser,
        "parser_version": structure.parser_version,
        "status": "ok",
        "boundary_status": boundary_status,
        "coverage": {key: coverage.get(key) for key in (
            "structure_status", "mapped_headings", "verified_outline_gaps", "unmapped_headings",
            "alignment_gaps", "unmatched_ranges", "missing_text_pages", "total_characters",
            "read_characters", "analysis_complete")},
        "anomalies": anomalies,
        "structural_nodes": nodes,
        "boundary_evidence_hash": _digest({"revision": str(revision.pk), "structure": str(structure.pk), "nodes": nodes}),
    }


class Command(BaseCommand):
    help = "导出候选社科库版本的只读章节边界审计底稿。"

    def add_arguments(self, parser):
        parser.add_argument("--input", required=True, help="版本底稿 JSON，元素必须包含 revision、edition、title。")
        parser.add_argument("--output", required=True, help="审计 JSON 输出路径。")

    def handle(self, *args, **options):
        source = Path(options["input"]).expanduser()
        output = Path(options["output"]).expanduser()
        if not source.is_file():
            raise CommandError("--input 文件不存在。")
        if output.exists() and output.is_dir():
            raise CommandError("--output 必须是文件路径。")
        rows = json.loads(source.read_text(encoding="utf-8"))
        if not isinstance(rows, list) or any(not isinstance(row, dict) or not row.get("revision") for row in rows):
            raise CommandError("--input 必须是包含 revision 的 JSON 数组。")
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
            editions = [_edition_row(row) for row in rows]
        statuses = {}
        for row in editions:
            key = row["boundary_status"]
            statuses[key] = statuses.get(key, 0) + 1
        manifest = {
            "schema": "stl.social_science_boundary_audit.v1",
            "read_only": True,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source_input": str(source),
            "input_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "scope": {"edition_count": len(editions), "statuses": statuses},
            "editions": editions,
        }
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=output.parent, delete=False) as stream:
            json.dump(manifest, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            temporary = Path(stream.name)
        temporary.replace(output)
        self.stdout.write(json.dumps({"output": str(output), "editions": len(editions), "statuses": statuses}, ensure_ascii=False))
