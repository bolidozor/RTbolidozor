"""
Doplní chybějící duration, peak_frequency a magnitude do Event záznamů z meta.csv souborů.
Zpracovává po měsících a stanicích, aby se nezdržovalo načítáním všeho najednou.

met.fits:  /storage/{obs}/{station}/meteors/{Y}/{M}/{D}/{H}/{filename}
meta.csv:  /storage/{obs}/{station}/data/{Y}/{M}/{D}/{YYYYMMDDH}0000_{station}_meta.csv

Použití:
  python backfill_duration.py                          # všechny záznamy s chybějícím polem
  python backfill_duration.py 2026-01-01 2026-06-01   # pouze dané rozmezí
"""
import os, sys
import argparse
import pandas as pd
from collections import defaultdict
from datetime import datetime, timezone

sys.path.append('/app')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'rtbolidozor_backend.settings')

import django
django.setup()

from django.db.models import Q
from rtbolidozor_backend.models import Event


def met_path_to_meta_csv(path):
    parts = path.split('/')
    try:
        met_idx = parts.index('meteors')
    except ValueError:
        return None
    base    = '/'.join(parts[:met_idx])
    year    = parts[met_idx + 1]
    month   = parts[met_idx + 2]
    day     = parts[met_idx + 3]
    hour    = parts[met_idx + 4]
    fname   = parts[-1]
    station = fname.split('_')[1] if '_' in fname else ''
    meta_name = f"{year}{month}{day}{hour}0000_{station}_meta.csv"
    return f"{base}/data/{year}/{month}/{day}/{meta_name}"


def process_chunk(events_qs):
    """Zpracuje sadu eventů — seskupí dle meta.csv, doplní duration, peak_frequency, magnitude."""
    meta_map = defaultdict(list)
    for event in events_qs.iterator(chunk_size=2000):
        path = str(event.met_file.file_path)
        meta_path = met_path_to_meta_csv(path)
        if meta_path:
            meta_map[meta_path].append((event, path.split('/')[-1]))

    updated = skipped_nofile = skipped_notfound = 0

    for meta_path, ev_list in meta_map.items():
        if not os.path.exists(meta_path):
            skipped_nofile += len(ev_list)
            continue
        try:
            df = pd.read_csv(meta_path, sep=';', comment='#', header=0,
                             names=['filename', 'noise', 'peak_f', 'mag', 'duration'])
            df_met = df[df['filename'].str.contains('_met.fits', na=False)]
            row_map = {row['filename']: row for _, row in df_met.iterrows()}
        except Exception as e:
            print(f"    Chyba cteni {meta_path}: {e}")
            continue

        bulk = []
        for event, met_name in ev_list:
            if met_name not in row_map:
                skipped_notfound += 1
                continue
            row = row_map[met_name]
            changed = False
            if event.duration is None and pd.notna(row.get('duration')):
                event.duration = float(row['duration'])
                changed = True
            if event.peak_frequency is None and pd.notna(row.get('peak_f')):
                event.peak_frequency = float(row['peak_f'])
                changed = True
            if event.magnitude is None and pd.notna(row.get('mag')):
                event.magnitude = float(row['mag'])
                changed = True
            if changed:
                bulk.append(event)

        if bulk:
            Event.objects.bulk_update(bulk, ['duration', 'peak_frequency', 'magnitude'], batch_size=500)
            updated += len(bulk)

    return updated, skipped_nofile, skipped_notfound


def backfill(date_from=None, date_to=None):
    base_qs = (
        Event.objects
        .filter(met_file__isnull=False)
        .filter(Q(duration__isnull=True) | Q(peak_frequency__isnull=True) | Q(magnitude__isnull=True))
        .select_related('met_file')
    )
    if date_from:
        base_qs = base_qs.filter(obs_start_time__gte=date_from)
    if date_to:
        base_qs = base_qs.filter(obs_start_time__lte=date_to)

    total_missing = base_qs.count()
    print(f"Celkem eventu s chybejicimi parametry: {total_missing}")

    combos = (
        base_qs
        .values('station_id', 'obs_start_time__year', 'obs_start_time__month')
        .distinct()
        .order_by('obs_start_time__year', 'obs_start_time__month', 'station_id')
    )
    combo_list = list(combos)
    print(f"Kombinaci (stanice x mesic): {len(combo_list)}\n")

    total_updated = total_nofile = total_notfound = 0

    for i, combo in enumerate(combo_list):
        station = combo['station_id']
        year    = combo['obs_start_time__year']
        month   = combo['obs_start_time__month']

        chunk_qs = base_qs.filter(
            station_id=station,
            obs_start_time__year=year,
            obs_start_time__month=month,
        )
        count = chunk_qs.count()
        print(f"[{i+1}/{len(combo_list)}] {station} {year}/{month:02d} — {count} eventu", end=' ', flush=True)

        updated, nofile, notfound = process_chunk(chunk_qs)
        total_updated  += updated
        total_nofile   += nofile
        total_notfound += notfound
        print(f"-> doplneno: {updated}, bez CSV: {nofile}, nenalezeno v CSV: {notfound}")

    print(f"\n=== HOTOVO ===")
    print(f"  Doplneno celkem:        {total_updated}")
    print(f"  Meta.csv nenalezeno:    {total_nofile}")
    print(f"  Radek v CSV nenalezen:  {total_notfound}")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Backfill chybejicich parametru eventu z meta.csv')
    parser.add_argument('date_from', nargs='?', help='Datum od (YYYY-MM-DD)')
    parser.add_argument('date_to',   nargs='?', help='Datum do (YYYY-MM-DD)')
    args = parser.parse_args()

    date_from = datetime.strptime(args.date_from, '%Y-%m-%d').replace(tzinfo=timezone.utc) if args.date_from else None
    date_to   = datetime.strptime(args.date_to,   '%Y-%m-%d').replace(tzinfo=timezone.utc) if args.date_to   else None

    backfill(date_from=date_from, date_to=date_to)
