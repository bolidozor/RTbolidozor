"""Mereni hlavy bez znalosti drahy a balicky pro reporty, na umelych zaznamech."""
import json
import os
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import numpy as np
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from rtbolidozor_backend import head_echo, reports, tasks
from rtbolidozor_backend.gmn_doppler import GRAVES_OFFSET, RATE
from rtbolidozor_backend.models import (CachedStats, Event, File, MultiStationEvent, Observatory, RecordingTime,
                                        Station)

T0 = datetime(2026, 12, 12, 0, 54, 41, tzinfo=timezone.utc)


def echo(rate, seconds, crossing, slope, level=.6, seed=1):
    """Sum, klesajici ozvena hlavy od 2,8 kHz a po bode odrazu stopa na nosne."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(rate * seconds)) / rate
    signal = rng.normal(size=len(t)) + 1j * rng.normal(size=len(t))
    head = (t < crossing) & (t > crossing - 2800 / slope)
    scale = level * np.sqrt(rate / RATE)
    return signal + head * scale * np.exp(-1j * np.pi * slope * (t - crossing) ** 2) + (t >= crossing) * 2 * scale


class HeadEchoTest(SimpleTestCase):
    def test_all_methods_agree_with_the_real_slope(self):
        for slope in (5200, 8800, 13000):
            signal = echo(RATE, 3, 1.5, slope)
            line, noise = head_echo.find_head(signal)
            self.assertIsNotNone(line, slope)
            self.assertGreater(line.strength, 1.4 * noise)
            tracks = head_echo.measure(signal, line)
            self.assertEqual(set(tracks), set(head_echo.METHODS))
            for method, track in tracks.items():
                self.assertAlmostEqual(track.slope / slope, 1, delta=.03, msg=method)
                self.assertAlmostEqual(track.crossing, 1.5, delta=.004, msg=method)

    def test_noise_and_a_trail_without_a_head_are_not_a_head(self):
        for seed in range(4):
            self.assertIsNone(head_echo.find_head(echo(RATE, 3, 1.5, 8800, level=0, seed=seed))[0])
        t = np.arange(int(3 * RATE)) / RATE
        self.assertIsNone(head_echo.find_head(echo(RATE, 3, 1.5, 8800, level=0) + (t > 1.5) * 3)[0])

    def test_short_recording(self):
        self.assertEqual(head_echo.find_head(np.ones(100, complex)), (None, None))


class PackageTest(TestCase):
    CROSSINGS = {'AAA-R1': 1.40, 'BBB-R1': 1.45, 'CCC-R1': 1.43}

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.target = os.path.join(self.directory, 'multibolids')
        for name, value in (('REPORTS_DIR', self.target), ('STORAGE_PROOF', self.directory)):
            patcher = patch.object(reports, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def multibolid(self, when=T0, silent=('CCC-R1',), status='precise'):
        events = []
        for i, (name, crossing) in enumerate(self.CROSSINGS.items()):
            observatory, _ = Observatory.objects.get_or_create(identifier=name[:3], defaults={
                'name': name, 'location': '', 'latitude': 49, 'longitude': 14 + i})
            station, _ = Station.objects.get_or_create(identifier=name, defaults={
                'name': name, 'location': '', 'observatory': observatory})
            signal = echo(96000, 3, crossing, 8800, level=0 if name in silent else .6, seed=i)
            signal *= np.exp(2j * np.pi * GRAVES_OFFSET / 96000 * np.arange(len(signal)))
            base = f'{when:%Y%m%d%H%M%S}000_{name}'
            path = os.path.join(self.directory, f'{base}_raws.fits')
            with open(path, 'wb') as f:
                f.write(b' ' * 2880 + np.stack([signal.real, signal.imag], 1).astype('>f4').tobytes() + b'\0' * 2880)
            events.append(Event.objects.create(
                raw_file=File.objects.create(name=f'{base}_raws.fits', hash='', file_path=path), station=station,
                obs_start_time=when, corrected_start_time=when, time_source='gps', time_error=3e-6, duration=1))
            RecordingTime.objects.create(name=base, station=station, start_ms=int(when.timestamp() * 1000),
                                         samples=len(signal), correction=0, sample_rate=96000, source='gps')
        multibolid = MultiStationEvent.objects.create(timestamp=when, status=status, changed_at=when)
        multibolid.events.set(events)
        MultiStationEvent.objects.filter(pk=multibolid.pk).update(timestamp=when)
        return MultiStationEvent.objects.get(pk=multibolid.pk)

    def read(self, multibolid):
        with open(os.path.join(self.target, reports.directory(multibolid), 'report.json')) as f:
            return json.load(f)

    def test_package_without_cameras(self):
        multibolid = self.multibolid()
        address = '/api/v1/multiStationEvent/'
        self.assertIsNone(self.client.get(address, {'id': multibolid.pk}).json()['results'][0]['report'])
        self.assertTrue(reports.make(multibolid))
        self.assertFalse(reports.make(multibolid))      # nic se nezmenilo

        content = self.read(multibolid)
        self.assertEqual(content['zero'], '2026-12-12T00:54:42+00:00')
        self.assertIsNone(content['cameras'])
        first, second, silent = content['stations']
        self.assertIsNone(silent['head'])
        for station in (first, second):
            crossing = station['head']['methods']['iq']['crossing']
            self.assertAlmostEqual(crossing, self.CROSSINGS[station['station']] - 1, delta=.004)
        folder = os.path.join(self.target, reports.directory(multibolid))
        expected = {'report.json'} | {name for s in content['stations'] for name in s['pictures']['files'].values()}
        self.assertEqual(set(os.listdir(folder)), expected)

        link = self.client.get(address, {'id': multibolid.pk}).json()['results'][0]['report']
        self.assertRegex(link, rf'^/storage/multibolids/2026/12/{multibolid.pk}/report\.json\?v=\d+$')
        self.assertNotIn('report', self.client.get(address).json()['results'][0])

        RecordingTime.objects.filter(station='AAA-R1').update(correction=.01)
        self.assertTrue(reports.make(multibolid))

    def test_missing_recordings_leave_the_station_without_pictures(self):
        multibolid = self.multibolid()
        for name in os.listdir(self.directory):
            if name.endswith('_raws.fits') and 'BBB' not in name:
                os.remove(os.path.join(self.directory, name))
        reports.make(multibolid)
        self.assertEqual([bool(s['pictures']) for s in self.read(multibolid)['stations']], [False, True, False])

    def test_new_ones_first_then_history_from_the_newest(self):
        now = T0 + timedelta(days=10)
        old = [self.multibolid(T0 - timedelta(days=d)) for d in (2, 1, 3)]
        self.multibolid(T0 - timedelta(days=4), status='preliminary')
        made = []
        with patch.object(reports, 'make', lambda m: made.append(m.pk) or True):
            reports.make_recent(now=now)
            self.assertEqual(made, [old[1].pk, old[0].pk, old[2].pk])
            made.clear()
            self.assertEqual(reports.make_recent(now=now)['made'], 0)
            MultiStationEvent.objects.filter(pk=old[0].pk).update(changed_at=now)
            reports.make_recent(now=now)
            self.assertEqual(made, [old[0].pk])

    def test_history_continues_where_it_stopped_and_survives_a_failure(self):
        events = [self.multibolid(T0 - timedelta(days=d)) for d in range(3)]
        with patch.object(reports, 'make', side_effect=[ValueError('spatny soubor'), True, True]):
            with patch.object(reports.time, 'monotonic', side_effect=[0, 0, 0, 2000, 2000]):
                counts = reports.make_recent(budget=1000, now=T0 + timedelta(days=1))
            self.assertEqual((counts['made'], counts['failed']), (0, 1))
            self.assertEqual(datetime.fromisoformat(CachedStats.objects.get(key='reports').data['history']), events[0].timestamp)
            self.assertEqual(reports.make_recent(now=T0 + timedelta(days=1))['made'], 2)

    def test_nothing_is_written_without_the_storage(self):
        self.multibolid()
        with patch.object(reports, 'STORAGE_PROOF', '/neni'), self.assertRaises(RuntimeError):
            reports.make_recent()
        self.assertFalse(os.path.exists(self.target))


class TaskTest(SimpleTestCase):
    def run_task(self, code, output):
        with patch.object(tasks, '_redis') as redis, patch.object(tasks.subprocess, 'run') as run:
            redis.set.return_value = True
            run.return_value = subprocess.CompletedProcess([], code, stdout=output)
            return tasks.make_reports()

    def test_result_comes_from_the_other_process(self):
        self.assertEqual(self.run_task(0, 'Report x: ValueError\n{"made": 3}\n'), {'made': 3})
        with self.assertRaisesRegex(RuntimeError, 'uloziste'):
            self.run_task(1, 'RuntimeError: uloziste neni pripojene')

    def test_command_lowers_only_its_own_priority(self):
        with patch.object(reports, 'make_recent', return_value={'made': 0}) as make, \
                patch('os.setpriority') as priority, patch('sys.stdout'):
            call_command('make_reports', budget=5)
        make.assert_called_once_with(5)
        priority.assert_called_once()
