"""Count actual initial reading calls and local review windows without starting a compilation."""

import json
from dataclasses import replace

from django.core.management.base import BaseCommand, CommandError
from rest_framework.exceptions import ValidationError

from catalog.models import KnowledgeCompilation
from catalog.services.intelligence_sentence_pipeline import (
    _chapter_runs,
    fitted_packets,
)
from catalog.services.intelligence_sentence_reading import people_in
from catalog.services.intelligence_source_context import candidates
from catalog.services.knowledge_compilation import run_configuration


class Command(BaseCommand):
    help = "按现有馆藏和本机模型的容量估算初读及复读次数。只读资料。"

    def add_arguments(self, parser):
        parser.add_argument(
            "--revision", action="append", help="只统计指定修订，可重复。"
        )
        parser.add_argument(
            "--initial-seconds", type=float, help="同机样本每次初读的平均模型时间。"
        )
        parser.add_argument(
            "--review-seconds", type=float, help="同机样本每次复读的平均模型时间。"
        )

    def handle(self, **options):
        versions = KnowledgeCompilation.objects.filter(enabled=True).select_related(
            "latest_run__structure",
            "latest_run__work",
            "latest_run__edition",
            "latest_run__document_revision__asset",
        )
        if options["revision"]:
            versions = versions.filter(
                latest_run__document_revision_id__in=options["revision"]
            )
        results = []
        for subscription in versions.order_by("pk"):
            run = subscription.latest_run
            row = {"subscription": str(subscription.pk), "ready": False}
            results.append(row)
            if not run or not run.structure_id:
                row["reason"] = "尚无可供估算的正文目录。"
                continue
            row["revision"] = str(run.document_revision_id)
            first = run.scope.get("start", 1)
            last = run.scope.get("end", run.document_revision.asset.page_count)
            nodes = list(
                run.structure.nodes.filter(
                    kind__in=[
                        "paragraph",
                        "footnote",
                        "table",
                        "references",
                        "unresolved",
                    ],
                    children__isnull=True,
                    segments__page__page_number__gte=first,
                    segments__page__page_number__lte=last,
                )
                .distinct()
                .order_by("order")
                .prefetch_related("segments__page")
            )
            config = run_configuration(run)
            bounded = replace(
                config, max_output_tokens=min(config.max_output_tokens, 500)
            )
            authors = list(
                run.edition.contributions.filter(role="author").values_list(
                    "person__preferred_name", flat=True
                )
            )
            initial = review = 0
            try:
                for _, rows in _chapter_runs(run, nodes):
                    names = people_in(rows)
                    initial += sum(
                        1 for _ in fitted_packets(rows, names, authors, bounded)
                    )
                    review += len(candidates(rows, names))
            except ValidationError as exc:
                row["reason"] = str(exc)
                continue
            row.update(ready=bool(initial), initial=initial, review=review)
        result = {
            "versions": len(results),
            "ready": sum(row["ready"] for row in results),
            "rows": results,
        }
        for phase in ("initial", "review"):
            count = sum(row[phase] for row in results if row["ready"])
            result[phase + "_calls"] = count
            seconds = options[phase + "_seconds"]
            if seconds is not None:
                if not 0 < seconds < float("inf"):
                    raise CommandError("每次模型调用的秒数须为有限正数。")
                result[phase + "_model_hours"] = round(count * seconds / 3600, 2)
        self.stdout.write(json.dumps(result, ensure_ascii=False, indent=2))
