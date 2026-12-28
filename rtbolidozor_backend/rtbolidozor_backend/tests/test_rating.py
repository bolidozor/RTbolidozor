import json
import os
from datetime import timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from rtbolidozor_backend import head_counts, multibolids, rating, reports
from rtbolidozor_backend.models import (
    BolidozorUser, Event, GmnMatch, GmnTrajectory, HeadCount, MultibolidVote, MultiStationEvent, Observatory, Station)

from .test_multibolids import T0

API = '/api/v1/multiStationEvent/'


class RatingBase(TestCase):
    def setUp(self):
        self.observatory = Observatory.objects.create(identifier='OBS', name='OBS', location='', latitude=49, longitude=14)
        self.heads = None
        patcher = patch.object(reports, 'head_stations', lambda multibolid: self.heads)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.patcher = patcher
        self.user = BolidozorUser.objects.create_user('jana')

    def multibolid(self, stations=3, source='gps', when=T0):
        row = MultiStationEvent.objects.create(timestamp=when, status='precise')
        for i in range(stations):
            station, _ = Station.objects.get_or_create(identifier=f'S{i}', defaults={'name': '', 'observatory': self.observatory})
            row.events.add(Event.objects.create(station=station, obs_start_time=when, corrected_start_time=when, duration=5,
                                                time_source=source))
        return row

    def match(self, multibolid, grade):
        path = GmnTrajectory.objects.create(
            identifier=f'{GmnTrajectory.objects.count()}', time=T0, begin_latitude=0, begin_longitude=0, begin_height=100,
            end_latitude=0, end_longitude=0, end_height=90, initial_speed=60, average_speed=60, length=50, cameras=2)
        GmnMatch.objects.create(trajectory=path, multibolid=multibolid, grade=grade, stations=3)

    def page(self, multibolid):
        return f'/portal/multibolid/{multibolid.pk}/'

    def vote(self, multibolid, stars, user=None):
        self.client.force_login(user or self.user)
        return self.client.post(self.page(multibolid), {'stars': stars})


class RatingTest(RatingBase):
    def test_automatic(self):
        for stations, source, heads, grades, expected in (
                (2, 'estimate', None, [], 0), (2, 'gps', None, ['candidate'], 1), (3, 'estimate', 0, [], 1),
                (3, 'gps', 1, [], 2), (4, 'ntp', 0, ['probable'], 3), (5, 'gps', 2, ['candidate', 'confirmed'], 5),
                (8, 'gps', 7, ['confirmed'], 5)):
            row, self.heads = self.multibolid(stations, source), heads
            for grade in grades:
                self.match(row, grade)
            found = rating.rating(row)
            self.assertEqual((found['automatic'], found['stars'], found['votes']), (expected, expected, 0))

    def test_votes(self):
        row = self.multibolid()                                 # automatic 1.5
        self.assertRedirects(self.vote(row, 5), self.page(row))
        self.assertEqual(rating.rating(row)['stars'], 2.7)      # (2 * 1.5 + 5) / 3
        self.vote(row, 4)
        self.vote(row, 0, BolidozorUser.objects.create_user('petr'))
        found = rating.rating(row)
        self.assertEqual((found['stars'], found['votes'], found['votes_average']), (1.8, 2, 2))
        self.vote(row, 'none')
        self.assertEqual(list(MultibolidVote.objects.values_list('user__username', 'stars')), [('petr', 0)])

    def test_wrong_votes(self):
        row = self.multibolid()
        self.client.post(self.page(row), {'stars': 5})          # not signed in
        for stars in ('6', '-1', '', 'x', '²', '4.5'):
            self.assertEqual(self.vote(row, stars).status_code, 302)
        MultiStationEvent.objects.filter(pk=row.pk).update(status='cancelled')
        self.vote(row, 5)
        self.assertFalse(MultibolidVote.objects.exists())

    def test_page(self):
        row = self.multibolid()
        self.assertRedirects(self.client.get(self.page(row)), f'/portal/account/?next={self.page(row)}')
        self.client.force_login(self.user)
        self.assertNotContains(self.client.get(self.page(row)), 'required checked')
        self.vote(row, 0)
        self.assertContains(self.client.get(self.page(row)), 'value="0" required checked')
        self.assertContains(self.client.get('/portal/data/multibolids/'), '1.0 ★, 1 vote')
        self.assertEqual(self.client.get('/portal/multibolid/11111111-1111-4111-8111-111111111111/').status_code, 404)

    def test_votes_follow_merged_multibolid(self):
        old, new = self.multibolid(), self.multibolid(when=T0 + timedelta(hours=1))
        petr = BolidozorUser.objects.create_user('petr')
        self.vote(old, 1)
        self.vote(old, 2, petr)
        self.vote(new, 4)
        old.status, old.replaced_by = 'cancelled', new
        old.save()
        self.assertEqual(sorted(new.votes.values_list('user__username', 'stars')), [('jana', 4), ('petr', 2)])
        self.assertRedirects(self.client.get(self.page(old)), self.page(new))

    def test_recompute_keeps_votes(self):
        row = self.multibolid()
        self.vote(row, 4)
        multibolids.recompute(T0 - timedelta(hours=1), T0 + timedelta(hours=1))
        self.assertEqual(row.votes.get().stars, 4)

    def test_api(self):
        row = self.multibolid()
        self.vote(row, 5)
        self.client.logout()
        for query in ('?doppler=1', f'?id={row.pk}'):
            found = self.client.get(API + query).json()['results'][0]['rating']
            self.assertEqual(found, {'stars': 2.7, 'automatic': 1.5, 'votes': 1, 'votes_average': 5,
                                     'parts': {'stations': 1, 'times': .5, 'cameras': 0, 'head': 0}})
        self.assertNotIn('rating', self.client.get(API).json()['results'][0])

    def test_api_queries_do_not_grow(self):
        def queries():
            with CaptureQueriesContext(connection) as captured:
                self.client.get(API + '?doppler=1')
            return len(captured)
        self.multibolid()
        one = queries()
        self.multibolid(when=T0 + timedelta(hours=1))
        self.assertEqual(queries(), one)


class FilterTest(RatingBase):
    def ids(self, query):
        found = self.client.get(f'{API}?{query}&page_size=100').json()
        self.assertEqual(found['count'], len(found['results']))
        return {row['id'] for row in found['results']}

    def test_same_stars_as_shown(self):
        users = [BolidozorUser.objects.create_user(f'u{i}') for i in range(3)]
        heads, hour = {}, 0
        for stations in (0, 2, 3, 4, 5, 7):
            for grades in ((), ('candidate',), ('probable', 'confirmed')):
                for count, given, source in ((None, (), 'gps'), (0, (5,), 'estimate'), (1, (0, 3), 'ntp'), (3, (5, 5, 4), 'gps'),
                                             (2, (3,), None)):
                    hour += 1
                    row = self.multibolid(stations, source, T0 + timedelta(hours=hour))
                    for grade in grades:
                        self.match(row, grade)
                    for user, stars in zip(users, given):
                        MultibolidVote.objects.create(multibolid=row, user=user, stars=stars)
                    if count is not None:
                        HeadCount.objects.create(multibolid=row, stations=count, checked_at=T0)
                    heads[row.pk] = count
        with patch.object(reports, 'head_stations', lambda multibolid: heads[multibolid.pk]):
            shown = {str(row.pk): rating.rating(row)['stars'] for row in MultiStationEvent.objects.all()}
        for stars in range(1, 6):
            self.assertEqual(self.ids(f'min_stars={stars}'), {pk for pk, value in shown.items() if value >= stars})
            for doppler in (1, 2, 3, 4):
                self.assertEqual(self.ids(f'min_stars={stars}&min_doppler={doppler}'), {
                    pk for pk, value in shown.items() if value >= stars and (heads[UUID(pk)] or 0) >= doppler})
        self.assertEqual(len(self.ids('min_stars=0')), len(shown))

    def test_pages_and_other_filters(self):
        rows = [self.multibolid(4, when=T0 + timedelta(hours=i)) for i in range(5)]      # 2 stars
        self.multibolid(3, when=T0 + timedelta(hours=9))                                 # 1.5
        found = self.client.get(API + '?min_stars=2&page_size=2&page=3').json()
        self.assertEqual((found['count'], [row['id'] for row in found['results']]), (5, [str(rows[0].pk)]))
        self.match(rows[1], 'candidate')
        self.assertEqual(self.ids('min_stars=2&gmn=1'), {str(rows[1].pk)})

    def test_wrong_values(self):
        for value in ('x', '-1', '2.5', '²', '1' * 30):
            for name in ('min_stars', 'min_doppler'):
                self.assertEqual(self.client.get(API, {name: value}).status_code, 400)


class HeadCountsTest(RatingBase):
    def setUp(self):
        super().setUp()
        self.patcher.stop()
        self.directory = self.enterContext(TemporaryDirectory())
        for name, value in (('REPORTS_DIR', self.directory), ('STORAGE_PROOF', self.directory)):
            self.enterContext(patch.object(reports, name, value))

    def report(self, multibolid, measured, made):
        path = os.path.join(self.directory, reports.directory(multibolid))
        os.makedirs(path, exist_ok=True)
        file = os.path.join(path, 'report.json')
        with open(file, 'w') as f:
            json.dump({'stations': [{'station': f'S{i}', 'event': i, 'head': {'methods': {'iq': {}}} if i < measured else None}
                                    for i in range(5)]}, f)
        os.utime(file, (made, made))
        return file

    def counts(self):
        return dict(HeadCount.objects.values_list('pk', 'stations'))

    def test_update(self):
        first, second = self.multibolid(), self.multibolid(when=T0 + timedelta(hours=1))
        self.multibolid(when=T0 + timedelta(hours=2))       # without a report
        self.report(first, 2, 1000.123456)
        file = self.report(second, 0, 1000)
        self.assertEqual(head_counts.update(), {'read': 2, 'removed': 0})
        self.assertEqual(self.counts(), {first.pk: 2, second.pk: 0})
        self.assertEqual(head_counts.update(), {'read': 0, 'removed': 0})
        self.report(first, 4, 2000)
        os.remove(file)
        self.assertEqual(head_counts.update(), {'read': 1, 'removed': 1})
        self.assertEqual(self.counts(), {first.pk: 4})

    def test_storage_not_mounted(self):
        HeadCount.objects.create(multibolid=self.multibolid(), stations=2, checked_at=T0)
        with patch.object(reports, 'STORAGE_PROOF', '/nothing'), self.assertRaises(RuntimeError):
            head_counts.update()
        self.assertEqual(HeadCount.objects.count(), 1)
