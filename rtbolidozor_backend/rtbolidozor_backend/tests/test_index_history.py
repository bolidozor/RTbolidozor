"""Indexing of older data and the check of the regular indexing."""
import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import numpy as np
from astropy.io import fits
from django.test import TestCase
from django_q.models import Task

from rtbolidozor_backend import index_history, station_status, tasks
from rtbolidozor_backend.models import CachedStats, Event, File, Observatory, Snapshot, Station

DAY = date(2026, 5, 31)
NOW = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)


class Storage(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name
        patcher = patch.object(station_status, 'STORAGE_ROOT', self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.observatory = Observatory.objects.create(identifier='OBS', name='', location='', latitude=49, longitude=14)
        self.station = self.make_station('OBS-R1')

    def make_station(self, name, status='active'):
        return Station.objects.create(identifier=name, name=name, location='', observatory=self.observatory, status=status)

    def write(self, when, kind='met', station='OBS-R1', broken=False, uploaded=None, **header):
        folder = {'met': 'meteors', 'snap': 'snapshots'}[kind]
        name = f'{when:%Y%m%d%H%M%S}000_{station}_{kind}.fits'
        path = f'{self.root}/OBS/{station}/{folder}/{when:%Y/%m/%d/%H}/{name}'
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if broken:
            open(path, 'w').close()
        else:
            image = fits.ImageHDU(np.zeros((351, 2), 'u1'), fits.Header({'DATE': f'{when:%Y-%m-%dT%H:%M:%S}', **header}))
            fits.HDUList([fits.PrimaryHDU(), image]).writeto(path)
        if uploaded:
            os.utime(path, (uploaded.timestamp(),) * 2)
        return name

    def at(self, day, hour=3, minute=0):
        return datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone.utc)


class IndexDayTest(Storage):
    def test_adds_only_what_is_missing(self):
        met = self.write(self.at(DAY), DURATION=1.5)
        snap = self.write(self.at(DAY, 4), 'snap')
        self.write(self.at(DAY, 5), broken=True)
        self.write(self.at(DAY), station='UNKNOWN-R1')
        result = index_history.index_day(DAY)
        self.assertEqual((result['files'], result['added'], result['unreadable'], result['stations']), (3, 2, 1, ['OBS-R1']))
        event = Event.objects.get()
        self.assertEqual((event.met_file.name, event.raw_file.name, event.duration, event.obs_start_time),
                         (met, met.replace('_met', '_raws'), 1.5, self.at(DAY)))
        self.assertIsNone(event.time_source)        # nothing else starts to work on it
        self.assertTrue(event.met_file.indexed)
        self.assertEqual(Snapshot.objects.get().snap_file.name, snap)
        self.assertEqual(index_history.index_day(DAY)['added'], 0)
        self.assertEqual(Event.objects.count(), 1)

    def test_the_same_result_as_the_regular_indexing(self):
        self.write(self.at(DAY), DURATION=1.5, PEAKFREQ=26500.0)
        self.write(self.at(DAY, 4), 'snap')
        index_history.index_day(DAY)

        def rows():
            return (list(Event.objects.values_list('met_file__name', 'raw_file__name', 'raw_file__online', 'met_file__hash', 'duration',
                                                   'peak_frequency', 'magnitude', 'obs_start_time', 'station')),
                    list(Snapshot.objects.values_list('snap_file__name', 'snap_file__hash', 'timestamp', 'duration', 'station')))
        new = rows()
        Event.objects.all().delete()
        Snapshot.objects.all().delete()
        File.objects.all().delete()
        real_glob = tasks.glob2.glob
        with patch.object(tasks.glob2, 'glob', lambda p: real_glob(f'{self.root}/*/*' if p == '/storage/*/*' else p)):
            tasks._file_index(date_from=self.at(DAY), date_to=self.at(DAY))
        self.assertEqual(rows(), new)

    def test_files_that_stay_missing_are_a_failure(self):
        self.write(self.at(DAY))
        with patch.object(index_history, '_save', return_value=True), self.assertRaises(index_history.DayFailed):
            index_history.index_day(DAY)

    def test_storage_that_is_not_mounted_is_a_failure(self):
        with self.assertRaises(RuntimeError):
            index_history.index_day(DAY)


class HistoryTest(Storage):
    def state(self):
        return index_history.INDEX.row().data

    def test_goes_back_to_the_oldest_year(self):
        self.write(self.at(date(2026, 1, 2)))
        self.write(self.at(date(2000, 1, 2)))       # a station with a wrong clock
        self.write(self.at(DAY))
        result = index_history.run_index()
        self.assertEqual((result['days'], result['added'], result['next']), (151, 2, '2025-12-31'))
        self.assertEqual(self.state()['months']['2026-01']['added'], 1)
        self.assertEqual(self.state()['months']['2026-05']['days'], 31)
        self.assertLessEqual(len(self.state()['days']), index_history.KEPT_DAYS)
        self.assertIn('2026-01-01', self.state()['days'])
        self.assertTrue(index_history.INDEX.summary()['finished'])
        self.assertEqual(index_history.run_index()['days'], 0)

    def test_failed_day_is_tried_again_and_then_stops_everything(self):
        self.write(self.at(DAY))
        with patch.object(index_history, 'index_day', side_effect=index_history.DayFailed('lost')):
            for _ in range(3):
                self.assertIsNone(self.state()['paused'])
                with self.assertRaises(index_history.DayFailed):
                    index_history.run_index()
                self.assertEqual(self.state()['next'], f'{DAY}')
            self.assertIn('2026-05-31', self.state()['paused'])
            self.assertIn('skipped', index_history.run_index())
        index_history.INDEX.set_paused(None)
        self.assertGreater(index_history.run_index()['days'], 0)
        self.assertIsNone(self.state()['failure'])

    def test_pause_during_the_work_is_kept(self):
        self.write(self.at(DAY))

        def pause(day, dirs):
            index_history.INDEX.set_paused('paused by hand')
            return {'files': 0, 'added': 0, 'unreadable': 0, 'stations': []}
        with patch.object(index_history, 'index_day', side_effect=pause) as index:
            index_history.run_index()
        self.assertEqual(index.call_count, 1)
        self.assertEqual((self.state()['paused'], self.state()['next']), ('paused by hand', '2026-05-30'))

    def test_waits_while_new_files_are_not_indexed(self):
        self.write(self.at(DAY))
        now = datetime.now(timezone.utc)
        CachedStats.objects.create(key=index_history.CHECK_KEY, data={'problem': 'x', 'at': now.isoformat(), 'stations': {}})
        self.assertIn('skipped', index_history.run_index())
        CachedStats.objects.update(data={'problem': 'x', 'at': (now - timedelta(hours=3)).isoformat(), 'stations': {}})
        self.assertIn('days', index_history.run_index())


class MatchTest(Storage):
    def setUp(self):
        super().setUp()
        self.make_station('OBS-R2')
        for name in ('check_time_calibration', 'match_gmn_night'):
            patcher = patch.object(tasks, name)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        self.check_time_calibration.side_effect = self.calibrate
        self.match_gmn_night.side_effect = lambda day: {f'{day}': {'trajectories': 9, 'confirmed': 1, 'probable': 2, 'candidate': 3}}

    def calibrate(self, start, lock):
        for event in Event.objects.filter(obs_start_time__range=(start, start + timedelta(days=1))):
            event.corrected_start_time, event.time_source = event.obs_start_time, 'gps'
            event.save()
        return {'stations': {'OBS-R1': {'recordings': 5}}, 'errors': {}, 'multibolids_by_chance': {'found': 4, 'by_chance': 0}}

    def heard(self, when, *stations):
        for station in stations:
            Event.objects.create(station_id=station, obs_start_time=when)

    def indexed_to(self, day):
        row = index_history.INDEX.row()
        row.data['next'] = f'{day - timedelta(days=1)}'
        row.save()

    def test_waits_for_the_indexing(self):
        self.assertIn('not indexed', index_history.run_match()['waiting'])
        self.indexed_to(DAY)
        self.assertIn('not indexed', index_history.run_match()['waiting'])      # the day before may hold its recordings
        self.indexed_to(DAY - timedelta(days=1))
        self.assertEqual(index_history.run_match()['days'], 1)

    def test_calibrates_groups_and_matches(self):
        self.heard(self.at(DAY, 20), 'OBS-R1', 'OBS-R2')
        self.heard(self.at(DAY - timedelta(days=2), 20), 'OBS-R1')
        self.indexed_to(DAY - timedelta(days=4))
        result = index_history.run_match()
        self.assertEqual((result['days'], result['recordings'], result['multibolids'], result['matches']), (4, 5, 4, 6))
        self.check_time_calibration.assert_called_once_with(self.at(DAY, 0), lock='calibrate_2026-05')
        self.match_gmn_night.assert_called_once_with(DAY)       # one station is not enough for the other night

    def test_api_says_from_when_recordings_are_matched(self):
        since = lambda: self.client.get('/api/v1/gmnMatch/').json()['matched_since']
        self.assertEqual(since(), '2026-06-01')
        self.assertFalse(CachedStats.objects.filter(key='match_history').exists())
        self.indexed_to(DAY - timedelta(days=4))
        index_history.run_match()
        self.assertEqual(since(), f"{date.fromisoformat(index_history.MATCH.row().data['next']) + timedelta(days=1)}")
        self.assertLess(since(), '2026-06-01')

    def test_morning_belongs_to_the_night_before(self):
        self.heard(self.at(DAY, 2), 'OBS-R1', 'OBS-R2')
        self.indexed_to(DAY - timedelta(days=3))
        index_history.run_match()
        self.match_gmn_night.assert_called_once_with(DAY - timedelta(days=1))

    def test_error_of_a_station_or_of_gmn_is_a_failure(self):
        self.heard(self.at(DAY, 20), 'OBS-R1', 'OBS-R2')
        self.indexed_to(DAY - timedelta(days=4))
        self.match_gmn_night.side_effect = lambda day: {f'{day}': 'paruje ji jina uloha'}
        with self.assertRaises(index_history.DayFailed):
            index_history.run_match()
        self.check_time_calibration.side_effect = lambda start, lock: {'errors': {'OBS-R1': 'x'}}
        with self.assertRaises(index_history.DayFailed):
            index_history.run_match()
        self.assertEqual(index_history.MATCH.row().data['tries'], 2)
        self.assertIsNone(index_history.INDEX.row().data['failure'])


class CheckTest(Storage):
    def indexed(self, name):
        File.objects.create(name=name, file_path=name, hash='')

    def last_run(self, stopped):
        Task.objects.create(id='a' * 32, name='a', func='rtbolidozor_backend.tasks.file_index', started=stopped, stopped=stopped, success=True)

    def test_silent_station_is_not_a_problem(self):
        self.make_station('OBS-R2')
        self.last_run(NOW - timedelta(minutes=10))
        self.indexed(self.write(NOW - timedelta(minutes=90), uploaded=NOW - timedelta(minutes=80)))
        self.write(NOW - timedelta(minutes=20), uploaded=NOW - timedelta(minutes=15))       # its turn comes
        self.write(NOW - timedelta(hours=11), station='OBS-R2', uploaded=NOW - timedelta(hours=11))
        result = index_history.check(NOW)
        self.assertIsNone(result['problem'])
        self.assertEqual({k: s['silent'] for k, s in result['stations'].items()}, {'OBS-R1': False, 'OBS-R2': True})

    def test_file_that_waits_too_long(self):
        self.last_run(NOW - timedelta(minutes=10))
        self.write(NOW - timedelta(minutes=90), uploaded=NOW - timedelta(minutes=80))
        self.write(NOW - timedelta(minutes=95), broken=True, uploaded=NOW - timedelta(minutes=80))
        self.assertIn('OBS-R1 1', index_history.check(NOW)['problem'])
        since = CachedStats.objects.get(key=index_history.CHECK_KEY).data['since']
        self.assertEqual(index_history.check(NOW)['since'], since)
        self.assertIn('OBS-R1', index_history.indexing_problem(NOW))
        self.assertIsNone(index_history.indexing_problem(NOW + timedelta(hours=3)))

    def test_indexing_that_does_not_run(self):
        self.write(NOW - timedelta(minutes=5), uploaded=NOW)
        self.last_run(NOW - timedelta(hours=2))
        self.assertIn('10:00', index_history.check(NOW)['problem'])
        with patch.object(index_history, 'check', return_value={'problem': 'x'}), self.assertRaises(RuntimeError):
            tasks.check_indexing()
