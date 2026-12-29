"""Nahle zmeny v I/Q zaznamu: prepnuti svazku GRAVES, znacky GPS, ztracene vzorky prijimace, ruseni.

GRAVES prepina svazek kazdych 1,6 s UTC. Ozvena v tu chvili skoci v amplitude i fazi a skok dorazi ke
stanici o dobu letu vysilac - meteor - stanice pozdeji. U stanic s casem z GPS je to tedy zmerena delka
cesty, u ostatnich je v tom hlavne chyba jejich hodin.

Postup podle /mnt/project-files/radio-draha (vlakno o draze z radia): zaznamem se posouva kratke okno a ke
kazdemu mistu se prolozi model bez skoku a se skokem. Kde je skok zretelne lepsi, porovna se jeste se
vzorem ztraceneho vzorku. Prepnuti GRAVES se pak meri zvlast u kazdeho nasobku 1,6 s.
"""
from collections import namedtuple

import numpy as np

from .gmn_doppler import DECIMATION, GRAVES_OFFSET, RATE, _low_pass
from .gmn_geometry import LIGHT_SPEED
from .gps_marks import SAMPLE_RATE

PERIOD = 1.6                            # [s] od zacatku epochy, tedy i od cele hodiny
GPS_PERIOD = 10.0
GPS_GAP = .0025                         # [s]
EXCESS = -.0001, .0019                  # [s] o kolik pozdeji nez po prime ceste muze ozvena prijit
USUAL_EXCESS = .0005                    # [s] obvykle, kdyz ho nezmerila jina stanice
LOOSE_CLOCK = .2                        # [s] nejvetsi hledana chyba hodin bez GPS
SAME_CLOCK = 1e-4                       # [s] o kolik se zpozdeni behem jedne nahravky muze zmenit

BLIND = 22.0                            # [nasobky rozptylu sumu] o kolik musi byt model se skokem lepsi
LOST_OVER_STEP = 30.0
TRUSTED, TRUSTED_SHORT, WEAK = 50.0, 20.0, 16.0
SAME_STEP = 3e-5                        # [s] kratke a dlouhe okno musi dat stejny cas
LARGEST_ERROR = 2.5e-5                  # [s]
SMALLEST_ERROR = 2e-6
TRAIL_ERROR = 1e-5                      # [s] kde ve stope se to odrazi
NEAR_HZ = 1500.0

PULSE = 4.0                             # kolikrat silnejsi nez median musi byt cele pasmo
PULSE_WINDOW, PULSE_HOP = 64, 8

# Ztraceny vzorek: 32 snimku ma prohozene kanaly, pak o snimek min
LOST_SECONDS = 32 / SAMPLE_RATE
LOST_PHASE = 2 * np.pi * GRAVES_OFFSET / SAMPLE_RATE
LOST_GAIN = np.sin(LOST_PHASE / 2) * np.exp(1j * (np.pi + LOST_PHASE / 2))

# time a error v s, gain je pomer zlepseni k sumu, before a after amplitudy
Step = namedtuple('Step', 'time error gain before after frequency noise edge')
Switch = namedtuple('Switch', 'grid delay error trusted')
Marks = namedtuple('Marks', 'switches lost gps pulses')


def _step_response(fine=32):
    """Jak nahly skok vypada po filtru v cut_out: (casy od skoku, hodnoty)."""
    taps = _low_pass()
    spectrum = np.fft.fft(taps, 1024)
    padded = np.zeros(1024 * fine, complex)
    padded[:512], padded[-512:] = spectrum[:512], spectrum[-512:]
    smooth = np.cumsum(np.fft.ifft(padded).real[:len(taps) * fine])
    return (np.arange(len(smooth)) - (len(taps) // 2) * fine) / (SAMPLE_RATE * fine), smooth


RESPONSE = _step_response()


def _after(times):
    """0 pred skokem, 1 po nem."""
    return np.interp(times, *RESPONSE, left=0.0, right=1.0)


def _residuals(models, y):
    """Soucet ctvercu odchylek a koeficienty pro kazdy model [model, vzorek, parametr]."""
    q, r = np.linalg.qr(models)
    projected = q.conj().transpose(0, 2, 1) @ y
    return np.sum(abs(y) ** 2) - np.sum(abs(projected) ** 2, axis=1), q, r, projected


def _tone(signal, times, before, after, size=1 << 14):
    """Kmitocet nejsilnejsiho tonu; obe strany skoku se scitaji zvlast, jinak by se vyrusily."""
    power = sum(abs(np.fft.fft(signal * side, size)) ** 2 for side in (times < before, times > after))
    return np.fft.fftfreq(size, np.median(np.diff(times)))[np.argmax(power)]


def _around(low, high, coarse, fine, cost):
    """Nejlepsi cas mezi low a high: nejdriv hrube, pak jemne kolem minima. (casy, hodnoty)"""
    times = np.arange(low, high, coarse)
    best = times[np.argmin(cost(times))]
    times = np.arange(max(low, best - 2 * coarse), min(high, best + 2 * coarse), fine)
    return times, cost(times)


def fit_step(signal, times, window, search, order=1, noise=None):
    """Kdy v okne nastal skok v amplitude a fazi tonu; casy v s od libovolneho pocatku."""
    inside = (times > window[0]) & (times < window[1])
    x, t = signal[inside].astype(complex), times[inside]
    middle, length = np.mean(window), window[1] - window[0]
    frequency = _tone(x, t, *search)
    y = x * np.exp(-2j * np.pi * frequency * (t - middle))
    powers = np.vander((t - middle) / length, order + 3, increasing=True)
    smooth = _residuals(powers[None], y)[0][0]      # bez skoku, ale o stupen ohebnejsi

    def models(when):
        after = _after(t - when[:, None])[..., None]
        return np.concatenate([powers[:, :order + 1] * (1 - after), powers[:, :order + 1] * after], axis=2)
    when, cost = _around(*search, 1e-5, 2e-6, lambda when: _residuals(models(when), y)[0])
    best = int(np.argmin(cost))
    variance = noise ** 2 if noise else cost[best] / (2 * len(y) - 4 * (order + 1) - 1)
    close = when[cost - cost[best] < variance]
    _, _, r, projected = _residuals(models(when[best:best + 1]), y)
    before, after = np.linalg.solve(r[0], projected[0]).reshape(2, -1) @ (
        ((when[best] - middle) / length) ** np.arange(order + 1))
    return Step(float(when[best]), max(SMALLEST_ERROR, float(np.ptp(close)) / 2), float((smooth - cost[best]) / variance),
                before, after, float(frequency), float(cost[best]),
                bool(min(when[best] - search[0], search[1] - when[best]) < 5e-6))


def _fit_lost(signal, times, window, search):
    """Totez se vzorem ztraceneho vzorku: (cas, soucet ctvercu)."""
    inside = (times > window[0]) & (times < window[1])
    x, t = signal[inside].astype(complex), times[inside]
    y = x * np.exp(-2j * np.pi * _tone(x, t, search[0], search[1] + LOST_SECONDS) * t)
    line = np.stack([np.ones(len(t)), t / (window[1] - window[0])], 1)

    def cost(when):
        first, second = _after(t - when[:, None]), _after(t - when[:, None] - LOST_SECONDS)
        gain = (1 - first) + LOST_GAIN * (first - second) + np.exp(1j * LOST_PHASE) * second
        return _residuals(gain[..., None] * line, y)[0]
    when, values = _around(*search, 1e-5, 4e-6, cost)
    return float(when[np.argmin(values)]), float(values.min())


def _scan(signal, half=36, hop=3, chunk=4096):
    """O kolik lepsi je model se skokem uprostred okna: (vzorky, zlepseni, rozptyl sumu jedne slozky)."""
    length = 2 * half
    place = np.arange(length) - (length - 1) / 2
    after = (place > 0).astype(float)[:, None]
    line = np.vander(place / length, 4, increasing=True)
    with_step = np.linalg.qr(np.hstack([line[:, :2] * (1 - after), line[:, :2] * after]))[0].astype('c8')
    smooth = np.linalg.qr(line)[0].astype('c8')
    taper = np.hanning(half).astype('f4')
    starts = np.arange(0, len(signal) - length, hop)
    windows = np.lib.stride_tricks.sliding_window_view(signal.astype('c8'), length)[::hop][:len(starts)]
    cost = []
    for i in range(0, len(starts), chunk):
        x = windows[i:i + chunk]
        power = sum(abs(np.fft.fft(side * taper, 256, axis=1)) ** 2 for side in (x[:, :half], x[:, half:]))
        frequency = np.fft.fftfreq(256)[np.argmax(power, axis=1)]
        x = x * np.exp(-2j * np.pi * frequency[:, None] * place).astype('c8')
        total = np.sum(abs(x) ** 2, axis=1)
        cost.append([total - np.sum(abs(x @ basis) ** 2, axis=1) for basis in (smooth, with_step)])
    smooth, with_step = np.concatenate(cost, axis=1)
    return starts + half, smooth - with_step, float(np.median(with_step)) / (2 * length - 8)


def sudden_changes(signal, times):
    """(druh, cas, skok) vsech zretelnych nahlych zmen; druh je lost, gone (signal zmizel) nebo step."""
    places, gain, variance = _scan(signal)
    gain = gain / variance
    found = []
    while (best := int(np.argmax(gain))) >= 0 and gain[best] >= BLIND:
        found.append(places[best])
        gain[max(0, best - 40):best + 40] = 0       # 5 ms na obe strany
    result = []
    margin = int(.004 * RATE)
    for place in sorted(found):
        if place < margin or place > len(signal) - margin:
            continue
        near = slice(place - margin, place + margin)
        t, x = times[near] - times[place], signal[near]
        step = fit_step(x, t, (-.0024, .0024), (-.0006, .0006), noise=variance ** .5)
        lost, lost_cost = _fit_lost(x, t, (-.0024, .0024), (-.0009, .0006))
        after, before = (np.mean(abs(x[(t > a) & (t < b)]) ** 2) - 2 * variance for a, b in (
            (step.time + .0005, step.time + .0023), (step.time - .0023, step.time - .0003)))
        if step.noise - lost_cost > LOST_OVER_STEP * variance:
            kind, when = 'lost', lost
        elif before > 8 * variance and after < .04 * before:
            kind, when = 'gone', step.time
        else:
            kind, when = 'step', step.time
        result.append((kind, float(times[place] + when), step))
    return result


def _measure_switch(signal, times, expected, half, disturbed):
    """Skok do half [s] od cekaneho casu ve dvou delkach okna: (cas, chyba, plati, kmitocet), nebo None."""
    near = slice(*np.searchsorted(times, (expected - .01, expected + .01)))
    t, x = times[near] - expected, signal[near]
    steps = []
    for beside, order in ((.0018, 1), (.006, 2)):
        low, high = -half - beside, half + beside
        for other in disturbed - expected:
            if -half <= other <= half:
                return None
            if low < other < -half:
                low = max(low, other + .0006)
            elif half < other < high:
                high = min(high, other - .0003)
        if -half - low < .0007 or high - half < .0007 or not len(t) or t[0] > low or t[-1] < high:
            return None
        steps.append(fit_step(x, t, (low, high), (-half, half), order))
    short, long = steps
    if short.edge or long.edge or long.gain < WEAK or abs(long.frequency) > NEAR_HZ:
        return None
    trusted = (long.gain >= TRUSTED and short.gain >= TRUSTED_SHORT and abs(long.time - short.time) < SAME_STEP
               and short.error < LARGEST_ERROR)
    return expected + short.time, short.error, trusted


def _switches(signal, times, direct, disturbed):
    """Prepnuti u stanice s presnym casem: hledaji se jen tam, kde podle delky cesty mohou byt."""
    result = []
    center, half = direct + sum(EXCESS) / 2, (EXCESS[1] - EXCESS[0]) / 2
    for i in range(int(np.ceil(times[0] / PERIOD)), int(times[-1] / PERIOD) + 1):
        found = _measure_switch(signal, times, i * PERIOD + center, half, disturbed)
        if found:
            when, error, trusted = found
            result.append(Switch(i * PERIOD, when - i * PERIOD, error, trusted))
    return result


def _loose_switches(signal, times, changes, disturbed):
    """Prepnuti u stanice bez GPS: aspon dva skoky, ktere jsou od nasobku 1,6 s stejne daleko.

    Jeden nestaci: na nahravkach ze ZEBRAK-R5 vypadalo stejne dobre jako prepnuti i nekolik jinych skoku.
    """
    found = []
    for kind, when, _ in changes:
        grid = round(when / PERIOD) * PERIOD
        if kind == 'step' and abs(when - grid) < LOOSE_CLOCK:
            measured = _measure_switch(signal, times, when, .0006, disturbed)
            if measured and measured[2]:
                found.append(Switch(grid, measured[0] - grid, measured[1], True))
    groups = [[s for s in found if abs(s.delay - other.delay) < SAME_CLOCK] for other in found]
    best = max(groups, key=len, default=[])
    return best if len({s.grid for s in best}) > 1 else []


def without_contradictions(stations):
    """Rozdil zpozdeni dvou stanic nemuze byt vetsi nez jejich vzdalenost. [(prepnuti, poloha v km)]

    Z dvojice, ktera tomu odporuje, se nevezme ta horsi, a kdyz neplati jiste ani jedna, tak zadna.
    """
    switches = [list(found) for found, _ in stations]
    for i, (_, place) in enumerate(stations):
        for j, (_, other) in enumerate(stations[:i]):
            farthest = np.linalg.norm(place - other) / LIGHT_SPEED
            for a in list(switches[i]):
                b = next((s for s in switches[j] if s.grid == a.grid), None)
                if a not in switches[i] or not b:
                    continue
                if abs(a.delay - b.delay) < farthest + 2 * np.sqrt(a.error ** 2 + b.error ** 2 + 2 * TRAIL_ERROR ** 2):
                    continue
                if a.trusted and b.trusted:
                    k, worse = (i, a) if a.error > b.error else (j, b)
                    switches[k][switches[k].index(worse)] = worse._replace(trusted=False)
                    continue
                for k, one in ((i, a), (j, b)):
                    if not one.trusted:
                        switches[k].remove(one)
    return switches


def pulses(signal, times):
    """Kratke pulzy pres cele pasmo mimo ozvenu."""
    frames = np.lib.stride_tricks.sliding_window_view(signal, PULSE_WINDOW)[::PULSE_HOP]
    power = abs(np.fft.fft(frames * np.hanning(PULSE_WINDOW).astype('f4'), axis=1)) ** 2
    frequencies = np.fft.fftfreq(PULSE_WINDOW, 1 / RATE)
    beside = ((frequencies >= -10000) & (frequencies <= -1500)) | ((frequencies >= 4500) & (frequencies <= 10000))
    level = np.median(power[:, beside], axis=1)
    over = np.flatnonzero(level > PULSE * np.median(level))
    if not len(over):
        return np.array([])
    groups = np.split(over, np.flatnonzero(np.diff(over) > 9) + 1)      # do 3 ms je to jeden
    return times[[g[np.argmax(level[g])] * PULSE_HOP + PULSE_WINDOW // 2 for g in groups]]


def _from_grid(times, period):
    return (times + period / 2) % period - period / 2


def find_marks(signal, start, sample_rate, direct, precise):
    """Vsechny znacky jednoho zaznamu; casy jsou unixove.

    direct je doba letu z GRAVES primo ke stanici [s], precise rika, ze cas je z GPS.
    """
    times = start + np.arange(len(signal)) / (sample_rate / DECIMATION)
    changes = sudden_changes(signal, times)
    lost = np.array([when for kind, when, _ in changes if kind == 'lost'])
    # Signal zmizi asi na 2 ms, nahla zmena je na zacatku i na konci; bez GPS se pozna jen podle toho, ze zmizel
    early, late = (.0002, GPS_GAP) if precise else (LOOSE_CLOCK, LOOSE_CLOCK)
    gps = np.array([when for kind, when, _ in changes if kind != 'lost' and (precise or kind == 'gone')
                    and -early < _from_grid(when, GPS_PERIOD) < late])
    disturbed = np.concatenate([lost, gps])
    switches = _switches(signal, times, direct, disturbed) if precise else _loose_switches(
        signal, times, changes, disturbed)
    found = pulses(signal, times)
    for others, distance in ((lost, .0025), (gps, .004), (np.array([s.grid + s.delay for s in switches]), .0025)):
        if len(others) and len(found):
            found = found[abs(found[:, None] - others).min(axis=1) > distance]
    if precise and len(found):
        found = found[abs(_from_grid(found, GPS_PERIOD)) > .004]
    return Marks(switches, lost, gps, found)
