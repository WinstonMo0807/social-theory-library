"""Import explicit two-reviewer adjudications into ClaimBenchmarkJudgment."""

from __future__ import annotations

import json

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from catalog.services.social_science_evaluation import import_adjudications


class Command(BaseCommand):
    help = "导入双评审标注和仲裁结果，形成可审计的人工 Gold。"

    def add_arguments(self, parser):
        parser.add_argument("--input", required=True)
        parser.add_argument("--actor-id", required=True)

    def handle(self, *args, **options):
        try:
            actor = get_user_model().objects.get(pk=options["actor_id"])
            report = import_adjudications(options["input"], actor)
        except Exception as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(report, ensure_ascii=False))
