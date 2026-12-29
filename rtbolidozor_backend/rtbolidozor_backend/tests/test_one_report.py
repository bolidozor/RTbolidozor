import os
from unittest.mock import patch

from django.test import TestCase
from django_q.models import OrmQ, Task

from rtbolidozor_backend import head_counts, portal, reports, tasks
from rtbolidozor_backend.models import BolidozorUser, HeadCount, MultiStationEvent

from .test_reports import T0, Storage


class OneReportTest(Storage, TestCase):
    """The button on the page of a multibolid."""

    def setUp(self):
        super().setUp()
        self.row = self.multibolid()
        self.address = f'/portal/multibolid/{self.row.pk}/report/'
        patcher = patch.object(portal.worker_state, 'published', return_value=None)
        self.published = patcher.start()
        self.addCleanup(patcher.stop)

    def sign_in(self, **more):
        self.client.force_login(BolidozorUser.objects.create_user('jana', **more))

    def test_only_staff(self):
        for is_signed_in in (False, True):
            if is_signed_in:
                self.sign_in()
            self.assertEqual(self.client.get(self.address).json(), {'allowed': False})
            self.assertEqual(self.client.post(self.address).status_code, 403)
        self.assertFalse(OrmQ.objects.exists())
        self.client = self.client_class(enforce_csrf_checks=True)
        self.client.force_login(BolidozorUser.objects.create_user('personal', is_staff=True))
        self.assertEqual(self.client.post(self.address).status_code, 403)
        token = self.client.get(self.address).json()['token']
        self.assertEqual(self.client.post(self.address, headers={'X-CSRFToken': token}).json()['state'], 'waiting')

    def test_button_in_the_portal(self):
        for more, count in (({}, 0), ({'is_staff': True}, 1)):
            BolidozorUser.objects.all().delete()
            self.sign_in(**more)
            page = self.client.get(f'/portal/multibolid/{self.row.pk}/')
            self.assertContains(page, 'id="process"', count)
            self.assertContains(page, 'aria-current="page"', 1)

    def test_waits_runs_and_ends(self):
        self.sign_in(is_staff=True)
        self.assertEqual(self.client.get(self.address).json()['state'], None)
        self.assertEqual(self.client.post(self.address).json()['state'], 'waiting')
        self.client.post(self.address)          # the second click starts nothing
        row = OrmQ.objects.get()
        self.assertEqual((row.func(), row.kwargs()), ('rtbolidozor_backend.tasks.remake_report', {'multibolid': str(self.row.pk)}))
        self.assertEqual(row.group(), 'internal:jana')
        self.published.return_value = {'running': [{'id': row.task_id()}]}
        self.assertEqual(self.client.get(self.address).json()['state'], 'running')
        self.published.return_value = {'running': []}
        row.delete()
        Task.objects.create(id=row.task_id(), name=row.name(), func=row.func(), started=T0, stopped=T0, success=False,
                            result='It broke : Traceback (most recent call last): ...')
        answer = self.client.get(self.address).json()
        self.assertEqual((answer['state'], answer['message']), ('failed', 'It broke'))
        self.assertEqual(answer['log'], f'/portal/tasks/detail/{row.task_id()}/')
        self.assertEqual(self.client.post(self.address).json()['state'], 'waiting')

    def test_only_verified_multibolids(self):
        self.sign_in(is_staff=True)
        MultiStationEvent.objects.update(status='preliminary')
        self.assertFalse(self.client.get(self.address).json()['possible'])
        self.assertEqual(self.client.post(self.address).status_code, 409)
        self.assertFalse(OrmQ.objects.exists())
        with self.assertRaisesRegex(RuntimeError, 'not verified'):
            tasks.remake_report(str(self.row.pk))

    def test_makes_a_finished_report_again(self):
        reports.make(self.row)
        path = os.path.join(self.target, reports.directory(self.row), 'report.json')
        os.utime(path, (1, 1))
        self.assertEqual(tasks.remake_report(str(self.row.pk)), {'stations_with_head_echo': 2})
        self.assertGreater(os.stat(path).st_mtime, 1)
        self.assertEqual(HeadCount.objects.get().stations, 2)
        self.assertEqual(head_counts.update()['read'], 0)       # the count is already right

    def test_waits_for_the_process_that_makes_it_now(self):
        with patch.object(reports, 'make', side_effect=[None, True]) as make, patch.object(tasks.time, 'sleep'), \
                patch.object(head_counts, 'store', return_value=1):
            tasks.remake_report(str(self.row.pk))
        self.assertEqual(make.call_count, 2)
        with patch.object(reports, 'make', return_value=None), patch.object(tasks, 'REPORT_WAIT', -1), \
                self.assertRaisesRegex(RuntimeError, 'too long'):
            tasks.remake_report(str(self.row.pk))
