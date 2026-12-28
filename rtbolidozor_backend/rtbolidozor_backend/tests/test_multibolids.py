from datetime import datetime, timedelta, timezone

from django.test import SimpleTestCase, TestCase

from rtbolidozor_backend import multibolids
from rtbolidozor_backend.models import CachedStats, Event, MultiStationEvent, Observatory, Station

T0 = datetime(2026, 8, 12, 20, tzinfo=timezone.utc)
URL = '/api/v1/multiStationEvent/'


class GroupingTest(SimpleTestCase):
    def groups(self, *events, exact=True):
        return [sorted(e[3] for e in g) for g in multibolids.group_events(
            [(t, station, duration, i, exact) for i, (t, station, duration, *_) in enumerate(events)])]

    def test_counts_stations_not_recordings(self):
        self.assertEqual(self.groups((0, 'A', 5), (.5, 'A', 5), (1, 'B', 5)), [])
        self.assertEqual(self.groups((0, 'A', 5), (.4, 'A', 5), (.5, 'B', 5), (1, 'C', 5)), [[1, 2, 3]])

    def test_verified_time(self):
        self.assertEqual(self.groups((0, 'A', 1), (.5, 'B', 1), (1, 'C', None)), [[0, 1, 2]])
        self.assertEqual(self.groups((0, 'A', .1), (.5, 'B', .5), (1, 'C', .1)), [[0, 1, 2]])
        self.assertEqual(self.groups((0, 'A', .4), (.5, 'B', .4), (1, 'C', None)), [])
        self.assertEqual(self.groups((0, 'A', 5), (.5, 'B', 5), (1.1, 'C', 5)), [])

    def test_estimated_time(self):
        self.assertEqual(self.groups((0, 'A', 5), (1, 'B', 1), (2, 'C', None), exact=False), [[0, 1, 2]])
        self.assertEqual(self.groups((0, 'A', 5), (1, 'B', 5), (2.1, 'C', 5), exact=False), [])
        self.assertEqual(self.groups((0, 'A', 2), (.1, 'B', 2), (.2, 'C', 3), exact=False), [])

    def test_estimated_recording_does_not_spoil_verified_ones(self):
        events = [(i / 10, s, 1, s, s != 'D') for i, s in enumerate('ABCD')]
        self.assertEqual([[e[3] for e in g] for g in multibolids.group_events(events)], [['A', 'B', 'C']])

    def test_late_starting_station(self):
        self.assertEqual(self.groups((0, 'A', 1), (.3, 'B', 1), (1.6, 'JHSPILKA-R1', 1)), [[0, 1, 2]])
        self.assertEqual(self.groups((0, 'A', 1), (.3, 'B', 1), (1.6, 'C', 1)), [])

    def test_two_meteors_shortly_after_each_other(self):
        found = self.groups(*[(t, s, 5) for t in (0, 3) for s in 'ABC'], (.9, 'D', 5))
        self.assertEqual(sorted(map(sorted, found)), [[0, 1, 2, 6], [3, 4, 5]])


class RecomputeTest(TestCase):
    def setUp(self):
        observatory = Observatory.objects.create(identifier='OBS', name='OBS', location='', latitude=0, longitude=0)
        for name in 'ABCDE':
            Station.objects.create(identifier=name, name=name, observatory=observatory)

    def event(self, station, seconds, source='gps', duration=5):
        when = T0 + timedelta(seconds=seconds)
        return Event.objects.create(station_id=station, obs_start_time=when + timedelta(seconds=9), duration=duration,
                                    corrected_start_time=when, time_source=source)

    def move(self, event, seconds, source='gps'):
        event.corrected_start_time, event.time_source = T0 + timedelta(seconds=seconds), source
        event.save()

    def recompute(self):
        return multibolids.recompute(T0 - timedelta(hours=1), T0 + timedelta(hours=1))

    def test_unknown_address_is_an_empty_answer(self):
        for address in ('nonsense', '00000000-0000-4000-8000-000000000000'):
            response = self.client.get(URL, {'id': address})
            self.assertEqual((response.status_code, response.json()['results']), (200, []))

    def test_calibration_keeps_address(self):
        events = [self.event(s, i / 2, 'estimate') for i, s in enumerate('ABC')]
        multibolids.recompute_estimated(now=T0 + timedelta(minutes=10))
        multibolid = MultiStationEvent.objects.get()
        self.assertEqual((multibolid.status, multibolid.events.count()), ('preliminary', 3))
        for i, event in enumerate(events):
            self.move(event, i / 2 + .02)
        late = self.event('D', 1)
        self.assertEqual(self.recompute()['changed'], 1)
        multibolid = MultiStationEvent.objects.get(pk=multibolid.pk)
        self.assertEqual(multibolid.status, 'precise')
        self.assertIn(late, multibolid.events.all())
        self.assertEqual(self.recompute(), {'created': 0, 'changed': 0, 'unchanged': 1, 'cancelled': 0, 'merged': 0})

    def test_split_cancel_and_revival(self):
        events = [self.event(s, i / 3) for i, s in enumerate('ABCD')]
        self.recompute()
        multibolid = MultiStationEvent.objects.get()
        self.move(events[0], 100)
        self.recompute()
        self.assertEqual(MultiStationEvent.objects.get().events.count(), 3)
        self.move(events[1], 200)
        self.assertEqual(self.recompute()['cancelled'], 1)
        self.assertEqual(self.client.get(URL).json()['results'], [])
        self.assertEqual(self.client.get(URL, {'id': multibolid.pk}).json()['results'][0]['status'], 'cancelled')
        self.move(events[1], .5)
        self.recompute()
        self.assertEqual([r['id'] for r in self.client.get(URL).json()['results']], [str(multibolid.pk)])

    def test_merge_redirects_to_older(self):
        first = [self.event(s, 0) for s in 'ABC']
        self.recompute()
        older = MultiStationEvent.objects.get()
        second = [self.event(s, 50) for s in 'CDE']
        self.recompute()
        newer = MultiStationEvent.objects.exclude(pk=older.pk).get()
        self.move(second[1], 1)
        self.move(second[2], 1)
        self.move(first[0], 300)
        self.recompute()
        result = self.client.get(URL, {'id': newer.pk}).json()['results']
        self.assertEqual([r['id'] for r in result], [str(older.pk)])
        self.assertEqual({e['station']['identifier'] for e in result[0]['events']}, set('BCDE'))

    def test_multibolid_on_the_edge_is_left_alone(self):
        for i, s in enumerate('ABC'):
            self.event(s, i / 2)
        self.recompute()
        edge = T0 + timedelta(seconds=30.75)     # obdobi s okrajem zacina az za prvnim zaznamem
        multibolids.recompute(edge, edge + timedelta(hours=1))
        multibolid = MultiStationEvent.objects.get()
        self.assertEqual((multibolid.status, multibolid.events.count()), ('precise', 3))

    def test_hour_by_hour_equals_whole_day(self):
        for k in range(40):
            for i, s in enumerate('ABCDE'):
                self.event(s, k * 173 + (i * k % 7) / 3)
        for hour in range(2):
            multibolids.recompute(T0 + timedelta(hours=hour), T0 + timedelta(hours=hour + 1))
        before = {m.pk: set(m.events.values_list('pk', flat=True)) for m in MultiStationEvent.objects.all()}
        self.assertGreater(len(before), 30)
        multibolids.recompute(T0, T0 + timedelta(hours=2))
        after = {m.pk: set(m.events.values_list('pk', flat=True))
                 for m in MultiStationEvent.objects.exclude(status='cancelled')}
        self.assertEqual(before, after)

    def test_chance_matches_are_not_real_groups(self):
        for i, s in enumerate('ABC'):
            self.event(s, i / 2)
        self.recompute()
        self.assertEqual(multibolids.store_chance_matches(T0), {'found': 1, 'by_chance': 0})
        self.assertIn('2026-08-12', CachedStats.objects.get(key='multibolid_chance').data)
