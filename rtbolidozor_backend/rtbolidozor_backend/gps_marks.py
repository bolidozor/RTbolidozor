"""Hledani GPS znacek v souborech *_raws.fits.

Kazdych 10 s UTC se na stanici asi na 100 us odpoji oscilator. V zaznamu I/Q je to
kratka plosina se skokem na obou stranach, jeji nabezna hrana urcuje cas znacky.
"""
import numpy as np

SAMPLE_RATE = 96000.0
HEADER_SIZE = 2880      # hlavicka raws.fits, stejne velka je nejvys i vypln na konci
SAMPLE_SIZE = 8         # dve cisla float32 (I, Q), big-endian


def sample_count(file_size):
    """Pocet vzorku podle velikosti souboru. Vypln na konci se odecita cela."""
    return max(0, (file_size - 2 * HEADER_SIZE) // SAMPLE_SIZE)


def read_samples(path, first, count):
    """Precte count vzorku od poradi first, nebo None, kdyz v souboru nejsou."""
    with open(path, 'rb', buffering=0) as f:
        f.seek(HEADER_SIZE + first * SAMPLE_SIZE)
        data = f.read(count * SAMPLE_SIZE)
    if len(data) < count * SAMPLE_SIZE:
        return None
    pairs = np.frombuffer(data, '>f4').reshape(-1, 2).astype(float)
    signal = pairs[:, 0] + 1j * pairs[:, 1]
    if not np.isfinite(signal).all() or not signal.any():
        return None
    return signal


def mark_scores(signal):
    """Skore znacky pro kazdy vzorek: asi 11 vzorku plosiny, skok pred ni i po ni."""
    sums = np.r_[0, np.cumsum(signal)]
    powers = np.r_[0, np.cumsum(abs(signal) ** 2)]
    index = np.arange(60, len(signal) - 80)

    def mean(a, b):
        return (sums[b] - sums[a]) / (b - a)

    def deviation(a, b):
        return np.sqrt(np.maximum((powers[b] - powers[a]) / (b - a) - abs(mean(a, b)) ** 2, 1e-9))

    before, plateau, after = mean(index - 26, index - 2), mean(index + 1, index + 10), mean(index + 16, index + 60)
    step_in, step_out = abs(plateau - before), abs(after - plateau)
    noise = deviation(index - 26, index - 2) + deviation(index + 1, index + 10) + 0.05
    return index, np.minimum(step_in, step_out) * np.minimum(step_in, 1) / noise


def rising_edge(signal, i):
    """Nabezna hrana v polovine skoku, na zlomek vzorku. NaN, kdyz tam hrana neni."""
    before = signal[i - 26:i - 3].mean()
    step = signal[i + 3:i + 9].mean() - before
    if step == 0:
        return np.nan
    level = ((signal[i - 6:i + 8] - before) * np.conj(step)).real / abs(step) ** 2
    crossings = np.where((level[:-1] < .5) & (level[1:] >= .5))[0]
    if not len(crossings):
        return np.nan
    k = crossings[np.argmin(abs(crossings - 5.5))]
    return i - 6 + k + (.5 - level[k]) / (level[k + 1] - level[k])


def find_mark(signal):
    """Nejlepsi kandidat na znacku: (poradi vzorku, skore)."""
    index, scores = mark_scores(signal)
    best = int(np.argmax(scores))
    return rising_edge(signal, index[best]), float(scores[best])
