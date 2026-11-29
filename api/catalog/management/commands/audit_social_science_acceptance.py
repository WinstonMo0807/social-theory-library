"""Write a read-only social-science completion-gate snapshot."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile

from django.core.management.base import BaseCommand, CommandError

from catalog.services.social_science_acceptance import build_acceptance_snapshot


class Command(BaseCommand):
    help = "生成社科智能化完成门槛回执，不写入书库、不激活索引。"

    def add_arguments(self, parser):
        parser.add_argument("--output", required=True, help="JSON 回执路径。")
        parser.add_argument("--evaluation-set-id", default="", help="可选的人审评测集 ID。")
        parser.add_argument("--source-manifest", help="逐版核对测试时使用的书目、原文、文字指纹和阅读权限。")
        parser.add_argument("--generation-id", default="", help="可选的候选 Discovery 代次 UUID 或 UID。")

    def handle(self, *args, **options):
        output = Path(options["output"]).expanduser()
        if output.exists() and output.is_dir():
            raise CommandError("--output 必须是文件路径。")
        manifest_file = options.get("source_manifest")
        try:
            manifest = json.loads(Path(manifest_file).read_text(encoding="utf-8")) if manifest_file else None
            if manifest_file and not isinstance(manifest, dict):
                raise ValueError("验收清单须按馆藏版本列出记录。")
            report = build_acceptance_snapshot(
                evaluation_set_id=options["evaluation_set_id"] or None,
                generation_id=options["generation_id"] or None, source_manifest=manifest)
        except (ValueError, OSError) as exc:
            raise CommandError(str(exc)) from exc
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=output.parent, delete=False
        ) as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            temporary = Path(stream.name)
        temporary.replace(output)
        self.stdout.write(
            json.dumps(
                {
                    "output": str(output),
                    "ready": report["completion"]["ready"],
                    "blockers": report["completion"]["blockers"],
                },
                ensure_ascii=False,
            )
        )
