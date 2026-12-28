"""
Doplní chybějící duration, peak_frequency a magnitude do Event záznamů z meta.csv souborů.
Zpracovává po měsících a stanicích, aby se nezdržovalo načítáním všeho najednou.

met.fits:  /storage/{obs}/{station}/meteors/{Y}/{M}/{D}/{H}/{filename}
meta.csv:  /storage/{obs}/{station}/data/{Y}/{M}/{D}/{YYYYMMDDHH}0000_{station}_meta.csv (téže nebo další hodiny)

Použití:
  python backfill_duration.py                          # všechny záznamy s chybějícím polem
  python backfill_duration.py 2026-01-01 2026-06-01   # pouze dané rozmezí
"""
import argparse
import os
import sys
from datetime import datetime, timezone

sys.path.append('/app')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'rtbolidozor_backend.settings')

import django
django.setup()

from rtbolidozor_backend.tasks import backfill_params


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Backfill chybejicich parametru eventu z meta.csv')
    parser.add_argument('date_from', nargs='?', help='Datum od (YYYY-MM-DD)')
    parser.add_argument('date_to',   nargs='?', help='Datum do (YYYY-MM-DD)')
    args = parser.parse_args()

    date_from = datetime.strptime(args.date_from, '%Y-%m-%d').replace(tzinfo=timezone.utc) if args.date_from else None
    date_to   = datetime.strptime(args.date_to,   '%Y-%m-%d').replace(tzinfo=timezone.utc) if args.date_to   else None

    backfill_params(date_from=date_from, date_to=date_to)
