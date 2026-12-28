"""Statistiky: rocni profil se pocita jen z uplnych let."""
from datetime import datetime, timedelta, timezone

from django.test import SimpleTestCase, TestCase

from rtbolidozor_backend.models import CachedStats, Event, Observatory, Station
from rtbolidozor_backend.tasks import _generate_statistics, complete_years


class CompleteYearsTest(SimpleTestCase):
    def test_only_finished_years_with_all_months(self):
        full = [5] * 12
        years = {2019: [0, 0] + [5] * 10, 2021: full, 2020: full, 2022: [5] * 11 + [0], 2026: full}
        self.assertEqual(complete_years(years, 2026), [2020, 2021])


class AnnualProfileTest(TestCase):
    def setUp(self):
        observatory = Observatory.objects.create(identifier='TEST', name='Test', location='', latitude=50, longitude=15)
        self.station = Station.objects.create(identifier='TEST-R1', name='Test', location='', observatory=observatory)

    def add(self, year, months, count):
        Event.objects.bulk_create([
            Event(station=self.station, obs_start_time=datetime(year, month, 10, tzinfo=timezone.utc) + timedelta(hours=i))
            for month in months for i in range(count)])

    def profile(self):
        _generate_statistics()  # without the lock, which needs redis
        return CachedStats.objects.get(key='main').data['annual_profile']

    def test_incomplete_year_does_not_change_the_profile(self):
        self.add(2020, range(1, 13), 10)
        self.add(2021, [12], 200)
        self.add(datetime.now(timezone.utc).year, [1], 200)
        profile = self.profile()
        self.assertEqual(profile['complete_years'], [2020])
        self.assertEqual(profile['n_years'], 1)
        self.assertEqual(profile['monthly_abs'], [10.0] * 12)
        self.assertAlmostEqual(sum(profile['weekly_norm']), 100, places=1)

    def test_no_complete_year(self):
        self.add(2021, [12], 200)
        profile = self.profile()
        self.assertEqual(profile['complete_years'], [])
        self.assertEqual(profile['monthly_norm'], [0.0] * 12)
        self.assertEqual(profile['weekly_abs'], [0.0] * 52)
