"""Kalibrace casu zaznamu podle GPS znacek.

    UTC(n) = start_ms / 1000 + correction + n / sample_rate

start_ms je cas z nazvu souboru (cas odvozeny z poctu vzorku). Hodiny vzorku se po
restartu radio-observeru nastavi znovu, proto se oprava pocita zvlast v kazdem useku
mezi restarty. Ktera desetisekunda ke znacce patri, urcuje systemovy (NTP) cas zapisu
snimku; presny okamzik dava nabezna hrana znacky.

Databaze drzi nactene znacky, takze hodinovy beh cte ze souboru jen to, co je nove.
Nocni kontrola (fresh=True) znacky z minuleho dne nacte znovu a vysledky porovna.
"""
import os
import re
import time
from collections import namedtuple
from datetime import datetime, timedelta, timezone

import numpy as np
from django.db import transaction
from django.db.models import Q

from . import station_status
from .gps_marks import SAMPLE_RATE, find_mark, mark_scores, read_samples, sample_count
from .models import (ClockReading, ClockSegment, Event, RecordingTime, Station, TimeMark,
                     TimeStatistics)
from .station_status import UPLOAD_GRACE_SECONDS, find_station_dirs, parse_file_time

ALGORITHM = 1

ROW_SAMPLES = 16384                             # krok FFT, na jeho nasobcich zacinaji vsechny soubory
ROW_SECONDS = ROW_SAMPLES / SAMPLE_RATE
GRID_MS = ROW_SECONDS * 1000
GRID_TOLERANCE_MS = 1.2                         # nazvy souboru jsou zaokrouhlene na ms
RESTART_JUMP = 1.6                              # DATE ma rozliseni 1 s, mensi skok z nej neni poznat
SAME_GRID_JUMP = 1.2                            # totez pro mediany, kdyz se mrizka FFT neposunula

MARK_PERIOD = 10
WIDE = 38400                                    # +-0,4 s, hledani podle NTP
NARROW = 2880                                   # +-30 ms, hledani podle jiz znamych znacek
EDGE = 80
MIN_READINGS = 6
MIN_MARKS = 5
MIN_PHASE = 0.2                                 # mensi posun znacek je v nejistote NTP
OUTLIER = 0.004

ERROR_BINS = [0, 60, 300, 900, 3600, 1e9]       # vzdalenost zaznamu od znacky [s]
NTP_ERROR = 0.1
MAX_DRIFT = 12e-6                               # nejvetsi namereny chod hodin vzorku

CONTEXT = timedelta(hours=24)                   # znacky pred pocitanou hodinou
FRESH_CONTEXT = timedelta(hours=6)
LOOKAHEAD = timedelta(hours=2)
KEEP_READINGS = timedelta(days=40)

LATE_AFTER = timedelta(hours=26)
LATE_LIMIT = timedelta(days=31)
LATE_BUDGET = 900                               # [s]

Fit = namedtuple('Fit', 'marks phase system_offset system_scatter errors slope grid')


# --- cas -------------------------------------------------------------------------------

def to_ms(when):
    return round(when.timestamp() * 1000)


def to_datetime(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc)


def _hour_dirs(station_dirs, kind, start, end):
    hour = start.replace(minute=0, second=0, microsecond=0)
    while hour < end:
        for station_dir in station_dirs:
            yield os.path.join(station_dir, kind, f'{hour:%Y}', f'{hour:%m}', f'{hour:%d}', f'{hour:%H}')
        hour += timedelta(hours=1)


def _list_files(path):
    try:
        with os.scandir(path) as entries:
            return sorted((e.name, e.path) for e in entries)
    except (FileNotFoundError, NotADirectoryError):
        return []


# --- nacteni souboru -------------------------------------------------------------------

def _read_snapshot_header(path):
    """(pocet radku, cas zapisu), nebo None."""
    try:
        with open(path, 'rb') as f:
            header = f.read(11520).replace(b'\0', b'').decode('latin1')
    except FileNotFoundError:
        return None
    rows = re.search(r'(?<!Z)NAXIS2  = +(\d+)', header)
    date = re.search(r"DATE    = '([^'.]+)", header)
    if not rows or not date:
        return None
    try:
        written = datetime.strptime(date.group(1).strip(), '%Y-%m-%dT%H:%M:%S').replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return int(rows.group(1)), int(written.timestamp())


def sync_readings(station, station_dirs, start, end):
    """Ulozi casy z hlavicek snimku, ktere v databazi jeste nejsou."""
    margin = 2 * 3600 * 1000
    known = set(ClockReading.objects.filter(
        station=station, start_ms__range=(to_ms(start) - margin, to_ms(end) + margin),
    ).values_list('start_ms', flat=True))
    new = {}
    for path in _hour_dirs(station_dirs, 'snapshots', start, end):
        for name, file_path in _list_files(path):
            when = parse_file_time(name)
            if not when or not name.endswith('.fits') or to_ms(when) in known:
                continue
            header = _read_snapshot_header(file_path)
            if header:
                new[to_ms(when)] = ClockReading(
                    station=station, start_ms=to_ms(when), rows=header[0], written=header[1])
    ClockReading.objects.bulk_create(new.values(), batch_size=1000, ignore_conflicts=True)


def load_recordings(station, station_dirs, start, end):
    """Zaznamy v ulozisti spojene s tim, co uz o nich vi databaze."""
    found = {}
    for path in _hour_dirs(station_dirs, 'meteors', start, end):
        for name, file_path in _list_files(path):
            when = parse_file_time(name)
            for suffix in ('_met.fits', '_raws.fits'):
                if when and name.endswith(suffix):
                    entry = found.setdefault(name[:-len(suffix)], {'start_ms': to_ms(when), 'path': None, 'samples': 0})
                    if suffix == '_raws.fits':
                        try:
                            info = os.stat(file_path)
                        except FileNotFoundError:
                            continue
                        # Soubor, ktery se jeste nahrava, se nacte az v pristim behu
                        if time.time() - info.st_mtime >= UPLOAD_GRACE_SECONDS:
                            entry.update(path=file_path, samples=sample_count(info.st_size))

    recordings = {r.name: r for r in RecordingTime.objects.filter(name__in=list(found))}
    for name, entry in found.items():
        recording = recordings.setdefault(name, RecordingTime(
            name=name, station=station, start_ms=entry['start_ms']))
        if entry['samples'] and recording.samples != entry['samples']:
            recording.samples = entry['samples']
            recording.marks_read = recording.final = False
        recording.path = entry['path']
    return sorted(recordings.values(), key=lambda r: r.start_ms)


def load_oscillator(station_dirs, start, end):
    """Mereni kmitoctu lokalniho oscilatoru z freq.csv: pole [cas, kmitocet]."""
    rows = []
    day = start.date()
    while day <= end.date():
        for station_dir in station_dirs:
            folder = os.path.join(station_dir, 'data', f'{day:%Y}', f'{day:%m}', f'{day:%d}')
            for name, path in _list_files(folder):
                if name.endswith('freq.csv'):
                    with open(path, encoding='latin1') as f:
                        for line in f:
                            match = re.match(r'([\d.]+),([\d.]+)', line)
                            if match:
                                try:
                                    rows.append((float(match.group(1)), float(match.group(2))))
                                except ValueError:
                                    pass
        day += timedelta(days=1)
    return np.array(sorted(rows)).reshape(-1, 2)


def disturbed_oscillator(oscillator, times):
    """Je kmitocet v okoli +-10 min aspon v petine mereni o vic nez 100 Hz jinde?"""
    if not len(oscillator):
        return np.zeros(len(times), bool)
    median = np.median(oscillator[:, 1])
    result = []
    for t in times:
        a, b = np.searchsorted(oscillator[:, 0], [t - 600, t + 600])
        near = oscillator[a:b, 1]
        result.append(len(near) > 5 and np.mean(abs(near - median) > 100) > .2)
    return np.array(result, bool)


# --- useky mezi restarty ---------------------------------------------------------------

def grid_residual(start_ms, reference_ms):
    """Odchylka zacatku souboru od mrizky FFT v ms."""
    return (np.asarray(start_ms, float) - reference_ms + GRID_MS / 2) % GRID_MS - GRID_MS / 2


def _split_by_grid(readings):
    """Restart, ktery neudela velky skok v case, prozradi posun mrizky FFT."""
    cuts, first, low, high = [], 0, 0.0, 0.0
    for i in range(1, len(readings)):
        r = float(grid_residual(readings[i, 0], readings[first, 0]))
        if max(high, r) - min(low, r) <= GRID_TOLERANCE_MS:
            low, high = min(low, r), max(high, r)
        elif i + 1 < len(readings) and abs(grid_residual(readings[i + 1, 0], readings[i, 0])) <= GRID_TOLERANCE_MS:
            cuts.append(i)
            first, low, high = i, 0.0, 0.0
    return np.split(readings, cuts)


def _is_restart(readings, offsets, i):
    """Je skok pred ctenim i restart, nebo se jen jeden snimek zapsal pozde?

    Restart skoro vzdy posune mrizku FFT. Kdyz se neposunula, musi se casy lisit
    trvale; median peti cteni se kvuli rozliseni DATE zmeni nejvys o 1 s.
    """
    if abs(grid_residual(readings[i, 0], readings[i - 1, 0])) > GRID_TOLERANCE_MS:
        return True
    return abs(np.median(offsets[i:i + 5]) - np.median(offsets[max(0, i - 5):i])) > SAME_GRID_JUMP


def split_segments(readings, write_delay):
    """Rozdeli cteni [start_ms, radky, cas zapisu] na useky mezi restarty."""
    readings = np.array(sorted(readings), float).reshape(-1, 3)
    if len(readings) < MIN_READINGS:
        return []
    offsets = system_offsets(readings, write_delay)
    # Jednotlivy chybny cas neni restart
    padded = np.pad(offsets, 2, mode='edge')
    medians = np.median(np.lib.stride_tricks.sliding_window_view(padded, 5), axis=1)
    good = abs(offsets - medians) <= RESTART_JUMP
    readings, offsets = readings[good], offsets[good]
    jumps = [i for i in np.where(abs(np.diff(offsets)) > RESTART_JUMP)[0] + 1 if _is_restart(readings, offsets, i)]
    return [part for group in np.split(readings, jumps) for part in _split_by_grid(group)
            if len(part) >= MIN_READINGS]


def system_offsets(readings, write_delay):
    """Systemovy cas minus cas vzorku; skutecna hodnota je o 0 az 1 s vetsi."""
    return readings[:, 2] - readings[:, 0] / 1000 - readings[:, 1] * ROW_SECONDS - write_delay


def middle_of_unit_spread(values):
    """Stred hodnot, ktere kvuli rozliseni 1 s lezi rovnomerne v rozsahu (x - 1, x)."""
    low, high = np.percentile(values, [3, 97])
    return (low + high + 1) / 2, max(0.0, high - low - 1)


def ntp_correction(readings, write_delay):
    """Hruba oprava jen ze systemoveho casu, jako funkce casu vzorku [s]."""
    t, offsets = readings[:, 0] / 1000, system_offsets(readings, write_delay)
    line = np.polyfit(t - t[0], offsets + .5, 1 if len(t) > 12 else 0)
    line[-1] += middle_of_unit_spread(offsets - np.polyval(line, t - t[0]))[0]
    return lambda x: np.polyval(line, np.asarray(x, float) - t[0])


# --- znacky ----------------------------------------------------------------------------

def expected_marks(recordings, correction, half, phase):
    """Kde v zaznamech maji byt znacky: [(zaznam, vzorek, UTC)]."""
    tasks = []
    for recording in recordings:
        start = recording.start_ms / 1000
        start += float(correction(start))
        mark = round(float(np.ceil((start - phase) / MARK_PERIOD) * MARK_PERIOD + phase), 3)
        while mark < start + recording.samples / SAMPLE_RATE:
            sample = int((mark - start) * SAMPLE_RATE)
            if half + EDGE < sample < recording.samples - half - EDGE:
                tasks.append((recording, sample, mark))
            mark = round(mark + MARK_PERIOD, 3)
    return tasks


def read_marks(tasks, half, threshold):
    marks = []
    for recording, sample, utc in tasks:
        try:
            signal = read_samples(recording.path, sample - half, 2 * half)
        except FileNotFoundError:
            continue
        if signal is None:
            continue
        edge, score = find_mark(signal)
        if score > threshold and np.isfinite(edge):
            marks.append(TimeMark(recording=recording, sample=float(sample - half + edge), utc=utc, score=score))
    return marks


def coarse_tasks(recordings, correction, phase):
    """Kazdych asi 30 min (u mnoha zaznamu 2 h) ctyri ocekavane znacky."""
    tasks = expected_marks(recordings, correction, WIDE, phase)
    step = 7.2e6 if len(tasks) > 200 else 1.8e6
    chosen, group_start, count = [], None, 0
    for task in tasks:
        if group_start is None or task[0].start_ms - group_start > step:
            group_start, count = task[0].start_ms, 0
        if count < 4:
            chosen.append(task)
            count += 1
    return chosen


def detect_phase(recordings, correction, threshold):
    """Poloha znacek vuci celym 10 s, kdyz GPS nebezi zarovnane na UTC. None, kdyz neni jasna."""
    length = MARK_PERIOD * int(SAMPLE_RATE) + 960
    candidates = [r for r in recordings if r.path and r.samples > 6 * SAMPLE_RATE]
    phases = []
    for recording in candidates[::max(1, len(candidates) // 40)]:
        try:
            signal = read_samples(recording.path, 0, min(recording.samples, length))
        except FileNotFoundError:
            continue
        if signal is None:
            continue
        index, scores = mark_scores(signal)
        best = int(np.argmax(scores))
        if scores[best] > max(threshold, 2.5):
            start = recording.start_ms / 1000
            phases.append((start + index[best] / SAMPLE_RATE + float(correction(start))) % MARK_PERIOD)
    if len(phases) < MIN_MARKS:
        return None
    phases = np.array(phases)
    circle = np.exp(2j * np.pi * phases / MARK_PERIOD)
    center = np.angle(np.median(circle.real) + 1j * np.median(circle.imag)) / 2 / np.pi * MARK_PERIOD
    around = wrap_period(phases - center)
    if np.mean(abs(around - np.median(around)) < .4) <= .7:
        return None
    return float(wrap_period(center + np.median(around)))


def wrap_period(x):
    return (x + MARK_PERIOD / 2) % MARK_PERIOD - MARK_PERIOD / 2


def good_marks(times, corrections):
    """Vyradi znacky, ktere se o vic nez 4 ms lisi od deseti sousednich."""
    ok = np.ones(len(times), bool)
    for _ in range(4):
        index, bad = np.where(ok)[0], []
        for q, i in enumerate(index):
            near = index[max(0, q - 5):q + 6]
            near = near[near != i]
            if len(near) < 4:
                continue
            slope = np.median(np.diff(corrections[near]) / np.maximum(np.diff(times[near]), 1))
            if abs(corrections[i] - np.median(corrections[near] - slope * (times[near] - times[i]))) > OUTLIER:
                bad.append(i)
        if not bad:
            break
        ok[bad] = False
    return ok


def _rough_line(marks):
    """Oprava z hrubych znacek, odolna proti falesnym."""
    marks = sorted(marks, key=lambda m: (m.recording.start_ms, m.utc))
    t = np.array([m.recording.start_ms / 1000 for m in marks])
    o = np.array([m.utc - m.recording.start_ms / 1000 - m.sample / SAMPLE_RATE for m in marks])
    keep = np.ones(len(t), bool)
    slope_known = np.ptp(t) > 1800
    line = np.polyfit(t - t[0], o, 1) if slope_known else np.array([0.0, np.median(o)])
    for _ in range(6):
        rest = o - np.polyval(line, t - t[0])
        rest = abs(rest - np.median(rest))
        keep = rest < max(.02, 2.5 * np.median(rest))
        slope_known = np.ptp(t[keep]) > 1800
        line = np.polyfit(t[keep] - t[0], o[keep], 1) if slope_known else np.array([0.0, np.median(o[keep])])
    times, values, origin = t[keep], o[keep], t[0]

    def correction(x):
        x = float(x)
        if x < times[0]:
            return values[0] + line[0] * (x - times[0])
        if x > times[-1]:
            return values[-1] + line[0] * (x - times[-1])
        return float(np.interp(x, times, values))
    return correction, int(keep.sum())


class Grid:
    """Zacatky zaznamu zpresnene z celych ms na mrizku FFT."""
    def __init__(self, starts_ms):
        starts_ms = np.asarray(starts_ms, float)
        self.reference = starts_ms[0]
        rest = grid_residual(starts_ms, self.reference)
        self.center = (rest.max() + rest.min()) / 2
        self.is_consistent = np.ptp(rest) <= GRID_TOLERANCE_MS

    def exact(self, start_ms):
        """Zacatek v sekundach."""
        steps = np.round((np.asarray(start_ms, float) - self.reference) / GRID_MS)
        return (self.reference + self.center + steps * GRID_MS) / 1000

    def contains(self, start_ms):
        return abs(grid_residual(start_ms, self.reference + self.center)) <= GRID_TOLERANCE_MS


def neighbour_errors(times, corrections, usable):
    """Chyba dopoctu, kdyz se jedna znacka vynecha: [(vzdalenost, chyba, poradi)]."""
    return np.array([
        (min(times[i] - times[i - 1], times[i + 1] - times[i]),
         abs(corrections[i] - np.interp(times[i], times[[i - 1, i + 1]], corrections[[i - 1, i + 1]])), i)
        for i in range(1, len(times) - 1)
        if times[i - 1] < times[i] < times[i + 1] and usable[i]]).reshape(-1, 3)


def _error_table(errors):
    """95% chyba podle vzdalenosti od znacky; s rostouci vzdalenosti neklesa."""
    table = []
    for low, high in zip(ERROR_BINS, ERROR_BINS[1:]):
        values = errors[(errors[:, 0] >= low) & (errors[:, 0] < high), 1]
        value = np.percentile(values, 95) if len(values) > 9 else np.nan
        table.append(np.nanmax([value, table[-1]]) if table and not np.isnan(table[-1]) else value)
    return table


def fit_segment(recordings, readings, known, station, phase, may_search_phase, oscillator):
    """Najde znacky v novych zaznamech useku a spocte prubeh opravy. None, kdyz znacky nestaci."""
    unread = [r for r in recordings if r.path and r.samples and not r.marks_read]
    by_ntp = ntp_correction(readings, station.write_delay)
    threshold = station.mark_threshold
    trusted = [m for m in known if not m.rejected]

    # 1. pruchod: par znacek v sirokem okne podle NTP
    # Dokud je usek neznamy, plati prisnejsi prah, aby se nechytly nahodne spicky
    tasks = coarse_tasks(unread, by_ntp, phase)
    rough = read_marks(tasks, WIDE, threshold if trusted else max(threshold, 2.0))
    if not trusted and len(rough) < max(MIN_MARKS, .3 * len(tasks)) and may_search_phase:
        found = detect_phase(unread, by_ntp, threshold)
        if found is not None:
            phase = 0.0 if abs(found) < MIN_PHASE else round(found, 3)
            rough = read_marks(coarse_tasks(unread, by_ntp, phase), WIDE, threshold)
    if len(trusted) + len(rough) < MIN_MARKS:
        return None
    correction, supporters = _rough_line(trusted + rough)
    if supporters < MIN_MARKS:
        return None

    # 2. pruchod: vsechny znacky v uzkem okne
    marks = list(known) + read_marks(expected_marks(unread, correction, NARROW, phase), NARROW, threshold)
    if len(marks) < MIN_MARKS:
        return None
    marks.sort(key=lambda m: (m.utc, m.recording.start_ms))
    grid = Grid([r.start_ms for r in recordings])
    times = np.array([m.utc for m in marks])
    corrections = times - grid.exact([m.recording.start_ms for m in marks]) - np.array([m.sample for m in marks]) / SAMPLE_RATE
    ok = good_marks(times, corrections)
    if ok.sum() < MIN_MARKS:
        return None
    disturbed = disturbed_oscillator(oscillator, times)
    for mark, value, is_ok, is_disturbed in zip(marks, corrections, ok, disturbed):
        mark.changed = mark.pk is None or mark.rejected == is_ok
        mark.correction, mark.rejected, mark.lo_disturbed = float(value), not is_ok, bool(is_disturbed)

    times, corrections = times[ok], corrections[ok]
    offset, scatter = middle_of_unit_spread(_mark_minus_system(readings, times, corrections, station.write_delay))
    errors = neighbour_errors(times, corrections, ~disturbed[ok])
    slope = np.polyfit(times - times[0], corrections, 1)[0] if np.ptp(times) > 300 else 0.0
    return Fit(marks, phase, float(offset), float(scatter), _error_table(errors), float(slope), grid)


def _mark_minus_system(readings, times, corrections, write_delay):
    ends = readings[:, 0] / 1000 + readings[:, 1] * ROW_SECONDS
    return readings[:, 2] - ends - np.interp(ends, times - corrections, corrections) - write_delay


# --- vysledky --------------------------------------------------------------------------

def apply_fit(recordings, fit, fresh):
    """Zapise opravu do zaznamu useku."""
    good = [m for m in fit.marks if not m.rejected]
    # Znacky mimo UTC davaji jen presny chod, absolutni cas je z NTP
    shift = fit.system_offset if fit.phase else 0.0
    times = np.array([m.utc for m in good]) + shift
    corrections = np.array([m.correction for m in good]) + shift
    disturbed = [m.lo_disturbed for m in good]
    for recording in recordings:
        start = float(fit.grid.exact(recording.start_ms))
        half = recording.samples / SAMPLE_RATE / 2
        center = start + float(np.interp(start, times - corrections, corrections)) + half
        nearest = int(np.argmin(abs(times - center)))
        distance = abs(times[nearest] - center)
        inside = distance <= half
        near = abs(times - center) < 900
        slope = fit.slope
        if near.sum() > 4 and np.ptp(times[near]) > 300:
            slope = np.polyfit(times[near] - center, corrections[near], 1)[0]
        if inside:
            value = corrections[nearest] + slope * (center - times[nearest])
        elif times[0] <= center <= times[-1]:
            value = np.interp(center, times, corrections)
        else:
            value = corrections[nearest] + fit.slope * (center - times[nearest])
        error = fit.errors[0 if inside else int(np.searchsorted(ERROR_BINS, distance, 'right')) - 1]

        recording.correction = float(value - slope * half + start - recording.start_ms / 1000)
        recording.sample_rate = float(SAMPLE_RATE / (1 + slope))
        recording.lo_disturbed = bool(disturbed[nearest])
        recording.source = 'ntp' if fit.phase else 'gps' if inside else 'gps_interp'
        recording.error = NTP_ERROR if fit.phase else None if np.isnan(error) else float(error)
        recording.final = bool(fresh or inside or times[-1] > center)
        recording.marks_read = recording.marks_read or bool(recording.path and recording.samples)


def apply_ntp(recordings, readings, station, fresh):
    correction = ntp_correction(readings, station.write_delay)
    for recording in recordings:
        recording.correction = float(correction(recording.start_ms / 1000))
        recording.sample_rate = SAMPLE_RATE
        recording.error = NTP_ERROR if len(readings) > 12 else .5
        recording.source = 'ntp'
        recording.final = fresh


def assign_recordings(recordings, segments):
    """Rozdeli zaznamy do useku. Na hranici, kde cas nestaci, rozhodne mrizka FFT."""
    groups = [[] for _ in segments]
    grids = [Grid(readings[:, 0]) for readings in segments]
    for recording in recordings:
        i = max(0, int(np.searchsorted([s[0, 0] for s in segments], recording.start_ms, 'right')) - 1)
        if i + 1 < len(segments) and not grids[i].contains(recording.start_ms) and grids[i + 1].contains(recording.start_ms):
            i += 1
        # Daleko od snimku useku uz neni jiste, ze mezitim nebyl restart
        if segments[i][0, 0] - 7.2e6 <= recording.start_ms <= segments[i][-1, 0] + 7.2e6:
            groups[i].append(recording)
    return groups


def find_segment(station, readings):
    """Usek z databaze, do ktereho cteni patri, nebo novy (jeste neulozeny)."""
    first, last = int(readings[0, 0]), int(readings[-1, 0])
    for segment in ClockSegment.objects.filter(
            station=station, start_ms__lte=last, end_ms__gte=first).order_by('-start_ms'):
        if abs(grid_residual(first, segment.start_ms)) <= GRID_TOLERANCE_MS:
            segment.end_ms = max(segment.end_ms, last)
            return segment
    return ClockSegment(station=station, start_ms=first, end_ms=last)


def load_segments(station, start, end):
    readings = ClockReading.objects.filter(
        station=station, start_ms__range=(to_ms(start), to_ms(end))).values_list('start_ms', 'rows', 'written')
    return split_segments(readings, station.write_delay)


def hour_statistics(station, hour, results, recordings):
    """Odchylky obou hodin od GPS v jedne hodine; hodiny minus GPS."""
    low, high = hour.timestamp(), hour.timestamp() + 3600
    in_hour = [r for r in recordings if low <= r.start_ms / 1000 < high]
    values = {
        'recordings': len(in_hour),
        'recordings_gps': sum(r.source in ('gps', 'gps_interp') for r in in_hour),
        'marks': 0, 'marks_rejected': 0, 'marks_on_utc': True,
        'sample_offset': None, 'sample_scatter': None, 'drift': None,
        'system_offset': None, 'system_scatter': None,
    }
    best = None
    for readings, fit in results:
        inside = readings[(readings[:, 0] / 1000 >= low) & (readings[:, 0] / 1000 < high)]
        if fit and len(inside) and (best is None or len(inside) > len(best[0])):
            best = inside, fit
    if best:
        readings, fit = best
        good = [m for m in fit.marks if not m.rejected]
        times = np.array([m.utc for m in good])
        corrections = np.array([m.correction for m in good])
        here = (times >= low) & (times < high)
        values['marks'] = int(here.sum())
        values['marks_rejected'] = sum(m.rejected and low <= m.utc < high for m in fit.marks)
        values['marks_on_utc'] = not fit.phase
        # Mimo znacky se nedopocitava dal nez hodinu
        middle = low + 1800
        if abs(times - middle).min() <= 5400:
            phase = wrap_period(fit.phase)
            near = abs(times - middle) <= 5400
            slope = fit.slope
            if near.sum() > 4 and np.ptp(times[near]) > 1800:
                slope = np.polyfit(times[near] - middle, corrections[near], 1)[0]
            values['sample_offset'] = float(phase - np.interp(middle, times, corrections))
            values['drift'] = float(-slope * 1e6)
            if len(readings) >= 20:
                offset, scatter = middle_of_unit_spread(
                    _mark_minus_system(readings, times, corrections, station.write_delay))
                values['system_offset'], values['system_scatter'] = float(offset + phase), float(scatter)
        errors = neighbour_errors(times, corrections, here)
        if len(errors) >= 3:
            values['sample_scatter'] = float(np.percentile(errors[:, 1], 95))
    if not best and not in_hour:
        return
    TimeStatistics.objects.update_or_create(station=station, hour=hour, defaults=values)


def apply_to_events(recordings):
    """Prenese opravy do udalosti. Puvodni cas obs_start_time zustava."""
    by_name = {f'{r.name}_met.fits': r for r in recordings}
    names = list(by_name)
    updated = 0
    for i in range(0, len(names), 1000):
        events = list(Event.objects.filter(
            met_file__name__in=names[i:i + 1000]).select_related('met_file').defer('metadata'))
        for event in events:
            recording = by_name[event.met_file.name]
            event.time_source, event.time_error = recording.source, recording.error
            event.corrected_time_flag = recording.source in ('gps', 'gps_interp', 'ntp')
            event.corrected_start_time = None if recording.correction is None else to_datetime(
                recording.start_ms / 1000 + recording.correction)
        Event.objects.bulk_update(
            events, ['time_source', 'time_error', 'corrected_time_flag', 'corrected_start_time'], batch_size=500)
        updated += len(events)
    return updated


def _save(results, changed, reread):
    with transaction.atomic():
        for _, fit, segment, _ in results:
            if fit:
                last = max((m for m in fit.marks if not m.rejected), key=lambda m: m.utc)
                shift = fit.system_offset if fit.phase else 0.0
                # Prepocet stareho dne nesmi vratit posledni znacku useku zpet
                if segment.last_mark is None or last.utc - last.correction >= segment.last_mark:
                    segment.last_mark = last.utc - last.correction
                    segment.last_correction = last.correction + shift
                    segment.drift = fit.slope
                    segment.system_offset = fit.system_offset + wrap_period(fit.phase)
                    segment.system_scatter = fit.system_scatter
                segment.mark_phase = fit.phase
            segment.save()
        for recording in changed:
            recording.segment_id = recording.segment.pk if recording.segment else None
            recording.algorithm = ALGORITHM
            recording.save()
        TimeMark.objects.filter(recording__in=[r.name for r in reread]).delete()
        marks = [m for _, fit, _, _ in results if fit for m in fit.marks if m.changed]
        saved = {r.name for r in changed}
        TimeMark.objects.bulk_create(
            [m for m in marks if m.pk is None and m.recording.name in saved], batch_size=1000)
        TimeMark.objects.bulk_update(
            [m for m in marks if m.pk is not None], ['correction', 'rejected', 'lo_disturbed'], batch_size=1000)
        apply_to_events(changed)


def calibrate_station(station, station_dirs, start, end, fresh=False, now=None):
    """Spocte opravy zaznamu stanice od start do end (cele hodiny).

    fresh=True nacte znacky z tohoto obdobi znovu a vrati, kolik oprav se zmenilo.
    """
    now = now or datetime.now(timezone.utc)
    window = start - (FRESH_CONTEXT if fresh else CONTEXT), min(now, end + LOOKAHEAD)
    sync_readings(station, station_dirs, *window)
    recordings = load_recordings(station, station_dirs, *window)
    segments = load_segments(station, *window)
    target = to_ms(start), to_ms(end)

    before, reread = {}, []
    if fresh:
        for recording in recordings:
            if target[0] <= recording.start_ms < target[1]:
                before[recording.name] = recording.correction, recording.error
                recording.final = False
                if recording.path:
                    recording.marks_read = False
                    reread.append(recording)

    known = {}
    reread_names = {r.name for r in reread}
    by_name = {r.name: r for r in recordings}
    for mark in TimeMark.objects.filter(recording__in=[n for n in by_name if n not in reread_names]):
        mark.recording = by_name[mark.recording_id]
        known.setdefault(mark.recording_id, []).append(mark)

    may_search_phase = fresh or TimeMark.objects.filter(recording__station=station).exists()
    oscillator = load_oscillator(station_dirs, *window)
    changed, results, assigned = [], [], set()
    for readings, group in zip(segments, assign_recordings(recordings, segments) if segments else []):
        segment = find_segment(station, readings)
        fit = None
        if group:
            marks = [m for r in group for m in known.get(r.name, [])]
            fit = fit_segment(group, readings, marks, station, segment.mark_phase if marks else 0.0,
                              may_search_phase, oscillator)
        pending = [r for r in group if not r.final]
        if fit:
            apply_fit(pending, fit, fresh)
        elif pending:
            apply_ntp(pending, readings, station, fresh)
        for recording in pending:
            recording.segment = segment
        assigned.update(r.name for r in group)
        changed += pending
        results.append((readings, fit, segment, group))

    for recording in recordings:
        if recording.name not in assigned and not recording.final:
            recording.correction = recording.error = recording.sample_rate = recording.segment = None
            recording.source = 'none'
            changed.append(recording)
    _save(results, changed, reread)

    hour = start if fresh else start - LOOKAHEAD
    while hour < end:
        hour_statistics(station, hour, [(r, f) for r, f, _, _ in results], recordings)
        hour += timedelta(hours=1)

    differences = [abs(r.correction - before[r.name][0]) for r in recordings
                   if r.name in before and before[r.name][0] is not None and r.correction is not None
                   and abs(r.correction - before[r.name][0]) > max(1e-4, 3 * (before[r.name][1] or 0))]
    return {
        'recordings': sum(target[0] <= r.start_ms < target[1] for r in recordings),
        'updated': len(changed),
        'marks': sum(len(f.marks) for _, f, _, _ in results if f),
        'without_marks': sum(1 for _, f, _, group in results if group and not f),
        'corrected_differences': len(differences),
        'largest_difference': max(differences, default=0.0),
    }


# --- rychly odhad pri indexaci ---------------------------------------------------------

def estimate_new_events(station, station_dirs, now=None):
    """Doplni predbezny cas udalostem, na ktere jeste neprisla kalibrace."""
    now = now or datetime.now(timezone.utc)
    events = list(Event.objects.filter(
        station=station, time_source__isnull=True, met_file__isnull=False,
        obs_start_time__gte=now - CONTEXT).select_related('met_file').defer('metadata'))
    if not events:
        return 0

    # Kalibrace mohla soubor zpracovat driv nez indexace
    names = {e.met_file.name[:-len('_met.fits')] for e in events}
    done = list(RecordingTime.objects.filter(name__in=names))
    updated = apply_to_events(done)
    done = {r.name for r in done}
    events = [e for e in events if e.met_file.name[:-len('_met.fits')] not in done]

    sync_readings(station, station_dirs, now - timedelta(hours=3), now)
    segments = load_segments(station, now - CONTEXT, now)
    if not segments:
        return updated
    recordings = []
    for event in events:
        when = parse_file_time(event.met_file.name)
        if when:
            recordings.append(RecordingTime(name=event.met_file.name[:-len('_met.fits')], start_ms=to_ms(when)))
    ready = []
    for readings, group in zip(segments, assign_recordings(recordings, segments)):
        segment, grid = find_segment(station, readings), Grid(readings[:, 0])
        by_ntp = ntp_correction(readings, station.write_delay)
        for recording in group:
            if not grid.contains(recording.start_ms):
                continue    # Restart, po kterem jeste neni dost snimku; pristi beh to zkusi znovu
            start = recording.start_ms / 1000
            if segment.last_correction is None:
                recording.correction, recording.error = float(by_ntp(start)), 1.0
            else:
                age = start - segment.last_mark
                recording.correction = segment.last_correction + segment.drift * age
                recording.error = max(.01, MAX_DRIFT * abs(age))
                if segment.mark_phase:
                    recording.error += NTP_ERROR
            recording.source = 'estimate'
            ready.append(recording)
    return updated + apply_to_events(ready)


# --- ulohy pro vsechny stanice ---------------------------------------------------------

def _for_all_stations(root, work):
    dirs = find_station_dirs(root or station_status.STORAGE_ROOT)
    if not dirs:
        raise RuntimeError('Uloziste je prazdne nebo nepripojene, casy se nepocitaji')
    results, errors = {}, {}
    for station in Station.objects.filter(identifier__in=list(dirs)).order_by('identifier'):
        try:
            result = work(station, dirs[station.identifier])
        except TimeoutError:
            raise
        except Exception as e:
            print(f'{station.identifier}: kalibrace casu selhala: {e}')
            errors[station.identifier] = str(e)
            continue
        if result:
            print(f'{station.identifier}: {result}')
            results[station.identifier] = result
    return {'stations': results, 'errors': errors}


def _calibrate_if_data(station, station_dirs, start, end, fresh, now):
    result = calibrate_station(station, station_dirs, start, end, fresh, now)
    return result if result['recordings'] or result['updated'] else None


def calibrate_hour(root=None, now=None):
    """Zkalibruje predchozi celou hodinu a pak zaznamy, ktere prisly pozde."""
    now = now or datetime.now(timezone.utc)
    end = now.replace(minute=0, second=0, microsecond=0)
    result = _for_all_stations(
        root, lambda station, dirs: _calibrate_if_data(station, dirs, end - timedelta(hours=1), end, False, now))
    result['late_days'] = calibrate_late_events(root, now)
    return result


def calibrate_late_events(root=None, now=None):
    """Dopocita dny, ze kterych se udalosti zaindexovaly az po hodinove kalibraci."""
    now = now or datetime.now(timezone.utc)
    dirs = find_station_dirs(root or station_status.STORAGE_ROOT)
    late = Event.objects.filter(
        Q(time_source__isnull=True) | Q(time_source='estimate'), met_file__isnull=False,
        obs_start_time__range=(now - LATE_LIMIT, now - LATE_AFTER))
    began, days, tried = time.monotonic(), set(), set()
    while time.monotonic() - began < LATE_BUDGET:
        event = late.exclude(pk__in=tried).order_by('-obs_start_time').select_related('station').first()
        if not event:
            break
        tried.add(event.pk)
        day = event.obs_start_time.replace(hour=0, minute=0, second=0, microsecond=0)
        try:
            calibrate_station(event.station, dirs.get(event.station_id, []), day, day + timedelta(days=1), True, now)
        except TimeoutError:
            raise
        except Exception as e:
            print(f'{event.station_id} {day:%Y-%m-%d}: kalibrace casu selhala: {e}')
            continue
        # Zaznamy, ktere uz v ulozisti nejsou, by se jinak zkousely kazdou hodinu
        late.filter(station=event.station, obs_start_time__range=(day, day + timedelta(days=1))).update(
            time_source='none', corrected_time_flag=False)
        days.add(day)
    return sorted(days)


def check_day(day=None, root=None, now=None):
    """Nocni kontrola: cely den spocte znovu od zacatku a opravi rozdily."""
    now = now or datetime.now(timezone.utc)
    start = (day or now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    result = _for_all_stations(
        root, lambda station, dirs: _calibrate_if_data(station, dirs, start, start + timedelta(days=1), True, now))
    # Jen dva dny pred hranici, starsi obdobi muze prave pocitat jiny proces
    limit = min(now - KEEP_READINGS, start - FRESH_CONTEXT)
    ClockReading.objects.filter(start_ms__range=(to_ms(limit - timedelta(days=2)), to_ms(limit))).delete()
    return result
