"""Indexace: meta.csv doplnuje delku k detekcim, takze musi prijit az po jejich _met.fits."""
from django.test import SimpleTestCase

from rtbolidozor_backend.tasks import index_order


class IndexOrderTest(SimpleTestCase):
    def test_metadata_come_after_the_recordings(self):
        met = '/storage/OBS/OBS-R1/meteors/2026/12/24/05/20261224050114426_OBS-R1_met.fits'
        meta = '/storage/OBS/OBS-R1/data/2026/12/24/20261224050000_OBS-R1_meta.csv'
        snap = '/storage/OBS/OBS-R1/snapshots/2026/12/24/05/20261224050014000_OBS-R1_snap.fits'
        self.assertEqual(sorted([meta, snap, met], key=index_order), [met, snap, meta])
