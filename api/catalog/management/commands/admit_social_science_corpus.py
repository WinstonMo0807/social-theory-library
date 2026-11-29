"""Plan or explicitly admit the real published corpus to the existing ledger."""

from __future__ import annotations

import json

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from catalog.services.social_science_corpus import admit_corpus_sources, corpus_admission_plan


class Command(BaseCommand):
    help = "规划或显式调度真实出版社科语料，不创建第二套索引或知识库。"

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=0, help="最多处理多少个出版版本。")
        parser.add_argument("--actor-id", default="", help="--execute 时使用的编辑账户 UUID。")
        parser.add_argument("--profile-key", default="", help="--execute 时使用的编纂 profile。")
        parser.add_argument("--execution-mode", choices=("provider",), default="provider")
        parser.add_argument("--execute", action="store_true", help="明确创建/恢复现有 KnowledgeCompilation 订阅并调度任务。")

    def handle(self, *args, **options):
        limit = options["limit"]
        if limit < 0:
            raise CommandError("--limit 不能为负数。")
        if options["execute"]:
            if not options["actor_id"] or not options["profile_key"]:
                raise CommandError("--execute 必须同时提供 --actor-id 和 --profile-key。")
            try:
                actor = get_user_model().objects.get(pk=options["actor_id"])
            except (get_user_model().DoesNotExist, ValueError):
                raise CommandError("编辑账户不存在。")
            rows = admit_corpus_sources(
                actor,
                profile_key=options["profile_key"],
                execution_mode=options["execution_mode"],
                limit=limit,
            )
            mode = "executed"
        else:
            rows = corpus_admission_plan(limit=limit)
            mode = "plan_only"
        self.stdout.write(json.dumps({"mode": mode, "count": len(rows), "rows": rows}, ensure_ascii=False))
