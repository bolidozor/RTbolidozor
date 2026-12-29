"""Parovani s GMN na umelych drahach: geometrie, hledani nahravek, Doppler a API."""
import io
import os
import tempfile
import urllib.error
from contextlib import nullcontext
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import numpy as np
from django.test import SimpleTestCase, TestCase

from rtbolidozor_backend import gmn, multibolids
from rtbolidozor_backend.gmn_doppler import GRAVES_OFFSET
from rtbolidozor_backend.gmn_geometry import (doppler, ecef, height, parse_summary, path_rate, reflection,
                                              without_duplicates)
from rtbolidozor_backend.models import (CachedStats, Event, File, GmnMatch, GmnRecording, GmnTrajectory, MultiStationEvent,
                                        Observatory, RecordingTime, Station)

PLACES = {'DDMTREBIC-R4': (49.2071, 15.8759, 350.0), 'FLZ-R0': (50.1274, 12.3526, 447.0),
          'JHSPILKA-R1': (49.130, 15.001, 500.0), 'ZEBRAK-R5': (49.8737, 13.8964, 400.0)}
NIGHT = date(2026, 8, 12)
T0 = datetime(2026, 8, 12, 21, 22, 41, 300000, tzinfo=timezone.utc)
RATE = 96000


def row(identifier='20260812212241_AAAAA', when=T0, begin=(48.061, 8.572, 118.0), end=(47.480, 8.212, 90.0), speed=60.0,
        shower='PER', cameras=5):
    """Radek souhrnu GMN, jen se sloupci, ktere se ctou."""
    q = ['0'] * 86
    q[0], q[2], q[4] = identifier, when.strftime('%Y-%m-%d %H:%M:%S.%f'), shower
    q[59], q[61] = str(speed), str(speed - .5)
    q[63], q[65], q[67] = map(str, begin)
    q[69], q[71], q[73] = map(str, end)
    q[75], q[76], q[80], q[81], q[84], q[85] = '0.7', '-1.5', '40', '30', str(cameras), 'XX0001,XX0002'
    return '; '.join(q)


def trajectory(**kwargs):
    return parse_summary([row(**kwargs)])[0]


class GeometryTest(SimpleTestCase):
    def test_height_is_inverse_of_ecef(self):
        for h in (0, 90000, 140000):
            self.assertAlmostEqual(float(height(ecef(49.0, 15.0, h))), h / 1000, places=2)

    def test_reflection_is_where_the_path_does_not_change(self):
        t = trajectory()
        for place in PLACES.values():
            r = reflection(t, place)
            self.assertLess(abs(float(path_rate(t, place, r.distance))), 1e-6)
            # Pred odrazem se meteor blizi, takze je kmitocet vyssi
            before, after = doppler(t, place, [r.distance - 20, r.distance + 20], 60)
            self.assertGreater(before, 0)
            self.assertLess(after, 0)
            self.assertAlmostEqual(r.time, t.time + r.distance / (59.5 if r.distance > 0 else 60) + r.range / 299792.458, places=6)

    def test_summary_is_filtered_and_duplicates_removed(self):
        lines = ['# header', '', row(), row(identifier='B', when=T0 + timedelta(seconds=.4), cameras=9),
                 row(identifier='C', when=T0 + timedelta(seconds=5)), row(identifier='far', begin=(35.0, -110.0, 100.0)),
                 row(identifier='bad').replace('; 60.0;', '; nan;')]
        found = parse_summary(lines)
        self.assertEqual([t.identifier for t in found[:3]], ['20260812212241_AAAAA', 'B', 'C'])
        self.assertEqual([t.identifier for t in without_duplicates(found[:3])], ['B', 'C'])
        self.assertEqual((found[0].info['shower'], found[0].info['cameras']), ('PER', 5))

    def test_grades(self):
        for expected, args in (
                ('candidate', (2, False, [1.0])), ('confirmed', (3, False, [1.05, .7])), ('candidate', (3, False, [.9])),
                ('probable', (3, False, [])), ('candidate', (3, True, [])), ('probable', (4, True, [])),
                ('confirmed', (3, True, [1.0]))):
            self.assertEqual(gmn.grade(*args), expected, args)


class DownloadTest(SimpleTestCase):
    NAME = 'traj_summary_20260812_solrange_139.0-140.0.txt'

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now, self.asked, self.answers = 1_800_000_000.0, [], []     # leden 2027, noc je davno konecna
        for patched in (patch.object(gmn, 'CACHE_DIR', os.path.join(folder.name, 'gmn')),
                        patch.object(gmn.time, 'time', lambda: self.now), patch.object(gmn.time, 'sleep', self.sleep),
                        patch.object(gmn.urllib.request, 'urlopen', self.answer)):
            patched.start()
            self.addCleanup(patched.stop)

    def sleep(self, seconds):
        self.now += seconds

    def answer(self, request, timeout):
        self.asked.append((request.full_url, self.now))
        code, headers, text = self.answers.pop(0) if self.answers else (200, {}, 'x')
        if code != 200:
            raise urllib.error.HTTPError(request.full_url, code, 'x', headers, None)
        response = io.BytesIO(text.encode())
        response.headers = headers
        return response

    def times(self):
        return [when - self.asked[0][1] for _, when in self.asked]

    def test_waits_when_there_are_too_many_requests(self):
        self.answers = [(429, {'Retry-After': '90'}, ''), (429, {}, ''), (200, {}, 'data')]
        self.assertEqual(gmn._fetch('https://x/1'), 'data')
        self.assertEqual(self.times(), [0, 90, 90 + gmn.DEFAULT_PAUSE])
        self.assertEqual(gmn._retry_after({'Retry-After': gmn.formatdate(self.now + 30, usegmt=True)}), 30)
        self.assertEqual(gmn._retry_after({'Retry-After': '99999'}), gmn.MAX_PAUSE)

    def test_gives_up_after_several_attempts(self):
        self.answers = [(429, {}, '')] * 9
        with self.assertRaises(urllib.error.HTTPError):
            gmn._fetch('https://x/1')
        self.assertEqual(len(self.asked), gmn.ATTEMPTS)
        self.answers = [(404, {}, '')]
        with self.assertRaises(urllib.error.HTTPError):
            gmn._fetch('https://x/1')
        self.assertEqual(len(self.asked), gmn.ATTEMPTS + 1)

    def test_requests_are_spaced_out(self):
        for i in range(3):
            gmn._fetch(f'https://x/{i}')
        self.assertEqual(self.times(), [0, gmn.REQUEST_GAP, 2 * gmn.REQUEST_GAP])

    def test_listing_is_used_again(self):
        page = f'<a href="{self.NAME}">{self.NAME}</a>     27-Dec-2026 14:48     13M\n<a href="traj_summary_yesterday.txt">x</a>'
        self.answers = [(200, {}, 'vypadek'), (200, {}, page), (200, {}, page)]
        with patch.object(gmn, '_stored_at', return_value=0):
            self.assertEqual(gmn.list_daily_files(3600), {})      # prazdny vypis se neulozi
        with patch.object(gmn, '_stored_at', return_value=0):
            files = gmn.list_daily_files(3600)
        self.assertEqual(files, {date(2026, 8, 12): [(self.NAME, '27-Dec-2026 14:48')]})
        with patch.object(gmn, '_stored_at', return_value=self.now - 60):
            self.assertEqual(gmn.list_daily_files(3600), files)
            self.assertEqual(len(self.asked), 2)
            gmn.list_daily_files()
        self.assertEqual(len(self.asked), 3)

    def test_unchanged_file_is_not_asked_for_again(self):
        self.answers = [(200, {'Last-Modified': 'Thu, 13 Aug 2026 10:00:20 GMT'}, 'drahy'), (304, {}, ''), (200, {}, 'nove')]
        for changed, text, count in (('13-Aug-2026 10:00', 'drahy', 1), ('13-Aug-2026 10:00', 'drahy', 1), ('', 'drahy', 2),
                                     ('27-Dec-2026 14:48', 'nove', 3)):
            self.assertEqual(gmn._daily_file(self.NAME, changed), text)
            self.assertEqual(len(self.asked), count)


class MatchTest(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        for name, (latitude, longitude, altitude) in PLACES.items():
            observatory = Observatory.objects.create(
                identifier=name, name=name, location='', latitude=latitude, longitude=longitude, altitude=altitude)
            Station.objects.create(identifier=name, name=name, observatory=observatory)

    def recording(self, station, t, delay=-1.5, late=0.0, speed_ratio=None, seed=1, duration=5):
        """Nahravka, ktera zacne delay sekund pred odrazem; se speed_ratio obsahuje ozvenu hlavy."""
        r = reflection(t, PLACES[station])
        start = r.time + late + delay
        name = f'{datetime.fromtimestamp(start, timezone.utc):%Y%m%d%H%M%S}000_{station}'
        path = os.path.join(self.root, f'{name}_raws.fits')
        samples = 5 * RATE
        if speed_ratio is not None:
            random = np.random.default_rng(seed)
            signal = random.normal(0, 1, (samples, 2)) @ np.array([1, 1j])
            seconds = np.arange(samples) / RATE + start - r.time - late
            places = r.distance + seconds * t.average_speed * speed_ratio
            near = abs(seconds) < 1.2
            shift = np.zeros(samples)
            shift[near] = doppler(t, PLACES[station], places[near], t.initial_speed * speed_ratio)
            phase = 2 * np.pi * np.cumsum(GRAVES_OFFSET + shift) / RATE
            signal += np.where(near & (seconds < 0), .5, 0) * np.exp(1j * phase)
            with open(path, 'wb') as f:
                f.write(b' ' * 2880)
                np.column_stack([signal.real, signal.imag]).astype('>f4').tofile(f)
        met = File.objects.create(name=f'{name}_met.fits', file_path=path.replace('_raws', '_met'))
        start_ms = round(start * 1000)
        RecordingTime.objects.create(name=name, station_id=station, start_ms=start_ms, samples=samples if speed_ratio else 0,
                                     correction=start - start_ms / 1000, sample_rate=RATE, source='gps')
        return Event.objects.create(met_file=met, station_id=station, obs_start_time=T0, duration=duration, time_source='gps',
                                    corrected_start_time=datetime.fromtimestamp(start, timezone.utc))

    def test_measured_speed_confirms_match(self):
        t = trajectory()
        for i, station in enumerate(('DDMTREBIC-R4', 'JHSPILKA-R1', 'FLZ-R0')):
            self.recording(station, t, late=.2, speed_ratio=1.02 if i else 1.03, seed=i)
        multibolids.recompute(T0 - timedelta(minutes=5), T0 + timedelta(minutes=5))
        counts = gmn.match_night(NIGHT, [t])
        self.assertEqual((counts['confirmed'], counts['three_stations'], counts['three_by_chance']), (1, 1, 0))
        match = GmnMatch.objects.get()
        self.assertAlmostEqual(match.speed_ratio, 1.02, delta=.025)
        self.assertAlmostEqual(match.time_shift, .2, delta=.03)
        self.assertEqual(match.multibolid, MultiStationEvent.objects.get())
        self.assertEqual(match.recordings.filter(head_measured=True).count(), 3)

        # Podruhe se nemeri znovu, ale zmenena draha ano
        with patch('rtbolidozor_backend.gmn.measure_head') as measure:
            gmn.match_night(NIGHT, [t])
            measure.assert_not_called()
        wrong = trajectory(speed=75.0)
        self.assertEqual(gmn.match_night(NIGHT, [wrong])['candidate'], 1)
        # Kdyz GMN drahu stahne, shoda zmizi
        gmn.match_night(NIGHT, [trajectory(identifier='other', when=T0 + timedelta(hours=1))])
        self.assertFalse(GmnTrajectory.objects.exists())

    def test_match_without_head_and_far_recordings(self):
        t = trajectory()
        self.recording('DDMTREBIC-R4', t)
        self.recording('JHSPILKA-R1', t, delay=-3)
        self.recording('FLZ-R0', t, delay=-4)
        gmn.match_night(NIGHT, [t])
        self.assertEqual((GmnMatch.objects.get().grade, GmnMatch.objects.get().stations), ('candidate', 2))
        self.recording('ZEBRAK-R5', t, delay=-1)
        gmn.match_night(NIGHT, [t])
        self.assertEqual((GmnMatch.objects.get().grade, GmnMatch.objects.get().stations), ('probable', 3))

    def test_scattered_starts_seen_by_cameras_make_a_multibolid(self):
        t, period = trajectory(), (T0 - timedelta(minutes=5), T0 + timedelta(minutes=5))
        for station in ('DDMTREBIC-R4', 'JHSPILKA-R1'):
            self.recording(station, t, duration=1)
        self.recording('FLZ-R0', t, delay=-.6, duration=2.4)     # moc pozdeji nez ostatni
        multibolids.recompute(*period)
        self.assertFalse(MultiStationEvent.objects.exists())
        gmn.match_night(NIGHT, [t])
        multibolid = MultiStationEvent.objects.get()
        self.assertEqual((multibolid.status, multibolid.events.count()), ('precise', 3))
        self.assertEqual(GmnMatch.objects.get().multibolid, multibolid)
        self.assertEqual(self.client.get('/api/v1/multiStationEvent/?gmn=1').json()['count'], 1)

        # Dalsi prepocty ani parovani nic nezmeni
        self.assertEqual(multibolids.recompute(*period)['unchanged'], 1)
        with patch('rtbolidozor_backend.gmn.recompute') as again:
            gmn.match_night(NIGHT, [t])
            again.assert_not_called()

        # Bez shody zmizi, a kdyz se shoda vrati, ma stejnou adresu
        other = trajectory(identifier='other', when=T0 + timedelta(hours=1))
        gmn.match_night(NIGHT, [other])
        multibolid.refresh_from_db()
        self.assertEqual(multibolid.status, 'cancelled')
        gmn.match_night(NIGHT, [t])
        self.assertEqual(GmnMatch.objects.get().multibolid, multibolid)
        self.assertEqual(MultiStationEvent.objects.get().status, 'precise')

        # Kdyz zacatky souhlasi, plati obycejne pravidlo i bez shody
        event = Event.objects.get(station_id='FLZ-R0')
        event.corrected_start_time -= timedelta(seconds=1)
        event.save()
        gmn.match_night(NIGHT, [other])
        multibolids.recompute(*period)
        self.assertEqual(MultiStationEvent.objects.get().status, 'precise')

    def test_candidate_makes_a_multibolid_that_stays(self):
        t, period = trajectory(), (T0 - timedelta(minutes=5), T0 + timedelta(minutes=5))
        events = [self.recording(station, t, duration=.1) for station in ('DDMTREBIC-R4', 'JHSPILKA-R1')]
        gmn.match_night(NIGHT, [t])
        match, multibolid = GmnMatch.objects.get(), MultiStationEvent.objects.get()
        self.assertEqual((match.grade, match.multibolid, multibolid.status), ('candidate', multibolid, 'precise'))
        self.assertEqual(multibolids.recompute(*period)['unchanged'], 1)
        # Prepocet, ktery vidi jen jednu z nahravek, ho necha byt
        times = sorted(e.corrected_start_time for e in events)
        multibolids.recompute(times[0] + multibolids.MARGIN + (times[1] - times[0]) / 2, period[1])
        multibolid.refresh_from_db()
        self.assertEqual((multibolid.status, multibolid.events.count()), ('precise', 2))

        # Treti stanice shodu vylepsi, adresa zustane
        self.recording('FLZ-R0', t, duration=.1)
        gmn.match_night(NIGHT, [t])
        match, same = GmnMatch.objects.get(), MultiStationEvent.objects.get()
        self.assertEqual((match.grade, match.multibolid, same.pk, same.events.count()), ('probable', same, multibolid.pk, 3))

    def test_candidate_joins_a_multibolid_with_one_of_its_recordings(self):
        t = trajectory()
        shared = self.recording('DDMTREBIC-R4', t)
        self.recording('JHSPILKA-R1', t, delay=-3)
        nowhere = Observatory.objects.create(identifier='X', name='X', location='', latitude=0, longitude=0)
        for station in 'AB':
            Station.objects.create(identifier=station, name=station, observatory=nowhere)
            Event.objects.create(station_id=station, obs_start_time=T0, duration=5, time_source='gps',
                                 corrected_start_time=shared.corrected_start_time - timedelta(seconds=1))
        multibolids.recompute(T0 - timedelta(minutes=5), T0 + timedelta(minutes=5))
        gmn.match_night(NIGHT, [t])
        self.assertEqual((GmnMatch.objects.get().grade, GmnMatch.objects.get().multibolid),
                         ('candidate', MultiStationEvent.objects.get()))

    def test_match_with_a_missing_multibolid_is_repaired(self):
        t = trajectory()
        for station in ('DDMTREBIC-R4', 'JHSPILKA-R1', 'FLZ-R0'):
            self.recording(station, t, duration=1)
        with patch('rtbolidozor_backend.gmn._update_multibolids'):      # shody z doby pred timto pravidlem
            gmn.match_night(NIGHT, [t])
        self.assertIsNone(GmnMatch.objects.get().multibolid)
        gmn.match_night(NIGHT, [t])
        self.assertIsNotNone(GmnMatch.objects.get().multibolid)

    def test_ordinary_multibolid_is_linked_and_not_doubled(self):
        t = trajectory()
        for station in ('DDMTREBIC-R4', 'JHSPILKA-R1', 'FLZ-R0', 'ZEBRAK-R5'):
            self.recording(station, t, duration=5 if station == 'FLZ-R0' else 1)
        multibolids.recompute(T0 - timedelta(minutes=5), T0 + timedelta(minutes=5))
        gmn.match_night(NIGHT, [t])
        self.assertEqual(GmnMatch.objects.get().multibolid, MultiStationEvent.objects.get())

    def test_api(self):
        good, weak = trajectory(), trajectory(identifier='weak', when=T0 + timedelta(minutes=10), shower='...')
        for station in ('DDMTREBIC-R4', 'JHSPILKA-R1', 'FLZ-R0'):
            self.recording(station, good)
        for station in ('DDMTREBIC-R4', 'JHSPILKA-R1'):
            self.recording(station, weak)
        multibolids.recompute(T0 - timedelta(minutes=5), T0 + timedelta(minutes=15))
        gmn.match_night(NIGHT, [good, weak])
        self.assertEqual(GmnMatch.objects.count(), 2)

        result = self.client.get('/api/v1/gmnMatch/').json()
        self.assertEqual([(m['trajectory']['identifier'], m['grade']) for m in result['results']],
                         [('weak', 'candidate'), (good.identifier, 'probable')])
        self.assertEqual(self.client.get('/api/v1/gmnMatch/', {'grade': 'probable'}).json()['count'], 1)
        curve = result['results'][1]['recordings'][0]['curve']
        self.assertEqual(curve[20][0], 0)
        self.assertLess(abs(curve[20][1]), 20)
        recording = GmnRecording.objects.filter(match__trajectory=result['results'][1]['trajectory']['identifier']).first()
        path = next(r for r in result['results'][1]['recordings'] if r['event'] == recording.event_id)['signal_path']
        receiver = gmn.position(recording.event.station.observatory)
        # V bode odrazu je cesta nejkratsi
        for km in (-10, 10):
            recording.distance += km
            self.assertGreater(gmn.signal_path(recording.match, recording, receiver), path)
            recording.distance -= km
        short = self.client.get('/api/v1/gmnMatch/', {'curves': '0'}).json()['results']
        self.assertEqual(short[1]['recordings'][0]['curve'], [])
        self.assertEqual(self.client.get('/api/v1/gmnMatch/', {'shower': 'GEM'}).json()['count'], 0)
        self.assertEqual(self.client.get('/api/v1/gmnMatch/', {'from': 'x'}).status_code, 400)

        with self.assertNumQueries(7):
            groups = self.client.get('/api/v1/multiStationEvent/?gmn=1').json()['results']
        self.assertEqual([g['gmn'][0]['grade'] for g in groups], ['candidate', 'probable'])
        self.assertTrue(groups[1]['gmn'][0]['recordings'][0]['curve'])
        groups = self.client.get('/api/v1/multiStationEvent/?gmn=1&curves=0').json()['results']
        self.assertEqual(groups[1]['gmn'][0]['recordings'][0]['curve'], [])
        lines = self.client.get('/api/v1/gmnMatch.csv').content.decode().splitlines()
        self.assertEqual(len(lines), 2 + 2 + 3)
        self.assertIn('CC BY 4.0', lines[0])

    def test_nights(self):
        now = datetime(2026, 9, 11, 9, tzinfo=timezone.utc)
        files = {date(2026, 8, 12): [('a', '1')], date(2026, 8, 13): [('b', '1')], date(2026, 8, 16): [('c', '1')]}
        checked = {'checked_at': '2026-08-13T00:00:00+00:00'}
        # 12. srpna se soubor zmenil, 13. srpna ne a 14. srpna pribyl dalsi
        done = {'2026-08-12': {**checked, 'files': ['1', '0']}, '2026-08-13': {**checked, 'files': ['1', '1']},
                '2026-08-14': {**checked, 'files': ['1']}, '2026-08-11': checked}      # 11. srpna je uz moc stare
        event = MultiStationEvent.objects.create(timestamp=datetime(2026, 9, 1, 2, tzinfo=timezone.utc), changed_at=now)
        nights = gmn.nights_to_match(now, done, files)
        self.assertEqual(nights, [date(2026, 9, 10) - timedelta(days=i) for i in range(7)] + [date(2026, 8, 31), date(2026, 8, 14), NIGHT])
        done['2026-08-31'] = {'checked_at': now.isoformat(), 'files': []}
        self.assertNotIn(date(2026, 8, 31), gmn.nights_to_match(now, done, files))
        event.changed_at = now + timedelta(hours=1)
        event.save()
        self.assertIn(date(2026, 8, 31), gmn.nights_to_match(now, done, files))

    def test_later_changes_of_an_old_night(self):
        t = trajectory()
        for station in ('DDMTREBIC-R4', 'JHSPILKA-R1', 'FLZ-R0'):
            self.recording(station, t)
        name = 'traj_summary_20260812_solrange_139.0-140.0.txt'

        def run(changed, *rows):
            pages = {gmn.DAILY_URL: f'<a href="{name}">{name}</a>   {changed}   1M', gmn.DAILY_URL + name: '\n'.join(rows)}
            with patch('rtbolidozor_backend.gmn._fetch', side_effect=lambda url, path=None: pages[url]), \
                    tempfile.TemporaryDirectory() as folder, patch.object(gmn, 'CACHE_DIR', folder):
                return gmn.match_recent(now=now)
        now = T0 + timedelta(hours=12)
        run('13-Aug-2026 07:00', row())
        now = T0 + timedelta(days=29)
        MultiStationEvent.objects.update(changed_at=T0)
        self.assertNotIn('2026-08-12', run('13-Aug-2026 07:00', row(shower='SDA')))

        with patch.object(gmn, '_measure') as measure:
            self.assertIn('2026-08-12', run('07-Sep-2026 14:48', row(shower='SDA', cameras=7)))
        measure.assert_not_called()
        match = GmnMatch.objects.get()
        self.assertEqual((match.trajectory.shower, match.trajectory.cameras), ('SDA', 7))

        MultiStationEvent.objects.update(changed_at=T0)
        inputs, multibolid = match.inputs, match.multibolid
        run('08-Sep-2026 14:48', row(speed=59.0))
        match = GmnMatch.objects.get()
        self.assertEqual((match.trajectory.initial_speed, match.multibolid), (59.0, multibolid))
        self.assertNotEqual(match.inputs, inputs)

        # Drahu GMN zrusila a zustala jina, kterou nikdo z nas neslysel
        run('09-Sep-2026 14:48', row(identifier='B', when=T0 + timedelta(hours=1)))
        self.assertFalse(GmnMatch.objects.exists() or GmnTrajectory.objects.exists())

    def test_download_and_outage(self):
        t = trajectory()
        for station in ('DDMTREBIC-R4', 'JHSPILKA-R1', 'FLZ-R0'):
            self.recording(station, t)
        name = 'traj_summary_20260812_solrange_139.0-140.0.txt'
        pages = {gmn.DAILY_URL: f'<a href="{name}">{name}</a> <a href="traj_summary_latest_daily.txt">x</a>',
                 gmn.DAILY_URL + name: '# header\n' + row()}
        now = T0 + timedelta(hours=12)
        with patch('rtbolidozor_backend.gmn._fetch', side_effect=lambda url, path=None: pages[url]), \
                tempfile.TemporaryDirectory() as folder, patch.object(gmn, 'CACHE_DIR', folder):
            result = gmn.match_recent(now=now)
            self.assertEqual(result['2026-08-12']['probable'], 1)
            self.assertEqual(list(gmn.match_recent(now=now, since=date(2026, 8, 11))), ['2026-08-12', '2026-08-11'])
            for count, nights in ((1, ['2026-08-10']), (2, ['2026-08-11', '2026-08-10']),
                                  (9, ['2026-08-12', '2026-08-11', '2026-08-10'])):
                self.assertEqual(list(gmn.match_recent(now=now, since=date(2026, 8, 10), count=count)), nights)
            self.assertIn('2026-08-12', CachedStats.objects.get(key='gmn_nights').data)
            # Zapis jine ulohy z doby parovani zustane a noc, kterou paruje jina uloha, se vynecha
            def other_task(night, *args):
                gmn._save_night('2026-06-01', {}, now)
                return {'trajectories': 1}
            with patch.object(gmn, 'match_night', side_effect=other_task) as match:
                gmn.match_recent(now=now, since=date(2026, 8, 12), lock=lambda night: nullcontext(True))
                self.assertTrue({'2026-06-01', '2026-08-12'} <= set(CachedStats.objects.get(key='gmn_nights').data))
                gmn.match_recent(now=now, since=date(2026, 8, 12), lock=lambda night: nullcontext(False))
                self.assertEqual(match.call_count, 1)
            # Prazdny soubor shody nesmaze
            pages[gmn.DAILY_URL + name] = ''
            gmn.match_recent(now=now)
            self.assertEqual(GmnMatch.objects.count(), 1)
            pages[gmn.DAILY_URL] = ''
            with self.assertRaises(RuntimeError):
                gmn.match_recent(now=now)
