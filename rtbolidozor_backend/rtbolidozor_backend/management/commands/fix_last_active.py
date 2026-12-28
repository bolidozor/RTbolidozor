"""Jednorazova oprava zastaraleho last_active podle snimku v databazi. Po spusteni jde smazat."""
from django.core.management.base import BaseCommand

from rtbolidozor_backend.station_status import fix_last_active


class Command(BaseCommand):
    help = 'Posune last_active stanic na nejnovejsi snimek v databazi. Jde pustit opakovane.'

    def handle(self, *args, **options):
        changes = fix_last_active()
        for station_id, (old, new) in changes.items():
            self.stdout.write(f'{station_id}: {old:%Y-%m-%d %H:%M} -> {new:%Y-%m-%d %H:%M}')
        self.stdout.write(f'Hotovo, opraveno stanic: {len(changes)}')
