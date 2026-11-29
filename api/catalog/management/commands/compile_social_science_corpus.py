"""Schedule whole-book social-science compilation through the provider queue."""

from __future__ import annotations

import json

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from catalog.services.social_science_compilation import whole_book_compilation_plan, schedule_whole_book_compilation


class Command(BaseCommand):
    help = "规划或调度真实社科版本的整书编纂，复用现有 provider/Celery/审阅链。"

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=0)
        parser.add_argument("--actor-id", default="")
        parser.add_argument("--profile-key", default="")
        parser.add_argument("--execute", action="store_true")

    def handle(self, *args, **options):
        if options["limit"] < 0:
            raise CommandError("--limit 不能为负数。")
        if not options["execute"]:
            self.stdout.write(json.dumps({"mode": "plan_only", **whole_book_compilation_plan(limit=options["limit"])}, ensure_ascii=False))
            return
        if not options["actor_id"] or not options["profile_key"]:
            raise CommandError("--execute 必须提供 --actor-id 和 --profile-key。")
        try:
            actor = get_user_model().objects.get(pk=options["actor_id"])
        except (get_user_model().DoesNotExist, ValueError):
            raise CommandError("编辑账户不存在。")
        try:
            report = schedule_whole_book_compilation(
                actor,
                profile_key=options["profile_key"],
                limit=options["limit"],
            )
        except Exception as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps({"mode": "executed", **report}, ensure_ascii=False))
