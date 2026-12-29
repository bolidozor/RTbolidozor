"""Copies the numbers of stations with a measured head echo from the reports to the database, where one can filter by them."""
import os
from datetime import datetime, timezone

from .models import HeadCount, MultiStationEvent
from . import reports

BATCH = 200


def store(multibolid):
    """The number of one report that was just made."""
    stations = reports.head_stations(multibolid)
    path = os.path.join(reports.REPORTS_DIR, reports.directory(multibolid), 'report.json')
    HeadCount.objects.update_or_create(multibolid=multibolid, defaults={
        'stations': stations or 0, 'checked_at': datetime.fromtimestamp(os.stat(path).st_mtime, timezone.utc)})
    return stations


def update():
    """Reads the reports that are new or were checked since the last time. It may be stopped and started again."""
    if not os.path.isdir(reports.STORAGE_PROOF):
        raise RuntimeError(f'{reports.STORAGE_PROOF} does not exist, the storage is not mounted')
    packages = {os.path.basename(name): (name, made) for name, made in reports._packages().items() if made}
    known = {str(pk): checked for pk, checked in HeadCount.objects.values_list('pk', 'checked_at')}
    gone = [pk for pk in known if pk not in packages]
    HeadCount.objects.filter(pk__in=gone).delete()
    new = [pk for pk, (_, made) in packages.items() if known.get(pk) != made]
    read = 0
    for start in range(0, len(new), BATCH):
        rows = []
        for multibolid in MultiStationEvent.objects.filter(pk__in=new[start:start + BATCH]).only('pk', 'timestamp'):
            stations = reports.head_stations(multibolid)
            if stations is not None:
                rows.append(HeadCount(multibolid=multibolid, stations=stations, checked_at=packages[str(multibolid.pk)][1]))
        HeadCount.objects.bulk_create(rows, update_conflicts=True, unique_fields=['multibolid'],
                                      update_fields=['stations', 'checked_at'])
        read += len(rows)
    return {'read': read, 'removed': len(gone)}
