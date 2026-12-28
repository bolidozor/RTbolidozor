"""Zacatek snimku podle jeho hlavicky.

DATE je systemovy cas stanice pri zapisu souboru, tedy kratce po konci zaznamu.
Zacatek se dopocita z delky snimku a z prodlevy zapisu.
"""
import time
from datetime import datetime, timedelta, timezone

from astropy.io import fits

from .models import Snapshot

ROW_MS = 16384 / 96     # jeden radek FFT, kdyz ho hlavicka neuvadi

# Drive se misto delky ukladala tato konstanta a jako zacatek cas zapisu
OLD_DURATION = 60000


def snapshot_time(header, write_delay):
    """(zacatek snimku, delka v sekundach) z hlavicky FITS."""
    written = datetime.strptime(header['DATE'], '%Y-%m-%dT%H:%M:%S').replace(tzinfo=timezone.utc)
    duration = header['NAXIS2'] * header.get('CDELT2', ROW_MS) / 1000
    return written - timedelta(seconds=duration + write_delay), duration


def fix_old_snapshots(batch=500, pause=0.0):
    """Opravi snimky ulozene se starym casem, od nejnovejsich. Lze kdykoli prerusit a pustit znovu."""
    last, fixed, failed = None, 0, 0
    while True:
        old = Snapshot.objects.filter(duration=OLD_DURATION, snap_file__isnull=False)
        if last is not None:
            old = old.filter(pk__lt=last)
        snapshots = list(old.select_related('snap_file', 'station').order_by('-pk')[:batch])
        if not snapshots:
            return {'fixed': fixed, 'failed': failed}
        last = snapshots[-1].pk
        done = []
        for snapshot in snapshots:
            try:
                header = fits.getheader(str(snapshot.snap_file.file_path), 1)
                snapshot.timestamp, snapshot.duration = snapshot_time(header, snapshot.station.write_delay)
                done.append(snapshot)
            except Exception:
                failed += 1     # soubor chybi nebo je poskozeny, cas zustava puvodni
        Snapshot.objects.bulk_update(done, ['timestamp', 'duration'])
        fixed += len(done)
        print(f'opraveno {fixed}, bez pouzitelneho souboru {failed}', flush=True)
        time.sleep(pause)
