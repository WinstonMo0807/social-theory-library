"""Export a blind two-reviewer social-science evaluation pack."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile

from django.core.management.base import BaseCommand, CommandError

from catalog.services.social_science_evaluation import build_human_evaluation_pack


class Command(BaseCommand):
    help = "导出带版本、页码和证据文本的双评审社科人工评测包。"

    def add_arguments(self, parser):
        parser.add_argument("--reviewer-id", default="", help="按指定有效编辑账户的馆藏权限导出本地评审包。")
        parser.add_argument("--evaluation-set-id", required=True)
        parser.add_argument("--index-version-id")
        parser.add_argument("--output", required=True)
        parser.add_argument("--limit", type=int, default=0)

    def handle(self, *args, **options):
        if options["limit"] < 0:
            raise CommandError("--limit 不能为负数。")
        try:
            reviewer = None
            if options["reviewer_id"]:
                from django.contrib.auth import get_user_model
                reviewer = get_user_model().objects.get(pk=options["reviewer_id"], is_active=True)
            report = build_human_evaluation_pack(reviewer=reviewer,
                evaluation_set_id=options["evaluation_set_id"],
                index_version_id=options.get("index_version_id"),
                limit=options["limit"],
            )
        except Exception as exc:
            raise CommandError(str(exc)) from exc
        output = Path(options["output"]).expanduser()
        if output.exists() and output.is_dir():
            raise CommandError("--output 必须是文件路径。")
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=output.parent, delete=False) as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            temporary = Path(stream.name)
        temporary.replace(output)
        self.stdout.write(json.dumps({"output": str(output), "queries": len(report["queries"]), "candidates": report["candidate_count"]}, ensure_ascii=False))
