"""What the worker container is doing, kept in Redis, because the web runs in another container.

Every task announces itself here when it starts. `manage.py worker` checks that the processes really exist, publishes
them for the Tasks page and ends the ones that somebody asked to end.
"""
import json
import os
import signal
import socket
from datetime import datetime, timezone

import redis
from django_q.exceptions import TimeoutException
from django_q.utils import get_func_repr

from . import task_logs

client = redis.Redis(host='redis', port=6379, db=0, decode_responses=True, socket_timeout=3, socket_connect_timeout=3)

RUNNING = 'bolidozor:running'       # hash: process -> the task it works on
STOPS = 'bolidozor:stops'           # hash: 'task:<id>' or 'process:<key>' -> who asked and when
PUBLISHED = 'bolidozor:worker'      # what the web shows; expires when the worker stops reporting
HOST = 'bolidozor:worker_host'
LOCK_PREFIX = 'task_lock_'

_current = None                     # the task of this process


class TaskStopped(TimeoutException):
    """Ends a task from outside. Not an Exception, so that no `except Exception` in the task swallows it.

    django-q saves the task as failed and replaces the worker process, the same as after a timeout.
    """


def stat_fields(pid):
    """Fields of /proc/<pid>/stat from the third one on; the second, the name, may contain spaces."""
    with open(f'/proc/{pid}/stat') as file:
        return file.read().rpartition(')')[2].split()


def process_key(pid=None):
    """Names one process for good: the numbers alone are used again, after a restart of the container very soon."""
    pid = pid or os.getpid()
    return f'{socket.gethostname()}:{pid}:{stat_fields(pid)[19]}'


def describe(args, kwargs):
    """Parameters of a task for the page; who started it has a column of its own."""
    text = ', '.join([*map(str, args or ()), *(f'{key}={value}' for key, value in (kwargs or {}).items() if key != 'by')])
    return text if len(text) <= 300 else text[:300] + '…'


STOPPED = 'Stopped on the Tasks page'


def request_stop(kind, identifier, username):
    client.hset(STOPS, f'{kind}:{identifier}', json.dumps({'by': username, 'at': datetime.now(timezone.utc).isoformat()}))


def stop_message(request):
    return f"{STOPPED} by {json.loads(request)['by']}"


def published():
    """State of the worker, or None when it does not report."""
    try:
        text = client.get(PUBLISHED)
    except redis.RedisError:
        return None
    return json.loads(text) if text else None


# --- in the process of a task ------------------------------------------------------------

def _stop(signum, frame):
    # Only inside the function of the task. In the code of django-q around it the exception would lose the result.
    if _current is None or _current['stopping']:
        return
    while frame and frame.f_code is not _current['code']:
        frame = frame.f_back
    if frame is None:
        return
    _current['stopping'] = True         # a second one would interrupt the cleaning up
    try:
        message = stop_message(client.hget(STOPS, f"task:{_current['id']}"))
    except Exception:
        message = STOPPED
    raise TaskStopped(message)


def task_started(sender, func, task, **kwargs):
    global _current
    if task.get('sync'):
        return
    try:
        signal.signal(signal.SIGUSR1, _stop)
        _current = {'id': task['id'], 'code': getattr(func, '__code__', None), 'stopping': False}
        client.hset(RUNNING, process_key(), json.dumps({
            'id': task['id'], 'name': task['name'], 'func': get_func_repr(task['func']), 'group': task.get('group'),
            'parameters': describe(task['args'], task['kwargs']), 'started': datetime.now(timezone.utc).isoformat()}))
    except Exception as e:              # the task matters more than its row on the page
        print(f'worker_state: {e}', flush=True)
    try:
        task_logs.begin(task['id'], f"{get_func_repr(task['func'])}({describe(task['args'], task['kwargs'])})")
    except Exception as e:
        print(f'task_logs: {e}', flush=True)


def task_ended(sender, task, **kwargs):
    global _current
    if task.get('sync'):
        return
    _current = None
    try:
        message = str(task.get('result')).partition(' : Traceback')[0]
        task_logs.end('done' if task.get('success') else f'failed: {message}')
    except Exception as e:
        print(f'task_logs: {e}', flush=True)
    try:
        client.hdel(RUNNING, process_key())
        client.hdel(STOPS, f"task:{task['id']}")
    except Exception as e:
        print(f'worker_state: {e}', flush=True)
