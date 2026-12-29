"""Ozvena hlavy v I/Q zaznamu, hledana bez znalosti drahy meteoru.

Kmitocet ozveny hlavy klesa skoro rovnomerne a nosnou protne v bode odrazu. Hleda se proto
primka: signal se pro ruzne sklony vynasobi kmitoctem bezicim opacne, takze se z ozveny stane
staly ton, a jeho vykon se secte pres dobu, po kterou je ozvena slyset. Sum udava stejny
vypocet na druhe strane nosne, kde zadna ozvena pred odrazem neni.

Kdyz se tak nic nenajde, hleda se kratka nebo pomala hlava u nosne a pod ni (search_near). Stopa
tam rusi, proto se scita jen mimo ni a jen v okoli chvile, kdy ozvena u nosne zacina.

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

# Hledani u nosne; signal ma 4 kHz, aby se nepocitalo zbytecne
NEAR_RATE, NEAR_DECIMATION = RATE / 6, 6
NEAR_WINDOW, NEAR_HOP, NEAR_PADDED = 86, 16, 512    # okno 21 ms, krok 4 ms
NEAR_SLOPES = 1500 * 1.15 ** np.arange(17)          # [Hz/s] do 14 kHz/s
NEAR_HIGH_HZ = 900.0
TRAIL_HZ = 110.0                        # tak daleko od stredu stopy uz jeji vykon nesaha
NEAR_SPAN_HZ, NEAR_STEPS = 200.0, 6     # nejkratsi usek primky
TRAIL_POWER, QUIET_POWER = 8.0, 4.0     # vykon u nosne: ozvena, ticho
NEAR_STRENGTH = 9.0
LINKED_STRENGTH, LINKED_OVER_NOISE = 8.0, 1.2   # kdyz se z jine stanice vi, kdy hlava byla
SLOW = 4000.0                           # [Hz/s]
WEAK = 15.0                             # slabsi primka mimo nosnou plati, jen kdyz po ni prijde stopa

# sklon v Hz/s, casy v s; near rika, ze primku naslo hledani u nosne
Line = namedtuple('Line', 'strength slope crossing begin end near', defaults=(False,))
Track = namedtuple('Track', 'times shifts slope error crossing')


def _spectra(signal, window, hop, padded):
    frames = np.lib.stride_tricks.sliding_window_view(signal, window)[::hop]
    return abs(np.fft.fft(frames * np.hanning(window).astype('f4'), padded, axis=1)) ** 2


def _noise(power):
    """Stredni vykon sumu kazde frekvence, z medianu exponencialniho rozdeleni."""
    median = np.median(power, axis=0)
    return np.where(median > 0, median, np.inf) / np.log(2)


def _best_span(excess, count, shortest=int(MIN_SECONDS * RATE / HOP)):
    """Pro kazdy sloupec nejsilnejsi souvisly usek: (sila, zacatek, konec)."""
    total = np.concatenate([np.zeros((1, excess.shape[1])), np.cumsum(excess, axis=0)])
    known = np.concatenate([np.zeros((1, excess.shape[1])), np.cumsum(count, axis=0)])
    best = np.full(excess.shape[1], -np.inf)
    span = np.zeros((2, excess.shape[1]), int)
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


def _slow_copy(signal):
    """Signal zpomaleny na NEAR_RATE; zacina o pul filtru pozdeji."""
    taps = 97
    n = np.arange(taps) - (taps - 1) / 2
    low_pass = np.sinc(2 * 1700 / RATE * n) * np.hamming(taps)
    frames = np.lib.stride_tricks.sliding_window_view(signal, taps)[::NEAR_DECIMATION]
    return (frames @ (low_pass / low_pass.sum()).astype('f4')).astype('c8'), (taps - 1) / 2 / RATE


def _onsets(level):
    """Okna, ve kterych u nosne zacina ozvena a 64 ms pred ni bylo ticho."""
    before = int(.064 * NEAR_RATE / NEAR_HOP)
    loud = level > TRAIL_POWER
    return np.array([i for i in range(before, len(level) - 3)
                     if loud[i:i + 3].all() and not loud[i - 1] and np.median(level[i - before:i - 2]) < QUIET_POWER
                     and loud[i - before:i - 2].mean() < .2], int)


def search_near(signal, around=None, reach=0.7, slope=None):
    """Totez co search v pasmu 900 Hz na obe strany nosne, bez uzkeho pasu, kde je stopa.

    Hleda se jen kolem zacatku ozveny u nosne. Od vykonu se odecita silny vykon na
    opacne strane stopy: praskani a okraje silne stopy jsou soumerne, hlava ne.
    """
    if len(signal) < RATE * .15:
        return None
    signal, delay = _slow_copy(signal.astype('c8'))
    frames = np.lib.stride_tricks.sliding_window_view(signal, NEAR_WINDOW)[::NEAR_HOP]
    middle = (np.arange(len(frames)) * NEAR_HOP + (NEAR_WINDOW - 1) / 2) / NEAR_RATE + delay
    offsets = (np.arange(NEAR_WINDOW) - (NEAR_WINDOW - 1) / 2) / NEAR_RATE
    taper = np.hanning(NEAR_WINDOW)
    frequencies = np.fft.fftfreq(NEAR_PADDED, 1 / NEAR_RATE)
    step = NEAR_RATE / NEAR_PADDED

    plain = abs(np.fft.fft(frames * taper.astype('f4'), NEAR_PADDED, axis=1)) ** 2
    plain = plain / _noise(plain)
    beside = (abs(frequencies) > 950) & (abs(frequencies) < 1550)
    crackle = np.maximum(np.median(plain[:, beside], axis=1) / np.log(2), 1)
    close = np.flatnonzero(abs(frequencies) < 130)
    peak = np.argmax(plain[:, close], axis=1)
    level = plain[np.arange(len(plain)), close[peak]]
    trail = np.where(level > TRAIL_POWER * crackle, frequencies[close][peak], 0)
    trail = np.median(np.lib.stride_tricks.sliding_window_view(np.pad(trail, 3, 'edge'), 7), axis=1)

    crossings = np.arange(-.1, len(signal) / NEAR_RATE + .1, .002)
    onsets = middle[_onsets(level)]
    crossings = crossings[(abs(crossings[:, None] - onsets - .03) < .09).any(axis=1)]
    if around is not None:
        crossings = crossings[abs(crossings - around) < reach]
    slopes = NEAR_SLOPES if slope is None else NEAR_SLOPES[(NEAR_SLOPES > slope * .6) & (NEAR_SLOPES < slope * 1.6)]
    if not len(crossings):
        return None
    best = None
    for k in slopes:
        chirp = (taper * np.exp(1j * np.pi * k * offsets ** 2)).astype('c8')
        power = abs(np.fft.fft(frames * chirp, NEAR_PADDED, axis=1)) ** 2
        power = np.minimum(power / _noise(power) / crackle[:, None], MAX_POWER)
        steps = np.arange(int(np.ceil(2 * NEAR_HIGH_HZ / k * NEAR_RATE / NEAR_HOP)))
        times = crossings - NEAR_HIGH_HZ / k + steps[:, None] * NEAR_HOP / NEAR_RATE
        column = np.round((times - middle[0]) * NEAR_RATE / NEAR_HOP).astype(int)
        valid = (column >= 0) & (column < len(middle))
        column = np.clip(column, 0, len(middle) - 1)
        shift = k * (crossings - middle[column])
        # Stopa se nasobenim opacne bezicim kmitoctem roztahne
        valid &= abs(shift - trail[column]) > _trail_edge(k)
        value = power[column, np.round(shift / step).astype(int) % NEAR_PADDED]
        other = power[column, np.round((2 * trail[column] - shift) / step).astype(int) % NEAR_PADDED]
        excess = np.where(valid, value - np.where(other > QUIET_POWER, other, 1), 0)
        shortest = max(NEAR_STEPS, int(np.ceil(NEAR_SPAN_HZ / k * NEAR_RATE / NEAR_HOP)))
        # Kazda strana zvlast, jinak by sklon urcovalo praskani pri zacatku stopy
        for side in (shift > trail[column], shift < trail[column]):
            strength, span = _best_span(np.where(side, excess, 0), valid & side, shortest)
            i = int(np.argmax(strength))
            if np.isfinite(strength[i]) and (best is None or strength[i] > best.strength):
                best = Line(float(strength[i]), float(k), float(crossings[i]),
                            float(times[span[0, i], i]), float(times[span[1, i] - 1, i]), True)
    return best


def _reaches_carrier(signal, crossing):
    """Je u nosne kolem pruseciku slyset ozvena?"""
    first = max(0, int((crossing - .1) * RATE))
    signal = signal.astype('c8')
    if len(signal) < first + WINDOW + 3 * HOP:
        return False
    close = abs(np.fft.fftfreq(PADDED, 1 / RATE)) < 130
    noise = _noise(_spectra(signal, WINDOW, HOP, PADDED)[:, close])
    level = (_spectra(signal[first:first + int(.4 * RATE)], WINDOW, HOP, PADDED)[:, close] / noise).max(axis=1)
    return np.sort(level)[-3] > TRAIL_POWER


def _trail_edge(slope):
    return max(TRAIL_HZ, 55 + slope * NEAR_WINDOW / NEAR_RATE / 2)


def _find(way, least, over_noise, signal, around, slope):
    line = way(signal, around, slope=slope)
    if line is None:
        return None, None
    mirrored = way(np.conj(signal), around, slope=slope)
    noise = mirrored.strength if mirrored else 0.0
    return (line if line.strength > max(least, over_noise * noise) else None), noise


def find_head(signal, around=None, slope=None):
    """(primka, sum), kdyz je v zaznamu ozvena hlavy, jinak (None, sum)."""
    line, noise = _find(search, MIN_STRENGTH, OVER_NOISE, signal, around, slope)
    if line and line.strength < WEAK and not _reaches_carrier(signal, line.crossing):
        line = None
    # Z pomale hlavy zbude nad LOW_HZ jen kousek a sklon z nej nesedi
    if line is None or line.slope < SLOW:
        limits = (NEAR_STRENGTH, OVER_NOISE) if around is None else (LINKED_STRENGTH, LINKED_OVER_NOISE)
        near, near_noise = _find(search_near, *limits, signal, around, slope)
        if near and (line is None or near.strength > line.strength):
            return near, near_noise
    return line, noise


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


def plain_power(signal, centers, window=FINE, slope=0.0, one_noise=False):
    """(kmitocty, vykon [cas, kmitocet] v nasobcich sumu) kolem vzorku centers.

    Se slope bezi kmitocet v kazdem okne opacne nez ozvena hlavy, ktera se tak neroztahne.
    S one_noise maji vsechny kmitocty stejny sum, takze dlouha stopa ani stale ruseni nezeslabnou.
    """
    starts = centers - window // 2
    offsets = (np.arange(window) - (window - 1) / 2) / RATE
    taper = (np.hanning(window) * np.exp(1j * np.pi * slope * offsets ** 2)).astype('c8')
    power = abs(np.fft.fftshift(np.fft.fft(_slices(signal, starts, window) * taper, PADDED, axis=1), axes=1)) ** 2
    everywhere = np.arange(window // 2, len(signal) - window // 2, window // 2)
    background = abs(np.fft.fftshift(np.fft.fft(
        _slices(signal, everywhere - window // 2, window) * taper, PADDED, axis=1), axes=1)) ** 2
    noise = _noise(background.reshape(-1, 1) if one_noise else background)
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


def _fit(times, shifts, least=12, shortest=MIN_SECONDS * .7):
    """Primka bez odlehlych bodu: (pouzite body, sklon, chyba, prusecik s nosnou), nebo None."""
    used = np.ones(len(times), bool)
    for _ in range(6):
        if used.sum() < least:
            return None
        middle = times[used].mean()
        a, b = np.polyfit(times[used] - middle, shifts[used], 1)
        rest = shifts - (a * (times - middle) + b)
        limit = max(15.0, 3 * 1.4826 * np.median(abs(rest[used])))
        new = abs(rest) < limit
        if (new == used).all():
            break
        used = new
    if used.sum() < least or np.ptp(times[used]) < shortest or a >= 0:
        return None
    # Sousedni okna se prekryvaji, takze nezavislych bodu je jen zlomek
    independent = max(3.0, used.sum() * STEP / (FINE / 2))
    error = np.sqrt(np.mean(rest[used] ** 2) / independent) / times[used].std()
    return used, -a, error, middle - b / a


def measure(signal, line):
    """{metoda: Track} nalezene primky; metoda, ktera ji nezmeri, chybi."""
    signal = signal.astype('c8')
    if line.near:
        first, last = line.begin - .02, line.end + .02
        low, high, visible = _trail_edge(line.slope), NEAR_HIGH_HZ, 4.0
        least, shortest = 8, 100 / line.slope
    else:
        first, last = max(line.crossing - HIGH_HZ / line.slope, line.begin - .08), line.crossing - LOW_HZ / line.slope
        low, high, visible = LOW_HZ - 60, HIGH_HZ + 60, VISIBLE
        least, shortest = 12, MIN_SECONDS * .7
    centers = np.arange(int(first * RATE), int(last * RATE), STEP)
    centers = centers[(centers >= WINDOW // 2) & (centers < len(signal) - WINDOW // 2)]
    if len(centers) < least:
        return {}
    times = centers / RATE
    powers = {'spectrogram': plain_power(signal, centers), 'wavelet': wavelet_power(signal, centers),
              'iq': plain_power(signal, centers, WINDOW, line.slope)}
    tracks = {}
    for method in METHODS:
        frequencies, power = powers[method]
        near = abs(frequencies - line.slope * (line.crossing - times)[:, None]) < NEAR_HZ
        distance = abs(frequencies) if line.near else frequencies
        near &= (distance >= low) & (distance <= high)
        near[:, [0, -1]] = False
        peak = np.argmax(np.where(near, power, -1), axis=1)
        rows = np.arange(len(times))
        height = power[rows, peak]
        left, right = power[rows, peak - 1], power[rows, peak + 1]
        with np.errstate(divide='ignore', invalid='ignore'):
            part = np.where((height >= left) & (height >= right) & (height > 0),
                            .5 * (left - right) / (left - 2 * height + right), 0)
        shifts = frequencies[peak] + np.nan_to_num(part) * (frequencies[1] - frequencies[0])
        good = near.any(axis=1) & (height > visible)
        if line.near:
            good &= (height >= left) & (height >= right)     # na kraji pasu je jen okraj stopy
        fit = _fit(times[good], shifts[good], least, shortest) if good.sum() >= least else None
        if fit:
            used, slope, error, crossing = fit
            if abs(slope / line.slope - 1) < (.5 if line.near else .3):     # kratky usek urci sklon jen zhruba
                tracks[method] = Track(times[good][used], shifts[good][used], float(slope), float(error), float(crossing))
    return tracks
