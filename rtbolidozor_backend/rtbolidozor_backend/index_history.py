"""Indexing and matching of older data, day by day into the past, and a check that new files keep getting into the database.

They run on a schedule in the worker and keep their state in CachedStats; the Tasks page shows it.
"""
import hashlib
import io
import os
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from astropy.io import fits
from django.db import transaction
from django_q.models import Task

from . import multibolids, station_status
from .models import CachedStats, Event, File, Snapshot, Station
from .snapshot_times import snapshot_time
from .station_status import FITS_BLOCK_SIZE, find_station_dirs, parse_file_time

# --- older data --------------------------------------------------------------------------

NEWEST_DAY = date(2026, 5, 31)      # everything after it was indexed in December 2026
FIRST_YEAR = 2010                   # stations with a wrong clock have folders of the year 2000
THREADS = 6                         # most of the time goes to waiting for the storage
BATCH = 300                         # files in one transaction
MAX_TRIES = 3
KEPT_DAYS = 60


class DayFailed(Exception):
    """Some readable files of a day did not get into the database."""


def _day_files(station_dir, day):
    """Recordings, snapshots and tables of one day: [(kind, path, name)]."""
    found = []
    for folder, suffix, kind in (('meteors', '_met.fits', 'met'), ('snapshots', '_snap.fits', 'snap'), ('data', '_meta.csv', 'csv')):
        for path, _, names in os.walk(os.path.join(station_dir, folder, f'{day:%Y/%m/%d}'), onerror=station_status._raise_unless_missing):
            found += [(kind, os.path.join(path, name), name) for name in names if name.endswith(suffix)]
    return found


def _known(names):
    names, known = list(names), set()
    for i in range(0, len(names), 5000):
        known.update(File.objects.filter(name__in=names[i:i + 5000]).values_list('name', flat=True))
    return known


def _read(item):
    """(item, checksum, header), or None instead of the header when the file cannot be used."""
    kind, path, _ = item
    try:
        with open(path, 'rb') as file:
            data = file.read()
    except FileNotFoundError:
        return item, None, None
    checksum = hashlib.md5(data).hexdigest()
    if kind == 'csv':
        return item, checksum, {}
    if len(data) < FITS_BLOCK_SIZE:
        return item, checksum, None
    try:
        return item, checksum, fits.getheader(io.BytesIO(data), 1)
    except Exception:
        return item, checksum, None


def _number(header, key):
    try:
        return float(header[key])
    except (KeyError, TypeError, ValueError):
        return None


def _save(station, item, checksum, header):
    """Saves one file the same way as the regular indexing. False when its header has no usable time."""
    kind, path, name = item
    if kind == 'csv':
        File.objects.create(file_path=path, name=name, hash=checksum, indexed=True, server='space')
        return True
    try:
        if kind == 'snap':
            start, duration = snapshot_time(header, station, name)
        else:
            start = datetime.strptime(header['DATE'], '%Y-%m-%dT%H:%M:%S').replace(tzinfo=timezone.utc)
    except (KeyError, TypeError, ValueError):
        return False
    file = File.objects.create(file_path=path, name=name, hash=checksum, indexed=True)
    if kind == 'snap':
        Snapshot.objects.create(snap_file=file, station=station, timestamp=start, duration=duration)
        return True
    raw_name = name.replace('_met.', '_raws.')
    raw, _ = File.objects.get_or_create(name=raw_name, defaults={'file_path': path.replace('_met.', '_raws.'), 'online': False})
    if Event.objects.filter(raw_file=raw).exists():
        raw = None
    Event.objects.create(met_file=file, raw_file=raw, station=station, obs_start_time=start, duration=_number(header, 'DURATION'),
                         peak_frequency=_number(header, 'PEAKFREQ'), magnitude=_number(header, 'MAG'))
    return True


def index_day(day, dirs=None):
    """Adds the files of one day that are missing in the database. Raises DayFailed when some of them stay missing."""
    dirs = dirs if dirs is not None else find_station_dirs(station_status.STORAGE_ROOT)
    if not dirs:
        raise RuntimeError('The storage is empty or not mounted')
    result, stations = Counter(files=0, added=0, unreadable=0), []
    for station in Station.objects.filter(pk__in=dirs).order_by('pk'):
        files = {}
        for station_dir in dirs[station.pk]:
            for item in _day_files(station_dir, day):
                files.setdefault(item[2], item)
        if not files:
            continue
        stations.append(station.pk)
        result['files'] += len(files)
        known = _known(files)
        missing = [item for name, item in sorted(files.items()) if name not in known]
        unreadable = set()
        with ThreadPoolExecutor(THREADS) as pool:
            for i in range(0, len(missing), BATCH):
                read = list(pool.map(_read, missing[i:i + BATCH]))
                with transaction.atomic():
                    for item, checksum, header in read:
                        if header is None or not _save(station, item, checksum, header):
                            unreadable.add(item[2])
        lost = {item[2] for item in missing} - unreadable
        lost -= _known(lost)
        if lost:
            raise DayFailed(f'{day} {station.pk}: {len(lost)} files are not in the database, for example {min(lost)}')
        result['added'] += len(missing) - len(unreadable)
        result['unreadable'] += len(unreadable)
    return {**result, 'stations': stations}


def _oldest_day(dirs):
    """First day of the oldest year on the storage, for the stations in the database."""
    years = []
    for station in Station.objects.filter(pk__in=dirs):
        for station_dir in dirs[station.pk]:
            for kind in ('meteors', 'snapshots'):
                try:
                    years += [int(name) for name in os.listdir(os.path.join(station_dir, kind)) if name.isdigit()]
                except FileNotFoundError:
                    pass
    years = [year for year in years if year >= FIRST_YEAR]
    return date(min(years), 1, 1) if years else NEWEST_DAY


class Backwards:
    """Work that goes day by day into the past and remembers in CachedStats where it is."""
    def __init__(self, key, newest, counts):
        self.key, self.newest, self.counts = key, newest, counts

    def _with_defaults(self, data):
        return {'next': f'{self.newest}', 'oldest': None, 'paused': None, 'failure': None, 'tries': 0, 'days': {}, 'months': {}, **data}

    def row(self):
        row, _ = CachedStats.objects.get_or_create(key=self.key, defaults={'data': {}})
        row.data = self._with_defaults(row.data)
        return row

    def _store(self, row, paused=False):
        """Saves the state. Somebody may have paused it meanwhile, so the pause is kept as it is in the database."""
        with transaction.atomic():
            current = CachedStats.objects.select_for_update().get(pk=row.pk).data.get('paused')
            row.data['paused'] = paused if paused is not False else current
            row.save()

    def set_paused(self, reason):
        row = self.row()
        with transaction.atomic():
            row = CachedStats.objects.select_for_update().get(pk=row.pk)
            row.data = {**row.data, 'paused': reason}
            row.save()

    def run(self, work, oldest, budget=1500, waits=lambda day: None):
        """Calls work(day) until the budget runs out. A day that keeps failing stops the whole thing.

        waits(day) returns the reason why the day cannot be done yet.
        """
        row, began, done, waiting = self.row(), time.monotonic(), [], None
        state = row.data
        if state['paused']:
            return {'skipped': state['paused']}
        if indexing_problem():
            return {'skipped': 'new files do not get into the database, older data wait'}
        state['oldest'] = f'{oldest}'
        while state['next'] >= state['oldest'] and time.monotonic() - began < budget and not state['paused']:
            day, day_began = date.fromisoformat(state['next']), time.monotonic()
            waiting = waits(day)
            if waiting:
                break
            try:
                result = work(day)
            except Exception as error:
                state['tries'] = state['tries'] % MAX_TRIES + 1
                state['failure'] = {'day': f'{day}', 'error': f'{type(error).__name__}: {error}'[:500], 'at': _now()}
                self._store(row, f'stopped, {day} failed {MAX_TRIES} times' if state['tries'] >= MAX_TRIES else False)
                raise
            result.update(seconds=round(time.monotonic() - day_began, 1), at=_now())
            print(day, result, flush=True)
            done.append(result)
            state['days'][f'{day}'] = result
            state['days'] = dict(sorted(state['days'].items())[:KEPT_DAYS])     # it goes into the past, so the oldest are the latest
            month = state['months'].setdefault(f'{day:%Y-%m}', {})
            month['days'] = month.get('days', 0) + 1
            for name in (*self.counts, 'seconds'):
                month[name] = round(month.get(name, 0) + result.get(name, 0), 1)
            month['at'] = result['at']
            state.update(next=f'{day - timedelta(days=1)}', tries=0, failure=None)
            self._store(row)
        return {'days': len(done), **{name: sum(r.get(name, 0) for r in done) for name in self.counts},
                'next': state['next'], 'oldest': state['oldest'], **({'waiting': waiting} if waiting else {})}

    def done_since(self):
        """The first day from which everything is done. Only reads, so that a page can ask."""
        row = CachedStats.objects.filter(key=self.key).first()
        return date.fromisoformat(self._with_defaults(row.data if row else {})['next']) + timedelta(days=1)

    def summary(self):
        """For the Tasks page: where it is, and when it could end at the speed of the last days."""
        row = CachedStats.objects.filter(key=self.key).first()
        state = self._with_defaults(row.data if row else {})
        summary = {**state, 'counts': self.counts, 'finished': bool(state['oldest']) and state['next'] < state['oldest'],
                   'months': [(month, values.get('days', 0), [values.get(name, 0) for name in self.counts])
                              for month, values in sorted(state['months'].items())[:12]],
                   'total': {name: sum(month.get(name, 0) for month in state['months'].values()) for name in self.counts}}
        times = sorted(datetime.fromisoformat(day['at']) for day in state['days'].values())
        if state['oldest'] and not summary['finished'] and len(times) > 5 and times[-1] > times[0]:
            left = (date.fromisoformat(state['next']) - date.fromisoformat(state['oldest'])).days + 1
            summary['left'] = left
            summary['end'] = datetime.now(timezone.utc) + (times[-1] - times[0]) / (len(times) - 1) * left
        return summary


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


INDEX = Backwards('index_history', NEWEST_DAY, ('files', 'added', 'unreadable'))
MATCH = Backwards('match_history', NEWEST_DAY, ('recordings', 'multibolids', 'matches'))


def run_index(budget=1500, finish_day=None):
    from .tasks import backfill_params
    finish_day = finish_day or backfill_params
    dirs = find_station_dirs(station_status.STORAGE_ROOT)
    if not dirs:
        raise RuntimeError('The storage is empty or not mounted')

    def work(day):
        result = index_day(day, dirs)
        start = _start(day)
        finish_day(date_from=start, date_to=start + timedelta(days=1))
        return result
    return INDEX.run(work, _oldest_day(dirs), budget)


# --- times, multibolids and GMN of older data ----------------------------------------------

OLDEST_MATCHED = date(2020, 1, 1)
MIN_STATIONS = 2                    # a meteor path from GMN is kept when two stations heard it


def _start(day):
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)


def _stations(field, start, **conditions):
    return Event.objects.filter(**{f'{field}__gte': start, f'{field}__lt': start + timedelta(days=1)}, **conditions).values(
        'station').distinct().count()


def match_day(day):
    """Calibrates the times of a day, groups its events again and matches the night that begins on it.

    The night ends the next noon; that day is done already, because the work goes into the past.
    """
    from . import tasks
    start, result = _start(day), {'recordings': 0, 'multibolids': 0, 'matches': 0}
    if _stations('obs_start_time', start) >= MIN_STATIONS:
        calibrated = tasks.check_time_calibration(start, lock=f'calibrate_{day:%Y-%m}')
        if isinstance(calibrated, str):
            raise DayFailed(calibrated)
        if calibrated['errors']:
            raise DayFailed(f"calibration: {calibrated['errors']}")
        result['recordings'] = sum(station['recordings'] for station in calibrated['stations'].values())
        result['multibolids'] = calibrated['multibolids_by_chance']['found']
    # GMN is not asked for nights with nothing to match
    if _stations('corrected_start_time', start + timedelta(hours=12), time_source__in=multibolids.CALIBRATED) >= MIN_STATIONS:
        counts = tasks.match_gmn_night(day).get(f'{day}')
        if not isinstance(counts, dict):
            raise DayFailed(f'GMN: {counts}')
        result['matches'] = sum(counts.get(grade, 0) for grade in ('confirmed', 'probable', 'candidate'))
    return result


def _not_indexed_yet(day):
    # Recordings of a night may be stored in the folder of the day before, so that one has to be indexed too
    indexed_to = date.fromisoformat(INDEX.row().data['next'])
    return None if indexed_to < day - timedelta(days=1) else f'{day} is not indexed yet'


def run_match(budget=1500):
    return MATCH.run(match_day, OLDEST_MATCHED, budget, _not_indexed_yet)


# --- check of the regular indexing ---------------------------------------------------------

CHECK_KEY = 'index_check'
GRACE = timedelta(minutes=60)       # the regular indexing runs every 15 minutes and takes a few
LOOK_BACK = timedelta(hours=5)      # and it goes only this far back
SILENT = timedelta(hours=2)
CHECK_LIFETIME = timedelta(hours=2)


def check(now=None):
    """Compares the newest files on the storage with the database, so that a silent station is not taken for a fault."""
    now = now or datetime.now(timezone.utc)
    dirs = find_station_dirs(station_status.STORAGE_ROOT)
    if not dirs:
        problem, stations = 'The storage is empty or not mounted', {}
    else:
        stations = {}
        for station in Station.objects.filter(pk__in=dirs).exclude(status__in=('retired', 'replaced')).order_by('pk'):
            files = [(kind, path, name) for station_dir in dirs[station.pk] for day in {(now - LOOK_BACK).date(), now.date()}
                     for kind, path, name in _day_files(station_dir, day) if kind != 'csv']
            times = [when for when in (parse_file_time(name) for _, _, name in files) if when and when <= now + station_status.MAX_CLOCK_SKEW]
            due = {}
            for _, path, name in files:
                try:
                    info = os.stat(path)
                except FileNotFoundError:
                    continue
                uploaded = datetime.fromtimestamp(info.st_mtime, timezone.utc)
                if info.st_size >= FITS_BLOCK_SIZE and now - LOOK_BACK < uploaded < now - GRACE:
                    due[name] = uploaded
            waiting = set(due) - _known(due)
            newest = max(times, default=station.last_active)
            stations[station.pk] = {'newest': newest.isoformat(timespec='seconds'), 'silent': now - newest > SILENT,
                                    'due': len(due), 'waiting': len(waiting)}
        behind = {pk: s['waiting'] for pk, s in stations.items() if s['waiting']}
        last = Task.objects.filter(func='rtbolidozor_backend.tasks.file_index', success=True).order_by('-stopped').first()
        if last and now - last.stopped > GRACE:
            problem = f'The last indexing ended at {last.stopped:%Y-%m-%d %H:%M} UTC'
        elif behind:
            problem = 'Files older than an hour are not in the database: ' + ', '.join(f'{pk} {n}' for pk, n in behind.items())
        else:
            problem = None
    row, _ = CachedStats.objects.get_or_create(key=CHECK_KEY, defaults={'data': {}})
    since = row.data.get('since') if problem and row.data.get('problem') else _now()
    row.data = {'problem': problem, 'since': since, 'at': now.isoformat(timespec='seconds'), 'stations': stations}
    row.save()
    return row.data


def indexing_problem(now=None):
    """The problem found by the last check, unless the check is too old to say anything."""
    row = CachedStats.objects.filter(key=CHECK_KEY).first()
    if not row or (now or datetime.now(timezone.utc)) - datetime.fromisoformat(row.data['at']) > CHECK_LIFETIME:
        return None
    return row.data['problem']


def check_summary():
    row = CachedStats.objects.filter(key=CHECK_KEY).first()
    if not row:
        return None
    now = datetime.now(timezone.utc)
    at = datetime.fromisoformat(row.data['at'])
    stations = [{'station': pk, **s, 'newest': datetime.fromisoformat(s['newest'])} for pk, s in row.data['stations'].items()]
    # Stations that stopped long ago would only make the table long
    recent = [s for s in stations if now - s['newest'] < timedelta(days=30) or s['waiting']]
    return {**row.data, 'at': at, 'old': now - at > CHECK_LIFETIME, 'since': datetime.fromisoformat(row.data['since']),
            'stations': sorted(recent, key=lambda s: s['newest'], reverse=True)}
