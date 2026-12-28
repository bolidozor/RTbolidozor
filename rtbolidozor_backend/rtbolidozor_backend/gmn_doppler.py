"""Mereni rychlosti meteoru z ozveny hlavy a porovnani s drahou z GMN.

Kmitocet ozveny hlavy pred bodem odrazu klesa podle drahy a rychlosti meteoru. Vykon ve
spektrogramu se proto secte podel krivky vypoctene z drahy GMN pro ruzne rychlosti
a posuny casu. Sum udava stejny vypocet podel krivky zrcadlene pres nosnou, kde nic neni.
"""
from collections import namedtuple

import numpy as np

from .gmn_geometry import doppler
from .gps_marks import SAMPLE_RATE, read_samples

GRAVES_OFFSET = 26500.0                 # [Hz] poloha GRAVES v zaznamu
DECIMATION = 4
RATE = SAMPLE_RATE / DECIMATION
CUT_BEFORE, CUT_AFTER = 2.6, 1.9        # [s] kolem bodu odrazu

WINDOW, HOP, PADDED = 256, 24, 1024     # spektrogram po 1 ms
MAX_SHIFT_HZ = 6500.0
HEAD_HZ = 250.0, 3500.0                 # bliz k nosne rusi stopa, dal uz ozvena neni
HEAD_SECONDS = 0.9                      # jak dlouho pred bodem odrazu se hlava sleduje
MIN_FRAMES = 60
MAX_POWER = 20                          # at jeden silny bod neprevazi celou krivku

RATIOS = np.arange(.5, 1.6001, .01)     # rychlost proti GMN
SHIFTS = np.arange(-120, 121) * .01     # posun casu GMN [s]

Head = namedtuple('Head', 'strength noise ratio shift')


def _low_pass(taps=129, cutoff=11500):
    n = np.arange(taps) - (taps - 1) / 2
    h = np.sinc(2 * cutoff / SAMPLE_RATE * n) * np.hamming(taps)
    return h / h.sum()


def cut_out(path, start, sample_rate, samples, when, before=CUT_BEFORE, after=CUT_AFTER):
    """(cas prvniho vzorku, I/Q kolem GRAVES s RATE) kolem casu when, nebo None."""
    first = max(0, int((when - before - start) * sample_rate))
    count = min(samples, int((when + after - start) * sample_rate)) - first
    if count < SAMPLE_RATE / 2:
        return None
    signal = read_samples(path, first, count)
    if signal is None:
        return None
    signal = signal * np.exp(-2j * np.pi * GRAVES_OFFSET / SAMPLE_RATE * np.arange(count))
    taps = _low_pass()
    frames = np.lib.stride_tricks.sliding_window_view(signal, len(taps))[::DECIMATION]
    return start + (first + (len(taps) - 1) / 2) / sample_rate, frames @ taps


def spectrogram(signal):
    """(kmitocty, vykon [kmitocet, cas]) v nasobcich sumu dane frekvence."""
    frames = np.lib.stride_tricks.sliding_window_view(signal, WINDOW)[::HOP]
    frequencies = np.fft.fftshift(np.fft.fftfreq(PADDED, 1 / RATE))
    inside = abs(frequencies) < MAX_SHIFT_HZ
    power = abs(np.fft.fftshift(np.fft.fft(frames * np.hanning(WINDOW), PADDED, axis=1), axes=1)[:, inside]) ** 2
    median = np.median(power, axis=0)
    # Median exponencialniho rozdeleni je ln 2 = 1/1,44 stredni hodnoty
    return frequencies[inside], (power / np.where(median > 0, median, np.inf) / 1.44).T


def _strengths(frequencies, power, first_frame, trajectory, receiver, reflection, sign):
    """Sila ozveny podel krivky pro kazdou rychlost a posun."""
    step = HOP / RATE
    result = np.full((len(RATIOS), len(SHIFTS)), np.nan)
    before = np.arange(-round(HEAD_SECONDS / step), 0) * step
    capped = np.minimum(power, MAX_POWER)
    shift_frames = np.round(SHIFTS / step).astype(int)
    for i, ratio in enumerate(RATIOS):
        distances = reflection.distance + ratio * trajectory.average_speed * before
        shift = doppler(trajectory, receiver, distances, ratio * trajectory.initial_speed)
        visible = (abs(shift) > HEAD_HZ[0]) & (abs(shift) < HEAD_HZ[1])
        if visible.sum() < MIN_FRAMES:
            continue
        row = (sign * shift[visible] - frequencies[0]) / (frequencies[1] - frequencies[0])
        low = np.floor(row).astype(int)
        part = row - low
        column = (reflection.time - first_frame + before[visible]) / step
        base = np.floor(column).astype(int)
        late = float(column[0] - base[0])
        columns = base + shift_frames[:, None]
        ok = (columns >= 0) & (columns < power.shape[1] - 1)
        columns = np.clip(columns, 0, power.shape[1] - 2)
        values = sum(weight * ((1 - part) * capped[low, columns + c] + part * capped[low + 1, columns + c])
                     for c, weight in ((0, 1 - late), (1, late)))
        count = ok.sum(1)
        usable = count >= MIN_FRAMES
        mean = (values * ok).sum(1)[usable] / count[usable]
        # Sousedni okna se prekryvaji, nezavisle je asi kazde osme
        result[i, usable] = (mean - 1) * np.sqrt(count[usable] / 8)
    return result


def measure_head(cut, trajectory, receiver, reflection):
    """Nejlepsi rychlost a posun casu, nebo None, kdyz je zaznam moc kratky."""
    first, signal = cut
    if len(signal) < WINDOW + 300 * HOP:
        return None
    frequencies, power = spectrogram(signal)
    first_frame = first + WINDOW / 2 / RATE
    real, mirrored = (_strengths(frequencies, power, first_frame, trajectory, receiver, reflection, sign)
                      for sign in (1, -1))
    if not np.isfinite(real).any() or not np.isfinite(mirrored).any():
        return None
    i, j = np.unravel_index(np.nanargmax(real), real.shape)
    return Head(float(real[i, j]), float(np.nanmax(mirrored)), float(RATIOS[i]), float(SHIFTS[j]))
