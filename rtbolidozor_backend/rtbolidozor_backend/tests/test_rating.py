from datetime import timedelta
from unittest.mock import patch

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from rtbolidozor_backend import multibolids, rating, reports
from rtbolidozor_backend.models import (
    BolidozorUser, Event, GmnMatch, GmnTrajectory, MultibolidVote, MultiStationEvent, Observatory, Station)

from .test_multibolids import T0

API = '/api/v1/multiStationEvent/'


class RatingTest(TestCase):
    def setUp(self):
        self.observatory = Observatory.objects.create(identifier='OBS', name='OBS', location='', latitude=49, longitude=14)
        self.heads = None
        patcher = patch.object(reports, 'head_stations', lambda multibolid: self.heads)
        patcher.start()
        self.addCleanup(patcher.stop)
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
