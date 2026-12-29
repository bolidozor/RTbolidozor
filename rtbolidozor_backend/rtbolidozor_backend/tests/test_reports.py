"""Mereni hlavy bez znalosti drahy a balicky pro reporty, na umelych zaznamech."""
import json
import os
import re
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import numpy as np
from django.core.management import call_command
from django.db import connection
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from PIL import Image

from rtbolidozor_backend import head_counts, head_echo, reports, tasks
from rtbolidozor_backend.gmn_doppler import GRAVES_OFFSET, RATE
from rtbolidozor_backend.models import (BolidozorUser, CachedStats, Event, File, GmnMatch, GmnRecording,
                                        GmnTrajectory, MultiStationEvent,
                                        Observatory, RecordingTime, Station)

T0 = datetime(2026, 12, 12, 0, 54, 41, tzinfo=timezone.utc)


def echo(rate, seconds, crossing, slope, level=.6, seed=1):
    """Sum, klesajici ozvena hlavy od 2,8 kHz a po bode odrazu stopa na nosne."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(rate * seconds)) / rate
    signal = rng.normal(size=len(t)) + 1j * rng.normal(size=len(t))
    head = (t < crossing) & (t > crossing - 2800 / slope)
    scale = level * np.sqrt(rate / RATE)
    return signal + head * scale * np.exp(-1j * np.pi * slope * (t - crossing) ** 2) + (t >= crossing) * 2 * scale


class EchoExtentTest(SimpleTestCase):
    def signal(self, seconds, pieces, level=.6):
        t = np.arange(int(RATE * seconds)) / RATE
        rng = np.random.default_rng(3)
        heard = sum(((t >= a) & (t < b)).astype(float) for a, b in pieces)
        return rng.normal(size=len(t)) + 1j * rng.normal(size=len(t)) + 2 * level * heard

    def check(self, found, begin, end):
        self.assertAlmostEqual(found[0], begin, delta=.05)
        self.assertAlmostEqual(found[1], end, delta=.05)

    def test_extent(self):
        self.check(reports.echo_extent(self.signal(6, [(1.5, 2.7)])), 1.5, 2.7)
        self.check(reports.echo_extent(self.signal(6, [(.9, 6)])), .9, 6)           # stopa pres vetsinu zaznamu
        self.check(reports.echo_extent(self.signal(6, [(1.5, 2), (2.2, 3)])), 1.5, 3)
        self.check(reports.echo_extent(self.signal(6, [(1.5, 2.7)], level=.2)), 1.5, 2.7)     # slaba stopa
        two = self.signal(6, [(1, 2), (4, 5)])
        self.check(reports.echo_extent(two, crossing=1.02), 1, 2)
        self.check(reports.echo_extent(two, crossing=4.02), 4, 5)
        self.assertIsNone(reports.echo_extent(two, crossing=3))
        self.assertIsNone(reports.echo_extent(self.signal(6, [])))
        self.assertIsNone(reports.echo_extent(self.signal(.05, [])))

    def test_direct_signal_is_not_an_echo(self):
        self.assertIsNone(reports.echo_extent(self.signal(6, [(0, 6)])))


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

    def test_slow_head_close_to_the_carrier(self):
        signal = self.short_head(3000, 450, 120)
        self.assertIsNone(head_echo.search_near(np.conj(signal), .5, .1))
        line, _ = head_echo.find_head(signal)
        self.assertTrue(line.near)
        track = head_echo.measure(signal, line)['iq']
        self.assertAlmostEqual(track.slope / 3000, 1, delta=.15)
        self.assertAlmostEqual(track.crossing, 1.5, delta=.02)

    def test_head_below_the_carrier(self):
        signal = self.short_head(10000, -120, -600)
        line, _ = head_echo.find_head(signal)
        self.assertTrue(line.near)
        self.assertGreater(line.begin, 1.49)
        self.assertAlmostEqual(head_echo.measure(signal, line)['iq'].slope / 10000, 1, delta=.15)

    def test_weak_head_is_found_with_the_help_of_another_station(self):
        signal = self.short_head(3000, 330, 120, level=.2)
        strength = head_echo.search_near(signal).strength
        with patch.object(head_echo, 'NEAR_STRENGTH', strength + 1), patch.object(
                head_echo, 'LINKED_STRENGTH', strength - 1):
            self.assertIsNone(head_echo.find_head(signal)[0])
            line, _ = head_echo.find_head(signal, 1.45, 3200)
        self.assertAlmostEqual(line.crossing, 1.5, delta=.05)

    @staticmethod
    def short_head(slope, high, low, level=.6):
        """Hlava jen mezi dvema kmitocty a od bodu odrazu v 1,5 s stopa na nosne."""
        t = np.arange(int(3 * RATE)) / RATE
        shift = slope * (1.5 - t)
        head = (shift < high) & (shift > low)
        return echo(RATE, 3, 1.5, slope, level=0) + 1.2 * (t > 1.5) + (
            head * level * np.exp(-1j * np.pi * slope * (t - 1.5) ** 2))

    def test_short_recording(self):
        self.assertEqual(head_echo.find_head(np.ones(100, complex)), (None, None))


class Storage:
    """Uloziste v docasne slozce a multibolidy s umelymi nahravkami."""
    CROSSINGS = {'AAA-R1': 1.40, 'BBB-R1': 1.45, 'CCC-R1': 1.43}
    DELAY = .0030       # [s] prepnuti GRAVES, o neco pozdeji nez po prime ceste

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.target = os.path.join(self.directory, 'multibolids')
        for name, value in (('REPORTS_DIR', self.target), ('STORAGE_PROOF', self.directory)):
            patcher = patch.object(reports, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def multibolid(self, when=T0, silent=('CCC-R1',), status='precise', switch=False):
        events = []
        for i, (name, crossing) in enumerate(self.CROSSINGS.items()):
            observatory, _ = Observatory.objects.get_or_create(identifier=name[:3], defaults={
                'name': name, 'location': '', 'latitude': 49, 'longitude': 14 + i})
            station, _ = Station.objects.get_or_create(identifier=name, defaults={
                'name': name, 'location': '', 'observatory': observatory})
            signal = echo(96000, 3, crossing, 8800, level=0 if name in silent else .6, seed=i)
            if switch and name not in silent:       # druha pulka zaznamu ma jinou amplitudu i fazi
                late = -when.timestamp() % 1.6 + self.DELAY
                signal[round((late + 1.6 * (late < crossing)) * 96000):] *= .5j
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


class PackageTest(Storage, TestCase):
    def test_package_without_cameras(self):
        multibolid = self.multibolid()
        address = '/api/v1/multiStationEvent/'
        self.assertIsNone(self.client.get(address, {'id': multibolid.pk}).json()['results'][0]['report'])
        RecordingTime.objects.filter(station='CCC-R1').update(samples=0)       # bez raws.fits se delka nezna
        found = self.client.get(address, {'id': multibolid.pk}).json()['results'][0]['recording_lengths']
        self.assertEqual(found, {str(e.pk): 3 for e in multibolid.events.exclude(station='CCC-R1')})
        RecordingTime.objects.filter(station='CCC-R1').update(samples=3 * 96000)
        self.assertTrue(reports.make(multibolid))
        self.assertFalse(reports.make(multibolid))      # nic se nezmenilo
        self.assertTrue(reports.make(multibolid, force=True))

        content = self.read(multibolid)
        self.assertEqual(content['zero'], '2026-12-12T00:54:42+00:00')
        self.assertIsNone(content['cameras'])
        first, second, silent = content['stations']
        self.assertIsNone(silent['head'])
        self.assertIsNone(silent['echo'])
        # Hlava zacina pred prusecikem a stopa trva do konce nahravky
        self.assertLess(first['echo']['begin'], first['head']['methods']['iq']['crossing'] - .1)
        self.assertAlmostEqual(first['echo']['end'], 2, delta=.06)
        self.assertFalse(first['echo']['whole'])
        for station in (first, second):
            crossing = station['head']['methods']['iq']['crossing']
            self.assertAlmostEqual(crossing, self.CROSSINGS[station['station']] - 1, delta=.004)
        folder = os.path.join(self.target, reports.directory(multibolid))
        expected = {'report.json', 'marks.json'} | {f'{name}_whole.webp' for name in self.CROSSINGS} | {
            name for s in content['stations'] for name in s['pictures']['files'].values()}
        self.assertEqual(set(os.listdir(folder)), expected)

        # Median sumu je 2 dB nad cernou a stopa u nosne nezeslabne, i kdyz trva vetsinu nahravky
        self.assertEqual(first['pictures']['decibels'], list(reports.DECIBELS))
        with Image.open(os.path.join(folder, first['pictures']['files']['spectrogram'])) as picture:
            gray = np.asarray(picture.convert('L'), float)
        self.assertAlmostEqual(np.median(gray), 255 * 2 / 34, delta=8)
        carrier = round((1 - 400 / 3900) * len(gray))
        self.assertGreater(gray[carrier - 3:carrier + 4, -20:].max(), 200)

        link = self.client.get(address, {'id': multibolid.pk}).json()['results'][0]['report']
        self.assertRegex(link, rf'^/storage/multibolids/2026/12/{multibolid.pk}/report\.json\?v=\d+$')
        self.assertNotIn('report', self.client.get(address).json()['results'][0])

        RecordingTime.objects.filter(station='AAA-R1').update(correction=.01)
        self.assertTrue(reports.make(multibolid))
        multibolid.events.remove(multibolid.events.get(station='CCC-R1'))
        self.assertTrue(reports.make(multibolid))
        self.assertFalse([name for name in os.listdir(folder) if name.startswith('CCC')])

    def test_marks_are_made_without_the_rest_of_the_report(self):
        multibolid = self.multibolid(switch=True)
        reports.make(multibolid)
        folder = os.path.join(self.target, reports.directory(multibolid))
        zero = datetime.fromisoformat(self.read(multibolid)['zero']).timestamp()

        def marks():
            with open(os.path.join(folder, 'marks.json')) as f:
                return json.load(f)
        content = marks()
        first, second, silent = content['stations']
        self.assertEqual(silent['switches'], [])
        for station in (first, second):
            switch, = station['switches']
            self.assertTrue(switch['trusted'])
            self.assertAlmostEqual((zero + switch['grid'] + .8) % 1.6, .8, delta=.001)
            self.assertAlmostEqual(switch['delay'], self.DELAY * 1000, delta=.03)
            self.assertAlmostEqual((switch['grid'] - content['first'] + .8) % 1.6, .8, delta=.001)
            self.assertIsNone(station['late'])
        with Image.open(os.path.join(folder, first['picture']['file'])) as picture:
            self.assertAlmostEqual(picture.width * 120 / RATE, 3, delta=.05)

        with patch.object(reports, 'build', side_effect=AssertionError('report se nema delat znovu')):
            self.assertFalse(reports.make(multibolid))
            for change in (lambda: os.remove(os.path.join(folder, 'marks.json')), lambda: None):
                change()
                with patch.object(reports, 'MARKS_VERSION', 2):
                    self.assertTrue(reports.make(multibolid))
                    self.assertFalse(reports.make(multibolid))
                self.assertTrue(reports.make(multibolid))
        self.assertEqual(marks()['stations'], content['stations'])
        self.assertTrue(os.path.exists(os.path.join(folder, 'AAA-R1_iq.webp')))

        # Bez GPS jeden skok nestaci, muze to byt cokoli
        Event.objects.filter(station='BBB-R1').update(time_source='ntp', time_error=.1)
        reports.make(multibolid)
        self.assertEqual([len(s['switches']) for s in marks()['stations']], [1, 0, 0])

    def test_counts_stations_with_a_measured_head(self):
        multibolid = self.multibolid()
        address = '/api/v1/multiStationEvent/'

        def counts():
            return [self.client.get(address, query).json()['results'][0]['doppler_stations']
                    for query in ({'id': multibolid.pk}, {'doppler': 1})]
        self.assertEqual(counts(), [None, None])
        reports.make(multibolid)
        self.assertEqual(counts(), [2, 2])
        path = os.path.join(self.target, reports.directory(multibolid), 'report.json')
        content = self.read(multibolid)
        for station in content['stations']:
            station['head'] = None
        with open(path, 'w') as f:
            json.dump(content, f)
        os.utime(path, (1, 1))
        self.assertEqual(counts(), [0, 0])
        with open(path, 'w') as f:
            f.write('{')
        self.assertEqual(counts(), [None, None])
        # Dlouhy seznam ani seznam bez dotazu na ulozisti nic nehleda
        for query in ({}, {'doppler': 1, 'page_size': 500}):
            self.assertNotIn('doppler_stations', self.client.get(address, query).json()['results'][0])

    def test_portal_shows_recordings_and_heads_of_gmn_matches(self):
        self.client.force_login(BolidozorUser.objects.create_user('kdokoli'))
        multibolid = self.multibolid()
        trajectory = GmnTrajectory.objects.create(
            identifier='X', time=T0, begin_latitude=49, begin_longitude=15, begin_height=100, end_latitude=49.2,
            end_longitude=15, end_height=80, initial_speed=35, average_speed=34, length=30, cameras=2)
        match = GmnMatch.objects.create(trajectory=trajectory, multibolid=multibolid, grade='probable', stations=3)
        for event in multibolid.events.all():
            # The matching found only the station where the report finds nothing
            GmnRecording.objects.create(match=match, event=event, reflection_time=T0, distance=0, height=90, azimuth=0,
                                        elevation=0, head_measured=event.station_id == 'CCC-R1')

        def shown():
            text = self.client.get('/portal/data/gmn/').content.decode()
            return re.findall('<td class="number">(.*?)</td>', text)[:2]
        self.assertEqual(shown(), ['3', 'no report yet'])
        reports.make(multibolid)
        self.assertEqual(shown(), ['3', '2'])
        multibolid.events.remove(multibolid.events.get(station='CCC-R1'))
        reports.make(multibolid)
        self.assertEqual(shown(), ['3', '3'])       # no longer in the report
        GmnMatch.objects.update(multibolid=None)
        self.assertEqual(shown(), ['3', '1'])
        GmnRecording.objects.update(head_measured=False)
        self.assertEqual(shown(), ['3', '0'])

    def test_missing_recordings_leave_the_station_without_pictures(self):
        multibolid = self.multibolid()
        for name in os.listdir(self.directory):
            if name.endswith('_raws.fits') and 'BBB' not in name:
                os.remove(os.path.join(self.directory, name))
        reports.make(multibolid)
        self.assertEqual([bool(s['pictures']) for s in self.read(multibolid)['stations']], [False, True, False])

    def run_recent(self, **options):
        """Pusti make_recent s nahradou za mereni; vraci (pocty, udelane multibolidy)."""
        made = []

        def make(multibolid):
            made.append(multibolid.pk)
            folder = os.path.join(self.target, reports.directory(multibolid))
            os.makedirs(folder, exist_ok=True)
            for name in ('report.json', 'marks.json', 'AAA-R1_iq.webp'):
                with open(os.path.join(folder, name), 'w') as f:
                    f.write('{}')
            return True
        with patch.object(reports, 'make', make):
            return reports.make_recent(**options), made

    def test_newest_first_also_among_changed_ones(self):
        old = [self.multibolid(T0 - timedelta(days=d)) for d in (2, 1, 3)]
        self.multibolid(T0 - timedelta(days=4), status='preliminary')
        self.assertEqual(self.run_recent()[1], [old[1].pk, old[0].pk, old[2].pk])
        self.assertEqual(self.run_recent()[1], [])
        now = datetime.now(timezone.utc)
        MultiStationEvent.objects.filter(pk__in=[old[2].pk, old[0].pk]).update(changed_at=now)
        self.assertEqual(self.run_recent()[1], [old[0].pk, old[2].pk])

    def test_report_without_marks_waits_for_them(self):
        multibolid = self.multibolid()
        self.run_recent()
        os.remove(os.path.join(self.target, reports.directory(multibolid), 'marks.json'))
        self.assertEqual(self.run_recent()[1], [multibolid.pk])
        self.assertEqual(self.run_recent()[1], [])

    def test_what_did_not_fit_waits_and_a_failure_is_not_repeated_at_once(self):
        events = [self.multibolid(T0 - timedelta(days=d)) for d in range(3)]
        clock = Mock(monotonic=Mock(return_value=0))

        def make(multibolid):
            clock.monotonic.return_value = 2000
            raise ValueError('spatny soubor')
        with patch.object(reports, 'make', make), patch.object(reports, 'time', clock):
            counts = reports.make_recent(budget=1000)
        self.assertEqual((counts['made'], counts['failed'], counts['waiting']), (0, 1, 2))
        self.assertEqual(self.run_recent()[1], [events[1].pk, events[2].pk])
        later = datetime.now(timezone.utc) + timedelta(days=2)
        self.assertEqual(self.run_recent(now=later)[1], [events[0].pk])
        self.assertEqual(CachedStats.objects.get(key='reports').data['failed'], {})

    def test_change_of_the_match_or_version_makes_it_again(self):
        multibolid, other = self.multibolid(), self.multibolid(T0 - timedelta(days=1))
        self.run_recent()
        trajectory = GmnTrajectory.objects.create(
            identifier='t', time=T0, begin_latitude=48, begin_longitude=12, begin_height=100, end_latitude=48,
            end_longitude=12.5, end_height=90, initial_speed=60, average_speed=59, length=40, cameras=3)
        GmnMatch.objects.create(trajectory=trajectory, multibolid=multibolid, grade='confirmed', stations=3,
                                inputs='a', outside_optical=False)
        self.assertEqual(self.run_recent()[1], [multibolid.pk])
        self.assertEqual(self.run_recent()[1], [])
        GmnMatch.objects.update(inputs='b')
        self.assertEqual(self.run_recent()[1], [multibolid.pk])
        trajectory.delete()     # GMN tuhle drahu uz nema
        self.assertEqual(self.run_recent()[1], [multibolid.pk])
        self.assertEqual(self.run_recent()[1], [])
        with patch.object(reports, 'VERSION', reports.VERSION + 1):
            self.assertEqual(self.run_recent()[1], [multibolid.pk, other.pk])
            self.assertEqual(self.run_recent()[1], [])

    def test_cancelled_and_moved_packages_are_removed(self):
        cancelled, moved, kept = [self.multibolid(T0 - timedelta(days=d)) for d in range(3)]
        self.run_recent()
        foreign = os.path.join(self.target, '2026/12/poznamky.txt')
        open(foreign, 'w').close()
        other = os.path.join(self.target, '2026/12/moje-dalsi-slozka-s-necim-jinym')
        os.mkdir(other)
        before = {m.pk: os.path.join(self.target, reports.directory(m)) for m in (cancelled, moved, kept)}
        MultiStationEvent.objects.filter(pk=cancelled.pk).update(status='cancelled')
        MultiStationEvent.objects.filter(pk=moved.pk).update(timestamp=T0 - timedelta(days=20))
        counts, made = self.run_recent()
        self.assertEqual((counts['removed'], made), (2, [moved.pk]))
        self.assertEqual([os.path.exists(before[m.pk]) for m in (cancelled, moved, kept)], [False, False, True])
        self.assertTrue(os.path.exists(foreign) and os.path.exists(other))
        self.assertIsNone(reports.link(cancelled))

        MultiStationEvent.objects.filter(pk=cancelled.pk).update(status='precise')      # ozil
        self.assertEqual(self.run_recent()[1], [cancelled.pk])

    def test_only_one_run_at_a_time(self):
        self.multibolid()
        # Zamek patri spojeni, takze ho drzi jine nez to testovaci
        other = connection.copy()
        self.addCleanup(other.close)
        with other.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_lock(%s)', [reports.LOCK_KEY])
        self.assertEqual(self.run_recent(), ({'skipped': 'already running'}, []))
        with other.cursor() as cursor:      # odpojeni by zamek pustilo az o chvili pozdeji
            cursor.execute('SELECT pg_advisory_unlock(%s)', [reports.LOCK_KEY])
        self.assertEqual(self.run_recent()[0]['made'], 1)

    def test_nothing_is_written_without_the_storage(self):
        self.multibolid()
        with patch.object(reports, 'STORAGE_PROOF', '/neni'), self.assertRaises(RuntimeError):
            reports.make_recent()
        self.assertFalse(os.path.exists(self.target))


class ProcessesTest(Storage, TransactionTestCase):
    """Vypocetni procesy maji vlastni spojeni, takze vidi jen data ulozena mimo transakci."""

    def test_events_are_shared_among_processes(self):
        multibolids = [self.multibolid(T0 - timedelta(days=d)) for d in range(3)]
        environment = {'REPORTS_DIR': self.target, 'DJANGO_DATABASE_NAME': connection.settings_dict['NAME']}
        with patch.dict(os.environ, environment):
            counts = reports.make_recent(processes=2)
        self.assertEqual((counts['made'], counts['failed'], counts['waiting'], counts['processes']), (3, 0, 0, 2))
        for multibolid in multibolids:
            self.assertEqual(self.read(multibolid)['id'], str(multibolid.pk))
        self.assertEqual(reports.make_recent(processes=2)['made'], 0)

    def at_once(self, function):
        """Vysledky funkce spustene dvakrat naraz, pokazde s vlastnim spojenim s databazi."""
        together = threading.Barrier(2)

        def run(_):
            try:
                connection.ensure_connection()
                together.wait()
                return function()
            finally:
                connection.close()
        with ThreadPoolExecutor(2) as pool:
            return list(pool.map(run, range(2)))

    def test_two_runs_at_once_make_every_report_once(self):
        for d in range(2):
            self.multibolid(T0 - timedelta(days=d))
        built = []
        build = reports.build
        with patch.object(reports, 'build', lambda m, *rest: built.append(m.pk) or build(m, *rest)):
            results = self.at_once(reports.make_recent)
        self.assertCountEqual([r.get('made') for r in results], [2, None])
        self.assertIn({'skipped': 'already running'}, results)
        self.assertEqual(len(built), len(set(built)))

    def test_one_report_is_not_made_twice_at_once(self):
        multibolid = self.multibolid()
        self.assertCountEqual(self.at_once(lambda: reports.make(multibolid)), [True, None])
        self.assertFalse([n for n in os.listdir(os.path.join(self.target, reports.directory(multibolid))) if 'part' in n])
        self.assertFalse(reports.make(multibolid))      # zamek je zase volny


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
                patch.object(head_counts, 'update') as count, patch('os.setpriority') as priority, patch('os.sched_setaffinity') as cores, \
                patch.dict(os.environ), patch('sys.stdout'):
            call_command('make_reports', budget=5, processes=3)
        make.assert_called_once_with(5, processes=3)
        count.assert_called_once_with()
        priority.assert_called_once()
        cores.assert_called_once_with(0, range(os.cpu_count()))
