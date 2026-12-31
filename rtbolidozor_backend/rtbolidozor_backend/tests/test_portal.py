import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from html import unescape
from unittest.mock import patch

import redis
from django.test import SimpleTestCase, TestCase
from django.utils.module_loading import import_string
from django_q.models import OrmQ, Task
from django_q.tasks import async_task

from rtbolidozor_backend import jobs, task_logs, tasks, worker_agent, worker_state
from rtbolidozor_backend.models import BolidozorUser, CachedStats, Event, MultiStationEvent, Observatory, Station
from rtbolidozor_backend.portal_tables import TABLES

NOW = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)


class OwnRedis:
    """Another database of the same Redis, so that a worker running next to the tests is left alone."""
    def setUp(self):
        super().setUp()
        self.redis = redis.Redis(host='redis', db=9, decode_responses=True)
        self.redis.flushdb()
        self.addCleanup(self.redis.flushdb)
        logs = tempfile.TemporaryDirectory()
        self.addCleanup(logs.cleanup)
        self.logs = logs.name
        for patcher in (patch.object(worker_state, 'client', self.redis), patch.object(task_logs, 'DIRECTORY', self.logs),
                        patch.object(tasks, '_redis', redis.Redis(host='redis', db=9))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def publish(self, running=(), manual=()):
        self.redis.set(worker_state.PUBLISHED, json.dumps({'running': list(running), 'manual': list(manual), 'locks': []}))


class Pages(OwnRedis, TestCase):
    def setUp(self):
        super().setUp()
        self.admin = BolidozorUser.objects.create_superuser('sprava', password='x')
        self.client.force_login(self.admin)


class AccessTest(Pages):
    def test_tasks_are_for_staff(self):
        pages = ['/portal/tasks/', '/portal/tasks/live/', '/portal/tasks/detail/x/', '/portal/tasks/log/x/', '/portal/data/tasks/']
        actions = ['/portal/tasks/start/file_index/', '/portal/tasks/stop/', '/portal/tasks/retry/']
        self.client.logout()
        for page in pages:
            self.assertRedirects(self.client.get(page), f'/portal/account/?next={page}')
        for page in actions:
            self.assertEqual(self.client.post(page, {'file_index-duration': 2}).status_code, 302)
        self.client.force_login(BolidozorUser.objects.create_user('kdokoli'))
        for page in pages:
            self.assertEqual(self.client.get(page).status_code, 403, page)
        for page in actions:
            self.assertEqual(self.client.post(page, {'file_index-duration': 2}).status_code, 403, page)
        self.assertFalse(OrmQ.objects.exists())

        self.client.force_login(BolidozorUser.objects.create_user('personal', is_staff=True))
        self.assertEqual(self.client.get('/portal/tasks/').status_code, 200)
        self.client.post('/portal/tasks/start/file_index/', {'file_index-duration': 2})
        self.assertTrue(OrmQ.objects.exists())

    def test_data_are_for_everybody_signed_in_but_only_to_read(self):
        observatory = Observatory.objects.create(identifier='OBS', name='', location='', latitude=49, longitude=14)
        station = Station.objects.create(identifier='AAA-R1', name='', location='', observatory=observatory)
        Event.objects.create(station=station, obs_start_time=NOW)
        pages = [f'/portal/data/{name}/' for name, table in TABLES.items() if not table.staff_only]
        self.client.logout()
        for page in pages:
            self.assertRedirects(self.client.get(page), f'/portal/account/?next={page}')
        self.client.force_login(BolidozorUser.objects.create_user('kdokoli'))
        self.assertRedirects(self.client.get('/portal/'), pages[0])
        for page in pages:
            text = self.client.get(page).content.decode()
            self.assertIn('AAA-R1', text) if page.split('/')[3] in ('meteors', 'stations') else None
            self.assertNotIn('/portal/admin/', text)
            self.assertNotIn('/portal/tasks/', text)
        self.client.force_login(BolidozorUser.objects.create_user('personal', is_staff=True))   # without permissions
        self.assertNotContains(self.client.get('/portal/data/meteors/'), '/change/')
        self.client.force_login(self.admin)
        text = self.client.get('/portal/data/meteors/').content.decode()
        self.assertIn('/change/', text)
        self.assertGreater(text.index('href="/portal/tasks/"'), text.index('>Stations</a>'))     # the last tab

    def test_old_addresses(self):
        for old, new in (('/admin', '/portal/admin/'), ('/admin/login/?next=/admin/', '/portal/admin/login/?next=/admin/'),
                         ('/admin/x/%C5%BE%3F/change/', '/portal/admin/x/%C5%BE%3F/change/'),
                         ('/admin//evil.example/', '/portal/admin//evil.example/'),
                         ('/account/', '/portal/account/'), ('/account/station/A/', '/portal/account/station/A/'),
                         ('/internal/', '/portal/tasks/'), ('/internal/data/gmn/?grade=probable', '/portal/data/gmn/?grade=probable')):
            self.assertRedirects(self.client.get(old), new, self.client.get(old).status_code, fetch_redirect_response=False)
        self.assertEqual(self.client.post('/admin/login/').status_code, 307)
        for link in ('/account/unsubscribe/x/', '/portal/account/unsubscribe/x/'):
            self.assertEqual(self.client.post(link).status_code, 404)       # served here, the token is wrong

    def test_actions_need_post(self):
        for page in ('start/file_index', 'stop', 'retry'):
            self.assertEqual(self.client.get(f'/portal/tasks/{page}/').status_code, 405)


class IndexingStateTest(Pages):
    def test_state_of_indexing_is_on_the_page(self):
        page = '/portal/tasks/live/'
        self.assertContains(self.client.get(page), 'have not been checked yet')
        now = datetime.now(timezone.utc).isoformat()
        CachedStats.objects.create(key='index_check', data={'problem': None, 'since': now, 'at': now, 'stations': {
            'AAA-R1': {'newest': now, 'silent': True, 'due': 0, 'waiting': 0}}})
        CachedStats.objects.create(key='index_history', data={'next': '2026-04-30', 'oldest': '2014-01-01', 'paused': 'paused by hand', 'months': {
            '2026-05': {'days': 31, 'files': 9, 'added': 7, 'unreadable': 2, 'seconds': 5}}, 'days': {
            f'2026-05-{d:02}': {'at': f'2026-12-31T0{9 - d}:00:00+00:00'} for d in range(1, 8)}})
        for text in ('New files get into the database', 'AAA-R1', 'sends nothing', 'paused by hand', 'Next day 2026-04-30', '2026-05', 'Matching of older data', 'Next day 2026-05-31'):
            self.assertContains(self.client.get(page), text)
        CachedStats.objects.filter(key='index_check').update(data={'problem': 'OBS-R1 3', 'since': now, 'at': now, 'stations': {}})
        self.assertContains(self.client.get(page), 'New files do not get into the database')

    def test_resume_and_pause(self):
        self.client.post('/portal/tasks/start/index_history/')
        self.assertEqual(OrmQ.objects.get().task['kwargs'], {'resume': True})
        tasks.pause_history()
        self.assertEqual(CachedStats.objects.get(key='index_history').data['paused'], 'paused by hand')
        self.assertFalse(CachedStats.objects.filter(key='match_history').exists())
        tasks.pause_matching()
        self.assertEqual(CachedStats.objects.get(key='match_history').data['paused'], 'paused by hand')


class JobsPageTest(Pages):
    def start(self, name, **parameters):
        return self.client.post(f'/portal/tasks/start/{name}/', {f'{name}-{key}': value for key, value in parameters.items()})

    def test_every_offered_task_exists_and_ends_before_the_queue_repeats_it(self):
        for name, job in jobs.JOBS.items():
            if job.startable:
                self.assertTrue(callable(getattr(jobs if name.endswith('_days') else tasks, name)), name)
                self.assertLess(job.timeout, 3600)

    def test_start_with_parameters(self):
        self.assertRedirects(self.start('make_reports', budget=60, processes=2), '/portal/tasks/')
        task = OrmQ.objects.get().task
        self.assertEqual(task['func'], 'rtbolidozor_backend.tasks.make_reports')
        self.assertEqual(task['kwargs'], {'budget': 60, 'processes': 2})
        self.assertEqual((task['timeout'], task['ack_failure'], task['group']), (2300, True, 'internal:sprava'))
        self.assertContains(self.client.get('/portal/tasks/live/'), 'budget=60, processes=2')

    def test_match_only_some_nights(self):
        for parameters in ({'since': '2026-02-01', 'nights': 3}, {'since': '2026-02-01'}, {}):
            self.assertRedirects(self.start('match_gmn', **parameters), '/portal/tasks/')
            kwargs = OrmQ.objects.get().task['kwargs']
            self.assertEqual(kwargs, parameters)
            with patch.object(tasks.gmn, 'match_recent') as match, patch.object(tasks, 'task_lock'):
                tasks.match_gmn(**kwargs)
            match.assert_called_once_with(since=date(2026, 2, 1) if parameters else None, count=parameters.get('nights'),
                                          lock=tasks.night_lock)
            OrmQ.objects.all().delete()

    def test_wrong_parameters_start_nothing(self):
        for name, parameters in (('make_reports', {'budget': 60, 'processes': 500}), ('file_index', {}),
                                 ('calibrate_days', {'first': '2026-02-03', 'last': '2026-02-01'}),
                                 ('index_days', {'first': '2026-02-03', 'last': '2999-02-01'}),
                                 ('match_gmn', {'since': '1999-01-01'}), ('match_gmn', {'nights': 3}),
                                 ('match_gmn', {'since': '2026-02-01', 'nights': 0})):
            self.assertEqual(self.start(name, **parameters).status_code, 400, name)
        for name in ('send_announcement', 'os.system'):
            self.assertEqual(self.start(name).status_code, 404)
        self.assertFalse(OrmQ.objects.exists())

    def test_the_same_task_is_not_started_twice(self):
        self.start('match_gmn')
        self.assertContains(self.start('match_gmn'), 'already running or waiting', status_code=400)
        self.publish([{'id': 'x', 'func': 'rtbolidozor_backend.tasks.calibrate_time', 'group': '7', 'parameters': '',
                       'started': NOW.isoformat(), 'processes': 1, 'memory': 1, 'cores': 1, 'stopping': False}])
        self.assertEqual(self.start('calibrate_time').status_code, 400)
        self.assertEqual(OrmQ.objects.count(), 1)

    def test_waiting_task_is_removed_even_if_a_worker_just_took_it(self):
        self.start('match_gmn')
        task_id = OrmQ.objects.get().task_id()
        self.client.post('/portal/tasks/stop/', {'kind': 'task', 'id': task_id})
        self.assertFalse(OrmQ.objects.exists())
        self.assertIn('sprava', self.redis.hget(worker_state.STOPS, f'task:{task_id}'))

    def test_only_listed_processes_can_be_stopped(self):
        self.publish(manual=[{'key': 'host:5:1', 'command': 'python x', 'started': NOW.isoformat(), 'processes': 1,
                              'memory': 1, 'cores': 0, 'stopping': False}])
        for key in ('host:1:1', 'host:5:1'):
            self.client.post('/portal/tasks/stop/', {'kind': 'process', 'id': key})
        self.assertEqual(list(self.redis.hgetall(worker_state.STOPS)), ['process:host:5:1'])

    def test_failed_task_can_be_tried_now(self):
        self.publish()
        task_id = async_task('rtbolidozor_backend.tasks.match_gmn')
        later = datetime.now(timezone.utc) + timedelta(minutes=50)
        OrmQ.objects.update(lock=later)
        Task.objects.create(id=task_id, name='x', func='x', started=NOW, stopped=NOW, success=False)
        self.assertContains(self.client.get('/portal/tasks/live/'), 'failed, will be tried again')
        self.client.post('/portal/tasks/retry/', {'id': task_id})
        self.assertLess(OrmQ.objects.get().lock, later)

    def test_says_when_the_worker_is_silent(self):
        self.assertContains(self.client.get('/portal/tasks/'), 'The worker does not report')

    def test_result_is_escaped(self):
        Task.objects.create(id='a', name='x', func='x', started=NOW, stopped=NOW, success=False, result='<script>')
        for page in ('/portal/tasks/', '/portal/tasks/detail/a/'):
            self.assertContains(self.client.get(page), '&lt;script&gt;')


class DaysTest(TestCase):
    def run_day(self, work, day='2026-02-01', last='2026-02-02'):
        with patch.object(jobs, '_regroup', work):
            try:
                return jobs.regroup_days(day, last, 'sprava')
            finally:
                self.next = [row.kwargs()['day'] for row in OrmQ.objects.all()]

    def test_goes_on_until_the_last_day(self):
        days = []
        self.run_day(lambda start, end: days.append((start, end)))
        self.assertEqual(days, [(datetime(2026, 2, 1, tzinfo=timezone.utc), datetime(2026, 2, 2, tzinfo=timezone.utc))])
        self.assertEqual(self.next, ['2026-02-02'])
        OrmQ.objects.all().delete()
        self.run_day(lambda start, end: None, day='2026-02-02')
        self.assertEqual(self.next, [])

    def test_whole_period_goes_through_the_queue(self):
        for name, work in (('index_days', '_index'), ('calibrate_days', '_calibrate'), ('regroup_days', '_regroup'),
                           ('fill_in_days', '_fill_in'), ('match_days', '_match')):
            days = []
            with patch.object(jobs, work, lambda start, end: days.append(f'{start.date()}')):
                jobs.enqueue(name, 'sprava', day='2026-02-01', last='2026-02-03')
                while row := OrmQ.objects.first():
                    task = row.task
                    self.assertEqual((OrmQ.objects.count(), task['group']), (1, 'internal:sprava'))
                    row.delete()
                    import_string(task['func'])(*task['args'], **task['kwargs'])
            self.assertEqual(days, ['2026-02-01', '2026-02-02', '2026-02-03'], name)

    def test_night_that_failed_is_matched_again(self):
        nights = []

        def fail(start, end):
            nights.append(f'{start.date()}')
            raise ValueError
        with patch.object(jobs, '_match', fail):
            jobs.enqueue('match_days', 'sprava', day='2026-02-01', last='2026-02-02')
            while row := OrmQ.objects.first():
                task = row.task
                row.delete()
                with self.assertRaises(ValueError):
                    jobs.match_days(**task['kwargs'])
        self.assertEqual(nights, ['2026-02-01'] * 3 + ['2026-02-02'] * 3)

    def test_busy_day_is_repeated(self):
        self.run_day(lambda start, end: 'skipped: calibrate_time is running')
        self.assertEqual(self.next, ['2026-02-01'])

    def test_old_months_are_calibrated_side_by_side(self):
        today = datetime.now(timezone.utc)
        for start, lock in ((datetime(2026, 6, 5, tzinfo=timezone.utc), 'calibrate_2026-06'),
                            (today - timedelta(days=2), 'calibrate_time')):
            with patch.object(tasks, 'check_time_calibration') as check:
                jobs._calibrate(start, start + timedelta(days=1))
            check.assert_called_once_with(start, lock=lock)

    def test_failed_day_does_not_end_the_rest_but_a_stopped_one_does(self):
        def fail(start, end):
            raise ValueError
        with self.assertRaises(ValueError):
            self.run_day(fail)
        self.assertEqual(self.next, ['2026-02-02'])
        OrmQ.objects.all().delete()

        def stopped(start, end):
            raise worker_state.TaskStopped
        with self.assertRaises(worker_state.TaskStopped):
            self.run_day(stopped)
        self.assertEqual(self.next, [])


class WeeklyTest(OwnRedis, TestCase):
    def test_queues_a_month_day_by_day_only_once(self):
        self.assertIn('in the queue', tasks.weekly_reindex_and_backfill())
        self.assertIn('skipped', tasks.weekly_reindex_and_backfill())
        task = OrmQ.objects.get().task
        first, last = (datetime.fromisoformat(task['kwargs'][name]) for name in ('day', 'last'))
        self.assertEqual((last - first).days, 29)
        self.assertEqual((task['func'], task['timeout']), ('rtbolidozor_backend.jobs.index_days', 3500))

        with patch.object(tasks, '_file_index', return_value='indexed') as index, \
                patch.object(tasks, 'backfill_params', return_value='filled') as fill:
            self.assertEqual(jobs.index_days(**task['kwargs']), 'indexed; filled')
        start = first.replace(tzinfo=timezone.utc)
        index.assert_called_once_with(date_from=start, date_to=start)
        fill.assert_called_once_with(date_from=start, date_to=start + timedelta(days=1))
        self.assertIn(f'{(first + timedelta(days=1)).date()}', [row.kwargs()['day'] for row in OrmQ.objects.all()])


class StopInTaskTest(OwnRedis, SimpleTestCase):
    def test_stops_a_task_that_swallows_exceptions_and_releases_its_lock(self):
        def work():
            with tasks.task_lock('zkouska') as acquired:
                self.assertTrue(acquired)
                self.assertEqual(self.redis.get('task_lock_zkouska'), worker_state.process_key())
                for _ in range(3):
                    try:
                        os.kill(os.getpid(), signal.SIGUSR1)
                        time.sleep(.01)
                    except Exception:
                        pass
        self.addCleanup(signal.signal, signal.SIGUSR1, signal.getsignal(signal.SIGUSR1))
        task = {'id': 'abc', 'name': 'x', 'func': 'x.work', 'args': (), 'kwargs': {'a': 1}}
        worker_state.request_stop('task', 'abc', 'sprava')
        worker_state.task_started(None, work, task)
        self.assertEqual(json.loads(self.redis.hget(worker_state.RUNNING, worker_state.process_key()))['parameters'], 'a=1')
        os.kill(os.getpid(), signal.SIGUSR1)        # outside the function it must do nothing
        time.sleep(.01)
        with self.assertRaisesRegex(worker_state.TaskStopped, 'by sprava'):
            work()
        self.assertFalse(self.redis.exists('task_lock_zkouska'))
        worker_state.task_ended(None, task)
        self.assertFalse(self.redis.exists(worker_state.RUNNING, worker_state.STOPS))

    def test_lock_of_somebody_else_stays(self):
        with tasks.task_lock('zkouska'):
            self.redis.set('task_lock_zkouska', 'other')
        self.assertEqual(self.redis.get('task_lock_zkouska'), 'other')


class LogTest(Pages):
    def write(self, name, text, age=0):
        path = os.path.join(self.logs, f'{name}.log')
        with open(path, 'w') as file:
            file.write(text)
        os.utime(path, (time.time() - age,) * 2)
        return path

    def test_keeps_everything_that_the_task_and_its_programs_print(self):
        code = ("import subprocess, sys\nfrom rtbolidozor_backend import task_logs\n"
                "print('before')\ntask_logs.begin('abc', 'work(a=1)')\nprint('from the task')\n"
                "subprocess.run(['sh', '-c', 'echo from a program; echo an error >&2'])\n"
                "task_logs.end('done')\nprint('after')\ntask_logs.begin('abc', 'again')\n")
        shell = subprocess.run([sys.executable, 'manage.py', 'shell', '-v', '0', '-c', code], capture_output=True, text=True, timeout=60,
                               env={**os.environ, 'TASK_LOGS_DIR': self.logs}, cwd=os.path.dirname(os.path.dirname(tasks.__file__)))
        # The shell uses the real database, not the one of the tests; when it is empty, a message about it comes first
        self.assertRegex(shell.stdout, r'(^|\n)before\nafter\n$', shell.stderr)
        lines = [re.sub(r'^--- .* UTC: ', '--- ', line) for line in task_logs.read('abc').splitlines()]
        self.assertEqual(lines, ['--- work(a=1)', 'from the task', 'from a program', 'an error', '--- done', '--- again'])

    def test_task_works_without_the_directory(self):
        task = {'id': 'abc', 'name': 'x', 'func': 'x.work', 'args': (), 'kwargs': {}}
        with patch.object(task_logs, 'DIRECTORY', '/proc/nothing'):
            worker_state.task_started(None, None, task)
            worker_state.task_ended(None, task)
        self.assertIsNone(task_logs.read('abc'))

    def test_log_of_running_and_finished_task(self):
        self.write('abc', 'x' * task_logs.SHOWN + '\n<b>last</b>\n')
        self.publish([{'id': 'abc', 'func': 'rtbolidozor_backend.tasks.match_gmn', 'group': 'internal:jana', 'parameters': 'nights=3',
                       'started': NOW.isoformat(), 'processes': 1, 'memory': 1, 'cores': 1, 'stopping': False}])
        self.assertContains(self.client.get('/portal/tasks/live/'), 'href="/portal/tasks/detail/abc/"')
        page = self.client.get('/portal/tasks/detail/abc/')
        self.assertContains(page, '&lt;b&gt;last&lt;/b&gt;')
        self.assertContains(page, 'nights=3')
        self.assertContains(page, '/portal/tasks/stop/')
        end, whole = self.client.get('/portal/tasks/log/abc/?end'), self.client.get('/portal/tasks/log/abc/')
        self.assertEqual((end.content, end['X-Task-Ended']), (b'<b>last</b>\n', 'no'))
        self.assertEqual(len(whole.content), task_logs.SHOWN + 13)
        self.assertTrue(whole['Content-Type'].startswith('text/plain'))

        self.publish()
        self.assertContains(self.client.get('/portal/tasks/detail/abc/'), 'the result is not saved')
        Task.objects.create(id='abc', name='x', func='x', started=NOW, stopped=NOW, success=True, result='3 nights')
        self.assertEqual(self.client.get('/portal/tasks/log/abc/')['X-Task-Ended'], 'yes')
        self.assertContains(self.client.get('/portal/tasks/detail/abc/'), '3 nights')
        os.remove(os.path.join(self.logs, 'abc.log'))
        self.assertContains(self.client.get('/portal/tasks/detail/abc/'), 'This task has no log')

    def test_only_logs_can_be_read(self):
        for name in ('nothing', '..', 'a.b', '%2e%2e%2fsecret', 'x' * 65):
            for page in ('log', 'detail'):
                self.assertEqual(self.client.get(f'/portal/tasks/{page}/{name}/').status_code, 404, name)

    def test_keeper_copies_shortens_and_cleans(self):
        self.write('old', 'before the start\n')
        output = io.BytesIO()
        keeper = task_logs.Keeper(output)
        keeper.cleaned = time.monotonic()
        keeper.tick()
        self.assertEqual(output.getvalue(), b'')
        with open(self.write('new', ''), 'a') as file:
            file.write('one\n')
            file.flush()
            keeper.tick()
            keeper.tick()
            self.assertEqual(output.getvalue(), b'one\n')
            with patch.object(task_logs, 'MAX_SIZE', 100), patch.object(task_logs, 'KEPT_SIZE', 25):
                file.write('0123456789\n' * 10)
                file.flush()
                keeper.tick()
            self.assertEqual(task_logs.read('new'), '--- The beginning is not kept.\n' + '0123456789\n' * 2)
            file.write('two\n')
            file.flush()
            keeper.tick()
        self.assertTrue(task_logs.read('new').endswith('9\ntwo\n'))
        self.assertTrue(output.getvalue().endswith(b'9\ntwo\n'))

    def test_old_logs_are_deleted(self):
        day = 86400
        for name, age in (('forgotten', day), ('running', 60), ('known', day), ('ancient', 31 * day)):
            self.write(name, 'x', age)
        for name in ('known', 'ancient'):
            Task.objects.create(id=name, name='x', func='x', started=NOW, stopped=NOW, success=False)
        task_logs.Keeper(io.BytesIO()).clean()
        self.assertEqual(sorted(os.listdir(self.logs)), ['known.log', 'running.log'])


class AgentTest(OwnRedis, TestCase):
    def child(self):
        # Ends only when it is killed, and so must its own child
        code = ("import signal, subprocess, sys, time\n"
                "signal.signal(signal.SIGUSR1, signal.SIG_IGN); signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
                "print(subprocess.Popen(['sleep', '60']).pid, flush=True); time.sleep(60)")
        process = subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process, int(process.stdout.readline())

    def assertEnded(self, process, grandchild):
        self.assertEqual(process.wait(5), -signal.SIGKILL)
        for _ in range(100):
            try:
                if worker_state.stat_fields(grandchild)[0] == 'Z':
                    return
            except FileNotFoundError:
                return
            time.sleep(.02)
        self.fail('The child of the process still runs')

    def test_task_that_does_not_end_is_killed(self):
        process, grandchild = self.child()
        task_id = async_task('rtbolidozor_backend.tasks.match_gmn')
        self.redis.hset(worker_state.RUNNING, worker_state.process_key(process.pid), 'null')
        agent = worker_agent.Agent(process.pid)         # forgets what the previous worker was doing
        self.assertFalse(self.redis.exists(worker_state.RUNNING))
        self.redis.hset(worker_state.RUNNING, mapping={worker_state.process_key(process.pid): json.dumps({
            'id': task_id, 'name': 'x', 'func': 'f', 'group': None, 'parameters': '', 'started': NOW.isoformat()}),
            'host:1:1': '{}'})
        self.redis.set('task_lock_match_gmn', worker_state.process_key(process.pid))
        agent.tick()
        [running] = worker_state.published()['running']
        self.assertEqual((running['id'], running['processes'], running['stopping']), (task_id, 2, False))

        worker_state.request_stop('task', task_id, 'sprava')
        with patch.object(worker_agent.connections, 'close_all'):       # the test needs its transaction
            agent.tick()
            self.assertIsNone(process.poll())
            with patch.object(worker_agent, 'GRACE', 0):
                agent.tick()
        self.assertEnded(process, grandchild)
        agent.tick()
        self.assertEqual(worker_state.published()['running'], [])
        self.assertFalse(self.redis.exists('task_lock_match_gmn', worker_state.STOPS))
        self.assertFalse(OrmQ.objects.exists())
        self.assertIn('by sprava', Task.objects.get(pk=task_id, success=False).result)

    def test_process_started_by_hand(self):
        process, grandchild = self.child()
        agent = worker_agent.Agent(-1)
        agent.tick()
        key = worker_state.process_key(process.pid)
        self.assertIn(key, [row['key'] for row in worker_state.published()['manual']])
        worker_state.request_stop('process', key, 'sprava')
        agent.tick()
        self.assertIsNone(process.poll())
        with patch.object(worker_agent, 'GRACE', 0):
            agent.tick()
        self.assertEnded(process, grandchild)
        agent.tick()
        self.assertFalse(self.redis.exists(worker_state.STOPS))

    def test_locks_of_the_previous_container(self):
        self.redis.set(worker_state.HOST, 'old')
        self.redis.mset({'task_lock_a': 'old:5:1', 'task_lock_b': 'web:5:1', 'task_lock_c': '1'})
        worker_agent.Agent(-1).tick()
        self.assertEqual(sorted(self.redis.keys('task_lock_*')), ['task_lock_b', 'task_lock_c'])


class TablesTest(Pages):
    def setUp(self):
        super().setUp()
        observatory = Observatory.objects.create(identifier='OBS', name='', location='', latitude=49, longitude=14)
        for name in ('AAA-R1', 'BBB-R1'):
            Station.objects.create(identifier=name, name=name, location='', observatory=observatory, last_active=NOW)
        # Many events have the same time, also across the borders of pages
        Event.objects.bulk_create([Event(station_id=('AAA-R1', 'BBB-R1')[i % 2], obs_start_time=NOW - timedelta(hours=i // 30))
                                   for i in range(120)])

    def rows(self, address):
        page = self.client.get(address)
        self.assertEqual(page.status_code, 200)
        text = page.content.decode()
        links = {label: '/portal/data/meteors/' + unescape(link)
                 for link, label in re.findall(r'<a href="(\?[^"]*)"[^>]*>(\w+)</a>', text)}
        return [int(pk) for pk in re.findall(r'/event/(\d+)/change/', text)], links

    def test_pages_show_every_row_once_in_both_directions(self):
        expected = list(Event.objects.order_by('-obs_start_time', '-pk').values_list('pk', flat=True))
        first, links = self.rows('/portal/data/meteors/')
        self.assertNotIn('Newer', links)
        second, links = self.rows(links['Older'])
        third, last_links = self.rows(links['Older'])
        self.assertEqual(first + second + third, expected)
        self.assertNotIn('Older', last_links)
        self.assertEqual(self.rows(last_links['Newer'])[0], second)
        self.assertEqual(self.rows(links['Newer'])[0], first)
        self.assertEqual(self.rows(links['Oldest'])[0], expected[-50:])

    def test_filters_stay_on_the_next_page(self):
        _, links = self.rows('/portal/data/meteors/?station=AAA-R1&from=2026-12-20&to=2026-12-20')
        found, _ = self.rows(links['Older'])
        self.assertEqual(set(Event.objects.filter(pk__in=found).values_list('station', flat=True)), {'AAA-R1'})
        self.assertEqual(len(found), 10)
        self.assertEqual(self.rows('/portal/data/meteors/?to=2026-12-19')[0], [])

    def test_nonsense_in_the_address(self):
        for query in ('before=x', 'before=[1]', 'after=["x","y"]', 'before=["2026-12-20","x"]'):
            self.assertEqual(len(self.rows(f'/portal/data/meteors/?{query}')[0]), 50, query)
        self.assertEqual(self.rows('/portal/data/meteors/?station=XXX')[0], [])
        self.assertEqual(self.client.get('/portal/data/users/').status_code, 404)

    def test_every_table_opens(self):
        multibolid = MultiStationEvent.objects.create(timestamp=NOW)
        multibolid.events.set(Event.objects.all()[:3])
        for name in ('multibolids', 'meteors', 'gmn', 'snapshots', 'files', 'stations', 'tasks'):
            self.assertEqual(self.client.get(f'/portal/data/{name}/').status_code, 200, name)
        self.assertContains(self.client.get('/portal/data/multibolids/?station=AAA-R1'), f'/multibolid/{multibolid.pk}')
        self.assertContains(self.client.get('/portal/data/files/?starts=20261220'), 'No rows')
