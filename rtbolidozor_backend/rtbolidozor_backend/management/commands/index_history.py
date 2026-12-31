import json
import os

from django.core.management.base import BaseCommand

from rtbolidozor_backend.index_history import run_history


class Command(BaseCommand):
    help = "Indexes older days, from the newest one that is not done yet into the past, at low priority."

    def add_arguments(self, parser):
        parser.add_argument('--budget', type=int, default=1500, help="Seconds after which no other day is started")

    def handle(self, budget, **options):
        os.setpriority(os.PRIO_PROCESS, 0, 15)
        os.sched_setaffinity(0, range(os.cpu_count()))      # the queue ties its workers to one core each
        self.stdout.write(json.dumps(run_history(budget)))
