"""The part of `manage.py worker` that reports to the Tasks page and ends tasks and processes."""
import json
import os
import signal
import time
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

from django.db import connections
from django_q.models import OrmQ, Task

from . import worker_state as state

GRACE = 20              # seconds to clean up before the process is killed
TICKS = os.sysconf('SC_CLK_TCK')
PAGE = os.sysconf('SC_PAGE_SIZE')


class Process(NamedTuple):
    pid: int
    parent: int
    key: str
    started: float      # unix seconds
    cpu: float          # seconds of processor time
    memory: int         # bytes
    command: list


def read_processes():
    with open('/proc/stat') as file:
        boot = next(int(line.split()[1]) for line in file if line.startswith('btime'))
    host = state.process_key().split(':')[0]
    found = {}
    for name in os.listdir('/proc'):
        if not name.isdigit():
            continue
        try:
            fields = state.stat_fields(name)
            with open(f'/proc/{name}/cmdline') as file:
                command = file.read().rstrip('\0').split('\0')
        except (OSError, IndexError):   # it ended meanwhile
            continue
        if fields[0] == 'Z':            # ended, only its parent has not noticed yet
            continue
        found[int(name)] = Process(
            int(name), int(fields[1]), f'{host}:{name}:{fields[19]}', boot + int(fields[19]) / TICKS,
            (int(fields[11]) + int(fields[12])) / TICKS, int(fields[21]) * PAGE, command)
    return found


def is_python(process):
    return os.path.basename(process.command[0]).startswith('python')


class Agent:
    def __init__(self, queue_pid):
        self.queue_pid = queue_pid
        self.stopping = {}      # task id or process key -> when we first asked it to end
        self.cpu = {}           # process key -> processor time at the last tick
        self.ticked = None
        self.forget_previous_worker()

    def forget_previous_worker(self):
        """A new container has another host name, so the locks of the old one are recognised by it."""
        me = state.process_key().split(':')[0]
        previous = state.client.getset(state.HOST, me)
        state.client.delete(state.RUNNING)
        if previous and previous != me:
            for key in state.client.scan_iter(state.LOCK_PREFIX + '*'):
                if (state.client.get(key) or '').startswith(previous + ':'):
                    state.client.delete(key)

    def tick(self):
        self.processes = read_processes()
        self.children = {}
        for process in self.processes.values():
            self.children.setdefault(process.parent, []).append(process.pid)
        keys = {process.key: process for process in self.processes.values()}

        running = []
        for key, text in state.client.hgetall(state.RUNNING).items():
            if key in keys:
                running.append((keys[key], json.loads(text)))
            else:
                state.client.hdel(state.RUNNING, key)
        # Started by hand, or left behind by a task that django-q ended
        ours = {os.getpid(), *self.tree(self.queue_pid)}
        manual = [p for p in self.processes.values() if p.pid not in ours and is_python(p)
                  and not any(is_python(a) and a.pid != os.getpid() for a in self.ancestors(p))
                  and not any('from multiprocessing' in part for part in p.command)]      # helpers of Python itself

        stops = state.client.hgetall(state.STOPS)
        self.stop_tasks(running, stops)
        self.stop_processes({p.key: p for p in manual}, stops)
        self.release_locks(keys)
        self.publish(running, manual, stops)

    def tree(self, pid):
        yield pid
        for child in self.children.get(pid, ()):
            yield from self.tree(child)

    def ancestors(self, process):
        while (process := self.processes.get(process.parent)):
            yield process

    def kill_tree(self, pid):
        for member in list(self.tree(pid)):
            self.send(member, signal.SIGKILL)

    @staticmethod
    def send(pid, number):
        try:
            os.kill(pid, number)
        except ProcessLookupError:
            pass

    def overdue(self, name):
        return time.monotonic() - self.stopping.setdefault(name, time.monotonic()) > GRACE

    def stop_tasks(self, running, stops):
        for process, task in running:
            request = stops.get(f"task:{task['id']}")
            if not request:
                continue
            if not self.overdue(task['id']):
                self.send(process.pid, signal.SIGUSR1)      # repeated, the first one may come too early
                continue
            self.kill_tree(process.pid)
            now = datetime.now(timezone.utc)
            for row in OrmQ.objects.all():
                if row.task_id() == task['id']:
                    row.delete()                            # or django-q would start it again
            Task.objects.get_or_create(id=task['id'], defaults={
                'name': task['name'], 'func': task['func'], 'group': task['group'], 'started': task['started'],
                'stopped': now, 'success': False, 'attempt_count': 1,
                'result': f'{state.stop_message(request)}. It did not end by itself, so its process was killed. '
                          f"Parameters: {task['parameters'] or 'none'}"})
            connections.close_all()
            state.client.hdel(state.RUNNING, process.key)
            state.client.hdel(state.STOPS, f"task:{task['id']}")
        # A request can wait for a task that is just about to start, but not for ever
        day_ago = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        for name, request in stops.items():
            if json.loads(request)['at'] < day_ago:
                state.client.hdel(state.STOPS, name)
        self.stopping = {name: since for name, since in self.stopping.items()
                         if f'task:{name}' in stops or f'process:{name}' in stops}

    def stop_processes(self, manual, stops):
        for name in stops:
            kind, _, key = name.partition(':')
            if kind != 'process':
                continue
            if key not in manual:
                state.client.hdel(state.STOPS, name)
            elif key not in self.stopping:
                self.overdue(key)
                self.send(manual[key].pid, signal.SIGINT)   # the same as Ctrl+C, once
            elif self.overdue(key):
                self.kill_tree(manual[key].pid)

    @staticmethod
    def release_locks(alive):
        """Locks of processes from this container that ended without releasing them."""
        me = state.process_key().split(':')[0]
        for key in state.client.scan_iter(state.LOCK_PREFIX + '*'):
            owner = state.client.get(key) or ''
            if owner.startswith(me + ':') and owner not in alive:
                # The owner may have started after we read the processes
                try:
                    if state.process_key(int(owner.split(':')[1])) == owner:
                        continue
                except (OSError, IndexError):
                    pass
                state.client.delete(key)

    def publish(self, running, manual, stops):
        now = time.monotonic()
        elapsed = self.ticked and now - self.ticked
        previous, self.cpu, self.ticked = self.cpu, {p.key: p.cpu for p in self.processes.values()}, now

        def usage(process):
            members = [self.processes[pid] for pid in self.tree(process.pid)]
            used = sum(max(0, p.cpu - previous.get(p.key, p.cpu)) for p in members)
            return {'processes': len(members), 'memory': sum(p.memory for p in members),
                    'cores': round(used / elapsed, 1) if elapsed else None}

        locks = []
        for key in state.client.scan_iter(state.LOCK_PREFIX + '*'):
            locks.append({'name': key.removeprefix(state.LOCK_PREFIX), 'expires': state.client.ttl(key)})
        state.client.set(state.PUBLISHED, json.dumps({
            'at': datetime.now(timezone.utc).isoformat(),
            'running': [{**task, **usage(process), 'stopping': f"task:{task['id']}" in stops} for process, task in running],
            'manual': [{'key': p.key, 'command': ' '.join(p.command)[:500], **usage(p),
                        'started': datetime.fromtimestamp(p.started, timezone.utc).isoformat(),
                        'stopping': f'process:{p.key}' in stops} for p in manual],
            'locks': sorted(locks, key=lambda lock: lock['name']),
        }), ex=15)
