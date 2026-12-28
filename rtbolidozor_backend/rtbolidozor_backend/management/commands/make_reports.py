import json
import os

from django.core.management.base import BaseCommand

from rtbolidozor_backend import head_counts, reports

PROCESSES = int(os.environ.get('REPORTS_PROCESSES', 8))


class Command(BaseCommand):
    help = "Prepares the data packages for the reports of multi-station events, at low priority."

    def add_arguments(self, parser):
        parser.add_argument('--budget', type=int, default=1500, help="Seconds after which no other event is started")
        parser.add_argument('--processes', type=int, default=PROCESSES, help="Events computed at once, 1 GB of memory each")

    def handle(self, budget, processes, **options):
        os.setpriority(os.PRIO_PROCESS, 0, 15)
        # The queue ties its workers, and so this process, to one core each
        os.sched_setaffinity(0, range(os.cpu_count()))
        # Read by numpy when it starts in the processes made from here
        for name in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS'):
            os.environ[name] = '1'
        result = reports.make_recent(budget, processes=processes)
        if 'skipped' not in result:
            head_counts.update()
        self.stdout.write(json.dumps(result))
