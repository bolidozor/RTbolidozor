"""Automaticke urcovani stavu stanic.

Cerstva data se hledaji primo v ulozisti, aby stav nezavisel na tom, zda bezi
indexace. Rozhoduje cas pozorovani z nazvu souboru, ne cas zapisu do databaze,
takze doindexovani starych dat stanici neozivi.
"""
import os
import time
from collections import namedtuple
from datetime import datetime, timedelta, timezone

from django.db.models import Max

from .models import Snapshot, Station

STORAGE_ROOT = '/storage'

# Stavy, ktere se meni samy. Maintenance, retired a replaced nastavuje jen clovek.
AUTOMATIC_STATUSES = ('active', 'inactive', 'offline', 'error', 'pending')

ACTIVE_LIMIT = timedelta(days=1)
INACTIVE_LIMIT = timedelta(days=7)

# Stavy, o kterych se pisou upozorneni spravcum
PROBLEM_STATUSES = ('inactive', 'offline', 'error')

# Stanice je v chybe, kdyz je aspon polovina z poslednich snimku necitelna.
SAMPLE_SIZE = 60
MIN_SAMPLE_SIZE = 5

FITS_BLOCK_SIZE = 2880      # kratsi soubor nemuze byt platny FITS
UPLOAD_GRACE_SECONDS = 120  # kratky soubor se muze jeste nahravat
MAX_CLOCK_SKEW = timedelta(minutes=10)

RecentFiles = namedtuple('RecentFiles', 'total broken newest_valid')
StationFile = namedtuple('StationFile', 'time path is_snapshot')


def parse_file_time(name):
    """Cas pozorovani z nazvu souboru, nebo None."""
    try:
        return datetime.strptime(name[:17], '%Y%m%d%H%M%S%f').replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def find_station_dirs(root):
    """Adresare stanic v ulozisti (<root>/<observator>/<stanice>) podle jmena stanice."""
    dirs = {}
    with os.scandir(root) as observatories:
        for observatory in observatories:
            if not observatory.is_dir():
                continue
            with os.scandir(observatory.path) as stations:
                for station in stations:
                    if station.is_dir():
                        dirs.setdefault(station.name, []).append(station.path)
    return dirs


def _raise_unless_missing(error):
    if not isinstance(error, FileNotFoundError):
        raise error


def _station_files(station_dir, day):
    """Vrati vsechny soubory stanice z jednoho dne."""
    with os.scandir(station_dir) as entries:
        kinds = [e.name for e in entries if e.is_dir()]
    for kind in kinds:
        day_dir = os.path.join(station_dir, kind, f'{day:%Y}', f'{day:%m}', f'{day:%d}')
        # Chybejici den je v poradku, ale chyba uloziste se nesmi vydavat za chybejici data
        for path, _, names in os.walk(day_dir, onerror=_raise_unless_missing):
            for name in names:
                # Hodinova meta.csv maji v nazvu cas bez milisekund
                file_time = parse_file_time(name) or parse_file_time(name[:14] + '000')
                if file_time:
                    is_snapshot = name.endswith('.fits') and ('snap' in kind or 'snap' in name)
                    yield StationFile(file_time, os.path.join(path, name), is_snapshot)


def _check_newest(files):
    """Zkontroluje nejnovejsich SAMPLE_SIZE souboru, ktere uz jsou cele nahrane."""
    total = broken = 0
    newest_valid = None
    for file_time, path, _ in sorted(files, reverse=True):
        if total == SAMPLE_SIZE:
            break
        try:
            info = os.stat(path)
        except FileNotFoundError:
            continue
        if info.st_size >= FITS_BLOCK_SIZE:
            newest_valid = newest_valid or file_time
        elif time.time() - info.st_mtime < UPLOAD_GRACE_SECONDS:
            continue
        else:
            broken += 1
        total += 1
    return RecentFiles(total, broken, newest_valid)


def scan_recent_files(station_dirs, now):
    """Zkontroluje soubory stanice, ne starsi nez ACTIVE_LIMIT.

    Vrati kvalitu poslednich snimku a to, zda stanice posila vubec nejaka data.
    """
    oldest = now - ACTIVE_LIMIT
    files = [f for station_dir in station_dirs
             for day in {oldest.date(), now.date()}
             for f in _station_files(station_dir, day)
             if oldest < f.time <= now + MAX_CLOCK_SKEW]
    return _check_newest(f for f in files if f.is_snapshot), bool(files)


def find_older_valid(station_dirs, since, now):
    """Posledni platny snimek z INACTIVE_LIMIT, ktery je novejsi nez since.

    Potrebne, kdyz se data behem vypadku serveru nezaindexovala. Z kazdeho dne
    se kontroluje jen SAMPLE_SIZE nejnovejsich souboru.
    """
    oldest = max(since, now - INACTIVE_LIMIT)
    day = (now - ACTIVE_LIMIT).date()
    while day >= oldest.date():
        newest = _check_newest(
            f for station_dir in station_dirs
            for f in _station_files(station_dir, day)
            if f.is_snapshot and oldest < f.time <= now - ACTIVE_LIMIT).newest_valid
        if newest:
            return newest
        day -= timedelta(days=1)
    return None


def decide_status(status, last_active, recent, sends_data, now):
    """Novy stav stanice podle posledniho platneho snimku a poslednich souboru."""
    if status not in AUTOMATIC_STATUSES:
        return status

    is_broken = recent.total >= MIN_SAMPLE_SIZE and recent.broken * 2 >= recent.total
    is_fresh = last_active > now - ACTIVE_LIMIT

    if status == 'pending':
        # Nova stanice ceka, dokud neposle prvni platna data
        return 'active' if is_fresh and not is_broken else 'pending'
    if is_broken:
        return 'error'
    if is_fresh:
        return 'active'
    if sends_data:
        # Stanice bezi, ale za posledni den neposlala zadny platny snimek
        return 'error'
    if last_active > now - INACTIVE_LIMIT:
        return 'inactive'
    return 'offline'


def mark_active(station_id, file_time):
    """Posune last_active dopredu, nikdy zpet ani do budoucnosti."""
    now = datetime.now(timezone.utc)
    if file_time and file_time <= now + MAX_CLOCK_SKEW:
        file_time = min(file_time, now)
        Station.objects.filter(pk=station_id, last_active__lt=file_time).update(last_active=file_time)


def fix_last_active():
    """Posune last_active vsech stanic na nejnovejsi snimek v databazi a vrati zmeny.

    Hodnota muze byt starsi nez data, ktera se zaindexovala drive, nez ji indexace
    zacala udrzovat. Pravidelna uloha to nedohledava, dotaz cte celou tabulku snimku.
    """
    now = datetime.now(timezone.utc)
    newest = dict(Snapshot.objects.filter(timestamp__lte=now).order_by()
                  .values_list('station').annotate(Max('timestamp')))
    changes = {}
    for station in Station.objects.filter(pk__in=newest).order_by('pk'):
        if station.last_active < newest[station.pk]:
            mark_active(station.pk, newest[station.pk])
            changes[station.pk] = (station.last_active, newest[station.pk])
    return changes


def update_station(station, station_dirs, now):
    """Prepocita stav jedne stanice a vrati novy stav."""
    recent, sends_data = scan_recent_files(station_dirs, now)
    mark_active(station.pk, recent.newest_valid)
    station.refresh_from_db(fields=['last_active'])

    if station.last_active.year <= 2000:
        # last_active jeste nikdo nevyplnil, jednou se dohleda v databazi
        newest = Snapshot.objects.filter(station=station, timestamp__lte=now).aggregate(t=Max('timestamp'))['t']
        mark_active(station.pk, newest)
        station.refresh_from_db(fields=['last_active'])

    if station.last_active <= now - ACTIVE_LIMIT:
        mark_active(station.pk, find_older_valid(station_dirs, station.last_active, now))
        station.refresh_from_db(fields=['last_active'])

    new_status = decide_status(station.status, station.last_active, recent, sends_data, now)
    if new_status != station.status:
        # Podminka na puvodni stav chrani zmenu, kterou mezitim nekdo udelal v adminu
        changed = Station.objects.filter(pk=station.pk, status=station.status).update(status=new_status)
        if not changed:
            return station.status
    return new_status


def update_all_stations(root=None):
    now = datetime.now(timezone.utc)
    dirs = find_station_dirs(root or STORAGE_ROOT)
    if not dirs:
        raise RuntimeError('Uloziste je prazdne nebo nepripojene, stavy stanic se nemeni')

    changes = {}
    errors = {}
    for station in Station.objects.filter(status__in=AUTOMATIC_STATUSES):
        old_status = station.status
        try:
            new_status = update_station(station, dirs.get(station.identifier, []), now)
        except TimeoutError:
            raise
        except Exception as e:
            print(f'{station.identifier}: stav se nepodarilo urcit: {e}')
            errors[station.identifier] = str(e)
            continue
        if new_status != old_status:
            print(f'{station.identifier}: {old_status} -> {new_status}')
            changes[station.identifier] = f'{old_status} -> {new_status}'
    return {'changes': changes, 'errors': errors}
