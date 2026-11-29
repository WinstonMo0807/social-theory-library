import json

from django.core.management.base import BaseCommand, CommandError

from catalog.services.social_science_evaluation_import import (
    DEFAULT_COUNT,
    evaluation_set_import_plan,
    import_evaluation_set,
)


class Command(BaseCommand):
    help = "导入固定社科题库到候选评测集，默认只输出计划。"

    def add_arguments(self, parser):
        parser.add_argument("--source", required=True)
        parser.add_argument("--name", required=True)
        parser.add_argument("--count", type=int, default=DEFAULT_COUNT)
        parser.add_argument("--actor-id")
        parser.add_argument("--execute", action="store_true")

    def handle(self, *args, **options):
        try:
            if options["count"] < 1 or options["count"] > 100:
                raise ValueError("count 必须在1至100之间。")
            if not options["execute"]:
                report = evaluation_set_import_plan(
                    source=options["source"], name=options["name"], count=options["count"]
                )
            else:
                if not options["actor_id"]:
                    raise ValueError("--execute 必须同时提供 --actor-id。")
                report = import_evaluation_set(
                    source=options["source"], name=options["name"],
                    actor_id=options["actor_id"], count=options["count"]
                )
        except (OSError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
