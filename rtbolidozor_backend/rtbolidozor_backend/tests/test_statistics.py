"""Rocni prubeh aktivity vuci bezne urovni kazde stanice."""
from datetime import date, datetime, timedelta, timezone

from django.test import SimpleTestCase, TestCase

from rtbolidozor_backend.annual_profile import annual_profile, week, working_days
from rtbolidozor_backend import daily_counts
from rtbolidozor_backend.models import CachedStats, Event, MultiStationEvent, Observatory, Snapshot, Station
from rtbolidozor_backend.tasks import _generate_statistics

SEASON = [1, 1, 1, 1, 1, 1, 2, 3, 2, 1, 1, 2]


def running(station, months, level, year=2025, season=SEASON):
    return {(station, date(year, month, day)): level * season[month - 1] for month in months for day in range(1, 29)}


class AnnualProfileTest(SimpleTestCase):
    def assertSeason(self, index):
        mean = sum(SEASON) / 12
        for value, expected in zip(index, SEASON):
            self.assertAlmostEqual(value, expected / mean, places=2)

    def test_mix_of_stations_does_not_change_the_season(self):
        # Silna stanice bezi jen v zime, slaba jen od jara do zari, treti celkem dlouho v jinem roce
        self.assertSeason(annual_profile({
            **running('STRONG', [1, 2, 3, 10, 11, 12], 5000),
            **running('WEAK', range(3, 11), 100),
            **running('WEAK', range(1, 6), 300, year=2024),
        })['monthly_index'])

    def test_broken_days_are_left_out(self):
        good = running('A', range(1, 13), 1000)
        broken = {('A', date(2025, 5, day)): 50 for day in range(1, 29)}
        dead = {('DEAD', date(2025, 8, day)): 2 for day in range(1, 29)}
        days = working_days({**good, **broken, **dead})
        self.assertEqual(len(days), 11 * 28)
        self.assertIsNone(annual_profile({**good, **broken, **dead})['monthly_index'][4])

    def test_last_days_of_the_year_are_in_the_last_week(self):
        self.assertEqual([week(date(2024, 1, 7)), week(date(2024, 1, 8)), week(date(2024, 12, 31))], [0, 1, 51])

    def test_empty_database(self):
        self.assertEqual(annual_profile({}), {'monthly_index': [None] * 12, 'weekly_index': [None] * 52,
                                              'station_days': 0, 'n_years': 0})


class GenerateStatisticsTest(TestCase):
    def test_profile_from_the_database(self):
        observatory = Observatory.objects.create(identifier='TEST', name='Test', location='', latitude=50, longitude=15)
        station = Station.objects.create(identifier='TEST-R1', name='Test', location='', observatory=observatory)
        now = datetime.now(timezone.utc)
        for start, count in ((datetime(2021, 5, 10, tzinfo=timezone.utc), 30), (datetime(2021, 8, 12, tzinfo=timezone.utc), 90),
                             (now, 30)):
            Event.objects.bulk_create(
                [Event(station=station, obs_start_time=start + timedelta(seconds=i)) for i in range(count)])

        _generate_statistics()  # without the lock, which needs redis
        profile = CachedStats.objects.get(key='main').data['annual_profile']
        self.assertEqual(profile['station_days'], 2)  # today is not over yet
        self.assertEqual((profile['monthly_index'][4], profile['monthly_index'][7]), (.5, 1.5))


class DailyCountsTest(TestCase):
    NOW = datetime(2026, 12, 30, 12, tzinfo=timezone.utc)      # Wednesday

    def setUp(self):
        observatory = Observatory.objects.create(identifier='TEST', name='Test', location='', latitude=50, longitude=15)
        self.stations = [Station.objects.create(identifier=f'TEST-R{i}', name='Test', location='', observatory=observatory)
                         for i in (1, 2, 3)]

    def event(self, station, when):
        return Event.objects.create(station=self.stations[station], obs_start_time=when)

    def multibolid(self, when, stations, status='precise'):
        group = MultiStationEvent.objects.create(timestamp=when, status=status)
        group.events.set([self.event(station, when) for station in stations])

    def test_multibolids(self):
        yesterday = self.NOW - timedelta(days=1)
        self.multibolid(yesterday, [0, 1, 1])
        self.multibolid(yesterday, [0, 2])
        self.multibolid(yesterday, [0, 1], status='cancelled')
        self.multibolid(self.NOW, [0, 1])
        self.multibolid(self.NOW - timedelta(days=800), [0, 1])

        data = daily_counts.counts(self.NOW)
        self.assertEqual((data['daily']['dates'][0], data['daily']['dates'][-1]), ('2025-12-30', '2026-12-30'))
        self.assertEqual(data['daily']['multibolids']['total'][-3:], [0, 2, 1])
        self.assertEqual(data['daily']['multibolids']['by_station']['TEST-R2'][-3:], [0, 1, 1])
        self.assertEqual(data['weekly']['dates'][-1], '2026-12-28')
        self.assertEqual(data['weekly']['multibolids']['total'][-1], 3)
        self.assertEqual(sum(data['weekly']['multibolids']['total']), 4)

    def test_working_stations(self):
        monday = datetime(2026, 12, 28, tzinfo=timezone.utc)
        self.event(0, monday)
        self.event(0, monday + timedelta(hours=1))
        Snapshot.objects.create(station=self.stations[0], timestamp=monday)
        Snapshot.objects.create(station=self.stations[1], timestamp=monday + timedelta(hours=23, minutes=59))
        self.event(2, self.NOW)
        self.event(1, self.NOW + timedelta(days=900))     # wrong clock

        data = daily_counts.counts(self.NOW)
        self.assertEqual(data['daily']['stations'][-4:], [0, 2, 0, 1])
        self.assertEqual(data['weekly']['stations'][-2:], [0, 1])     # three days of this week so far

    def test_api(self):
        _generate_statistics()
        self.assertNotIn('day_counts', self.client.get('/api/v1/stats/').json())
        daily_counts.count_days()
        self.assertEqual(len(self.client.get('/api/v1/stats/').json()['day_counts']['daily']['stations']), 366)
