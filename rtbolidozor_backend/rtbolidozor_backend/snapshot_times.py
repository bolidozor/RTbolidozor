"""Zacatek snimku podle jeho hlavicky.

DATE je systemovy cas stanice pri zapisu souboru, tedy kratce po konci zaznamu.
Zacatek se dopocita z delky snimku a z prodlevy zapisu.
"""
import time
from datetime import datetime, timedelta, timezone

from astropy.io import fits
from django.db import transaction
from django.db.models import Q

from . import station_status
from .models import CachedStats, Snapshot
from .station_status import find_station_dirs

ROW_MS = 16384 / 96     # jeden radek FFT, kdyz ho hlavicka neuvadi

# Drive se misto delky ukladala tato konstanta a jako zacatek cas zapisu
OLD_DURATION = 60000
USUAL_DURATION = 351 * ROW_MS / 1000    # [s] minutovy snimek
PROGRESS_KEY = 'snapshot_time_fix'


def snapshot_time(header, write_delay):
    """(zacatek snimku, delka v sekundach) z hlavicky FITS."""
    written = datetime.strptime(header['DATE'], '%Y-%m-%dT%H:%M:%S').replace(tzinfo=timezone.utc)
    duration = header['NAXIS2'] * header.get('CDELT2', ROW_MS) / 1000
    return written - timedelta(seconds=duration + write_delay), duration


def shown_time(snapshot):
    """(zacatek, delka) pro API. U dosud neopravenych snimku odhad, dokud se neprecte hlavicka."""
    if snapshot.duration != OLD_DURATION or snapshot.timestamp is None:
        return snapshot.timestamp, snapshot.duration
    shift = USUAL_DURATION + snapshot.station.write_delay
    return snapshot.timestamp - timedelta(seconds=shift), USUAL_DURATION


def snapshots_between(start, end):
    """Snimky, ktere zacaly mezi start a end, od nejnovejsich; opravene i dosud neopravene."""
    margin = timedelta(seconds=USUAL_DURATION + 10)     # prodleva zapisu je u kazde stanice jina
    found = Snapshot.objects.filter(
        Q(timestamp__range=(start, end)) | Q(duration=OLD_DURATION, timestamp__range=(start, end + margin)),
    ).select_related('station', 'snap_file')
    found = [(shown_time(s)[0], s) for s in found]
    return [s for when, s in sorted(found, key=lambda f: (-f[0].timestamp(), f[1].station_id)) if start <= when <= end]


def fix_old_snapshots(batch=200, pause=0.2, busy=lambda: False, wait=10, report=print):
    """Opravi vsechny snimky ulozene se starym casem, od naposledy zaindexovanych.

    Dokud busy() hlasi dulezitejsi ulohu, ceka. Kam dosla, si pamatuje v CachedStats,
    takze jde kdykoli prerusit a pristi spusteni pokracuje dal.
    """
    row, _ = CachedStats.objects.get_or_create(
        key=PROGRESS_KEY, defaults={'data': {'before': None, 'fixed': 0, 'failed': 0, 'done': False}})
    progress = row.data
    reported = time.monotonic()
    while not progress['done']:
        if busy():
            report('ceka, bezi indexace nebo kalibrace casu')
            while busy():
                time.sleep(wait)
        old = Snapshot.objects.filter(duration=OLD_DURATION, snap_file__isnull=False)
        if progress['before'] is not None:
            old = old.filter(pk__lt=progress['before'])
        snapshots = list(old.select_related('snap_file', 'station').order_by('-pk')[:batch])
        if not snapshots:
            progress['done'] = True
            row.save()
            break
        done = []
        for snapshot in snapshots:
            try:
                header = fits.getheader(str(snapshot.snap_file.file_path), 1)
                snapshot.timestamp, snapshot.duration = snapshot_time(header, snapshot.station.write_delay)
                done.append(snapshot)
            except Exception:
                pass            # soubor chybi nebo je poskozeny, API dal ukazuje odhad
        if not done and not find_station_dirs(station_status.STORAGE_ROOT):
            raise RuntimeError('Uloziste je prazdne nebo nepripojene, snimky se neopravuji')
        with transaction.atomic():
            Snapshot.objects.bulk_update(done, ['timestamp', 'duration'])
            progress['before'] = snapshots[-1].pk
            progress['fixed'] += len(done)
            progress['failed'] += len(snapshots) - len(done)
            row.save()
        if time.monotonic() - reported >= 10:
            reported = time.monotonic()
            report(f"opraveno {progress['fixed']}, bez pouzitelneho souboru {progress['failed']}, "
                   f"ted snimky z {snapshots[-1].timestamp:%Y-%m-%d}")
        time.sleep(pause)
    return progress
