"""Balicky dat, ze kterych web kresli report multibolidu.

Balicek je slozka <rok>/<mesic>/<id multibolidu>/ v REPORTS_DIR na ulozisti: report.json s merenim
hlavy tremi metodami, marks.json s prepnutimi GRAVES a znackami prijimacu a obrazky spektrogramu kazde
stanice. Ven ho dava nginx serveru spolu
s ostatnimi daty. Pocita se predem na pozadi (tasks.make_reports) a da se kdykoliv vyrobit znovu.
"""
import glob
import hashlib
import json
import multiprocessing
import os
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import numpy as np
from django.db import connection
from django.db.models import Prefetch
from PIL import Image

from . import gmn, head_echo, report_process, signal_marks
from .gmn_doppler import RATE, cut_out
from .gmn_geometry import GRAVES, LIGHT_SPEED, ecef
from .models import CachedStats, GmnMatch, GmnRecording, MultiStationEvent, RecordingTime
from .multibolids import CALIBRATED

REPORTS_DIR = os.environ.get('REPORTS_DIR', '/storage/multibolids')
REPORTS_URL = '/storage/multibolids'       # stejna adresa na webu, dava ji nginx serveru
STORAGE_PROOF = '/storage/support/rmob'     # je na ulozisti; bez nej neni pripojene
GROUP = 1005                                # bolidozor

VERSION = 3                                 # po zmene vypoctu se balicky delaji znovu
MARKS_VERSION = 1                           # totez jen pro marks.json, na zbytek balicku se nesahne
STATE_KEY = 'reports'
LOCK_KEY = 7302614                          # zamek celeho behu, rucniho i planovaneho

reading = [0.0]                             # [s] cteni nahravek u prave delaneho balicku

SEARCH_BEFORE, SEARCH_SECONDS = .5, 8.0     # hlava byva 1 az 2 s po zacatku nahravky
SAME_METEOR = .7                            # [s] nejvetsi rozdil odrazu mezi stanicemi
SHIFTS = -400.0, 3500.0                     # [Hz] rozsah obrazku
SETTLED = timedelta(minutes=15)              # prepocet zapise zmenu az po case, ktery u ni ma
TRY_AGAIN = timedelta(days=1)               # za jak dlouho zkusit znovu balicek, ktery se nepovedl
AFTER = .25                                 # [s] stopy za prusecikem s nosnou
DECIBELS = -3.6, 30.4                       # od 2 dB pod do 32 dB nad median sumu, web to obarvi
PICTURE_STEP = 36
WHOLE_SHIFTS = -1000.0, 3500.0              # [Hz] rozsah obrazku celeho prohledaneho useku
WHOLE_NAME = '_whole.webp'
GPS_ERROR = 1e-3                            # [s] s horsim casem se zpozdeni prepnuti nemeri
ECHO_WINDOW, ECHO_STEP = 512, 120           # [vzorky] okno 21 ms, krok 5 ms
ECHO_BAND = 100.0                           # [Hz] na obe strany od nosne
ECHO_NOISE = -3000.0, -1000.0               # [Hz] pod nosnou hlava byva az po pruseciku a slaba
ECHO_OVER_NOISE = 3.0                       # kolikrat silnejsi nez sum je jeste ozvena
ECHO_SMOOTH = .05                           # [s]
ECHO_GAP = .5                               # [s] kratsi vypadek stopu nedeli


def directory(multibolid):
    return os.path.join(f'{multibolid.timestamp.astimezone(timezone.utc):%Y/%m}', str(multibolid.pk))


def link(multibolid):
    """Adresa hotoveho balicku, nebo None."""
    name = os.path.join(directory(multibolid), 'report.json')
    try:
        made = os.stat(os.path.join(REPORTS_DIR, name)).st_mtime
    except OSError:
        return None
    return f'{REPORTS_URL}/{name}?v={int(made)}'


@lru_cache(maxsize=2000)
def _read_heads(path, made):
    with open(path, encoding='utf-8') as f:
        return {str(s['event']): (s['station'], bool(s['head'] and s['head']['methods'])) for s in json.load(f)['stations']}


def heads(multibolid):
    """Pro kazdou nahravku v balicku {event: (stanice, zmerila se ozvena hlavy)}, nebo None, kdyz balicek jeste neni."""
    path = os.path.join(REPORTS_DIR, directory(multibolid), 'report.json')
    try:
        return _read_heads(path, os.stat(path).st_mtime_ns)
    except (OSError, ValueError, KeyError):
        return None


def head_stations(multibolid):
    """Na kolika stanicich se zmerila ozvena hlavy, nebo None, kdyz balicek jeste neni."""
    found = heads(multibolid)
    return None if found is None else len({station for station, measured in found.values() if measured})


# --- mereni ----------------------------------------------------------------------------

class Station:
    """Zaznam jedne stanice a to, co se v nem namerilo; casy jsou unixove."""

    def __init__(self, event, timing, match_row):
        self.event, self.timing, self.match_row = event, timing, match_row
        self.start = self.signal = self.line = self.noise = None
        self.tracks = {}
        self.linked = False                 # hlava se nasla az podle jine stanice

    @property
    def calibrated(self):
        return self.event.time_source in CALIBRATED

    def load(self):
        path, timing = gmn.raw_path(self.event), self.timing
        if not path or not timing or not timing.samples:
            return
        start = timing.start_ms / 1000 + timing.correction
        around = self.match_row.reflection_time.timestamp() - 3 if self.match_row else start
        began = time.monotonic()
        try:
            cut = cut_out(path, start, timing.sample_rate or 96000.0, timing.samples,
                          max(start, around), SEARCH_BEFORE, SEARCH_SECONDS)
        except OSError:
            return
        finally:
            reading[0] += time.monotonic() - began
        if cut and len(cut[1]) > RATE / 2:
            self.start, self.signal = cut[0], cut[1].astype('c8')

    def find(self, crossing=None, slope=None):
        if self.signal is None:
            return
        around = None if crossing is None else crossing - self.start
        line, noise = head_echo.find_head(self.signal, around, slope)
        self.noise = noise
        if line:
            tracks = head_echo.measure(self.signal, line)
            if tracks:
                self.line, self.tracks, self.linked = line, tracks, crossing is not None

    @property
    def best(self):
        return next((self.tracks[m] for m in ('iq', 'spectrogram', 'wavelet') if m in self.tracks), None)

    @property
    def crossing(self):
        return self.start + self.best.crossing if self.best else None


def find_heads(stations):
    """Hlavu, kterou jedna stanice slysela nejlip, hleda u ostatnich ve stejnou chvili."""
    for s in stations:
        s.find()
    found = [s for s in stations if s.line]
    if not found:
        return
    leader = max((s for s in found if s.calibrated), key=lambda s: s.line.strength / max(s.noise, 6), default=None)
    if leader is None:
        return
    for s in stations:
        far = s.line and (abs(s.crossing - leader.crossing) > SAME_METEOR
                          or not .5 < s.best.slope / leader.best.slope < 2)
        if s.calibrated and (far or not s.line):
            s.line, s.tracks = None, {}
            s.find(leader.crossing, leader.best.slope)
        elif s.calibrated and s.line.near and s is not leader:
            # Kratka hlava u nosne ma nejisty sklon; s napovedou se casto najde i jeji delsi cast
            before = s.line, s.tracks, s.noise
            s.find(leader.crossing, leader.best.slope)
            if s.line is before[0] or s.line.near:
                s.line, s.tracks, s.noise = before
                s.linked = False


def _onset(signal):
    """Kdy v zaznamu zacina ozvena u nosne, nebo None."""
    centers = np.arange(256, len(signal) - 256, 48)
    if not len(centers):
        return None
    frequencies, power = head_echo.plain_power(signal, centers)
    band = np.convolve(power[:, abs(frequencies) < 150].mean(axis=1), np.ones(20) / 20, 'same')
    above = np.flatnonzero(band > max(4.0, .2 * band.max()))
    return centers[above[0]] / RATE if len(above) else None


def echo_strength(signal):
    """(casy [s], sila uzkeho pasma u nosne v nasobcich sumu) po ECHO_STEP vzorcich.

    Stopa je siroka jen desitky Hz, v sirsim pasmu by slabsi zanikla. Sum se bere vedle nosne, protoze
    dlouha stopa muze zabrat vetsinu zaznamu, a aspon takovy, jaky je v tu chvili: ruseni byva pres cele pasmo.
    """
    frames = np.lib.stride_tricks.sliding_window_view(signal, ECHO_WINDOW)[::ECHO_STEP] * np.hanning(ECHO_WINDOW)
    power = abs(np.fft.fft(frames, axis=1)) ** 2
    frequencies = np.fft.fftfreq(ECHO_WINDOW, 1 / RATE)
    smooth = np.ones(max(1, round(ECHO_SMOOTH * RATE / ECHO_STEP)))
    # Na krajich se deli jen tim, co v okne opravdu je
    count = np.convolve(np.ones(len(power)), smooth, 'same')
    carrier, beside = (np.convolve(power[:, band].mean(axis=1), smooth, 'same') / count for band in (
        abs(frequencies) <= ECHO_BAND, (frequencies >= ECHO_NOISE[0]) & (frequencies <= ECHO_NOISE[1])))
    times = (np.arange(len(power)) * ECHO_STEP + ECHO_WINDOW / 2) / RATE
    return times, carrier / np.maximum(beside, np.median(beside))


def echo_extent(signal, crossing=None):
    """(zacatek, konec) stopy u nosne [s] v useku signal, nebo None.

    Plati usek s prusecikem, bez zmerene hlavy ten nejsilnejsi; kratke mezery ho nedeli.
    """
    if len(signal) < 2 * ECHO_WINDOW:
        return None
    times, strength = echo_strength(signal)
    # Kde je na nosne slyset i primy signal vysilace, musi ozvena vycnivat i nad nej
    above = np.flatnonzero(strength > ECHO_OVER_NOISE * max(1, np.percentile(strength, 10)))
    if not len(above):
        return None
    pieces = np.split(above, np.flatnonzero(np.diff(times[above]) > ECHO_GAP) + 1)
    if crossing is None:
        piece = max(pieces, key=lambda p: strength[p].max())
    else:
        def distance(p):
            return max(times[p[0]] - crossing, crossing - times[p[-1]], 0)
        piece = min(pieces, key=distance)
        if distance(piece) > ECHO_GAP:
            return None
    return float(times[piece[0]]), float(times[piece[-1]])


def _echo(station, zero):
    """Kde je v nahravce ozvena i s hlavou; whole je False, kdyz trva skoro do konce
    prohledaneho useku a muze pokracovat za nim."""
    if station.signal is None:
        return None
    best = station.best
    found = echo_extent(station.signal, best and best.crossing)
    if not found:
        return None
    begin, end = found
    if best:
        begin = min(begin, float(best.times[0]))
    return {'begin': round(station.start + begin - zero, 3), 'end': round(station.start + end - zero, 3),
            'whole': bool(end < len(station.signal) / RATE - ECHO_GAP)}


def _picture(power, decibels=(3.0, 25.0)):
    """Vykon [cas, kmitocet] jako sedy obrazek, vysoke kmitocty nahore."""
    low, high = decibels
    level = (10 * np.log10(np.maximum(power, 1e-3)) - low) / (high - low)
    return Image.fromarray(np.round(np.clip(level, 0, 1) * 255).astype('uint8').T[::-1])


def pictures(signal, begin, end, slope):
    """{metoda: obrazek} useku od begin do end [s] v rozsahu SHIFTS; mimo zaznam je cerno."""
    centers = np.arange(int(begin * RATE), int(end * RATE), PICTURE_STEP)
    inside = (centers >= head_echo.WINDOW // 2) & (centers < len(signal) - head_echo.WINDOW // 2)
    if not inside.any():
        return {}
    result = {}
    frequencies = None
    for method, window, k in (('spectrogram', head_echo.FINE, 0.0), ('iq', head_echo.WINDOW, slope)):
        frequencies, part = head_echo.plain_power(signal, centers[inside], window, k, one_noise=True)
        rows = (frequencies >= SHIFTS[0]) & (frequencies <= SHIFTS[1])
        power = np.zeros((len(centers), rows.sum()))
        power[inside] = part[:, rows]
        result[method] = _picture(power, DECIBELS)
    shown = frequencies[(frequencies >= SHIFTS[0]) & (frequencies <= SHIFTS[1])]
    high = shown >= head_echo.LOW_HZ
    power = np.zeros((len(centers), len(shown)))
    power[np.ix_(inside, high)] = head_echo.wavelet_power(signal, centers[inside], shown[high])[1]
    result['wavelet'] = _picture(power, DECIBELS)
    return result


# --- balicek ---------------------------------------------------------------------------

def _match(multibolid):
    return GmnMatch.objects.filter(multibolid=multibolid).select_related(
        'trajectory').prefetch_related(Prefetch('recordings', queryset=GmnRecording.objects.select_related(
            'match__trajectory', 'event__station__observatory'))).order_by(*gmn.best_first()).first()


def _names(events):
    """{jmeno zaznamu bez pripony: udalost}"""
    names = {}
    for e in events:
        path = gmn.raw_path(e)
        if path:
            names[os.path.basename(path)[:-len('_raws.fits')]] = e.pk
    return names


def lengths(events):
    """{udalost: delka cele nahravky v sekundach}; delka udalosti je jen delka ozveny."""
    names = _names(events)
    return {names[name]: round(samples / (rate or 96000.0), 3) for name, samples, rate in RecordingTime.objects.filter(
        name__in=names, samples__gt=0).values_list('name', 'samples', 'sample_rate')}


def _timings(events):
    names = _names(events)
    return {names[t.name]: t for t in RecordingTime.objects.filter(name__in=names, correction__isnull=False)}


def _fingerprint(multibolid, events, timings, match):
    text = repr((VERSION, match and match.inputs, sorted(
        (e.pk, e.time_source, t and (t.start_ms, t.correction, t.sample_rate))
        for e in events for t in [timings.get(e.pk)])))
    return hashlib.sha256(text.encode()).hexdigest()


def _camera_curve(match, row, shift, zero, best, start):
    """Krivka z drahy GMN posunuta o shift a z ni sklon a rychlost ve stejnem useku jako mereni."""
    curve = np.array(gmn.curve(match, row, gmn.position(row.event.station.observatory)), float)
    times = row.reflection_time.timestamp() + shift + curve[:, 0]
    result = {'reflection': round(row.reflection_time.timestamp() + shift - zero, 4),
              'curve': [[round(t - zero, 4), f, bool(seen)] for t, (_, f, seen) in zip(times, curve.tolist())]}
    if best:
        at = start + best.times
        slope = -float(np.polyfit(at - at.mean(), np.interp(at, times, curve[:, 1]), 1)[0])
        result['slope'] = round(slope, 1)
        # Sklon v bode odrazu roste s druhou mocninou rychlosti
        if slope > 0:
            result['speed'] = round(match.trajectory.initial_speed * (best.slope / slope) ** .5, 2)
    return result


def load(events, match, timings):
    """Zaznamy vsech stanic nactene z uloziste."""
    rows = {r.event_id: r for r in match.recordings.all()} if match else {}
    stations = [Station(e, timings.get(e.pk), rows.get(e.pk)) for e in events]
    for s in stations:
        s.load()
    return stations


def _prefix(event, events):
    """Zacatek jmen obrazku. Kdyby stanice mela v multibolidu dva zaznamy, nesmi se jejich obrazky prepsat."""
    twice = sum(e.station_id == event.station_id for e in events) > 1
    return f'{event.station_id}-{event.pk}' if twice else event.station_id


def build(multibolid, events=None, match=None, timings=None, stations=None):
    """(obsah report.json bez data vyroby, {jmeno souboru: obrazek})"""
    events = events if events is not None else _events(multibolid)
    match = match or _match(multibolid)
    timings = timings if timings is not None else _timings(events)
    stations = stations or load(events, match, timings)
    find_heads(stations)

    measured = [s for s in stations if s.line]
    shifts = [s.crossing - s.match_row.reflection_time.timestamp() for s in measured if s.match_row and s.calibrated]
    shift = float(np.median(shifts)) if shifts else 0.0
    zero = float(np.floor(min(
        [s.crossing for s in measured] or [e.corrected_start_time.timestamp() for e in events if e.corrected_start_time]
        or [multibolid.timestamp.timestamp()])))
    common = float(np.median([s.crossing for s in measured if s.calibrated])) if any(
        s.calibrated for s in measured) else None
    slope = float(np.median([s.best.slope for s in measured])) if measured else 8000.0
    before = min(1.2, SHIFTS[1] / min([s.best.slope for s in measured] or [slope]) + .08)

    result, files = [], {}
    for s in stations:
        event = s.event
        item = {'station': event.station_id, 'name': event.station.name, 'event': event.pk,
                'time_source': event.time_source, 'time_error': event.time_error,
                'head': None, 'cameras': None, 'pictures': None, 'echo': _echo(s, zero)}
        if s.line:
            item['head'] = {
                'strength': round(s.line.strength, 1), 'noise': round(s.noise, 1), 'linked': s.linked,
                'methods': {method: {
                    'slope': round(t.slope, 1), 'error': round(t.error, 1),
                    'crossing': round(s.start + t.crossing - zero, 5),
                    'points': [[round(s.start + a - zero, 4), round(float(f), 1)] for a, f in zip(t.times.tolist(), t.shifts)],
                } for method, t in s.tracks.items()}}
        if s.match_row:
            item['cameras'] = _camera_curve(match, s.match_row, shift, zero, s.best, s.start)
        if s.signal is not None:
            center = s.crossing or (s.match_row and s.match_row.reflection_time.timestamp() + shift) or (
                s.calibrated and common)
            if not center:
                onset = _onset(s.signal)
                center = s.start + (onset if onset is not None else before)
            begin, end = center - before, center + AFTER
            images = pictures(s.signal, begin - s.start, end - s.start, s.best.slope if s.best else slope)
            if images:
                prefix = _prefix(event, events)
                names = {method: f'{prefix}_{method}.webp' for method in images}
                files.update({names[method]: image for method, image in images.items()})
                item['pictures'] = {'begin': round(begin - zero, 4), 'end': round(end - zero, 4),
                                    'low': SHIFTS[0], 'high': SHIFTS[1], 'decibels': DECIBELS, 'files': names}
        result.append(item)
    return {
        'version': VERSION, 'id': str(multibolid.pk), 'inputs': _fingerprint(multibolid, events, timings, match),
        'zero': datetime.fromtimestamp(zero, timezone.utc).isoformat(),
        'cameras': match and {'identifier': match.trajectory_id, 'speed': match.trajectory.initial_speed,
                              'time_shift': round(shift, 4) if shifts else None},
        'stations': result}, files


def _whole_picture(signal):
    centers = np.arange(ECHO_WINDOW // 2, len(signal) - ECHO_WINDOW // 2, ECHO_STEP)
    frequencies, power = head_echo.plain_power(signal, centers, ECHO_WINDOW, one_noise=True)
    rows = (frequencies >= WHOLE_SHIFTS[0]) & (frequencies <= WHOLE_SHIFTS[1])
    return _picture(power[:, rows][:, ::2], DECIBELS)


def build_marks(stations, zero, inputs):
    """(obsah marks.json bez data vyroby, {jmeno souboru: obrazek}); zero je unixovy cas nuly v report.json"""
    events = [s.event for s in stations]
    result, files, found, places, directs = [], {}, [], [], []
    for s in stations:
        event = s.event
        item = {'station': event.station_id, 'name': event.station.name, 'event': event.pk,
                'gps': event.time_source in ('gps', 'gps_interp') and (event.time_error or 0) <= GPS_ERROR,
                'direct': None, 'switches': [], 'late': None, 'lost': [], 'marks': [], 'pulses': [], 'picture': None}
        result.append(item)
        places.append(ecef(*gmn.position(event.station.observatory)))
        directs.append(float(np.linalg.norm(places[-1] - ecef(*GRAVES))) / LIGHT_SPEED)
        item['direct'] = round(directs[-1] * 1000, 3)
        if s.signal is None:
            found.append([])
            continue
        marks = signal_marks.find_marks(s.signal, s.start, s.timing.sample_rate or 96000.0, directs[-1], item['gps'])
        found.append(marks.switches)
        for name, times in (('lost', marks.lost), ('marks', marks.gps), ('pulses', marks.pulses)):
            item[name] = [round(float(t) - zero, 4) for t in times]
        name = _prefix(event, events) + WHOLE_NAME
        files[name] = _whole_picture(s.signal)
        item['picture'] = {'begin': round(s.start - zero, 4), 'end': round(s.start + len(s.signal) / RATE - zero, 4),
                           'low': WHOLE_SHIFTS[0], 'high': WHOLE_SHIFTS[1], 'decibels': DECIBELS, 'file': name}
    exact = [i for i, item in enumerate(result) if item['gps']]
    settled = signal_marks.without_contradictions([(found[i], places[i]) for i in exact])
    for i, switches in zip(exact, settled):
        found[i] = switches
    excess = {}
    for i in exact:
        for s in found[i]:
            if s.trusted:
                excess.setdefault(s.grid, []).append(s.delay - directs[i])
    for i, (item, station) in enumerate(zip(result, stations)):
        clock = (station.event.time_error or 0) if item['gps'] else 0
        item['switches'] = [{
            'grid': round(s.grid - zero, 3), 'delay': round(s.delay * 1000, 4), 'trusted': bool(s.trusted),
            'error': round(float(np.sqrt(s.error ** 2 + clock ** 2 + signal_marks.TRAIL_ERROR ** 2)) * 1000, 4),
        } for s in found[i]]
        if found[i] and not item['gps']:
            # Cesta je skoro stejna jako u ostatnich stanic, zbytek zpozdeni je chyba hodin
            item['late'] = round(1000 * float(np.median([
                s.delay - directs[i] - np.mean(excess.get(s.grid, signal_marks.USUAL_EXCESS)) for s in found[i]])), 1)
    return {'version': MARKS_VERSION, 'inputs': inputs, 'period': signal_marks.PERIOD,
            'first': round(float(np.ceil(zero / signal_marks.PERIOD)) * signal_marks.PERIOD - zero, 3),
            'stations': result}, files


def _events(multibolid):
    return list(multibolid.events.select_related('station', 'met_file', 'raw_file').defer(
        'metadata', 'station__metadata').order_by('station_id', 'pk'))


def _give_to_group(path, mode):
    """Zapisovatelne pro skupinu bolidozor, i kdyz soubor zaklada root z kontejneru."""
    os.chmod(path, mode)
    try:
        os.chown(path, -1, GROUP)
    except OSError:
        pass


def _write(path, save):
    part = f'{path}.{os.getpid()}.part'
    save(part)
    _give_to_group(part, 0o664)
    os.replace(part, path)


def _make_directory(path):
    missing = []
    while not os.path.isdir(path):
        missing.append(path)
        path = os.path.dirname(path)
    for p in reversed(missing):
        os.mkdir(p)
        _give_to_group(p, 0o775)


@contextmanager
def _lock(key):
    """Zamek v databazi, plati pro vsechny procesy i kontejnery. Pusti se i po padu procesu."""
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_try_advisory_lock(%s)', [key])
        acquired = cursor.fetchone()[0]
        try:
            yield acquired
        finally:
            if acquired:
                cursor.execute('SELECT pg_advisory_unlock(%s)', [key])


def lock_key(multibolid):
    return int.from_bytes(multibolid.pk.bytes[:8], 'big', signed=True)


def make(multibolid, force=False):
    """Vyrobi balicek, kdyz chybi nebo se zmenily jeho vstupy; s force vzdycky.

    Vraci, jestli ho vyrobila, nebo None, kdyz ho prave dela jiny proces.
    """
    with _lock(lock_key(multibolid)) as acquired:
        return _make(multibolid, force) if acquired else None


def _made(path, inputs):
    """Obsah souboru vyrobeneho ze stejnych vstupu, nebo None."""
    try:
        with open(path, encoding='utf-8') as f:
            content = json.load(f)
        return content if content['inputs'] == inputs else None
    except (OSError, ValueError, KeyError):
        return None


def _save(target, name, content, files, old):
    """Zapise obrazky a po nich jejich json; old rika, ktere jine soubory uz k nemu nepatri."""
    for file, image in files.items():
        _write(os.path.join(target, file), lambda path: image.save(path, 'WEBP', quality=70, method=4))
    content['made_at'] = datetime.now(timezone.utc).isoformat(timespec='seconds')

    def save(path):
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(content, f, ensure_ascii=False, separators=(',', ':'))
    _write(os.path.join(target, name), save)        # posledni: bez nej web obrazky neukaze
    for file in os.listdir(target):     # po stanicich, ktere uz k nemu nepatri, a po preruseni
        if file not in files and (file.endswith('.part') or file.endswith('.webp') and old(file)):
            os.remove(os.path.join(target, file))


def _make(multibolid, force=False):
    events, match = _events(multibolid), _match(multibolid)
    timings = _timings(events)
    target = os.path.join(REPORTS_DIR, directory(multibolid))
    inputs = _fingerprint(multibolid, events, timings, match)
    marks_inputs = f'{MARKS_VERSION}-{inputs}'
    content = None if force else _made(os.path.join(target, 'report.json'), inputs)
    marks = content and _made(os.path.join(target, 'marks.json'), marks_inputs)
    if not marks:
        stations = load(events, match, timings)
        if not content:
            content, files = build(multibolid, events, match, timings, stations)
            _make_directory(target)
            _save(target, 'report.json', content, files, lambda file: not file.endswith(WHOLE_NAME))
        zero = datetime.fromisoformat(content['zero']).timestamp()
        _save(target, 'marks.json', *build_marks(stations, zero, marks_inputs), lambda file: file.endswith(WHOLE_NAME))
    for name in ('report.json', 'marks.json'):      # zkontrolovane, viz _waiting; cas je i v adrese pro web
        os.utime(os.path.join(target, name))
    return not marks


# --- co je potreba vyrobit -------------------------------------------------------------

def _packages():
    """{slozka balicku: cas posledni kontroly, nebo None u nedokonceneho}"""
    found = {}
    for path in glob.glob(os.path.join(REPORTS_DIR, '[0-9]' * 4, '[0-9]' * 2, '*-*-*-*-*')):
        try:
            uuid.UUID(os.path.basename(path))
        except ValueError:      # cizi slozka
            continue
        try:
            made = datetime.fromtimestamp(os.stat(os.path.join(path, 'report.json')).st_mtime, timezone.utc)
        except OSError:
            made = None
        found[os.path.relpath(path, REPORTS_DIR)] = made
    return found


def _without_marks(name):
    """Chybi v balicku marks.json, nebo je z doby pred poslednim report.json?"""
    report, marks = (os.path.join(REPORTS_DIR, name, file) for file in ('report.json', 'marks.json'))
    try:
        return os.stat(marks).st_mtime_ns < os.stat(report).st_mtime_ns
    except OSError:
        return True


def _remove(name):
    """Smaze jeden balicek; soubory, ktere nevyrobil make, necha byt."""
    path = os.path.join(REPORTS_DIR, name)
    for file in sorted(os.listdir(path)):
        if file in ('report.json', 'marks.json') or file.endswith(('.webp', '.part')):
            os.remove(os.path.join(path, file))
    try:
        os.rmdir(path)
    except OSError:
        pass


def _remove_cancelled(packages):
    """Smaze balicky zrusenych multibolidu a ty, ktere po posunu casu patri do jineho mesice."""
    removed = 0
    multibolids = MultiStationEvent.objects.only('pk', 'timestamp', 'status').in_bulk(
        [os.path.basename(name) for name in packages])
    known = {str(pk): m for pk, m in multibolids.items()}
    for name in list(packages):
        multibolid = known.get(os.path.basename(name))
        if multibolid and (multibolid.status == 'cancelled' or directory(multibolid) != name):
            _remove(name)
            del packages[name]
            removed += 1
    return removed


def _waiting(packages, matches, state, now):
    """Multibolidy bez balicku nebo zmenene od jeho posledni kontroly, od nejnovejsich."""
    since = datetime.fromisoformat(state['since'])
    result = []
    for m in MultiStationEvent.objects.filter(status='precise').only('pk', 'timestamp', 'changed_at').order_by(
            '-timestamp'):
        key = str(m.pk)
        needed = max(since, m.changed_at + SETTLED) if m.changed_at else since
        failed = state['failed'].get(key)
        if failed:
            failed = datetime.fromisoformat(failed)
            if now - failed < TRY_AGAIN and failed > needed:
                continue
        checked = packages.get(directory(m))
        if checked is None or checked < needed or state['matches'].get(key) != matches.get(key) or (
                _without_marks(directory(m))):
            result.append(m.pk)
    return result


def make_one(pk):
    """Balicek jednoho multibolidu; vraci (co se stalo, sekundy cekani na nahravky, sekundy celkem)."""
    began = time.monotonic()
    reading[0] = 0.0
    try:
        multibolid = MultiStationEvent.objects.filter(pk=pk, status='precise').first()
        if not multibolid:      # mezitim zruseny
            result = 'cancelled'
        else:
            result = {True: 'made', False: 'unchanged', None: 'busy'}[make(multibolid)]
    except Exception as e:
        print(f'Report {pk}: {type(e).__name__}: {e}', flush=True)
        result = 'failed'
    return result, reading[0], time.monotonic() - began


def _results(waiting, processes, in_time):
    """Dvojice (multibolid, vysledek make_one), jak jsou hotove; po case uz dalsi nezacina."""
    waiting = iter(waiting)
    if processes == 1:
        while in_time() and (pk := next(waiting, None)):
            yield pk, make_one(pk)
        return
    # spawn: proces si otevre vlastni spojeni s databazi, zadne nezdedi
    with ProcessPoolExecutor(processes, multiprocessing.get_context('spawn'), report_process.start) as pool:
        running = {}
        while True:
            while len(running) < processes and in_time() and (pk := next(waiting, None)):
                running[pool.submit(report_process.make_one, pk)] = pk
            if not running:
                return
            for future in wait(running, return_when=FIRST_COMPLETED).done:
                pk = running.pop(future)
                try:
                    yield pk, future.result()
                except BrokenProcessPool:       # proces zabil system, treba kvuli pameti
                    for other in [pk, *running.values()]:
                        yield other, ('failed', 0.0, 0.0)
                    print('Report: vypocetni proces skoncil, zbytek priste', flush=True)
                    return


def make_recent(budget=1500, now=None, processes=1):
    """Smaze balicky zrusenych multibolidu a vyrobi chybejici a zmenene, od nejnovejsich."""
    if not os.path.isdir(STORAGE_PROOF):
        raise RuntimeError(f'{STORAGE_PROOF} neexistuje, uloziste neni pripojene')
    with _lock(LOCK_KEY) as acquired:
        if not acquired:
            return {'skipped': 'already running'}
        return _make_recent(budget, now or datetime.now(timezone.utc), processes)


def _make_recent(budget, now, processes):
    began = time.monotonic()
    row, _ = CachedStats.objects.get_or_create(key=STATE_KEY, defaults={'data': {}})
    # Po zmene verze se zkontroluje vsechno, co vzniklo driv; vyrobi se jen to, co zastaralo
    version = f'{VERSION}.{MARKS_VERSION}'
    new_version = row.data.get('version', version) != version
    row.data = {'version': version,
                'since': now.isoformat() if new_version else row.data.get('since', '2000-01-01T00:00:00+00:00'),
                'matches': row.data.get('matches', {}), 'failed': row.data.get('failed', {})}
    row.save()
    # Stejne poradi jako v _match: plati prvni
    matches = {}
    for pk, inputs in GmnMatch.objects.filter(multibolid__status='precise').order_by(
            *gmn.best_first()).values_list('multibolid', 'inputs'):
        matches.setdefault(str(pk), inputs)

    packages = _packages()
    counts = {'made': 0, 'unchanged': 0, 'failed': 0, 'removed': _remove_cancelled(packages)}
    waiting = _waiting(packages, matches, row.data, now)
    done = 0
    seconds = [0.0, 0.0]
    processes = max(1, min(processes, len(waiting)))
    for pk, (result, read, total) in _results(waiting, processes, lambda: time.monotonic() - began < budget):
        done += 1
        if result == 'failed' and not os.path.isdir(STORAGE_PROOF):
            raise RuntimeError('Uloziste se behem prace odpojilo')
        if result in ('cancelled', 'busy'):
            continue
        key = str(pk)
        counts[result] += 1
        if result == 'made':
            seconds = [seconds[0] + read, seconds[1] + total]
        if result == 'failed':
            row.data['failed'][key] = datetime.now(timezone.utc).isoformat()
        else:
            row.data['failed'].pop(key, None)
        if key in matches:
            row.data['matches'][key] = matches[key]
        else:
            row.data['matches'].pop(key, None)
        row.save()
    made = max(1, counts['made'])
    return {**counts, 'waiting': len(waiting) - done, 'processes': processes,
            'seconds_per_report': round(seconds[1] / made, 1), 'seconds_reading': round(seconds[0] / made, 1),
            'seconds': round(time.monotonic() - began)}
