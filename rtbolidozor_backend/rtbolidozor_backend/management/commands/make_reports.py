import json
import os

from django.core.management.base import BaseCommand

from rtbolidozor_backend import reports


class Command(BaseCommand):
    help = "Prepares the data packages for the reports of multi-station events, at low priority."

    def add_arguments(self, parser):
        parser.add_argument('--budget', type=int, default=1500, help="Seconds after which no other event is started")

    def handle(self, budget, **options):
        os.setpriority(os.PRIO_PROCESS, 0, 15)
        self.stdout.write(json.dumps(reports.make_recent(budget)))
