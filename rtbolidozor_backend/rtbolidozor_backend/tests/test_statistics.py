"""Rocni prubeh aktivity vuci bezne urovni kazde stanice."""
from datetime import date, datetime, timedelta, timezone

from django.test import SimpleTestCase, TestCase

from rtbolidozor_backend.annual_profile import annual_profile, week, working_days
from rtbolidozor_backend.models import CachedStats, Event, Observatory, Station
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

    def test_background_noise_of_the_stations(self):
        observatory = Observatory.objects.create(identifier='TEST', name='Test', location='', latitude=50, longitude=15)
        station = Station.objects.create(identifier='TEST-R1', name='Test', location='', observatory=observatory)
        other = Station.objects.create(identifier='TEST-R2', name='Other', location='', observatory=observatory)
        day = datetime.now(timezone.utc) - timedelta(days=3)
        Event.objects.bulk_create([
            Event(station=station, obs_start_time=day + timedelta(seconds=i), noise=noise)
            for i, noise in enumerate((1.0, 3.0))
        ] + [
            Event(station=other, obs_start_time=day + timedelta(minutes=1), noise=10.0),
            Event(station=station, obs_start_time=day + timedelta(days=1)),      # a detection without a noise value
        ])

        _generate_statistics()  # without the lock, which needs redis
        background = CachedStats.objects.get(key='main').data['background']
        first = background['dates'].index(day.strftime('%Y-%m-%d'))
        self.assertEqual(background['by_station']['TEST-R1'][first], 2.0)
        self.assertIsNone(background['by_station']['TEST-R1'][first + 1])
        self.assertEqual(background['by_station']['TEST-R2'][first], 10.0)
        self.assertEqual(background['total'][first], 4.667)      # mean of 1, 3 and 10
