from django.core.management.base import BaseCommand
from distribution.edge import reconcile


class Command(BaseCommand):
    help = "Check private reading cache or run one bounded rotation."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        self.stdout.write(str(reconcile(apply=options["apply"])))
