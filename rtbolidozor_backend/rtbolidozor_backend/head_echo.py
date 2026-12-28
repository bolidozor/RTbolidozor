"""Ozvena hlavy v I/Q zaznamu, hledana bez znalosti drahy meteoru.

Kmitocet ozveny hlavy klesa skoro rovnomerne a nosnou protne v bode odrazu. Hleda se proto
primka: signal se pro ruzne sklony vynasobi kmitoctem bezicim opacne, takze se z ozveny stane
staly ton, a jeho vykon se secte pres dobu, po kterou je ozvena slyset. Sum udava stejny
vypocet na druhe strane nosne, kde zadna ozvena pred odrazem neni.

Nalezena primka se pak presne zmeri tremi zpusoby: ve spektrogramu, ve waveletu a primo z I/Q.
"""
from collections import namedtuple

import numpy as np

from .gmn_doppler import RATE

LOW_HZ, HIGH_HZ = 250.0, 3500.0         # bliz k nosne rusi stopa, dal uz ozvena neni
SLOPES = np.arange(2000.0, 20001.0, 500.0)  # [Hz/s]
WINDOW, HOP, PADDED = 512, 96, 1024     # okno 21 ms, krok 4 ms
MAX_POWER = 20.0                        # at jeden silny bod neprevazi celou primku
MIN_SECONDS = 0.08
INDEPENDENT = WINDOW / HOP / 2          # tolik sousednich oken se prekryva
MIN_STRENGTH, OVER_NOISE = 9.0, 1.4

Line = namedtuple('Line', 'strength slope crossing begin end')      # sklon v Hz/s, casy v s
Track = namedtuple('Track', 'times shifts slope error crossing')


def _spectra(signal, window, hop, padded):
    frames = np.lib.stride_tricks.sliding_window_view(signal, window)[::hop]
    return abs(np.fft.fft(frames * np.hanning(window).astype('f4'), padded, axis=1)) ** 2


def _noise(power):
    """Stredni vykon sumu kazde frekvence, z medianu exponencialniho rozdeleni."""
    median = np.median(power, axis=0)
    return np.where(median > 0, median, np.inf) / np.log(2)


def _best_span(excess, count):
    """Pro kazdy sloupec nejsilnejsi souvisly usek: (sila, zacatek, konec)."""
    total = np.concatenate([np.zeros((1, excess.shape[1])), np.cumsum(excess, axis=0)])
    known = np.concatenate([np.zeros((1, excess.shape[1])), np.cumsum(count, axis=0)])
    best = np.full(excess.shape[1], -np.inf)
    span = np.zeros((2, excess.shape[1]), int)
    shortest = int(MIN_SECONDS * RATE / HOP)
    length = shortest
    while length <= len(excess):
        for start in range(0, len(excess) - length + 1, max(1, length // 5)):
            n = known[start + length] - known[start]
            with np.errstate(divide='ignore', invalid='ignore'):
                value = np.where(n >= shortest, (total[start + length] - total[start]) / np.sqrt(n * INDEPENDENT), -np.inf)
            better = value > best
            best[better] = value[better]
            span[0, better], span[1, better] = start, start + length
        length = int(length * 1.3) + 1
    return best, span


def search(signal, around=None, reach=0.6, slope=None):
    """Nejsilnejsi klesajici primka, nebo None. Casy jsou v s od prvniho vzorku.

    around je cas, kdy odraz nejspis nastal (podle jine stanice), slope priblizny sklon.
    """
    if len(signal) < WINDOW + 25 * HOP:
        return None
    signal = signal.astype('c8')
    seconds = np.arange(len(signal)) / RATE
    middle = (np.arange(0, len(signal) - WINDOW + 1, HOP) + WINDOW / 2) / RATE
    frequencies = np.arange(PADDED) * RATE / PADDED
    plain = _noise(_spectra(signal, WINDOW, HOP, PADDED))
    slopes = SLOPES if slope is None else SLOPES[(SLOPES > slope * .6) & (SLOPES < slope * 1.6)]
    crossings = np.arange(0.02, len(signal) / RATE + .15, .002)
    if around is not None:
        crossings = crossings[abs(crossings - around) < reach]
    if not len(crossings) or not len(slopes):
        return None
    best = None
    for k in slopes:
        power = _spectra((signal * np.exp(1j * np.pi * k * seconds ** 2)).astype('c8'), WINDOW, HOP, PADDED)
        # Kmitocet k * crossing je po odecteni sklonu staly; okna se pocitaji od HIGH_HZ k LOW_HZ
        steps = np.arange(int(np.ceil(HIGH_HZ / k * RATE / HOP)))
        times = crossings - HIGH_HZ / k + steps[:, None] * HOP / RATE
        shift = k * (crossings - times)
        column = np.round((times - middle[0]) * RATE / HOP).astype(int)
        valid = (column >= 0) & (column < len(middle)) & (shift >= LOW_HZ)
        column = np.clip(column, 0, len(middle) - 1)
        row = np.round(k * crossings * PADDED / RATE).astype(int) % PADDED
        real = np.round((k * crossings - k * middle[column]) * PADDED / RATE).astype(int) % PADDED
        value = np.minimum(power[column, row] / plain[real], MAX_POWER) - 1
        strength, span = _best_span(np.where(valid, value, 0), valid)
        i = int(np.argmax(strength))
        if np.isfinite(strength[i]) and (best is None or strength[i] > best.strength):
            best = Line(float(strength[i]), float(k), float(crossings[i]),
                        float(times[span[0, i], i]), float(times[span[1, i] - 1, i]))
    return best


def find_head(signal, around=None, slope=None):
    """(primka, sum), kdyz je v zaznamu ozvena hlavy, jinak (None, sum)."""
    line = search(signal, around, slope=slope)
    if line is None:
        return None, None
    mirrored = search(np.conj(signal), around, slope=slope)
    noise = mirrored.strength if mirrored else 0.0
    return (line if line.strength > max(MIN_STRENGTH, OVER_NOISE * noise) else None), noise


# --- presne mereni nalezene primky -----------------------------------------------------

METHODS = 'spectrogram', 'wavelet', 'iq'
NEAR_HZ = 160.0                         # jak daleko od primky se hleda spicka
VISIBLE = 5.0                           # vykon proti sumu, od ktereho se spicka bere
STEP = 48                               # merici bod kazde 2 ms
FINE = 256                              # okno spektrogramu 11 ms
CYCLES = 14.0                           # sirka waveletu v periodach
WAVELET_HZ = np.arange(LOW_HZ, HIGH_HZ + 1, 20.0)


def _slices(signal, starts, window):
    return signal[starts[:, None] + np.arange(window)]


def plain_power(signal, centers, window=FINE, slope=0.0):
    """(kmitocty, vykon [cas, kmitocet] v nasobcich sumu) kolem vzorku centers.

    Se slope bezi kmitocet v kazdem okne opacne nez ozvena hlavy, ktera se tak neroztahne.
    """
    starts = centers - window // 2
    offsets = (np.arange(window) - (window - 1) / 2) / RATE
    taper = (np.hanning(window) * np.exp(1j * np.pi * slope * offsets ** 2)).astype('c8')
    power = abs(np.fft.fftshift(np.fft.fft(_slices(signal, starts, window) * taper, PADDED, axis=1), axes=1)) ** 2
    everywhere = np.arange(window // 2, len(signal) - window // 2, window // 2)
    noise = _noise(abs(np.fft.fftshift(np.fft.fft(
        _slices(signal, everywhere - window // 2, window) * taper, PADDED, axis=1), axes=1)) ** 2)
    return np.fft.fftshift(np.fft.fftfreq(PADDED, 1 / RATE)), power / noise


def wavelet_power(signal, centers, frequencies=WAVELET_HZ):
    """Totez Morletovym waveletem: cim vyssi kmitocet, tim kratsi okno."""
    size = 1 << int(np.ceil(np.log2(len(signal) + RATE / 4)))
    spectrum = np.fft.fft(signal, size)
    grid = np.fft.fftfreq(size, 1 / RATE)
    result = np.empty((len(centers), len(frequencies)))
    every = np.arange(0, len(signal), 64)
    for i, f in enumerate(frequencies):
        width = f / CYCLES
        power = abs(np.fft.ifft(spectrum * np.exp(-.5 * ((grid - f) / width) ** 2).astype('f4'))) ** 2
        result[:, i] = power[centers] / _noise(power[every][:, None])[0]
    return frequencies, result


def _fit(times, shifts):
    """Primka bez odlehlych bodu: (pouzite body, sklon, chyba, prusecik s nosnou), nebo None."""
    used = np.ones(len(times), bool)
    for _ in range(6):
        if used.sum() < 12:
            return None
        middle = times[used].mean()
        a, b = np.polyfit(times[used] - middle, shifts[used], 1)
        rest = shifts - (a * (times - middle) + b)
        limit = max(15.0, 3 * 1.4826 * np.median(abs(rest[used])))
        new = abs(rest) < limit
        if (new == used).all():
            break
        used = new
    if used.sum() < 12 or np.ptp(times[used]) < MIN_SECONDS * .7 or a >= 0:
        return None
    # Sousedni okna se prekryvaji, takze nezavislych bodu je jen zlomek
    independent = max(3.0, used.sum() * STEP / (FINE / 2))
    error = np.sqrt(np.mean(rest[used] ** 2) / independent) / times[used].std()
    return used, -a, error, middle - b / a


def measure(signal, line):
    """{metoda: Track} nalezene primky; metoda, ktera ji nezmeri, chybi."""
    signal = signal.astype('c8')
    first = max(line.crossing - HIGH_HZ / line.slope, line.begin - .08)
    centers = np.arange(int(first * RATE), int((line.crossing - LOW_HZ / line.slope) * RATE), STEP)
    centers = centers[(centers >= WINDOW // 2) & (centers < len(signal) - WINDOW // 2)]
    if len(centers) < 12:
        return {}
    times = centers / RATE
    powers = {'spectrogram': plain_power(signal, centers), 'wavelet': wavelet_power(signal, centers),
              'iq': plain_power(signal, centers, WINDOW, line.slope)}
    tracks = {}
    for method in METHODS:
        frequencies, power = powers[method]
        near = abs(frequencies - line.slope * (line.crossing - times)[:, None]) < NEAR_HZ
        near &= (frequencies >= LOW_HZ - 60) & (frequencies <= HIGH_HZ + 60)
        near[:, [0, -1]] = False
        peak = np.argmax(np.where(near, power, -1), axis=1)
        rows = np.arange(len(times))
        height = power[rows, peak]
        left, right = power[rows, peak - 1], power[rows, peak + 1]
        with np.errstate(divide='ignore', invalid='ignore'):
            part = np.where((height >= left) & (height >= right) & (height > 0),
                            .5 * (left - right) / (left - 2 * height + right), 0)
        shifts = frequencies[peak] + np.nan_to_num(part) * (frequencies[1] - frequencies[0])
        good = near.any(axis=1) & (height > VISIBLE)
        fit = _fit(times[good], shifts[good]) if good.sum() >= 12 else None
        if fit:
            used, slope, error, crossing = fit
            if abs(slope / line.slope - 1) < .3:
                tracks[method] = Track(times[good][used], shifts[good][used], float(slope), float(error), float(crossing))
    return tracks
