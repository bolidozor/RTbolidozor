import traceback

from django.core.management.base import BaseCommand
from django.db import connections
from django_q.cluster import Cluster

from rtbolidozor_backend.task_logs import Keeper
from rtbolidozor_backend.worker_agent import Agent


class Command(BaseCommand):
    help = 'Runs the task queue (as qcluster does) and reports to the Tasks page what it is doing.'

    def handle(self, *args, **options):
        connections.close_all()         # the processes of the queue must not inherit a connection
        cluster = Cluster()
        cluster.start()
        parts = {'agent': lambda: Agent(cluster.sentinel.pid), 'logs': Keeper}
        working, last_errors = {}, {}
        while cluster.sentinel.is_alive():
            for name, make in parts.items():
                try:
                    if name not in working:
                        working[name] = make()
                    working[name].tick()
                    last_errors.pop(name, None)
                except Exception as e:      # the queue has to run even without the reports
                    if str(e) != last_errors.get(name):
                        traceback.print_exc()
                    last_errors[name] = str(e)
            cluster.sentinel.join(2)
