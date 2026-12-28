import traceback

from django.core.management.base import BaseCommand
from django.db import connections
from django_q.cluster import Cluster

from rtbolidozor_backend.worker_agent import Agent


class Command(BaseCommand):
    help = 'Runs the task queue (as qcluster does) and reports to the Tasks page what it is doing.'

    def handle(self, *args, **options):
        connections.close_all()         # the processes of the queue must not inherit a connection
        cluster = Cluster()
        cluster.start()
        agent, last_error = None, None
        while cluster.sentinel.is_alive():
            try:
                agent = agent or Agent(cluster.sentinel.pid)
                agent.tick()
                last_error = None
            except Exception as e:      # the queue has to run even without the reports
                if str(e) != last_error:
                    traceback.print_exc()
                last_error = str(e)
            cluster.sentinel.join(2)
