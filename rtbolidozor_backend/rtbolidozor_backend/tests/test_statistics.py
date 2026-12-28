"""Statistiky: rocni profil se prumeruje jen pres dny, kdy stanice bezela."""
from datetime import date, datetime, timedelta, timezone

from django.test import SimpleTestCase, TestCase

from rtbolidozor_backend.models import CachedStats, Event, Observatory, Snapshot, Station
from rtbolidozor_backend.tasks import _generate_statistics, annual_profile


class AnnualProfileTest(SimpleTestCase):
    def test_days_without_the_station_do_not_lower_the_average(self):
        # Leden: jedna stanice dva dny, unor: dve stanice po jednom dni
        profile = annual_profile({('A', date(2020, 1, 1)): 10, ('A', date(2021, 1, 2)): 20,
                                  ('A', date(2020, 2, 1)): 40, ('B', date(2020, 2, 1)): 50}, set())
        self.assertEqual(profile['monthly_abs'], [15, 45] + [None] * 10)
        self.assertEqual(profile['monthly_norm'], [25, 75] + [None] * 10)
        self.assertEqual(profile['station_days'], 4)
        self.assertEqual(profile['n_years'], 2)

    def test_running_day_without_detections_counts_as_zero(self):
        detections = {('A', date(2020, 1, 1)): 10}
        snapshots = {('A', date(2020, 1, 1)), ('A', date(2020, 1, 2)),
                     # Zadna detekce v celem mesici: detektor nebezel nebo jeho data chybi
                     ('A', date(2020, 3, 1)), ('B', date(2020, 1, 1))}
        profile = annual_profile(detections, snapshots)
        self.assertEqual(profile['monthly_abs'], [5] + [None] * 11)
        self.assertEqual(profile['station_days'], 2)

    def test_last_days_of_a_leap_year_are_in_the_last_week(self):
        profile = annual_profile({('A', date(2020, 1, 7)): 1, ('A', date(2020, 1, 8)): 2, ('A', date(2020, 12, 31)): 3}, set())
        self.assertEqual(profile['weekly_abs'], [1, 2] + [None] * 49 + [3])

    def test_empty_database(self):
        self.assertEqual(annual_profile({}, set())['monthly_norm'], [None] * 12)


class GenerateStatisticsTest(TestCase):
    def test_profile_from_the_database(self):
        observatory = Observatory.objects.create(identifier='TEST', name='Test', location='', latitude=50, longitude=15)
        station = Station.objects.create(identifier='TEST-R1', name='Test', location='', observatory=observatory)
        start = datetime(2021, 5, 10, tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        Event.objects.bulk_create(
            [Event(station=station, obs_start_time=start + timedelta(hours=i)) for i in range(6)]
            + [Event(station=station, obs_start_time=now)])
        Snapshot.objects.bulk_create(
            [Snapshot(station=station, timestamp=start + timedelta(hours=i)) for i in range(48)] + [Snapshot(station=station)])

        _generate_statistics()  # without the lock, which needs redis
        profile = CachedStats.objects.get(key='main').data['annual_profile']
        self.assertEqual(profile['station_days'], 2)
        self.assertEqual(profile['monthly_abs'][4], 3)
