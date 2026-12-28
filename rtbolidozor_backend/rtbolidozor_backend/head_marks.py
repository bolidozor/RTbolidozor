"""Echoes of meteor heads marked by people, measured in the I/Q recording around the mark.

Points of a mark are [sample of the recording, shift from GRAVES in Hz]. They do not contain the time,
so a later calibration of the clock does not make them wrong.
"""
import json
import os
import random

import numpy as np

from . import gmn, head_echo, reports
from .gmn_doppler import RATE, cut_out
from .gps_marks import SAMPLE_RATE, sample_count
from .models import Event, HeadMark, MultiStationEvent

VERSION = 1
SECONDS = 8.0                           # the meteor comes 1 to 2 s after the start of a recording
# name: (seconds, lowest and highest shift in Hz, window in samples)
VIEWS = {'near': (.9, -600.0, 900.0, 512), 'whole': (1.6, -3500.0, 3500.0, 256)}
PICTURE_WIDTH = 900
SHORTEST, LONGEST = .02, 1.5            # [s] how long a marked head can be
SLOPES = 150.0, 40000.0                 # [Hz/s] of a mark

TRAIL = 120.0                           # [Hz] a trail reaches so far from the carrier
HOP = 48                                # 2 ms
HAND = .025                             # [s] how far from the head a hand can be
BANDS = np.arange(600.0, 7000.0, 150.0)  # [Hz] distance from the mark where only noise is measured
PARTS = 8                               # the line is divided into so many parts and each is checked
NEAR = 70.0                             # [Hz] how far from the line the peaks are looked for


# --- recording --------------------------------------------------------------------------

def load(event):
    """I/Q around GRAVES with RATE from the start of the recording, or None. See `to_sample`."""
    path = gmn.raw_path(event)
    try:
        # Without a calibration: time zero is the first sample
        cut = path and cut_out(path, 0, SAMPLE_RATE, sample_count(os.path.getsize(path)), 0, 0, SECONDS)
    except OSError:
        return None
    return cut[1].astype('c8') if cut else None


FIRST_SAMPLE = 64                       # the filter of cut_out is centred on it


def to_sample(seconds):
    """Sample of the recording from seconds in the signal of `load`."""
    return seconds * SAMPLE_RATE + FIRST_SAMPLE


def to_seconds(sample):
    return (sample - FIRST_SAMPLE) / SAMPLE_RATE


def first_view(signal):
    """Where the picture starts, in seconds. It does not depend on the detector of heads, so it gives no hint."""
    onset = reports._onset(signal)
    return max(0.0, (onset or 1.0) - .6)


def picture(signal, view, begin):
    seconds, low, high, window = VIEWS[view]
    centers = np.linspace(begin * RATE, (begin + seconds) * RATE, PICTURE_WIDTH, endpoint=False).astype(int)
    inside = (centers >= window // 2) & (centers < len(signal) - window // 2)
    if not inside.any():
        return None
    part, frequencies = _along(signal, _noise_of(signal, window), centers[inside], np.zeros(inside.sum()), 0.0, window)
    step = frequencies[1] - frequencies[0]
    # The middle of the first and last row must lie half a row from the edge
    rows = np.arange(low + step / 2, high, step)
    columns = np.round((rows - frequencies[0]) / step).astype(int)
    power = np.zeros((PICTURE_WIDTH, len(rows)))
    power[inside] = part[:, columns]
    return reports._picture(power)


# --- measuring --------------------------------------------------------------------------

def _strengths(power, frequencies, middle_shift, offsets):
    """Mean power along the line for each offset, in multiples of noise."""
    rows = np.round((middle_shift + offsets - frequencies[0]) / (frequencies[1] - frequencies[0])).astype(int)
    return np.minimum(power[:, np.clip(rows, 0, power.shape[1] - 1)], head_echo.MAX_POWER).mean(axis=0)


def refine(signal, points):
    """The falling echo nearest to the mark, as JSON for HeadMark.result.

    status: measured, noise (nothing stands out of the noise there), trail (an echo that does not fall)
    or short (it is there, but its slope cannot be measured).
    """
    (t1, f1), (t2, f2) = [(to_seconds(sample), shift) for sample, shift in (points[0], points[-1])]
    middle_time, middle_shift = (t1 + t2) / 2, (f1 + f2) / 2
    marked = (f1 - f2) / (t2 - t1)
    window = 512 if t2 - t1 > .1 else 256
    centers = np.arange(int(t1 * RATE), int(t2 * RATE) + 1, HOP)
    centers = centers[(centers >= window // 2) & (centers < len(signal) - window // 2)]
    nothing = {'version': VERSION, 'status': 'noise'}
    if len(centers) < 5:
        return nothing
    times = centers / RATE - middle_time
    # At the carrier a strong trail would pull the line to itself, so that part is used only when nothing else is left
    clear = abs(middle_shift - marked * times) > TRAIL
    if clear.sum() >= 8 and np.ptp(times[clear]) >= SHORTEST:
        centers, times = centers[clear], times[clear]

    reach = min(60 + HAND * marked, 400.0)
    near = np.arange(-reach, reach + 1, 12.0)
    away = np.concatenate([-BANDS, BANDS])
    # A band is of no use where the line would cross the carrier with its trail
    away = away[abs(middle_shift + away) > abs(f1 - f2) / 2 + reach + 150]
    noises = _noise_of(signal, window)
    best, noise = None, 0.0
    slopes = marked * np.geomspace(.55, 1.8, 25)
    for slope in slopes:
        power, frequencies = _along(signal, noises, centers, times, slope, window)
        strengths = _strengths(power, frequencies, middle_shift, near)
        i = int(np.argmax(strengths))
        if best is None or strengths[i] > best[0]:
            best = float(strengths[i]), float(slope), float(middle_shift + near[i])
        for band in away:
            noise = max(noise, float(_strengths(power, frequencies, middle_shift + band, near).max()))
    strength, slope, shift = best
    result = {'version': VERSION, 'status': 'noise', 'strength': round(strength, 2), 'noise': round(noise, 2)}
    if strength <= noise:
        return result

    steady = np.arange(min(f1, f2) - 60, max(f1, f2) + 61, 12.0)
    if _loudness(signal, noises, centers, times, 0.0, window, steady) >= _loudness(
            signal, noises, centers, times, slope, window, shift + np.arange(-24.0, 25.0, 12.0)):
        return {**result, 'status': 'trail'}

    track = _peaks(signal, noises, centers, times, slope, shift, window)
    if track is None or track[1] < 3 * track[2]:
        return {**result, 'status': 'short'}
    used, slope, error, crossing = track
    crossing += middle_time
    power, frequencies = _along(signal, noises, centers, times, slope, window)
    row = np.round((slope * (crossing - middle_time) - frequencies[0]) / (frequencies[1] - frequencies[0])).astype(int)
    on_line = np.minimum(power[:, max(0, row - 1):row + 2].max(axis=1), head_echo.MAX_POWER)
    return {
        **result, 'status': 'measured', 'slope': round(slope, 1), 'error': round(error, 1),
        'crossing': round(to_sample(crossing), 1),
        'line': [[round(to_sample(t), 1), round(slope * (crossing - t), 1)] for t in (t1, t2)],
        # A trail can flatten the slope when nothing farther from the carrier is marked
        'near_carrier': max(abs(f1), abs(f2)) < 500,
        # Parts of the line where the echo really stands out; elsewhere the person only guessed it
        'heard': [bool(part.mean() > 3.5) for part in np.array_split(on_line, PARTS) if len(part)],
        'points': [[round(to_sample(t + middle_time), 1), round(float(f), 1)] for t, f in used]}


def _loudness(signal, noises, centers, times, slope, window, shifts):
    """Mean decibels along the loudest line. Unlike in _strengths, a strong echo has no limit."""
    power, frequencies = _along(signal, noises, centers, times, slope, window)
    rows = np.round((shifts - frequencies[0]) / (frequencies[1] - frequencies[0])).astype(int)
    return float(np.log10(np.maximum(power[:, rows], .1)).mean(axis=0).max())


def _along(signal, noises, centers, times, slope, window):
    """(power [time, shift in the middle of the mark], shifts): an echo falling by slope is a straight row."""
    frequencies = np.fft.fftshift(np.fft.fftfreq(head_echo.PADDED, 1 / RATE))
    frames = head_echo._slices(signal, centers - window // 2, window)
    offsets = (np.arange(window) - (window - 1) / 2) / RATE
    phase = np.exp(1j * np.pi * slope * offsets ** 2 + 2j * np.pi * slope * times[:, None] * offsets)
    power = abs(np.fft.fftshift(np.fft.fft(frames * (np.hanning(window) * phase), head_echo.PADDED, axis=1), axes=1)) ** 2
    rows = np.arange(len(frequencies)) - np.round(slope * times[:, None] * head_echo.PADDED / RATE).astype(int)
    return power / noises[rows % len(noises)], frequencies


def _noise_of(signal, window):
    """Mean power of noise for each shift, from the whole recording.

    A long trail would count as noise and disappear, so the noise at the carrier is taken from both sides of it.
    """
    everywhere = np.arange(0, len(signal) - window, window // 2)
    noise = head_echo._noise(abs(np.fft.fftshift(np.fft.fft(
        head_echo._slices(signal, everywhere, window) * np.hanning(window), head_echo.PADDED, axis=1), axes=1)) ** 2)
    distance = abs(np.fft.fftshift(np.fft.fftfreq(head_echo.PADDED, 1 / RATE)))
    noise[distance < 250] = np.median(noise[(distance >= 250) & (distance < 1000)])
    return noise


def _peaks(signal, noises, centers, times, slope, shift, window):
    """(points [time, shift], slope, error, crossing) of the echo, or None. Times are from the middle of the mark."""
    power, frequencies = _along(signal, noises, centers, times, slope, window)
    near = np.flatnonzero(abs(frequencies - shift) < NEAR)
    peak = near[np.argmax(power[:, near], axis=1)]
    rows = np.arange(len(times))
    height, left, right = power[rows, peak], power[rows, peak - 1], power[rows, peak + 1]
    with np.errstate(divide='ignore', invalid='ignore'):
        part = np.where((height >= left) & (height >= right), .5 * (left - right) / (left - 2 * height + right), 0)
    shifts = frequencies[peak] + np.nan_to_num(part) * (frequencies[1] - frequencies[0]) - slope * times
    good = height > head_echo.VISIBLE
    if good.sum() < 6:
        return None
    x, y = times[good], shifts[good]
    used = np.ones(len(x), bool)
    for _ in range(6):
        a, b = np.polyfit(x[used], y[used], 1)
        rest = y - (a * x + b)
        new = abs(rest) < max(12.0, 3 * 1.4826 * np.median(abs(rest[used])))
        if (new == used).all() or new.sum() < 6:
            break
        used = new
    if np.ptp(x[used]) < SHORTEST or a >= 0:
        return None
    # Neighbouring windows overlap, so only some points are independent
    independent = max(3.0, used.sum() * HOP / (window / 2))
    error = max(np.sqrt(np.mean(rest[used] ** 2) / independent), .5) / x[used].std()
    return np.stack([x[used], y[used]], 1), float(-a), float(error), float(-b / a)


# --- what to mark next ------------------------------------------------------------------

RANDOM_SHARE = .2                       # only pictures picked at random tell how many heads the detector misses
LOOK_AT = 40                            # multi-station events picked from at once


def _report(multibolid):
    try:
        with open(os.path.join(reports.REPORTS_DIR, reports.directory(multibolid), 'report.json'), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def detected(event):
    """What the detector found in the recording: {'slope', 'error'}, False for nothing, None when it is not known."""
    for multibolid in event.other_stations.filter(status='precise').only('pk', 'timestamp'):
        for station in (_report(multibolid) or {}).get('stations', []):
            if station['event'] == event.pk and station['pictures']:
                methods = (station['head'] or {}).get('methods') or {}
                best = next((methods[name] for name in ('iq', 'spectrogram', 'wavelet') if name in methods), None)
                return {'slope': best['slope'], 'error': best['error']} if best else False
    return None


def _is_readable(path):
    """Some stations send empty files, and cut_out needs at least half a second."""
    try:
        return bool(path) and sample_count(os.path.getsize(path)) >= SAMPLE_RATE / 2
    except OSError:
        return False


def _disputed(multibolid):
    """The detector found the head at some stations only."""
    heads = [bool(s['head']) for s in (_report(multibolid) or {}).get('stations', []) if s['pictures']]
    return any(heads) and not all(heads)


def next_event(user, multibolid=None):
    """(recording the user has not marked yet, why it was picked), or (None, None)."""
    found = MultiStationEvent.objects.only('pk', 'timestamp')
    found = found.filter(pk=multibolid) if multibolid else found.filter(status='precise').order_by('?')[:LOOK_AT]
    origin = 'chosen' if multibolid else 'random'
    found = list(found)
    if not multibolid and random.random() > RANDOM_SHARE:
        disputed = [m for m in found if _disputed(m)]
        if disputed:
            found, origin = disputed, 'disputed'
    marked = set(HeadMark.objects.filter(author=user).values_list('event_id', flat=True))
    for m in found:
        events = [e for e in Event.objects.filter(other_stations=m).select_related('raw_file', 'met_file').defer(
            'metadata').order_by('station_id', 'pk') if e.pk not in marked]
        if not multibolid:
            random.shuffle(events)
        for event in events:
            if _is_readable(gmn.raw_path(event)):
                return event, origin
    return None, None
