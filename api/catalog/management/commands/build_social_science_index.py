"""Plan or schedule the inactive full-corpus discovery generation."""

from __future__ import annotations

import json

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from catalog.services.social_science_index import full_corpus_index_plan, request_full_corpus_index


class Command(BaseCommand):
    help = "为真实社科全馆创建不激活的派生检索代次。"

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=0, help="限制预览行数。执行全馆构建时保持为 0。")
        parser.add_argument("--actor-id", default="")
        parser.add_argument("--execute", action="store_true")

    def handle(self, *args, **options):
        if options["limit"] < 0:
            raise CommandError("--limit 不能为负数。")
        if not options["execute"]:
            self.stdout.write(json.dumps({"mode": "plan_only", **full_corpus_index_plan(limit=options["limit"])}, ensure_ascii=False))
            return
        if not options["actor_id"]:
            raise CommandError("--execute 必须提供 --actor-id。")
        try:
            actor = get_user_model().objects.get(pk=options["actor_id"])
        except (get_user_model().DoesNotExist, ValueError):
            raise CommandError("编辑账户不存在。")
        try:
            report = request_full_corpus_index(actor, limit=options["limit"])
        except Exception as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps({"mode": "executed", **report}, ensure_ascii=False))
