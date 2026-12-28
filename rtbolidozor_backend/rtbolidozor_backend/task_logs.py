"""What each task printed, in one file per task in /data, which the worker shares with the web.

While a task runs, the standard output and error of its process lead to the file, so the programs it starts are there
too. The Agent copies the files to the log of the container, and keeps their size and age within limits.
"""
import os
import re
import sys
import time
from datetime import datetime, timezone

from django.db import connections
from django_q.models import OrmQ, Task

DIRECTORY = os.environ.get('TASK_LOGS_DIR', '/data/task_logs')
MAX_SIZE = 2_000_000        # bytes; a longer log loses its beginning
KEPT_SIZE = 1_000_000       # what is left of it then
MAX_AGE = 30 * 86400        # seconds
WITHOUT_TASK = 2 * 3600     # the queue forgets old successful tasks; no task runs this long without being in it
CLEAN_EVERY = 600
SHOWN = 200_000             # bytes on the page

_original = None            # the real output of this process while a task has its own


def path(task_id):
    return os.path.join(DIRECTORY, f'{task_id}.log') if re.fullmatch(r'[\w-]{1,64}', str(task_id)) else None


def read(task_id, last=None):
    """Text of the log, or of its last bytes; None when there is no log."""
    try:
        with open(path(task_id) or '', 'rb') as file:
            size = os.fstat(file.fileno()).st_size
            if last and size > last:
                file.seek(size - last)
                file.readline()         # probably only a part of a line
            return file.read().decode(errors='replace')
    except OSError:
        return None


# --- in the process of a task ------------------------------------------------------------

def _say(text):
    print(f'--- {datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} UTC: {text}', flush=True)


def _flush():
    sys.stdout.flush()
    sys.stderr.flush()


def begin(task_id, title):
    global _original
    os.makedirs(DIRECTORY, exist_ok=True)
    log = os.open(path(task_id), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o640)
    _flush()
    _original = os.dup(1), os.dup(2)
    os.dup2(log, 1)
    os.dup2(log, 2)
    os.close(log)
    _say(title)


def end(result):
    global _original
    if not _original:
        return
    try:
        _say(result)
        _flush()
    finally:
        for number, original in enumerate(_original, 1):
            os.dup2(original, number)
            os.close(original)
        _original = None


# --- in the main process of the worker ---------------------------------------------------

class Keeper:
    def __init__(self, output=None):
        self.output = output or sys.stdout.buffer
        self.copied = {entry.path: entry.stat().st_size for entry in self.files()}
        self.cleaned = None

    @staticmethod
    def files():
        try:
            return [entry for entry in os.scandir(DIRECTORY) if entry.name.endswith('.log')]
        except FileNotFoundError:
            return []

    def tick(self):
        sizes = {}
        for entry in self.files():
            size = entry.stat().st_size
            start = self.copied.get(entry.path, 0)
            if size > start:
                with open(entry.path, 'rb') as file:
                    file.seek(max(start, size - MAX_SIZE))
                    text = file.read(size - file.tell())
                self.output.write(text if text.endswith(b'\n') else text + b'\n')
                self.output.flush()
            sizes[entry.path] = self.shorten(entry.path) if size > MAX_SIZE else size
        self.copied = sizes
        if self.cleaned is None or time.monotonic() - self.cleaned > CLEAN_EVERY:
            self.cleaned = time.monotonic()
            try:
                self.clean()
            finally:
                connections.close_all()     # the next time is far away, and the database may restart until then

    @staticmethod
    def shorten(name):
        """In place, because the task has the file open; it always writes at the end."""
        with open(name, 'r+b') as file:
            file.seek(-KEPT_SIZE, os.SEEK_END)
            file.readline()
            rest = b'--- The beginning is not kept.\n' + file.read()
            file.truncate(0)
        with open(name, 'ab') as file:
            file.write(rest)
        return len(rest)

    def clean(self):
        now = time.time()
        old = {entry.name.removesuffix('.log'): (entry.path, now - entry.stat().st_mtime) for entry in self.files()
               if now - entry.stat().st_mtime > WITHOUT_TASK}
        known = set(Task.objects.filter(pk__in=old).values_list('pk', flat=True)) | {row.task_id() for row in OrmQ.objects.all()}
        for task_id, (name, age) in old.items():
            if age > MAX_AGE or task_id not in known:
                os.remove(name)
