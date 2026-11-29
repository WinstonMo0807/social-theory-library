"""Explicit local acceptance/operations adapter; no new frontend or MCP tool."""
import json
import os
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Continue an owned search as one bounded native research request, preserving its receipts."

    def add_arguments(self, parser):
        parser.add_argument("--session", required=True)
        parser.add_argument("--actor", required=True)
        parser.add_argument("--generation-artifact", help="Explicit generator identity for a new receipt; never changes the index manifest.")
        parser.add_argument("--output", type=Path, required=True)

    def handle(self, *args, **options):
        from catalog.services.mac_research import run
        path = options["output"]
        if path.exists():
            raise CommandError("Output already exists; keep the prior receipt and choose a new report file.")
        actor = get_user_model().objects.get(pk=options["actor"], is_active=True)
        result = run(options["session"], actor, generation_artifact=options["generation_artifact"])
        with path.open("x", encoding="utf-8") as output:
            os.chmod(path, 0o600)
            json.dump(result, output, ensure_ascii=False, indent=2)
        self.stdout.write(json.dumps({"request_id": result["request_id"], "status": result["status"],
                                     "claims": len(result["claims"]), "output": str(path)}))
