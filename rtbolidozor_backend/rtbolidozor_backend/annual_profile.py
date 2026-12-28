"""Rocni prubeh aktivity: kolikrat vic nebo min nez obvykle stanice zachyti v kazdem mesici a tydnu.

Stanice se porovnava jen sama se sebou ve stejnem roce, takze vysledek nezavisi na tom,
ktere stanice zrovna bezely a kolik toho ktera zachyti.
"""
from collections import defaultdict

import numpy as np

# Den, kdy stanice zachytila mene nez tohle, se bere jako porucha, ne jako klidny den
MIN_DETECTIONS = 20
MIN_SHARE_OF_USUAL_DAY = 0.1


def month(day):
    return day.month - 1


def week(day):
    """Tyden od 1. ledna, 0 az 51. Posledni ma 8 nebo 9 dni."""
    return min((day.timetuple().tm_yday - 1) // 7, 51)


def working_days(detections):
    """Dny, kdy stanice opravdu fungovala. detections: {(stanice, datum): pocet}."""
    counts = defaultdict(list)
    for (station, _), count in detections.items():
        if count >= MIN_DETECTIONS:
            counts[station].append(count)
    limits = {station: max(MIN_DETECTIONS, MIN_SHARE_OF_USUAL_DAY * float(np.median(values)))
              for station, values in counts.items()}
    return {key: count for key, count in detections.items() if key[0] in limits and count >= limits[key[0]]}


def seasonal_index(days, period_of, periods, full_weight):
    """Aktivita v obdobich roku, prumer je 1; None, kdyz v obdobi nefungovala zadna stanice.

    Prumerny den stanice v obdobi = uroven stanice v tom roce * index obdobi. Oboje se hleda
    naraz metodou nejmensich ctvercu v logaritmech, takze nevadi, ze stanice bezi jen cast roku.
    Vaha roste s poctem dnu az do full_weight dnu.
    """
    cells = defaultdict(list)
    for (station, day), count in days.items():
        cells[(station, day.year), period_of(day)].append(count)
    if not cells:
        return [None] * periods

    levels = {level: i for i, level in enumerate(sorted({level for level, _ in cells}))}
    used = {period: len(levels) + i for i, period in enumerate(sorted({period for _, period in cells}))}
    matrix = np.zeros((len(cells), len(levels) + len(used)))
    target = np.zeros(len(cells))
    for row, ((level, period), counts) in enumerate(cells.items()):
        weight = min(len(counts), full_weight) ** 0.5
        matrix[row, levels[level]] = matrix[row, used[period]] = weight
        target[row] = weight * np.log(np.mean(counts))
    solution = np.linalg.lstsq(matrix, target, rcond=None)[0]

    index = {period: np.exp(solution[column]) for period, column in used.items()}
    mean = np.mean(list(index.values()))
    return [round(float(index[period] / mean), 3) if period in index else None for period in range(periods)]


def annual_profile(detections):
    days = working_days(detections)
    return {
        'monthly_index': seasonal_index(days, month, 12, full_weight=28),
        'weekly_index': seasonal_index(days, week, 52, full_weight=7),
        'station_days': len(days),
        'n_years': len({day.year for _, day in days}),
    }
