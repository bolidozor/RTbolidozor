"""Drahy meteoru z Global Meteor Network a mista, kde od nich GRAVES dopadne ke stanici.

Hlava i stopa meteoru odrazeji zrcadlove: k prijimaci se signal dostane z bodu drahy,
kde je draha kolma na osu uhlu vysilac - meteor - stanice. Delky jsou v km, casy v s.
"""
from collections import namedtuple
from datetime import datetime, timezone

import numpy as np

LIGHT_SPEED = 299792.458                        # [km/s]
CARRIER = 143.05e6                              # [Hz]
GRAVES = (47.3480, 5.5151, 200.0)               # vysilac, Broye-les-Pesmes

AXIS, ECCENTRICITY2 = 6378137.0, 6.69437999014e-3

# Draha se prodluzuje i mimo cast, kterou videly kamery: radio vidi i temny meteor
BEFORE_KM = 30.0
AFTER_KM = 20.0
MAX_HEIGHT_KM = 140.0
MIN_HEIGHT_KM = 60.0
MIN_ELEVATION_GRAVES = 5.0

# Oblast, kde GRAVES meteory osvetluje a zaroven je stanice slysi
LATITUDES, LONGITUDES = (42.0, 52.0), (-2.0, 18.0)

Reflection = namedtuple('Reflection', 'distance time height azimuth elevation range')


class Trajectory:
    """Primka z bodu begin (cas time) do end, ktere jsou v ECEF v km."""

    def __init__(self, identifier, time, begin, end, initial_speed, average_speed, **info):
        self.identifier, self.time, self.info = identifier, time, info
        self.latitude, self.longitude, self.begin_height = begin
        self.end_latitude, self.end_longitude, self.end_height = end
        self.begin = ecef(begin[0], begin[1], begin[2] * 1000)
        self.end = ecef(end[0], end[1], end[2] * 1000)
        self.length = float(np.linalg.norm(self.end - self.begin))
        self.direction = (self.end - self.begin) / self.length
        self.initial_speed, self.average_speed = initial_speed, average_speed

    def points(self, distances):
        return self.begin + np.asarray(distances, float)[..., None] * self.direction

    def seconds(self, distance):
        """Cas od zacatku drahy. Sloupec Duration v GMN neodpovida delce drahy, proto z rychlosti."""
        return distance / (self.average_speed if distance > 0 else self.initial_speed)


def ecef(latitude, longitude, altitude):
    """Zemepisne souradnice (stupne, metry) na ECEF v km."""
    lat, lon = np.radians(latitude), np.radians(longitude)
    n = AXIS / np.sqrt(1 - ECCENTRICITY2 * np.sin(lat) ** 2)
    return np.stack([(n + altitude) * np.cos(lat) * np.cos(lon), (n + altitude) * np.cos(lat) * np.sin(lon),
                     (n * (1 - ECCENTRICITY2) + altitude) * np.sin(lat)], -1) / 1000


def height(point):
    """Vyska bodu v ECEF nad elipsoidem v km; presnost v atmosfere lepsi nez 10 m."""
    p = np.hypot(point[..., 0], point[..., 1])
    a, b = AXIS / 1000, AXIS / 1000 * np.sqrt(1 - ECCENTRICITY2)
    angle = np.arctan2(point[..., 2] * a, p * b)
    lat = np.arctan2(point[..., 2] + (a * a - b * b) / b * np.sin(angle) ** 3, p - ECCENTRICITY2 * a * np.cos(angle) ** 3)
    return p * np.cos(lat) + point[..., 2] * np.sin(lat) - a * np.sqrt(1 - ECCENTRICITY2 * np.sin(lat) ** 2)


def look(point, latitude, longitude, altitude):
    """(azimut, vyska nad obzorem, vzdalenost) bodu z mista na zemi."""
    lat, lon = np.radians(latitude), np.radians(longitude)
    d = point - ecef(latitude, longitude, altitude)
    east = -np.sin(lon) * d[0] + np.cos(lon) * d[1]
    north = -np.sin(lat) * np.cos(lon) * d[0] - np.sin(lat) * np.sin(lon) * d[1] + np.cos(lat) * d[2]
    up = np.cos(lat) * np.cos(lon) * d[0] + np.cos(lat) * np.sin(lon) * d[1] + np.sin(lat) * d[2]
    return (float(np.degrees(np.arctan2(east, north)) % 360), float(np.degrees(np.arctan2(up, np.hypot(east, north)))),
            float(np.linalg.norm(d)))


def path_rate(trajectory, receiver, distances):
    """Jak rychle se zkracuje cesta vysilac - meteor - stanice na km drahy; v bode odrazu nula."""
    points = trajectory.points(distances)
    result = 0
    for place in (GRAVES, receiver):
        d = ecef(*place) - points
        result = result + (d / np.linalg.norm(d, axis=-1, keepdims=True)) @ trajectory.direction
    return result


def doppler(trajectory, receiver, distances, speed):
    return path_rate(trajectory, receiver, distances) * speed * CARRIER / LIGHT_SPEED


def reflection(trajectory, receiver, before=BEFORE_KM, after=AFTER_KM):
    """Odkud a kdy dopadne odraz ke stanici (sirka, delka, vyska v m), nebo None."""
    distances = np.linspace(-before, trajectory.length + after, 60)
    rate = path_rate(trajectory, receiver, distances)
    change = np.flatnonzero(np.sign(rate[:-1]) != np.sign(rate[1:]))
    if not len(change):
        return None
    low, high = distances[change[0]], distances[change[0] + 1]
    a, b = rate[change[0]], rate[change[0] + 1]
    for _ in range(3):      # rozdil cest je skoro primka, secna zkonverguje hned
        middle = low - a * (high - low) / (b - a)
        m = float(path_rate(trajectory, receiver, middle))
        if m == 0:
            break
        if (m < 0) == (a < 0):
            low, a = middle, m
        else:
            high, b = middle, m
    point = trajectory.points(middle)
    km = float(height(point))
    outside = middle < 0 or middle > trajectory.length
    if outside and not MIN_HEIGHT_KM <= km <= MAX_HEIGHT_KM:
        return None
    azimuth, elevation, _ = look(point, *GRAVES)
    _, above_station, distance = look(point, *receiver)
    if elevation < MIN_ELEVATION_GRAVES or above_station <= 0:
        return None
    return Reflection(float(middle), trajectory.time + trajectory.seconds(middle) + distance / LIGHT_SPEED,
                      km, azimuth, elevation, distance)


def _number(text):
    try:
        value = float(text)
    except ValueError:
        return None
    return value if np.isfinite(value) else None


def parse_summary(lines):
    """Drahy z textoveho souhrnu GMN (traj_summary_*.txt), jejichz zacatek je v nasi oblasti."""
    trajectories = []
    for line in lines:
        if line.startswith('#') or line.count(';') < 80:
            continue
        q = [x.strip() for x in line.split(';')]
        try:
            latitude, longitude = float(q[63]), float(q[65])
            if not (LATITUDES[0] < latitude < LATITUDES[1] and LONGITUDES[0] < longitude < LONGITUDES[1]):
                continue
            when = datetime.fromisoformat(q[2][:26]).replace(tzinfo=timezone.utc)
            trajectory = Trajectory(
                q[0], when.timestamp(), (latitude, longitude, float(q[67])),
                (float(q[69]), float(q[71]), float(q[73])), float(q[59]), float(q[61]),
                shower=q[4] if q[4] not in ('', '...') else '', magnitude=_number(q[76]), duration=_number(q[75]),
                convergence=_number(q[80]), fit_error=_number(q[81]), cameras=int(q[84]))
        except (ValueError, IndexError):
            continue
        if trajectory.length > 0 and trajectory.average_speed > 0 and np.isfinite(trajectory.length):
            trajectories.append(trajectory)
    return trajectories


def without_duplicates(trajectories):
    """GMN obcas uvadi tentyz meteor dvakrat; zustane reseni z vice kamer."""
    kept = []
    for t in sorted(trajectories, key=lambda t: t.time):
        same = next((i for i in range(len(kept) - 1, max(-1, len(kept) - 20), -1)
                     if t.time - kept[i].time < 1.5 and np.linalg.norm(t.begin - kept[i].begin) < 60), None)
        if same is None:
            kept.append(t)
        elif t.info['cameras'] > kept[same].info['cameras']:
            kept[same] = t
    return kept
