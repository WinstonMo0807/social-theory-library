"""Export the bounded cross-document candidate graph without publishing edges."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile

from django.core.management.base import BaseCommand, CommandError

from catalog.services.cross_document_graph import build_cross_document_candidate_graph


class Command(BaseCommand):
    help = "导出带原文证据和版本边界的跨文档候选图，不创建或发布关系。"

    def add_arguments(self, parser):
        parser.add_argument("--output", required=True)
        parser.add_argument("--revision-id", action="append", default=[])
        parser.add_argument("--limit", type=int, default=0)
        parser.add_argument("--status", action="append", dest="statuses")

    def handle(self, *args, **options):
        if options["limit"] < 0:
            raise CommandError("--limit 不能为负数。")
        report = build_cross_document_candidate_graph(
            revision_ids=options["revision_id"] or None,
            limit=options["limit"],
            statuses=options.get("statuses"),
        )
        output = Path(options["output"]).expanduser()
        if output.exists() and output.is_dir():
            raise CommandError("--output 必须是文件路径。")
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=output.parent, delete=False) as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            temporary = Path(stream.name)
        temporary.replace(output)
        self.stdout.write(json.dumps({"output": str(output), **report["counts"]}, ensure_ascii=False))
