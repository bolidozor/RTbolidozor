"""Indexace: meta.csv doplnuje delku k detekcim, takze musi prijit az po jejich _met.fits."""
import os
import tempfile
from datetime import datetime, timezone

from django.test import SimpleTestCase, TestCase

from rtbolidozor_backend.models import Event, File, Observatory, Station
from rtbolidozor_backend.tasks import backfill_params, index_order


class IndexOrderTest(SimpleTestCase):
    def test_metadata_come_after_the_recordings(self):
        met = '/storage/OBS/OBS-R1/meteors/2026/12/24/05/20261224050114426_OBS-R1_met.fits'
        meta = '/storage/OBS/OBS-R1/data/2026/12/24/20261224050000_OBS-R1_meta.csv'
        snap = '/storage/OBS/OBS-R1/snapshots/2026/12/24/05/20261224050014000_OBS-R1_snap.fits'
        self.assertEqual(sorted([meta, snap, met], key=index_order), [met, snap, meta])


class BackfillTest(TestCase):
    def test_row_may_be_in_the_file_of_the_next_hour(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        observatory = Observatory.objects.create(identifier='OBS', name='OBS', location='', latitude=0, longitude=0)
        station = Station.objects.create(identifier='OBS-R1', name='OBS-R1', observatory=observatory)
        root = f'{folder.name}/OBS/OBS-R1'
        events = {}
        for when in ('20260610011000', '20260610014000', '20260610015000', '20260630234500'):
            name = f'{when}000_OBS-R1_met.fits'
            path = f'{root}/meteors/{when[:4]}/{when[4:6]}/{when[6:8]}/{when[8:10]}/{name}'
            events[when] = name, Event.objects.create(
                station=station, met_file=File.objects.create(name=name, file_path=path, hash=''),
                obs_start_time=datetime.strptime(when, '%Y%m%d%H%M%S').replace(tzinfo=timezone.utc))
        for hour, rows in (('2026061001', {'20260610011000': 1.5}), ('2026061002', {'20260610014000': 2.5}),
                           ('2026070100', {'20260630234500': 3.5})):
            path = f'{root}/data/{hour[:4]}/{hour[4:6]}/{hour[6:8]}'
            os.makedirs(path, exist_ok=True)
            with open(f'{path}/{hour}0000_OBS-R1_meta.csv', 'w') as f:
                f.write('# file name; noise; peak f.; mag.; duration\n' if hour != '2026061002' else 'file name;noise;x;y;z\n')
                f.writelines(f'{events[when][0]};1;26500;10;{duration}\n' for when, duration in rows.items())
        self.assertEqual(backfill_params(), 'backfill_params: updated=3, nofile=0, notfound=1')
        durations = [Event.objects.get(pk=event.pk).duration for _, event in events.values()]
        self.assertEqual(durations, [1.5, 2.5, None, 3.5])
        noises = [Event.objects.get(pk=event.pk).noise for _, event in events.values()]
        self.assertEqual(noises, [1.0, 1.0, None, 1.0])
