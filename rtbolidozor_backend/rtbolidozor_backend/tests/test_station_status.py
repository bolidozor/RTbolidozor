import errno
import os
import tempfile
import time
from datetime import datetime, timedelta, timezone
from io import StringIO
from unittest import mock

import numpy as np
from astropy.io import fits
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django_q.models import Schedule

from rtbolidozor_backend import tasks
from rtbolidozor_backend.models import Observatory, Snapshot, Station
from rtbolidozor_backend.station_status import RecentFiles, decide_status, update_all_stations

NOW = datetime.now(timezone.utc)
NO_FILES = RecentFiles(0, 0, None)
GOOD = RecentFiles(60, 0, NOW)
BROKEN = RecentFiles(60, 45, NOW)


class DecideStatusTest(SimpleTestCase):
    def check(self, status, age, recent, expected, sends_data=None):
        if sends_data is None:
            sends_data = recent.total > 0
        self.assertEqual(decide_status(status, NOW - age, recent, sends_data, NOW), expected)

    def test_age_of_last_valid_snapshot(self):
        for status in ('active', 'inactive', 'offline', 'error'):
            with self.subTest(status=status):
                self.check(status, timedelta(hours=1), GOOD, 'active')
                self.check(status, timedelta(days=2), NO_FILES, 'inactive')
                self.check(status, timedelta(days=8), NO_FILES, 'offline')

    def test_broken_files(self):
        self.check('active', timedelta(minutes=1), BROKEN, 'error')
        self.check('offline', timedelta(days=30), BROKEN, 'error')
        self.check('active', timedelta(minutes=1), RecentFiles(60, 10, NOW), 'active')
        self.check('active', timedelta(minutes=1), RecentFiles(2, 2, None), 'active')

    def test_data_without_snapshots(self):
        for age in (timedelta(days=2), timedelta(days=8)):
            self.check('offline', age, NO_FILES, 'error', sends_data=True)
        self.check('active', timedelta(hours=1), NO_FILES, 'active', sends_data=True)
        self.check('pending', timedelta(days=9999), NO_FILES, 'pending', sends_data=True)
        self.check('retired', timedelta(days=9999), NO_FILES, 'retired', sends_data=True)

    def test_pending_waits_for_valid_data(self):
        self.check('pending', timedelta(days=9999), NO_FILES, 'pending')
        self.check('pending', timedelta(minutes=1), BROKEN, 'pending')
        self.check('pending', timedelta(minutes=1), GOOD, 'active')

    def test_manual_statuses_are_kept(self):
        for status in ('maintenance', 'retired', 'replaced'):
            self.check(status, timedelta(minutes=1), GOOD, status)
            self.check(status, timedelta(days=30), BROKEN, status)


class UpdateStationsTest(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.observatory = Observatory.objects.create(
            identifier='OBS', name='OBS', location='', latitude=0, longitude=0)
        os.makedirs(os.path.join(self.root, 'OBS', 'OTHER-R0'))

    def station(self, name, status='active'):
        return Station.objects.create(identifier=name, name=name, observatory=self.observatory, status=status)

    def write(self, name, when, size=5760, mtime_age=3600):
        path = os.path.join(self.root, 'OBS', name, 'snapshots', f'{when:%Y/%m/%d/%H}')
        os.makedirs(path, exist_ok=True)
        path = os.path.join(path, f'{when:%Y%m%d%H%M%S}000_{name}_snap.fits')
        with open(path, 'wb') as f:
            f.write(b'x' * size)
        mtime = time.time() - mtime_age
        os.utime(path, (mtime, mtime))
        return path

    def status(self, name):
        update_all_stations(self.root)
        return Station.objects.get(pk=name).status

    def test_station_sending_only_metadata(self):
        """NACHODSKO-R5: snimky chybi tyden, hodinova meta.csv chodi dal."""
        self.station('NACHODSKO-R5')
        self.write('NACHODSKO-R5', NOW - timedelta(days=7, hours=1))
        hour = (NOW - timedelta(hours=1)).replace(minute=0, second=0)
        path = os.path.join(self.root, 'OBS', 'NACHODSKO-R5', 'data', f'{hour:%Y/%m/%d}')
        os.makedirs(path)
        path = os.path.join(path, f'{hour:%Y%m%d%H}0000_NACHODSKO-R5_meta.csv')
        with open(path, 'w') as f:
            f.write('file; noise\n')
        self.assertEqual(self.status('NACHODSKO-R5'), 'error')
        os.remove(path)
        self.assertEqual(self.status('NACHODSKO-R5'), 'offline')

    def test_working_station(self):
        self.station('DDMTREBIC-R4', 'offline')
        for i in range(1, 11):
            self.write('DDMTREBIC-R4', NOW - timedelta(minutes=i))
        self.assertEqual(self.status('DDMTREBIC-R4'), 'active')

    def test_station_sending_only_empty_files_then_silent(self):
        """SVAKOV-R12: cerstve soubory jsou prazdne, posledni platny snimek je stary."""
        station = self.station('SVAKOV-R12')
        Snapshot.objects.create(station=station, timestamp=NOW - timedelta(days=76))
        paths = [self.write('SVAKOV-R12', NOW - timedelta(minutes=i), size=0) for i in range(1, 11)]
        self.assertEqual(self.status('SVAKOV-R12'), 'error')
        for path in paths:
            os.remove(path)
        self.assertEqual(self.status('SVAKOV-R12'), 'offline')

    def test_station_with_three_quarters_empty_recovers(self):
        """LIBNATOV-R0: ctvrtina snimku je v poradku, presto je to chyba."""
        self.station('LIBNATOV-R0')
        for i in range(120, 240):
            self.write('LIBNATOV-R0', NOW - timedelta(minutes=i), size=5760 if i % 4 == 0 else 0)
        self.assertEqual(self.status('LIBNATOV-R0'), 'error')
        for i in range(1, 61):
            self.write('LIBNATOV-R0', NOW - timedelta(minutes=i))
        self.assertEqual(self.status('LIBNATOV-R0'), 'active')

    def test_file_being_uploaded_is_not_broken(self):
        self.station('ZEBRAK-R5')
        for i in range(1, 11):
            self.write('ZEBRAK-R5', NOW - timedelta(minutes=i), size=0, mtime_age=5)
        self.write('ZEBRAK-R5', NOW - timedelta(minutes=20))
        self.assertEqual(self.status('ZEBRAK-R5'), 'active')

    def write_fits(self, name, when, header_time):
        path = self.write(name, when)
        header = fits.Header({'DATE': header_time.strftime('%Y-%m-%dT%H:%M:%S')})
        fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(np.zeros((2, 2)), header)]).writeto(path, overwrite=True)

    def index(self, when):
        pattern = os.path.join(self.root, '*', '*')
        real_glob = tasks.glob2.glob
        with mock.patch.object(tasks.glob2, 'glob', lambda p: real_glob(pattern if p == '/storage/*/*' else p)):
            tasks._file_index(date_from=when, date_to=when)

    def test_late_indexing_of_old_data_does_not_revive_station(self):
        station = self.station('OLD-R0', 'offline')
        newer, older = NOW - timedelta(days=20), NOW - timedelta(days=40)
        for when in (newer, older):
            self.write_fits('OLD-R0', when, when)
        for when in (older, newer, older):
            self.index(when)
            self.assertEqual(self.status('OLD-R0'), 'offline')
        station.refresh_from_db()
        self.assertEqual(station.last_active, newer.replace(microsecond=0))

    def test_wrong_header_date_does_not_revive_station(self):
        station = self.station('HEADER-R0', 'offline')
        when = NOW - timedelta(days=40)
        self.write_fits('HEADER-R0', when, NOW)
        self.index(when)
        self.assertEqual(self.status('HEADER-R0'), 'offline')
        station.refresh_from_db()
        self.assertEqual(station.last_active, when.replace(microsecond=0))

    def test_unindexed_snapshot_from_last_week_is_found(self):
        self.station('GAP-R0', 'offline')
        self.write('GAP-R0', NOW - timedelta(days=2))
        self.write('GAP-R0', NOW - timedelta(days=1, hours=1), size=0)
        self.assertEqual(self.status('GAP-R0'), 'inactive')

    def test_uploads_in_progress_do_not_fill_the_sample(self):
        self.station('UPLOAD-R0', 'pending')
        for i in range(1, 61):
            self.write('UPLOAD-R0', NOW - timedelta(minutes=i), size=0, mtime_age=5)
        self.write('UPLOAD-R0', NOW - timedelta(minutes=61))
        self.assertEqual(self.status('UPLOAD-R0'), 'active')

    def test_snapshot_without_time_or_from_future_is_ignored(self):
        station = self.station('CLOCK-R0')
        Snapshot.objects.create(station=station, timestamp=None)
        Snapshot.objects.create(station=station, timestamp=NOW + timedelta(days=400))
        Snapshot.objects.create(station=station, timestamp=NOW - timedelta(days=2))
        self.assertEqual(self.status('CLOCK-R0'), 'inactive')

    def test_old_last_active_is_fixed_from_database(self):
        """DDMTREBIC-R4: last_active bylo o dva roky starsi nez posledni snimek."""
        stale = self.station('DDMTREBIC-R4', 'offline')
        current = self.station('ZEBRAK-R5')
        newest = NOW - timedelta(days=65)
        Station.objects.filter(pk=stale.pk).update(last_active=NOW - timedelta(days=780))
        Station.objects.filter(pk=current.pk).update(last_active=NOW)
        for station in (stale, current):
            for when in (newest - timedelta(days=1), newest, NOW + timedelta(days=5), None):
                Snapshot.objects.create(station=station, timestamp=when)

        call_command('fix_last_active', stdout=StringIO())
        stale.refresh_from_db()
        current.refresh_from_db()
        self.assertEqual(stale.last_active, newest)
        self.assertEqual(current.last_active, NOW)
        self.assertEqual(self.status('DDMTREBIC-R4'), 'offline')

    def test_missing_storage_keeps_statuses(self):
        self.station('FLZ-R0')
        with tempfile.TemporaryDirectory() as empty:
            with self.assertRaises(RuntimeError):
                update_all_stations(empty)
        self.assertEqual(Station.objects.get(pk='FLZ-R0').status, 'active')

    def test_unreadable_day_keeps_status(self):
        self.station('NACHODSKO-R5')
        self.write('NACHODSKO-R5', NOW - timedelta(minutes=1))
        day_part = os.path.join('NACHODSKO-R5', 'snapshots', '')

        def broken(real):
            def call(path='.', *args, **kwargs):
                if day_part in str(path):
                    raise OSError(errno.ESTALE, 'stale handle')
                return real(path, *args, **kwargs)
            return call

        with mock.patch('os.scandir', broken(os.scandir)), mock.patch('os.stat', broken(os.stat)):
            result = update_all_stations(self.root)
        self.assertIn('NACHODSKO-R5', result['errors'])
        self.assertEqual(Station.objects.get(pk='NACHODSKO-R5').status, 'active')


class ScheduleTest(TestCase):
    def test_old_hourly_schedule_is_shortened(self):
        from django.apps import apps
        func = 'rtbolidozor_backend.tasks.updateStationStatus'
        Schedule.objects.filter(func=func).delete()
        Schedule.objects.create(func=func, schedule_type=Schedule.HOURLY)
        apps.get_app_config('rtbolidozor_backend').ready()
        schedule = Schedule.objects.get(func=func)
        self.assertEqual((schedule.schedule_type, schedule.minutes), (Schedule.MINUTES, 15))

    def test_all_tasks_are_scheduled_once(self):
        from django.apps import apps
        Schedule.objects.all().delete()
        config = apps.get_app_config('rtbolidozor_backend')
        config.ready()
        config.ready()
        self.assertEqual(sorted(Schedule.objects.values_list('func', flat=True)), sorted(
            f'rtbolidozor_backend.{name}' for name in
            ('daily_counts.count_days', 'tasks.calibrate_time', 'tasks.check_indexing', 'tasks.check_time_calibration', 'tasks.file_index', 'tasks.index_history',
             'tasks.make_reports', 'tasks.match_gmn', 'tasks.match_history', 'tasks.run_meteor_clusterer',
             'tasks.updateStationStatus', 'tasks.weekly_reindex_and_backfill')))

    def test_django_q_can_read_the_options_of_every_schedule(self):
        from ast import literal_eval
        from django.apps import apps
        config = apps.get_app_config('rtbolidozor_backend')
        config.ready()
        Schedule.objects.filter(func__endswith='index_history').update(kwargs='{"q_options": {"timeout": 2300, "ack_failure": true}}')
        config.ready()
        for schedule in Schedule.objects.exclude(kwargs=None):
            literal_eval(schedule.kwargs)
        kwargs = literal_eval(Schedule.objects.get(func__endswith='index_history').kwargs)
        self.assertEqual(kwargs['q_options'], {'timeout': 3500, 'ack_failure': True})
