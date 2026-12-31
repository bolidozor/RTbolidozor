"""/portal/: tables of the data for everybody who is signed in, and tasks of the server for administrators."""
import functools
from datetime import datetime, timedelta, timezone

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import OperationalError, connection, transaction
from django.db.models import Prefetch
from django.http import Http404, HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.dateparse import parse_datetime
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST
from django_q.conf import Conf
from django_q.models import OrmQ, Schedule, Task

from . import index_history, jobs, rating, reports, task_logs, worker_state
from .models import Event, MultibolidVote, MultiStationEvent
from .portal_tables import TABLES


def staff_only(view):
    """Anybody can make an account with GitHub, so being signed in is not enough for the tasks."""
    @never_cache
    @login_required
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        if request.user.is_staff:
            return view(request, *args, **kwargs)
        return render(request, 'portal/staff_only.html', status=403)
    return wrapper


def _origin(group):
    group = str(group or '')
    if group.startswith(jobs.GROUP):
        return group.removeprefix(jobs.GROUP)
    return 'schedule' if group.isdigit() else ''


def _queue(state, now):
    """Rows of the queue that are not running, with what they wait for."""
    running = {task['id'] for task in state['running']} if state else set()
    rows = [row for row in OrmQ.objects.order_by('lock', 'pk') if row.task_id() not in running]
    failed = set(Task.objects.filter(pk__in=[row.task_id() for row in rows], success=False).values_list('pk', flat=True))
    free_workers = state and len(running) < Conf.WORKERS
    waiting = []
    for row in rows:
        # The queue hands a task over to the workers at once and only moves its lock into the future
        taken = row.lock and row.lock > now
        if row.task_id() in failed:
            waits, again = 'failed, will be tried again', row.lock
        elif taken and free_workers and now - (row.lock - timedelta(seconds=Conf.RETRY)) > timedelta(seconds=30):
            waits, again = 'interrupted, will start again', row.lock
        else:
            waits, again = 'waits for a free worker', None
        waiting.append({
            'id': row.task_id(), 'title': jobs.title(row.func() or '?'), 'origin': _origin(row.group()),
            'parameters': worker_state.describe(row.args(), row.kwargs()), 'queued': row.task.get('started'),
            'waits': waits, 'again': again})
    return waiting


def _live_context():
    now = datetime.now(timezone.utc)
    state = worker_state.published()
    running = []
    for task in (state or {}).get('running', []):
        running.append({**task, 'title': jobs.title(task['func']), 'origin': _origin(task['group']),
                        'started': task['started'],
                        'lasts': _duration(parse_datetime(task['started']), now)})
    manual = [{**process, 'lasts': _duration(parse_datetime(process['started']), now)} for process in (state or {}).get('manual', [])]
    schedules = []
    for schedule in Schedule.objects.exclude(repeats=0).order_by('next_run'):
        every = f'{schedule.minutes} min' if schedule.schedule_type == Schedule.MINUTES else schedule.get_schedule_type_display()
        schedules.append({'title': jobs.title(schedule.func), 'every': every, 'next': schedule.next_run})
    recent = [{'id': task.pk, 'title': jobs.title(task.func), 'stopped': task.stopped, 'success': task.success,
               'origin': _origin(task.group), 'parameters': worker_state.describe(task.args, task.kwargs),
               'result': _short(task.result), 'stopped_by_hand': str(task.result).startswith('Stopped ')} for task in Task.objects.order_by('-stopped')[:15]]
    return {'now': now, 'state': state, 'workers': Conf.WORKERS, 'waiting': _queue(state, now), 'schedules': schedules,
            'running': sorted(running, key=lambda task: task['started']), 'manual': manual, 'recent': recent,
            'locks': (state or {}).get('locks', []),
            'index_check': index_history.check_summary(), 'histories': [
                ('Indexing of older data', 'Index older data', index_history.INDEX.summary()),
                ('Matching of older data with GMN', 'Match older data', index_history.MATCH.summary())]}


def _duration(since, now):
    seconds = max(0, int((now - since).total_seconds()))
    if seconds < 60:
        return f'{seconds} s'
    minutes = seconds // 60
    return f'{minutes} min' if minutes < 60 else f'{minutes // 60} h {minutes % 60} min'


def _short(result):
    # django-q adds the traceback to the message of an error
    lines = str(result if result is not None else '').partition(' : Traceback')[0].strip().splitlines()
    return (lines[0] if len(lines[0]) <= 160 else lines[0][:160] + '…') if lines else ''


def _jobs_page(request, name=None, form=None, status=200):
    startable = [{'job': job, 'form': form if key == name else job.form(prefix=key), 'open': key == name}
                 for key, job in jobs.JOBS.items() if job.startable]
    return render(request, 'portal/jobs.html', {**_live_context(), 'jobs': startable, 'tables': TABLES}, status=status)


@staff_only
def jobs_page(request):
    return _jobs_page(request)


@staff_only
def live(request):
    return render(request, 'portal/live.html', _live_context())


@staff_only
@require_POST
def start(request, name):
    job = jobs.JOBS.get(name)
    if not job or not job.startable:
        raise Http404
    form = job.form(request.POST, prefix=name)
    if form.is_valid() and jobs.is_active(name):
        form.add_error(None, 'This task is already running or waiting. Stop it first, or wait until it ends.')
    if not form.is_valid():
        return _jobs_page(request, name, form, status=400)
    jobs.enqueue(name, request.user.username, **form.parameters(request.user.username))
    messages.success(request, f'{job.title}: in the queue.')
    return redirect('tasks')


@staff_only
@require_POST
def stop(request):
    kind, identifier = request.POST.get('kind'), request.POST.get('id', '')
    state = worker_state.published() or {'running': [], 'manual': []}
    if kind == 'process' and any(process['key'] == identifier for process in state['manual']):
        worker_state.request_stop('process', identifier, request.user.username)
        messages.success(request, 'The process was asked to end. If it does not within 20 seconds, it will be killed.')
        return redirect('tasks')
    if kind == 'task':
        rows = [row for row in OrmQ.objects.all() if row.task_id() == identifier]
        is_running = any(task['id'] == identifier for task in state['running'])
        if rows or is_running:
            # The request is needed for a waiting task too: a worker may already have it in hand
            worker_state.request_stop('task', identifier, request.user.username)
            for row in rows:
                row.delete()        # or django-q would start it again in an hour
            messages.success(request, 'The task was asked to end. If it does not within 20 seconds, it will be killed.'
                             if is_running else 'The task was removed from the queue.')
            return redirect('tasks')
    messages.warning(request, 'It has already ended.')
    return redirect('tasks')


@staff_only
@require_POST
def retry(request):
    """Starts now a task that waits for its next attempt."""
    waiting = {row['id'] for row in _queue(worker_state.published(), datetime.now(timezone.utc)) if row['again']}
    now = datetime.now(timezone.utc)
    for row in OrmQ.objects.all():
        if row.task_id() == request.POST.get('id') and row.task_id() in waiting:
            OrmQ.objects.filter(pk=row.pk, lock=row.lock).update(lock=now)
            messages.success(request, 'The task will start now.')
            break
    else:
        messages.warning(request, 'It is not waiting any more.')
    return redirect('tasks')


def _find_task(pk):
    """(row of a finished task, running task) with this id; a task that is tried again can be both."""
    running = next((task for task in (worker_state.published() or {'running': []})['running'] if task['id'] == pk), None)
    return Task.objects.filter(pk=pk).first(), running


@staff_only
def task(request, pk):
    row, running = _find_task(pk)
    log = task_logs.read(pk, task_logs.SHOWN)
    if not row and not running and log is None:
        raise Http404
    context = {'pk': pk, 'tables': TABLES, 'log': log, 'is_live': bool(running) or not row}
    if running:
        context |= {'title': jobs.title(running['func']), 'origin': _origin(running['group']), 'running': running,
                    'parameters': running['parameters'], 'started': parse_datetime(running['started'])}
    elif row:
        context |= {'title': jobs.title(row.func), 'origin': _origin(row.group), 'task': row,
                    'parameters': worker_state.describe(row.args, row.kwargs)}
    return render(request, 'portal/task.html', context)


@staff_only
def task_log(request, pk):
    """The whole log as text, or its end for the page, which asks again while the task runs."""
    log = task_logs.read(pk, task_logs.SHOWN if 'end' in request.GET else None)
    row, running = _find_task(pk)
    if log is None and not row and not running:
        raise Http404
    response = HttpResponse(log or '', content_type='text/plain; charset=utf-8')
    response['X-Task-Ended'] = 'yes' if row and not running else 'no'
    return response


@never_cache
@login_required
def multibolid(request, pk):
    """Where people give stars to a multibolid. They can change them or take them back."""
    row = get_object_or_404(MultiStationEvent.objects.defer('metadata').prefetch_related(
        Prefetch('events', Event.objects.select_related('station', 'met_file').defer(
            'metadata', 'station__metadata').order_by('station_id', 'pk')), *rating.PREFETCH), pk=pk)
    if row.replaced_by_id:
        return redirect('multibolid', row.replaced_by_id)
    if request.method == 'POST' and row.status != 'cancelled':
        stars = request.POST.get('stars', '')
        if stars == 'none':
            MultibolidVote.objects.filter(multibolid=row, user=request.user).delete()
            messages.success(request, 'Your vote was removed.')
        elif stars in map(str, range(rating.MAX_STARS + 1)):
            MultibolidVote.objects.update_or_create(multibolid=row, user=request.user, defaults={'stars': int(stars)})
            messages.success(request, f'Your vote was saved: {stars} of {rating.MAX_STARS} stars.')
        else:
            messages.warning(request, 'Choose from 0 to 5 stars.')
        return redirect('multibolid', row.pk)
    mine = next((vote.stars for vote in row.votes.all() if vote.user_id == request.user.pk), None)
    return render(request, 'portal/multibolid.html', {
        'multibolid': row, 'rating': rating.rating(row), 'mine': mine, 'choices': range(rating.MAX_STARS + 1),
        'heads': reports.head_stations(row), 'tables': TABLES, 'name': 'multibolids'})


def _report_task(name):
    """The last task that made this report by hand: what the page of the multibolid says about it."""
    row = next((row for row in OrmQ.objects.all() if row.name() == name), None)
    if row:
        running = (worker_state.published() or {'running': []})['running']
        is_running = any(task['id'] == row.task_id() for task in running)
        return {'state': 'running' if is_running else 'waiting', 'log': reverse('task', args=[row.task_id()])}
    task = Task.objects.filter(name=name).order_by('-stopped').first()
    if not task:
        return {'state': None}
    return {'state': 'done' if task.success else 'failed', 'log': reverse('task', args=[task.pk]),
            'ended': task.stopped.isoformat(), 'message': None if task.success else _short(task.result)}


@never_cache
@require_http_methods(['GET', 'POST'])
def multibolid_report(request, pk):
    """For the button on the page of a multibolid, which is not drawn by Django; so everybody gets an answer."""
    if not request.user.is_staff:
        return JsonResponse({'allowed': False}, status=403 if request.method == 'POST' else 200)
    row = get_object_or_404(MultiStationEvent.objects.only('pk', 'status'), pk=pk)
    name = f'report {row.pk}'
    task = _report_task(name)
    status = 200
    if request.method == 'POST' and task['state'] not in ('waiting', 'running'):
        if row.status == 'precise':
            jobs.enqueue('remake_report', request.user.username, task_name=name, multibolid=str(row.pk))
            task = _report_task(name)
        else:
            status = 409
    return JsonResponse({'allowed': True, 'possible': row.status == 'precise', 'token': get_token(request), **task}, status=status)


@never_cache
@login_required
def table(request, name):
    source = TABLES.get(name)
    if not source:
        raise Http404
    if source.staff_only and not request.user.is_staff:
        return render(request, 'portal/staff_only.html', status=403)
    context = {'table': source, 'name': name, 'tables': TABLES}
    try:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL statement_timeout = '10s'")
            context |= source.page(request.GET, request.user)
    except OperationalError as e:
        if getattr(e.__cause__, 'sqlstate', '') != '57014':      # query_canceled
            raise
        context |= {'form': source.form(request.GET), 'too_slow': True}
    return render(request, 'portal/table.html', context, status=503 if context.get('too_slow') else 200)
