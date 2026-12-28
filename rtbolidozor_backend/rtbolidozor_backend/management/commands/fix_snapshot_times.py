"""Jednorazova oprava zacatku drive zaindexovanych snimku. Po dokonceni jde smazat."""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from rtbolidozor_backend.snapshot_times import fix_old_snapshots
from rtbolidozor_backend.tasks import _redis

LOCK_KEY = 0x736e6170


def busy():
    return _redis.exists('task_lock_file_index', 'task_lock_calibrate_time') > 0


class Command(BaseCommand):
    help = 'Opravi zacatky starych snimku podle hlavicek. Jde prerusit (Ctrl+C) a pustit znovu.'

    def add_arguments(self, parser):
        parser.add_argument('--pause', type=float, default=0.2, help='sekundy mezi davkami po 200 snimcich')

    def handle(self, *args, pause, **options):
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_try_advisory_lock(%s)', [LOCK_KEY])   # uvolni se s koncem spojeni
            if not cursor.fetchone()[0]:
                raise CommandError('Oprava uz bezi')
        try:
            progress = fix_old_snapshots(pause=pause, busy=busy, report=lambda text: print(text, flush=True))
        except KeyboardInterrupt:
            print('Preruseno, pristi spusteni bude pokracovat')
            return
        finally:
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_unlock(%s)', [LOCK_KEY])
        print(f"Hotovo: opraveno {progress['fixed']}, bez pouzitelneho souboru {progress['failed']}")
