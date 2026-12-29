"""Parovani nahravek s drahami meteoru z Global Meteor Network (data CC BY 4.0).

Pro kazdou drahu se spocte, kdy a odkud dopadne odraz GRAVES ke kazde stanici, a hledaji
se nahravky, ktere v tu chvili zacaly. Rychlost ozveny hlavy pak shodu potvrdi.
"""
import fcntl
import hashlib
import os
import re
import time
import urllib.error
import urllib.request
from collections import defaultdict
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from email.utils import formatdate, parsedate_to_datetime

import numpy as np
from django.db import transaction
from django.db.models import Case, Max, Value, When

from .gmn_doppler import cut_out, measure_head
from .gmn_geometry import GRAVES, Trajectory, doppler, ecef, parse_summary, reflection, without_duplicates
from .models import (CachedStats, Event, GmnMatch, GmnRecording, GmnTrajectory, MultiStationEvent,
                     RecordingTime, Station)
from .multibolids import CALIBRATED, GRADES, recompute

DAILY_URL = 'https://globalmeteornetwork.org/data/traj_summary_data/daily/'
CACHE_DIR = os.environ.get('GMN_CACHE_DIR', '/tmp/gmn')
USER_AGENT = 'meteor-data-client'

# GMN pri mnoha dotazech najednou odpovida 429 Too Many Requests
REQUEST_GAP = 5                         # [s] mezi dotazy vsech uloh dohromady
DEFAULT_PAUSE = 60                      # [s] po odpovedi 429 bez Retry-After
MAX_PAUSE = 600
ATTEMPTS = 4

# Nahravka zacina kousek pred ozvenou; v srpnu 2026 0,3 az 3,2 s pred vypoctenym odrazem.
# Obsahuje to i chybu casu GMN, ktera byva nekolik desetin sekundy.
START_WINDOW = -3.2, -0.3               # [s]
MIN_STATIONS = 2
SURE_STATIONS = 3
EDGE_KM = 2.0                           # odraz tesne za koncem svetelne drahy je jeste jeji soucast

HEAD_STRENGTH = 7.0                     # sum podel nahodne krivky byva nejvys 5,7
HEAD_OVER_NOISE = 1.5
SPEED_TOLERANCE = 0.05

RECENT_NIGHTS = 7
CHANGED_NIGHTS = 30                     # tak daleko zpet se noc paruje znovu, kdyz GMN zmeni soubory
CHANCE_SHIFTS = (-26, -19, -13, -8, -5, 5, 8, 13, 19, 26)   # [min]
NIGHTS_KEY = 'gmn_nights'
DEFAULT_ALTITUDE = 400.0


# --- data z GMN ------------------------------------------------------------------------

def _in_turn(pause=0):
    """Pocka, az smi odejit dalsi dotaz: mezi dotazy vsech uloh je aspon REQUEST_GAP.

    S pause jen odlozi nejblizsi dotaz vsech uloh o tolik sekund.
    """
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(os.path.join(CACHE_DIR, 'next_request'), 'a+') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        turn = float(f.read() or 0)
        if pause:
            following = max(turn, time.time() + pause)
        else:
            time.sleep(min(max(0, turn - time.time()), MAX_PAUSE))
            following = time.time() + REQUEST_GAP
        f.truncate(0)
        f.write(str(following))


def _retry_after(headers):
    """Kolik sekund ma podle odpovedi 429 trvat pauza."""
    value = (headers.get('Retry-After') or '').strip()
    try:
        seconds = float(value) if value.isdigit() else parsedate_to_datetime(value).timestamp() - time.time()
    except ValueError:
        seconds = DEFAULT_PAUSE
    return min(max(seconds, REQUEST_GAP), MAX_PAUSE)


def _open(request):
    """(data, hlavicky); kdyz ma GMN dotazu moc, pocka a zkusi to znovu."""
    for attempt in range(ATTEMPTS):
        _in_turn()
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.read(), response.headers
        except urllib.error.HTTPError as e:
            if e.code not in (429, 503) or attempt == ATTEMPTS - 1:
                raise
            pause = _retry_after(e.headers)
            print(f'GMN: moc dotazu ({e.code}), dalsi za {pause:.0f} s', flush=True)
            _in_turn(pause)


def _store(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    part = f'{path}.{os.getpid()}.part'      # sousedni noci se mohou parovat soucasne
    with open(part, 'wb') as f:
        f.write(data)
    os.replace(part, path)


def _stored(path):
    with open(path, 'rb') as f:
        return f.read().decode('utf-8', 'replace')


def _fetch(url, path=None):
    """Stahne url. S path ho uklada a znovu stahuje, jen kdyz se na serveru zmenil."""
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    if path and os.path.exists(path):
        request.add_header('If-Modified-Since', formatdate(os.path.getmtime(path), usegmt=True))
    try:
        data, headers = _open(request)
    except urllib.error.HTTPError as e:
        if e.code != 304:
            raise
        return _stored(path)
    if path:
        _store(path, data)
        modified = headers.get('Last-Modified')
        if modified:
            when = parsedate_to_datetime(modified).timestamp()
            os.utime(path, (when, when))
    return data.decode('utf-8', 'replace')


def _stored_at(path):
    """Kdy byl soubor ulozen, nebo 0. Cas zmeny (mtime) ma ze serveru GMN."""
    try:
        return os.stat(path).st_ctime
    except FileNotFoundError:
        return 0


def list_daily_files(max_age=0):
    """{datum: [(jmeno souboru, kdy ho GMN zmenila)]} z vypisu adresare, i z ulozeneho do stari max_age sekund."""
    path = os.path.join(CACHE_DIR, 'listing.html')
    fresh = time.time() - _stored_at(path) >= max_age
    text = _fetch(DAILY_URL) if fresh else _stored(path)
    files = defaultdict(set)
    for name, day, changed in re.findall(
            r'href="(traj_summary_(\d{8})_solrange_[\d.\-]+\.txt)"(?:>[^<]*</a>\s+(\d\d-\w{3}-\d{4} \d\d:\d\d))?', text):
        files[datetime.strptime(day, '%Y%m%d').date()].add((name, changed))
    if files and fresh:
        _store(path, text.encode())
    return {day: sorted(names) for day, names in files.items()}


def _daily_file(name, changed):
    """Obsah denniho souboru. Kdyz ma ulozeny stejny cas zmeny jako ve vypisu, na GMN se nepta."""
    path = os.path.join(CACHE_DIR, name)
    try:
        stored = datetime.fromtimestamp(os.path.getmtime(path), timezone.utc)
    except FileNotFoundError:
        stored = None
    if stored and f'{stored:%d-%b-%Y %H:%M}' == changed:
        return _stored(path)
    return _fetch(DAILY_URL + name, path)


def _night_files(night, files):
    """[(jmeno, kdy se zmenil)] souboru, ve kterych muze byt noc.

    Soubory jsou delene podle delky Slunce, takze noc muze zasahovat i do sousednich.
    """
    return [file for offset in (-1, 0, 1, 2) for file in files.get(night + timedelta(days=offset), ())]


def load_night(night, files):
    """Drahy od poledne dne night do dalsiho poledne UTC."""
    start = datetime(night.year, night.month, night.day, 12, tzinfo=timezone.utc)
    trajectories = {}
    for name, changed in _night_files(night, files):
        for t in parse_summary(_daily_file(name, changed).splitlines()):
            if start.timestamp() <= t.time < start.timestamp() + 86400:
                trajectories[t.identifier] = t
    return without_duplicates(trajectories.values())


def clean_cache(keep_days=10):
    try:
        for entry in os.scandir(CACHE_DIR):
            if time.time() - entry.stat().st_ctime > keep_days * 86400:
                os.remove(entry.path)
    except FileNotFoundError:
        pass


# --- hledani shod ----------------------------------------------------------------------

def position(observatory):
    """(sirka, delka, vyska v m)"""
    altitude = DEFAULT_ALTITUDE if observatory.altitude is None else observatory.altitude
    return float(observatory.latitude), float(observatory.longitude), altitude


def receivers():
    """{stanice: poloha}"""
    return {
        station.identifier: position(station.observatory) for station in Station.objects.select_related('observatory')
        if station.observatory.latitude or station.observatory.longitude}


class Recordings:
    """Zacatky zkalibrovanych nahravek kazde stanice, serazene podle casu."""

    def __init__(self, start, end):
        rows = defaultdict(list)
        for pk, station, when in Event.objects.filter(
                time_source__in=CALIBRATED, corrected_start_time__range=(start, end),
        ).order_by('corrected_start_time').values_list('pk', 'station_id', 'corrected_start_time'):
            rows[station].append((when.timestamp(), pk))
        self.times = {s: np.array([r[0] for r in v]) for s, v in rows.items()}
        self.ids = {s: [r[1] for r in v] for s, v in rows.items()}

    def find(self, reflections, shift=0.0):
        """{stanice: (event, zacatek minus odraz)} nahravek, ktere zacaly v ocekavanou chvili."""
        found = {}
        for station, r in reflections.items():
            times = self.times[station]
            low, high = np.searchsorted(times, [r.time + shift + START_WINDOW[0], r.time + shift + START_WINDOW[1]])
            if high > low:
                delays = times[low:high] - r.time - shift
                best = int(np.argmin(abs(delays - sum(START_WINDOW) / 2)))
                found[station] = self.ids[station][low + best], float(delays[best])
        return found


def is_outside(trajectory, reflections):
    """Lezi vsechny odrazy mimo cast drahy, kterou videly kamery?"""
    return all(r.distance < -EDGE_KM or r.distance > trajectory.length + EDGE_KM for r in reflections)


def grade(stations, outside, ratios):
    """Stupen jistoty; ratios jsou zmerene rychlosti proti GMN od nejsilnejsi ozveny."""
    if stations < SURE_STATIONS:
        return 'candidate'
    if ratios:
        return 'confirmed' if abs(ratios[0] - 1) <= SPEED_TOLERANCE + 1e-9 else 'candidate'
    # Mimo svetelnou cast je nahodnych trojic na skutecne moc
    return 'candidate' if outside and stations < SURE_STATIONS + 1 else 'probable'


def raw_path(event):
    if event.raw_file:
        return str(event.raw_file.file_path)
    return str(event.met_file.file_path).replace('_met.fits', '_raws.fits') if event.met_file else None


def _measure(event, trajectory, receiver, r):
    """Ozvena hlavy v nahravce, nebo None."""
    path = raw_path(event)
    timing = path and RecordingTime.objects.filter(
        name=os.path.basename(path)[:-len('_raws.fits')], correction__isnull=False).first()
    if not timing or not timing.samples:
        return None
    try:
        cut = cut_out(path, timing.start_ms / 1000 + timing.correction, timing.sample_rate or 96000.0,
                      timing.samples, r.time)
    except OSError:
        return None
    return cut and measure_head(cut, trajectory, receiver, r)


def best_first():
    """Razeni shod tehoz multibolidu: od nejjistejsi, pak podle poctu stanic."""
    return Case(*(When(grade=name, then=Value(i)) for i, name in enumerate(GRADES))), '-stations', 'pk'


def is_head(head):
    return head is not None and head.strength > max(HEAD_STRENGTH, HEAD_OVER_NOISE * head.noise)


def _find_multibolid(event_ids):
    """Multibolid, ktery ma s drahou nejvic spolecnych nahravek; i jedina znamena, ze jde o tyz odraz."""
    shared = defaultdict(int)
    for pk in MultiStationEvent.objects.filter(events__in=event_ids).exclude(
            status='cancelled').values_list('pk', flat=True):
        shared[pk] += 1
    return max(shared, key=lambda pk: (shared[pk], str(pk)), default=None)


def _to_datetime(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc)


def _fingerprint(trajectory, events):
    text = repr((trajectory.identifier, trajectory.time, trajectory.begin.tolist(), trajectory.end.tolist(),
                 trajectory.initial_speed, trajectory.average_speed,
                 sorted((e.pk, e.corrected_start_time.timestamp()) for e in events)))
    return hashlib.sha256(text.encode()).hexdigest()


def save_match(trajectory, reflections, found, places):
    """Ulozi shodu drahy s nahravkami; nezmenenou znovu nemeri. Vraci jeji stupen."""
    events = {e.station_id: e for e in Event.objects.filter(
        pk__in=[pk for pk, _ in found.values()]).select_related('met_file', 'raw_file').defer('metadata')}
    multibolid = _find_multibolid([e.pk for e in events.values()])
    inputs = _fingerprint(trajectory, events.values())
    info = {name: trajectory.info[name] for name in (
        'shower', 'magnitude', 'duration', 'cameras', 'convergence', 'fit_error')}
    old = GmnMatch.objects.filter(pk=trajectory.identifier).select_related('trajectory').first()
    if old and old.inputs == inputs:
        # Zarazeni k roji nebo jasnost muze GMN zmenit i bez zmeny drahy
        if any(getattr(old.trajectory, name) != value for name, value in info.items()):
            for name, value in info.items():
                setattr(old.trajectory, name, value)
            old.trajectory.save()
        if old.multibolid_id != multibolid:
            old.multibolid_id = multibolid
            old.save()
        return old.grade

    heads = {s: _measure(e, trajectory, places[s], reflections[s]) for s, e in events.items()}
    measured = sorted((h for h in heads.values() if is_head(h)), key=lambda h: -h.strength / h.noise)
    used = [reflections[s] for s in events]
    outside = is_outside(trajectory, used)
    first = min(r.distance for r in used)
    result = grade(len(events), outside, [h.ratio for h in measured])
    with transaction.atomic():
        row, _ = GmnTrajectory.objects.update_or_create(identifier=trajectory.identifier, defaults={
            'time': _to_datetime(trajectory.time),
            'begin_latitude': trajectory.latitude, 'begin_longitude': trajectory.longitude,
            'begin_height': trajectory.begin_height, 'end_latitude': trajectory.end_latitude,
            'end_longitude': trajectory.end_longitude, 'end_height': trajectory.end_height,
            'initial_speed': trajectory.initial_speed, 'average_speed': trajectory.average_speed,
            'length': trajectory.length, **info})
        match, _ = GmnMatch.objects.update_or_create(trajectory=row, defaults={
            'multibolid_id': multibolid, 'grade': result, 'stations': len(events),
            'speed_ratio': measured[0].ratio if measured else None,
            'time_shift': measured[0].shift if measured else None, 'outside_optical': outside,
            'optical_lead': -trajectory.seconds(first) if first < 0 else None, 'inputs': inputs})
        match.recordings.all().delete()
        GmnRecording.objects.bulk_create([GmnRecording(
            match=match, event=e, reflection_time=_to_datetime(reflections[s].time),
            distance=reflections[s].distance, height=reflections[s].height, azimuth=reflections[s].azimuth,
            elevation=reflections[s].elevation, strength=h and h.strength, noise=h and h.noise,
            head_measured=is_head(h), speed_ratio=h.ratio if is_head(h) else None,
            time_shift=h.shift if is_head(h) else None) for (s, e), h in ((i, heads[i[0]]) for i in events.items())])
    return result


def _stored_matches(start, end):
    """{draha: (otisk vstupu, zaznamy)}"""
    recordings = defaultdict(set)
    inputs = {}
    for trajectory, text, event in GmnRecording.objects.filter(
            match__trajectory__time__gte=start, match__trajectory__time__lt=end,
    ).values_list('match', 'match__inputs', 'event'):
        recordings[trajectory].add(event)
        inputs[trajectory] = text
    return {t: (inputs[t], events) for t, events in recordings.items()}


def _update_multibolids(before, after):
    """Zalozi nebo zrusi multibolidy, ktere stoji jen na shode s GMN, a propoji je se shodami."""
    missing = set(GmnMatch.objects.filter(pk__in=list(after), multibolid=None).values_list('pk', flat=True))
    for trajectory in sorted(before.keys() | after.keys()):
        if before.get(trajectory) == after.get(trajectory) and trajectory not in missing:
            continue
        ids = before.get(trajectory, ('', set()))[1] | after.get(trajectory, ('', set()))[1]
        times = [t for t in Event.objects.filter(pk__in=ids).values_list('corrected_start_time', flat=True) if t]
        if times:
            recompute(min(times), max(times))
        match = GmnMatch.objects.filter(pk=trajectory).first()
        if match:
            multibolid = _find_multibolid(match.recordings.values_list('event', flat=True))
            if multibolid != match.multibolid_id:
                match.multibolid_id = multibolid
                match.save()


def match_night(night, trajectories, places=None):
    """Sparuje jednu noc a smaze shody, ktere uz neplati. Vraci pocty."""
    places = places or receivers()
    start = datetime(night.year, night.month, night.day, 12, tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    recordings = Recordings(start - timedelta(hours=1), end + timedelta(hours=1))
    places = {s: p for s, p in places.items() if s in recordings.times}
    computed = [(t, {s: r for s, p in places.items() if (r := reflection(t, p))}) for t in trajectories]
    computed = [(t, reflections) for t, reflections in computed if len(reflections) >= MIN_STATIONS]

    counts = {'trajectories': len(trajectories), 'reflected': len(computed), 'confirmed': 0, 'probable': 0, 'candidate': 0}
    kept, before = [], _stored_matches(start, end)
    for t, reflections in computed:
        found = recordings.find(reflections)
        if len(found) >= MIN_STATIONS:
            counts[save_match(t, reflections, found, places)] += 1
            kept.append(t.identifier)
    # GMN drahy prepocitava, takze stare reseni muze zmizet nebo dostat jine jmeno
    GmnTrajectory.objects.filter(time__gte=start, time__lt=end).exclude(pk__in=kept).delete()
    _update_multibolids(before, _stored_matches(start, end))

    three = [(t, r) for t, r in computed if len(r) >= SURE_STATIONS]
    counts['three_stations'] = sum(len(recordings.find(r)) >= SURE_STATIONS for _, r in three)
    by_chance = sum(len(recordings.find(r, 60 * minutes)) >= SURE_STATIONS
                    for _, r in three for minutes in CHANCE_SHIFTS)
    counts['three_by_chance'] = round(by_chance / len(CHANCE_SHIFTS), 2)
    return counts


# --- ktere noci pocitat ----------------------------------------------------------------

def nights_to_match(now, done, files):
    """Poslednich 7 noci, noci posledniho mesice se zmenenymi soubory GMN a vsechny se zmenenymi multibolidy.

    Zmeny se pocitaji od posledniho parovani noci.
    """
    today = (now - timedelta(hours=12)).date()
    nights = [today - timedelta(days=i) for i in range(RECENT_NIGHTS)]
    oldest = today - timedelta(days=RECENT_NIGHTS)
    changed = defaultdict(lambda: None)
    for when, at in MultiStationEvent.objects.filter(
            changed_at__isnull=False, timestamp__lt=datetime(oldest.year, oldest.month, oldest.day, 12, tzinfo=timezone.utc)
            + timedelta(days=1)).values_list('timestamp').annotate(Max('changed_at')).order_by('-timestamp'):
        night = (when - timedelta(hours=12)).date()
        changed[night] = max(at, changed[night] or at)
    older = {night for night, at in changed.items()
             if f'{night}' not in done or at > datetime.fromisoformat(done[f'{night}']['checked_at'])}
    for name, row in done.items():
        night = datetime.strptime(name, '%Y-%m-%d').date()
        if RECENT_NIGHTS <= (today - night).days < CHANGED_NIGHTS and row.get('files') != _file_times(night, files):
            older.add(night)
    return nights + sorted(older - set(nights), reverse=True)


def _file_times(night, files):
    return [changed for _, changed in _night_files(night, files)]


def _save_night(night, counts, now):
    """Zapise jen svou noc; ostatni mezitim mohou zapisovat jine ulohy."""
    with transaction.atomic():
        row = CachedStats.objects.select_for_update().get(key=NIGHTS_KEY)
        row.data[f'{night}'] = {**counts, 'checked_at': now.isoformat()}
        row.save()


def _no_lock(night):
    return nullcontext(True)


def match_recent(budget=2400, now=None, since=None, count=None, lock=_no_lock, listing_age=0):
    """Sparuje noci, ktere to potrebuji; co se nestihne, zbyde na pristi beh.

    Se since (datum) sparuje vsechny noci od nej, s count jen tolik prvnich. Noc, jejiz lock(noc)
    drzi jina uloha, vynecha. Vypis souboru GMN muze byt az listing_age sekund stary.
    """
    now = now or datetime.now(timezone.utc)
    began = time.monotonic()
    row, _ = CachedStats.objects.get_or_create(key=NIGHTS_KEY, defaults={'data': {}})
    files, places, results = list_daily_files(listing_age), receivers(), {}
    if not files:
        raise RuntimeError('Ve vypisu GMN nejsou zadne denni soubory')
    nights = nights_to_match(now, row.data, files)
    if since:
        nights = [nights[0] - timedelta(days=i) for i in range((nights[0] - since).days + 1)]
        if count:
            nights = nights[-count:]
    for night in nights:
        if time.monotonic() - began > budget:
            print(f'GMN: cas vyprsel, na dalsi beh zbyva noc {night} a dalsi', flush=True)
            break
        with lock(night) as acquired:
            if not acquired:
                results[f'{night}'] = 'paruje ji jina uloha'
                continue
            trajectories = load_night(night, files)
            # Prazdna noc muze znamenat vypadek GMN, starsi shody kvuli ni nemizi
            if not trajectories and (now.date() - night).days <= RECENT_NIGHTS:
                results[f'{night}'] = 'zadne drahy'
                continue
            counts = match_night(night, trajectories, places) if trajectories else {'trajectories': 0}
            results[f'{night}'] = counts
            _save_night(night, {**counts, 'files': _file_times(night, files)}, now)
        print(f'GMN {night}: {counts}', flush=True)
    clean_cache()
    return results


# --- pro API ---------------------------------------------------------------------------

def _trajectory(row):
    return Trajectory(
        row.identifier, row.time.timestamp(), (row.begin_latitude, row.begin_longitude, row.begin_height),
        (row.end_latitude, row.end_longitude, row.end_height), row.initial_speed, row.average_speed)


def signal_path(match, recording, receiver):
    """Delka cesty vysilac - bod odrazu - stanice [km]. Kolem odrazu je nejkratsi, takze se skoro nemeni."""
    point = _trajectory(match.trajectory).points(np.float64(recording.distance))
    return float(sum(np.linalg.norm(ecef(*place) - point) for place in (GRAVES, receiver)))


def curve(match, recording, receiver, seconds=1.0, points=41):
    """Ocekavany posun kmitoctu hlavy kolem odrazu: [[s od odrazu, Hz, videly kamery]]."""
    row = match.trajectory
    trajectory = _trajectory(row)
    times = np.linspace(-seconds, seconds, points)
    distances = recording.distance + times * row.average_speed
    shifts = doppler(trajectory, receiver, distances, row.initial_speed)
    return [[round(float(t), 3), round(float(f), 1), bool(0 <= d <= row.length)]
            for t, f, d in zip(times, shifts, distances)]
