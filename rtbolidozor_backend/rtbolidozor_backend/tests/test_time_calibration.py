"""Umele zaznamy se znamou chybou hodin: spoctena oprava se porovna se skutecnosti."""
import glob
import os
import tempfile
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import numpy as np
from astropy.io import fits
from django.core.management import call_command
from django.test import TestCase
from django_q.models import Schedule

from rtbolidozor_backend import time_calibration as tc
from rtbolidozor_backend.models import (CachedStats, ClockReading, ClockSegment, Event, File, Observatory, RecordingTime,
                                        Snapshot, Station, TimeMark, TimeStatistics)
from rtbolidozor_backend.snapshot_times import OLD_DURATION, USUAL_DURATION, fix_old_snapshots, snapshot_time, snapshots_between

T0 = datetime(2026, 8, 12, 18, tzinfo=timezone.utc)
RATE = 96000
ROW = 16384 / RATE
SNAPSHOT_ROWS = 352
NAME = 'JHSPILKA-R1'


class FakeStation:
    """Stanice, ktere hodiny vzorku jdou jinak nez UTC a zapisuje soubory jako radio-observer."""

    def __init__(self, root, ppm=5.0, system_error=0.0, mark_phase=0.0, marks=True):
        self.dir = os.path.join(root, 'OBS', NAME)
        self.ppm, self.system_error, self.mark_phase, self.marks = ppm, system_error, mark_phase, marks
        self.truth = {}
        self.random = np.random.default_rng(1)
        noise = self.random.normal(0, .05, (12 * RATE, 2)) @ np.array([1, 1j])
        self.noise = noise.astype(np.complex64)

    def restart(self, utc, sample_offset):
        """Od okamziku utc ukazuji hodiny vzorku utc + sample_offset."""
        self.utc0, self.clock0 = utc.timestamp(), utc.timestamp() + sample_offset

    def utc(self, row):
        """Skutecny cas zacatku radku FFT."""
        return self.utc0 + row * ROW / (1 + self.ppm * 1e-6)

    def path(self, kind, row, suffix):
        clock_ms = int((self.clock0 + row * ROW) * 1000)
        when = datetime.fromtimestamp(clock_ms // 1000, timezone.utc)
        folder = os.path.join(self.dir, kind, f'{when:%Y/%m/%d/%H}')
        os.makedirs(folder, exist_ok=True)
        return os.path.join(folder, f'{when:%Y%m%d%H%M%S}{clock_ms % 1000:03d}_{NAME}_{suffix}.fits')

    def written(self, utc_end):
        return datetime.fromtimestamp(int(utc_end + self.system_error + .89), timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')

    def snapshots(self, start, end):
        row = int(np.ceil((start.timestamp() - self.utc0) / ROW))
        while self.utc(row + SNAPSHOT_ROWS) < end.timestamp():
            date = self.written(self.utc(row + SNAPSHOT_ROWS))
            cards = (f"NAXIS2  = {SNAPSHOT_ROWS:20d}", f"CRVAL2  = {int((self.clock0 + row * ROW) * 1000):20d}",
                     f"DATE    = '{date}'")
            with open(self.path('snapshots', row, 'snap'), 'w') as f:
                f.write(''.join(card.ljust(80) for card in cards).ljust(5760))
            row += SNAPSHOT_ROWS

    def recording(self, utc, seconds=6.0):
        row = int((utc.timestamp() - self.utc0) / ROW)
        start, count = self.utc(row), int(seconds * RATE)
        rate = RATE * (1 + self.ppm * 1e-6)
        signal = 1 + np.roll(self.noise, int(self.random.integers(RATE)))[:count]
        mark = np.ceil((start - self.mark_phase) / 10) * 10 + self.mark_phase
        if self.marks and mark < start + seconds:
            i = int(np.ceil((mark - start) * rate))
            signal[i:i + 11] -= 1
        path = self.path('meteors', row, 'raws')
        with open(path, 'wb') as f:
            f.write(b' ' * 2880)
            np.column_stack([signal.real, signal.imag]).astype('>f4').tofile(f)
            f.write(b'\0' * 2880)
        old = time.time() - 3600
        os.utime(path, (old, old))
        met = path.replace('_raws', '_met')
        open(met, 'w').close()
        name = os.path.basename(met)[:-len('_met.fits')]
        self.truth[name] = start
        return name

    def recordings(self, start, end, every=420):
        when = start + timedelta(seconds=30)
        while when < end - timedelta(seconds=30):
            self.recording(when)
            when += timedelta(seconds=every + float(self.random.uniform(-60, 60)))


class CalibrationTest(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        observatory = Observatory.objects.create(identifier='OBS', name='OBS', location='', latitude=0, longitude=0)
        self.station = Station.objects.create(identifier=NAME, name=NAME, observatory=observatory, status='active')

    def fake(self, offset=3.9, **kwargs):
        fake = FakeStation(self.root, **kwargs)
        fake.restart(T0 - timedelta(minutes=5), offset)
        return fake

    def hour(self, i, minute=0):
        return T0 + timedelta(hours=i, minutes=minute)

    def event(self, name):
        path = f'/storage/{name}_met.fits'
        met = File.objects.create(name=f'{name}_met.fits', file_path=path)
        return Event.objects.create(met_file=met, station=self.station, obs_start_time=tc.to_datetime(
            RecordingTimeName(name).seconds + 7))

    def errors(self, fake, sources=('gps', 'gps_interp')):
        """Rozdil spocteneho a skutecneho zacatku v sekundach."""
        rows = {r.name: r for r in RecordingTime.objects.filter(source__in=sources)}
        return np.array([rows[n].start_ms / 1000 + rows[n].correction - t for n, t in fake.truth.items() if n in rows])

    def test_hour_by_hour_gives_true_time(self):
        fake = self.fake(system_error=.05)
        fake.snapshots(T0, self.hour(3))
        fake.recordings(T0, self.hour(3))
        for i in range(1, 4):
            tc.calibrate_hour(self.root, now=self.hour(i, 30))
        errors = self.errors(fake)
        self.assertEqual(len(errors), len(fake.truth))
        self.assertLess(abs(errors).max(), 50e-6)
        rates = RecordingTime.objects.values_list('sample_rate', flat=True)
        self.assertLess(max(abs(r - RATE * (1 + 5e-6)) for r in rates), .1)

        row = TimeStatistics.objects.get(hour=self.hour(1))
        self.assertAlmostEqual(row.sample_offset, 3.9 + 5e-6 * 5700, delta=.002)
        self.assertAlmostEqual(row.drift, 5, delta=.5)
        self.assertAlmostEqual(row.system_offset, .05, delta=.06)
        self.assertEqual(row.recordings, row.recordings_gps)

        # Nocni kontrola od zacatku dojde ke stejnym opravam
        result = tc.check_day(T0, self.root, now=self.hour(3, 30))
        self.assertEqual(result['errors'], {})
        self.assertEqual(result['stations'][NAME]['corrected_differences'], 0)
        self.assertLess(abs(self.errors(fake)).max(), 50e-6)
        marks = TimeMark.objects.count()
        self.assertEqual(marks, len({(m.recording_id, m.utc) for m in TimeMark.objects.all()}))

    def test_old_day_leaves_readings_of_other_months(self):
        fake = self.fake()
        for day in (0, 30):
            fake.snapshots(T0 + timedelta(days=day), self.hour(24 * day + 2))
        station = Station.objects.get(pk=NAME)
        tc.sync_readings(station, tc.find_station_dirs(self.root)[NAME],
                         T0 + timedelta(days=30), self.hour(24 * 30 + 2))
        others = set(ClockReading.objects.values_list('pk', flat=True))
        self.assertTrue(others)
        tc.check_day(T0, self.root, now=T0 + timedelta(days=100))
        tc.check_day(T0 + timedelta(days=2), self.root, now=T0 + timedelta(days=100))
        self.assertEqual(set(ClockReading.objects.values_list('pk', flat=True)) & others, others)
        self.assertFalse(ClockReading.objects.filter(start_ms__lt=tc.to_ms(T0 + timedelta(hours=2))).exists())

    def test_known_marks_are_not_read_again(self):
        fake = self.fake()
        fake.snapshots(T0, self.hour(2))
        fake.recordings(T0, self.hour(1))
        tc.calibrate_hour(self.root, now=self.hour(1, 30))
        for directory, _, names in os.walk(os.path.join(fake.dir, 'meteors')):
            for name in names:
                if name.endswith('_raws.fits'):     # stejna velikost, ale bez dat
                    path = os.path.join(directory, name)
                    size = os.path.getsize(path)
                    os.truncate(path, 0)
                    os.truncate(path, size)
        fake.recordings(self.hour(1), self.hour(2))
        tc.calibrate_hour(self.root, now=self.hour(2, 30))
        errors = self.errors(fake)
        self.assertEqual(len(errors), len(fake.truth))
        self.assertLess(abs(errors).max(), 50e-6)

    def test_restart_does_not_mix_corrections(self):
        for offset in (0.0, 3.5):       # velky skok a skok pod rozlisenim DATE
            with self.subTest(offset=offset):
                RecordingTime.objects.all().delete()
                ClockReading.objects.all().delete()
                ClockSegment.objects.all().delete()
                with tempfile.TemporaryDirectory() as root:
                    fake = FakeStation(root)
                    fake.restart(T0 - timedelta(minutes=5), 3.9)
                    fake.snapshots(T0, self.hour(1))
                    fake.recordings(T0, self.hour(1), every=240)
                    fake.restart(self.hour(1, 2), offset)
                    fake.snapshots(self.hour(1, 2), self.hour(2))
                    fake.recordings(self.hour(1, 2), self.hour(2), every=240)
                    tc.calibrate_hour(root, now=self.hour(1, 30))
                    tc.calibrate_hour(root, now=self.hour(2, 30))
                    self.assertEqual(ClockSegment.objects.count(), 2)
                    errors = self.errors(fake)
                    self.assertEqual(len(errors), len(fake.truth))
                    self.assertLess(abs(errors).max(), 50e-6)

    def test_late_written_snapshot_is_not_a_restart(self):
        fake = self.fake()
        fake.snapshots(T0, self.hour(1))
        tc.sync_readings(self.station, [fake.dir], T0, self.hour(1))
        readings = np.array(sorted(ClockReading.objects.values_list('start_ms', 'rows', 'written')), float)
        for late in (1, 2):
            for i in range(len(readings)):
                changed = readings.copy()
                changed[i, 2] += late
                self.assertEqual(len(tc.split_segments(changed.tolist(), .89)), 1, (late, i))
        # Skutecny skok se pozna, i kdyz mrizka FFT nahodou navazuje
        moved = readings.copy()
        moved[30:, 2] += 3
        self.assertEqual([len(s) for s in tc.split_segments(moved.tolist(), .89)], [30, len(readings) - 30])

    def test_snapshot_start_from_calibrated_clock(self):
        fake = self.fake()
        fake.snapshots(T0, self.hour(1))
        fake.recordings(T0, self.hour(1))
        paths = sorted(glob.glob(os.path.join(fake.dir, 'snapshots/*/*/*/*/*.fits')))
        by_date, by_clock = [], []
        for errors in (by_date, by_clock):
            for i, path in enumerate(paths):
                rows, written = tc._read_snapshot_header(path)
                header = {'NAXIS2': rows, 'DATE': tc.to_datetime(written).strftime('%Y-%m-%dT%H:%M:%S')}
                start, _ = snapshot_time(header, self.station, os.path.basename(path))
                first = int(np.ceil((T0.timestamp() - fake.utc0) / ROW))
                errors.append(start.timestamp() - fake.utc(first + i * SNAPSHOT_ROWS))
            tc.calibrate_hour(self.root, now=self.hour(1, 30))
        self.assertLess(np.abs(by_date).max(), .52)
        self.assertLess(abs(np.median(by_date)), .1)
        self.assertLess(np.abs(by_clock).max(), .005)
        # Po restartu se oprava z predchoziho behu nepouzije
        header['DATE'] = '2026-08-12T20:30:00'
        start, _ = snapshot_time(header, self.station, f'20260812202905000_{NAME}_snap.fits')
        self.assertEqual(start, snapshot_time(header, self.station)[0])

    def test_marks_off_utc_leave_time_from_ntp(self):
        fake = self.fake(mark_phase=5.1)
        fake.snapshots(T0, self.hour(2))
        when = T0 + timedelta(seconds=30)
        while when < self.hour(2) - timedelta(minutes=2):
            fake.recording(when, seconds=8)
            when += timedelta(seconds=251)
        tc.check_day(T0, self.root, now=self.hour(3))
        self.assertEqual(set(RecordingTime.objects.values_list('source', flat=True)), {'ntp'})
        self.assertLess(abs(self.errors(fake, ['ntp'])).max(), .1)
        row = TimeStatistics.objects.get(hour=T0)
        self.assertFalse(row.marks_on_utc)
        self.assertAlmostEqual(row.system_offset, -4.9, delta=.1)

    def test_station_without_marks_uses_system_time(self):
        fake = self.fake(marks=False)
        fake.snapshots(T0, self.hour(1))
        fake.recordings(T0, self.hour(1))
        tc.calibrate_hour(self.root, now=self.hour(1, 30))
        self.assertEqual(set(RecordingTime.objects.values_list('source', flat=True)), {'ntp'})
        self.assertLess(abs(self.errors(fake, ['ntp'])).max(), .15)
        self.assertFalse(RecordingTime.objects.filter(final=True).exists())

    def test_quick_estimate_is_replaced_by_calibration(self):
        fake = self.fake()
        fake.snapshots(T0, self.hour(2))
        fake.recordings(T0, self.hour(1))
        tc.calibrate_hour(self.root, now=self.hour(1, 30))
        name = fake.recording(self.hour(1, 40))
        event = self.event(name)
        tc.estimate_new_events(self.station, [fake.dir], now=self.hour(1, 50))
        event.refresh_from_db()
        self.assertEqual((event.time_source, event.corrected_time_flag), ('estimate', False))
        self.assertLess(abs(event.corrected_start_time.timestamp() - fake.truth[name]), event.time_error)

        original = event.obs_start_time
        tc.calibrate_hour(self.root, now=self.hour(2, 30))
        event.refresh_from_db()
        self.assertIn(event.time_source, ('gps', 'gps_interp'))
        self.assertTrue(event.corrected_time_flag)
        self.assertEqual(event.obs_start_time, original)
        self.assertLess(abs(event.corrected_start_time.timestamp() - fake.truth[name]), 1e-4)

    def test_estimate_after_restart_does_not_use_old_offset(self):
        fake = self.fake()
        fake.snapshots(T0, self.hour(1))
        fake.recordings(T0, self.hour(1))
        tc.calibrate_hour(self.root, now=self.hour(1, 30))
        fake.restart(self.hour(1, 31), 0.0)
        early = self.event(fake.recording(self.hour(1, 32)))
        fake.snapshots(self.hour(1, 31), self.hour(1, 34))
        tc.estimate_new_events(self.station, [fake.dir], now=self.hour(1, 35))
        early.refresh_from_db()
        self.assertIsNone(early.time_source)            # restart jeste neni jisty
        fake.snapshots(self.hour(1, 34), self.hour(1, 50))
        tc.estimate_new_events(self.station, [fake.dir], now=self.hour(1, 50))
        early.refresh_from_db()
        self.assertLess(abs(early.corrected_start_time.timestamp() - list(fake.truth.values())[-1]), 1)

    def test_late_events_are_calibrated_once(self):
        fake = self.fake()
        fake.snapshots(T0, self.hour(1))
        fake.recordings(T0, self.hour(1))
        event = self.event(list(fake.truth)[2])
        lost = self.event(f'{T0:%Y%m%d%H}4500000_{NAME}')      # soubor uz v ulozisti neni
        now = T0 + timedelta(days=3)
        self.assertEqual(tc.calibrate_late_events(self.root, now), [T0.replace(hour=0)])
        event.refresh_from_db()
        lost.refresh_from_db()
        self.assertIn(event.time_source, ('gps', 'gps_interp'))
        self.assertEqual(lost.time_source, 'none')
        self.assertEqual(tc.calibrate_late_events(self.root, now), [])

    def test_statistics_api(self):
        for i in range(3):
            TimeStatistics.objects.create(station=self.station, hour=self.hour(i), sample_offset=i)
        url = '/api/v1/timeStatistics/'
        latest = self.client.get(url).json()
        self.assertEqual([(r['station'], r['sample_offset']) for r in latest], [(NAME, 2.0)])
        rows = self.client.get(url, {'station': NAME, 'from': '2026-08-12T19:00:00Z', 'to': '2026-08-13T00:00'}).json()
        self.assertEqual([r['sample_offset'] for r in rows], [1.0, 2.0])
        self.assertEqual(self.client.get(url, {'station': NAME, 'from': 'x'}).status_code, 400)

    def test_tasks_are_scheduled_with_own_timeout(self):
        from django.apps import apps
        Schedule.objects.all().delete()
        apps.get_app_config('rtbolidozor_backend').ready()
        schedule = Schedule.objects.get(func='rtbolidozor_backend.tasks.calibrate_time')
        self.assertEqual((schedule.schedule_type, schedule.next_run.minute), (Schedule.HOURLY, 30))
        self.assertIn('timeout', schedule.kwargs)
        self.assertEqual(Schedule.objects.filter(func__endswith='check_time_calibration').count(), 1)


class RecordingTimeName:
    def __init__(self, name):
        self.seconds = tc.to_ms(tc.parse_file_time(name)) / 1000


class SnapshotTimeTest(TestCase):
    HEADER = {'DATE': '2026-12-27T10:01:01', 'NAXIS2': 351, 'CDELT2': 1000 * ROW}

    def test_start_is_before_write_time(self):
        start, duration = snapshot_time(self.HEADER, Station(write_delay=.89))
        self.assertAlmostEqual(duration, 59.904, places=3)
        # Zapis mohl skoncit kdykoli mezi 10:01:01 a 10:01:02
        self.assertAlmostEqual(start.timestamp(), datetime(2026, 12, 27, 10, 1, 1, 500000, tzinfo=timezone.utc).timestamp()
                               - 59.904 - .89, places=3)

    def test_old_snapshots_are_fixed_once(self):
        observatory = Observatory.objects.create(identifier='OBS', name='OBS', location='', latitude=0, longitude=0)
        station = Station.objects.create(identifier=NAME, name=NAME, observatory=observatory)
        written = datetime(2026, 12, 27, 10, 1, 1, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as root:
            snapshots = []
            for i, exists in enumerate((True, True, False)):
                path = os.path.join(root, f'{i}_snap.fits')
                if exists:
                    image = fits.ImageHDU(np.zeros((351, 2), 'u1'), fits.Header({'DATE': self.HEADER['DATE']}))
                    fits.HDUList([fits.PrimaryHDU(), image]).writeto(path)
                file = File.objects.create(name=f'{i}_snap.fits', file_path=path)
                snapshots.append(Snapshot.objects.create(
                    snap_file=file, station=station, timestamp=written, duration=OLD_DURATION))
            storage = 'rtbolidozor_backend.snapshot_times.find_station_dirs'
            with patch(storage, return_value={}), self.assertRaises(RuntimeError):
                fix_old_snapshots(batch=1)      # nejnovejsi soubor chybi a uloziste je prazdne
            with patch(storage, return_value={NAME: [root]}):
                with self.assertRaises(KeyboardInterrupt):
                    fix_old_snapshots(batch=1, pause=0, busy=Mock(side_effect=[False, False, KeyboardInterrupt]))
                progress = CachedStats.objects.get(key='snapshot_time_fix').data
                self.assertEqual((progress['fixed'], progress['failed'], progress['done']), (1, 1, False))
                # Pocka, az skonci dulezitejsi uloha, a pokracuje dal
                with patch('rtbolidozor_backend.management.commands.fix_snapshot_times.busy',
                           side_effect=[True, True, False, False]) as busy, \
                        patch('rtbolidozor_backend.snapshot_times.time.sleep'):
                    call_command('fix_snapshot_times')
                self.assertEqual(busy.call_count, 4)
                progress = CachedStats.objects.get(key='snapshot_time_fix').data
                self.assertEqual((progress['fixed'], progress['failed'], progress['done']), (2, 1, True))
        for snapshot in snapshots:
            snapshot.refresh_from_db()
        self.assertEqual(snapshots[0].timestamp, snapshot_time(self.HEADER, station)[0])
        self.assertEqual(snapshots[2].timestamp, written)

    def test_old_and_fixed_snapshots_line_up(self):
        observatory = Observatory.objects.create(identifier='OBS', name='OBS', location='', latitude=0, longitude=0)
        start = datetime(2026, 12, 27, 10, 0, 0, tzinfo=timezone.utc)
        for name, fixed in (('OLD-R1', False), ('NEW-R1', True)):
            station = Station.objects.create(identifier=name, name=name, observatory=observatory)
            for minute in range(-10, 11):
                when = start + timedelta(minutes=minute)
                if not fixed:
                    when += timedelta(seconds=USUAL_DURATION + station.write_delay - .5)
                Snapshot.objects.create(
                    snap_file=File.objects.create(name=f'{name}{minute}', file_path=f'/{name}{minute}'),
                    station=station, timestamp=when, duration=USUAL_DURATION if fixed else OLD_DURATION)
        for second in (0, 1, 31, 59):
            asked = start + timedelta(seconds=second)
            columns = {c['station_info']['identifier']: [(s['timestamp'], s['duration']) for s in c['snapshots']]
                       for c in self.client.get(f'/api/v1/snapshots/{asked:%Y-%m-%dT%H:%M:%S}+00:00/').json()}
            self.assertEqual(len(columns['NEW-R1']), 4)
            self.assertEqual(columns['OLD-R1'], columns['NEW-R1'])
            # Web posila cas bez pasma
            answer = self.client.get(f'/api/v1/snapshots/{asked:%Y%m%dT%H%M%S}/')
            self.assertEqual(answer.status_code, 200)
            self.assertEqual({c['station_info']['identifier']: [(s['timestamp'], s['duration']) for s in c['snapshots']]
                              for c in answer.json()}, columns)
        self.assertEqual(len(snapshots_between(start, start)), 2)
