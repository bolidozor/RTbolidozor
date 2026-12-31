
from django_q.tasks import async_task
import time
import json
import signal
import subprocess
import sys
from functools import lru_cache
from datetime import date, datetime, timedelta, timezone
from collections import defaultdict
from contextlib import contextmanager
import glob2
import re
import os
import hashlib
import pandas as pd

import redis as redis_lib
from django.db.models import Prefetch, Q
from . import index_history as history
from . import gmn, head_counts, multibolids, reports
from .annual_profile import annual_profile
from .notifications import check_alerts
from .models import Snapshot, File, Event, Station, MultiStationEvent
from .snapshot_times import snapshot_time
from .station_status import mark_active, update_all_stations
from .time_calibration import calibrate_hour, check_day, estimate_new_events
from .worker_state import process_key
from astropy.io import fits

_redis = redis_lib.Redis(host='redis', port=6379, db=0)


REPORT_WAIT = 300           # [s] nez jiny proces dodela tentyz balicek


@contextmanager
def task_lock(lock_name, timeout=3600):
    """Získá Redis SET NX zámek sdílený napříč workery. Pokud je task již spuštěn, vrátí False."""
    key = f'task_lock_{lock_name}'
    owner = process_key()       # podle nej `manage.py worker` pozna zamek po procesu, ktery uz nebezi
    acquired = _redis.set(key, owner, nx=True, ex=timeout)
    try:
        yield bool(acquired)
    finally:
        # Po vyprseni uz muze patrit jinemu procesu
        if acquired and _redis.get(key) == owner.encode():
            _redis.delete(key)


@contextmanager
def task_timeout(seconds, name='task'):
    """SIGALRM timeout — vyvolá TimeoutError pokud task neprojde za daný čas."""
    def _handler(signum, frame):
        raise TimeoutError(f"{name} timed out after {seconds}s")
    old = signal.signal(signal.SIGALRM, _handler)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)

def md5Checksum(filePath):
    with open(filePath, 'rb') as fh:
        m = hashlib.md5()
        while True:
           data = fh.read(8192)
           if not data:
               break
           m.update(data)
        return m.hexdigest()
    
def save_indexed(row, *fields):
    """Ulozi radek; u existujiciho jen pole ze souboru, at se neprepisou metadata a kalibrovany cas."""
    row.save(update_fields=None if row._state.adding else fields)


def daterange(start_date, end_date):
    """Generátor pro iteraci přes kalendářní dny, včetně obou krajních."""
    for n in range((end_date.date() - start_date.date()).days + 1):
        yield end_date - timedelta(n)
    

def index_order(path):
    """meta.csv az po FITS souborech, na ktere odkazuje; podle cesty by data/ slo pred meteors/."""
    return path.endswith('.csv'), path


def generate_date_regex(year, month, day_start, day_end):
    """Vytvoří regex na základě roku, měsíce a rozsahu dnů."""
    day_range = f"[{day_start:02}-{day_end:02}]"
    return f"/{year}/{month:02}/{day_range}/"

        
def file_index(duration=None, date_from=None, date_to=None, check_met=True, check_snap=True, check_meta=True):
    with task_lock('file_index', timeout=1800) as acquired:
        if not acquired:
            print("file_index: jiz bezi, preskakuji")
            return "skipped: already running"
        with task_timeout(900, 'file_index'):
            return _file_index(duration, date_from, date_to, check_met, check_snap, check_meta)


def _file_index(duration=None, date_from=None, date_to=None, check_met=True, check_snap=True, check_meta=True):
    start = datetime.now()

    if duration:
        time_end = datetime.now(timezone.utc)
        time_start = time_end - timedelta(hours=duration)
    elif date_from and date_to:
        time_start = date_from
        time_end = date_to
    else:
        raise ValueError("Either duration or date_from and date_to must be specified")


    for station_dir in glob2.glob('/storage/*/*'):
        print("Station dir: ", station_dir)
        station_name = station_dir.split('/')[-1]
        print("Station name: ", station_name)
        ostat = Station.objects.filter(identifier=station_name).first()
        if ostat: # and ostat.status == 'active':

            for date in daterange(time_start, time_end):
                search_path = f'{station_dir}/*/{date.year}/{date.month:02}/{date.day:02}/**'
                print("Searching in: ", search_path)

                new_ofiles = []
                new_osnaps = []
                newest_snapshot = None
                for file in sorted(glob2.iglob(search_path), key=index_order):
                    try:
                        print(file)
                        name = file.split('/')[-1]
                        if 'snap' in file and '.fits' in name and check_snap:
                            if True:

                                #print("Name: ", name)
                                datetime_obj = datetime.strptime(name[0:17], "%Y%m%d%H%M%S%f").replace(tzinfo=timezone.utc)
                                #datetime_obj = datetime_obj.replace(tzinfo=timezone.utc)

                                ofile = File.objects.filter(name=name).first()
                                if not ofile:
                                    #print("New file: ", file)
                                    ofile = File(file_path=file, name=name, hash=md5Checksum(file))
                                    ofile.save()
                                
                                try:
                                    osnap = ofile.snapshots
                                except Exception as e:
                                    osnap = Snapshot(snap_file=ofile, station_id=ostat.identifier, timestamp=datetime_obj)
                                    ofile.snapshots = osnap
                                
                                osnap.timestamp, osnap.duration = snapshot_time(fits.getheader(file, 1), ostat, name)
                                save_indexed(osnap, 'timestamp', 'duration')
                                # Cas z nazvu souboru, stejne jako v station_status; DATE v hlavicce muze byt chybny
                                if newest_snapshot is None or datetime_obj > newest_snapshot:
                                    newest_snapshot = datetime_obj

                                ofile.indexed = True
                                ofile.save()

                        if '_met.fits' in file and check_met:

                            datetime_obj = datetime.strptime(name[0:17], "%Y%m%d%H%M%S%f").replace(tzinfo=timezone.utc)

                            ofile = File.objects.filter(name=name).first()
                            rfile = File.objects.filter(name=name.replace('met.', 'raws.')).first()

                            print("Ofile", ofile)
                            if not ofile or not rfile:
                                print("New file: ", file)
                                ofile = File(file_path=file, name=name, hash=md5Checksum(file))
                                rfile = File(file_path=file.replace('met.', 'raws.'), name=name.replace('met.', 'raws.'), online=False)
                                ofile.save()
                                rfile.save()

                            try:
                                oevent = ofile.event_met
                            except Exception:
                                oevent = Event(met_file=ofile, raw_file=rfile, station_id=ostat.identifier, obs_start_time=datetime_obj)
                                ofile.event_met = oevent

                            fits_header = fits.getheader(file, 1)
                            d = fits_header['DATE']
                            oevent.obs_start_time = datetime.strptime(d, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
                            for fits_key, attr in [('DURATION', 'duration'), ('PEAKFREQ', 'peak_frequency'), ('MAG', 'magnitude')]:
                                try:
                                    val = fits_header[fits_key]
                                    if val is not None and getattr(oevent, attr) is None:
                                        setattr(oevent, attr, float(val))
                                except KeyError:
                                    pass
                            save_indexed(oevent, 'obs_start_time', 'duration', 'peak_frequency', 'magnitude')

                            ofile.indexed = True
                            ofile.save()

                        if 'meta.csv' in file and check_meta:
                            print("Meta file: ", file)

                            file_hash = md5Checksum(file)
                            # Puvodni hash je potreba nacist drive, nez ho update_or_create prepise
                            old_hash = File.objects.filter(name=name).values_list('hash', flat=True).first()
                            File.objects.update_or_create(name=name, defaults={'file_path': file, 'hash': file_hash, 'indexed': True, 'server': 'space'})
                            needs_to_parse = old_hash != file_hash

                            if needs_to_parse:
                                print("Parsing meta file: ", file)
                                df = pd.read_csv(file, sep=';', comment='#', header=None,
                                                 names=['filename', 'noise', 'peak_f', 'mag', 'duration'])
                                for _, row in df[df['filename'].str.contains('_met.fits', na=False)].iterrows():
                                    obj = File.objects.filter(name=row['filename']).first()
                                    if obj:
                                        try:
                                            try:
                                                oevent = obj.event_met
                                            except Exception:
                                                station_id = row['filename'].split('_')[1] if '_' in row['filename'] else ostat.identifier
                                                oevent = Event(met_file=obj, station_id=station_id, obs_start_time=datetime.now(timezone.utc))
                                                obj.event_met = oevent
                                                obj.save()
                                            oevent.peak_frequency = float(row['peak_f']) if pd.notna(row['peak_f']) else oevent.peak_frequency
                                            oevent.magnitude = float(row['mag']) if pd.notna(row['mag']) else oevent.magnitude
                                            oevent.duration = float(row['duration']) if pd.notna(row['duration']) else oevent.duration
                                            save_indexed(oevent, 'obs_start_time', 'duration', 'peak_frequency', 'magnitude')
                                        except Exception as e:
                                            print("Error metadata-met: ", e)

                                        




                    except Exception as e:
                        print("Error: ", e)
                        pass

                mark_active(ostat.identifier, newest_snapshot)

            try:
                estimate_new_events(ostat, [station_dir])
            except TimeoutError:
                raise
            except Exception as e:
                print("Error quick time estimate: ", e)

    print("Task1 done: ", datetime.now() - start)

    backfill_from = datetime.now(timezone.utc) - timedelta(hours=12)
    backfill_params(date_from=backfill_from)

    return "Task1 done, duration {}".format(datetime.now() - start)


def updateStationStatus():
    with task_lock('updateStationStatus', timeout=600) as acquired:
        if not acquired:
            print("updateStationStatus: jiz bezi, preskakuji")
            return "skipped: already running"
        with task_timeout(300, 'updateStationStatus'):
            result = update_all_stations()
        # Az po casovem limitu, aby neprerusil zapis stavu a zarazeni e-mailu
        result['alerts'] = check_alerts()
        return result


def calibrate_time():
    """Kazdou hodinu: kalibrace casu predchozi hodiny podle GPS znacek."""
    with task_lock('calibrate_time', timeout=2400) as acquired:
        if not acquired:
            print("calibrate_time: jiz bezi, preskakuji")
            return "skipped: already running"
        with task_timeout(2100, 'calibrate_time'):
            now = datetime.now(timezone.utc)
            result = calibrate_hour(now=now)
            result['multibolids'] = multibolids.recompute(now - timedelta(hours=5), now)
            for day in result['late_days']:
                multibolids.recompute(day, day + timedelta(days=1))
            return result


def check_time_calibration(day=None, lock='calibrate_time'):
    """Kazdou noc: vypocet celeho vcerejsiho dne znovu a oprava rozdilu."""
    for _ in range(8):
        with task_lock(lock, timeout=3600) as acquired:
            if acquired:
                with task_timeout(3000, 'check_time_calibration'):
                    day = day or datetime.now(timezone.utc) - timedelta(days=1)
                    day = day.replace(hour=0, minute=0, second=0, microsecond=0)
                    result = check_day(day)
                    result['multibolids'] = multibolids.recompute(day, day + timedelta(days=1))
                    result['multibolids_by_chance'] = multibolids.store_chance_matches(day)
                    return result
        time.sleep(60)      # hodinova kalibrace pracuje se stejnymi zaznamy
    return f"skipped: {lock} is running"


def match_gmn(since=None, nights=None):
    """Kazdych 6 hodin: sparuje posledni noci (a zmenene starsi) s drahami z GMN.

    Rucne jde se since='2026-10-21' sparovat znovu vsechny noci od tohoto data,
    s nights=10 jen deset noci od nej.
    """
    with task_lock('match_gmn', timeout=3600) as acquired:
        if not acquired:
            return "skipped: already running"
        with task_timeout(3300, 'match_gmn'):
            return gmn.match_recent(since=since and date.fromisoformat(since), count=nights, lock=night_lock)


def night_lock(night):
    return task_lock(f'match_gmn_{night}', timeout=3600)


def match_gmn_night(night):
    """Jedna noc od poledne; ruzne noci se mohou parovat soucasne, i kdyz zrovna bezi match_gmn."""
    with task_timeout(3300, 'match_gmn_night'):
        return gmn.match_recent(since=night, count=1, lock=night_lock, listing_age=12 * 3600)


def make_reports(budget=None, processes=None):
    """Kazdou pulhodinu: balicky pro reporty multibolidu, s nizkou prioritou.

    Maji vlastni proces a ten jeste nekolik dalsich: v kontejneru si proces prioritu snizi, ale zpatky uz ji zvysit nesmi,
    a worker po teto uloze dela i jine.
    """
    with task_lock('make_reports', timeout=2400) as acquired:
        if not acquired:
            return "skipped: already running"
        manage = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'manage.py')
        options = [f'--{name}={value}' for name, value in (('budget', budget), ('processes', processes)) if value]
        done = subprocess.run([sys.executable, manage, 'make_reports', *options], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, timeout=2100)
        print(done.stdout, flush=True)
        if done.returncode:
            raise RuntimeError(f'make_reports: {done.stdout[-2000:]}')
        return json.loads(done.stdout.strip().splitlines()[-1])


def _into_the_past(work, budget, resume, *options):
    """Starsi dny, od nejnovejsiho do minulosti, ve vlastnim procesu s nizkou prioritou."""
    if resume:
        work.set_paused(None)
    with task_lock(work.key, timeout=5400) as acquired:
        if not acquired:
            return "skipped: already running"
        manage = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'manage.py')
        if budget:
            options += (f'--budget={budget}',)
        done = subprocess.run([sys.executable, manage, 'index_history', *options],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=3400)
        print(done.stdout, flush=True)
        if done.returncode:
            raise RuntimeError(f'{work.key}: {done.stdout[-2000:]}')
        return json.loads(done.stdout.strip().splitlines()[-1])


def index_history(budget=None, resume=False):
    """Kazdou pulhodinu: indexace starsich dnu, den po dni do minulosti."""
    return _into_the_past(history.INDEX, budget, resume)


def match_history(budget=None, resume=False):
    """Kazdou pulhodinu: casy, multibolidy a parovani s GMN u dnu, ktere uz index_history zaindexovala."""
    return _into_the_past(history.MATCH, budget, resume, '--match')


def pause_history():
    """Zastavi starsi data po rozdelanem dni, dokud je nekdo znovu nespusti."""
    history.INDEX.set_paused('paused by hand')
    return 'paused'


def pause_matching():
    history.MATCH.set_paused('paused by hand')
    return 'paused'


def check_indexing():
    """Kazdou pulhodinu: dostavaji se nove soubory do databaze? Kdyz ne, skonci chybou, aby byla videt."""
    result = history.check()
    if result['problem']:
        raise RuntimeError(result['problem'])
    silent = [pk for pk, station in result['stations'].items() if station['silent']]
    return {'indexed': sum(s['due'] for s in result['stations'].values()), 'silent': silent}


def remake_report(multibolid):
    """Znovu zpracuje jeden multibolid, i kdyz ma hotovy balicek. Pousti se tlacitkem na jeho strance.

    Hromadny make_reports jede v jednom workeru, takze tahle uloha na nej neceka.
    """
    if not os.path.isdir(reports.STORAGE_PROOF):
        raise RuntimeError('The storage is not mounted')
    row = MultiStationEvent.objects.filter(pk=multibolid, status='precise').first()
    if not row:
        raise RuntimeError('The event was cancelled, or its times are not verified yet')
    began = time.monotonic()
    while reports.make(row, force=True) is None:    # prave ho dela make_reports
        if time.monotonic() - began > REPORT_WAIT:
            raise RuntimeError('Another process has been working on this event for too long')
        time.sleep(1)
    heads = head_counts.store(row)
    print(f'Head echo measured at {heads} stations, {time.monotonic() - began:.1f} s', flush=True)
    return {'stations_with_head_echo': heads}


def run_meteor_clusterer():
    """Predbezne multibolidy z udalosti, na ktere jeste neprisla hodinova kalibrace."""
    with task_lock('run_meteor_clusterer', timeout=600) as acquired:
        if not acquired:
            print("run_meteor_clusterer: jiz bezi, preskakuji")
            return "skipped: already running"
        with task_timeout(300, 'run_meteor_clusterer'):
            return multibolids.recompute_estimated()


def _meta_csv_paths(path):
    """Kde muze byt radek nahravky: meta.csv jeji hodiny a te dalsi.

    Nektere stanice zacinaji novy soubor uprostred hodiny, napr. DDMTREBIC-R4 v cervnu 2026 v :31.
    """
    parts = path.split('/')
    try:
        met_idx = parts.index('meteors')
        hour = datetime.strptime(''.join(parts[met_idx + 1:met_idx + 5]), '%Y%m%d%H')
    except ValueError:
        return []
    station = parts[-1].split('_')[1] if '_' in parts[-1] else ''
    base = '/'.join(parts[:met_idx])
    return [f'{base}/data/{h:%Y/%m/%d/%Y%m%d%H}0000_{station}_meta.csv' for h in (hour, hour + timedelta(hours=1))]


@lru_cache(maxsize=4)
def _read_meta_csv(path):
    """{jmeno _met.fits: radek}, nebo None, kdyz soubor chybi nebo nejde precist."""
    if not os.path.exists(path):
        return None
    try:
        df = pd.read_csv(path, sep=';', comment='#', header=None, names=['filename', 'noise', 'peak_f', 'mag', 'duration'])
        return {row['filename']: row for row in df[df['filename'].str.contains('_met.fits', na=False)].to_dict('records')}
    except Exception as e:
        print(f"\n  Chyba cteni {path}: {e}")
        return None


def backfill_params(date_from=None, date_to=None):
    """Doplní chybějící duration, peak_frequency a magnitude z meta.csv souborů."""
    base_qs = (
        Event.objects
        .filter(met_file__isnull=False)
        .filter(Q(duration__isnull=True) | Q(peak_frequency__isnull=True) | Q(magnitude__isnull=True))
        .select_related('met_file')
        .defer('metadata')
    )
    if date_from:
        base_qs = base_qs.filter(obs_start_time__gte=date_from)
    if date_to:
        base_qs = base_qs.filter(obs_start_time__lte=date_to)

    total_missing = base_qs.count()
    print(f"Eventu s chybejicimi parametry: {total_missing}")

    combos = (
        base_qs
        .values('station_id', 'obs_start_time__year', 'obs_start_time__month')
        .distinct()
        .order_by('obs_start_time__year', 'obs_start_time__month', 'station_id')
    )
    combo_list = list(combos)
    print(f"Kombinaci (stanice x mesic): {len(combo_list)}")

    total_updated = total_nofile = total_notfound = 0
    _read_meta_csv.cache_clear()        # soubory mezitim mohly prirust

    for i, combo in enumerate(combo_list):
        station = combo['station_id']
        year    = combo['obs_start_time__year']
        month   = combo['obs_start_time__month']

        chunk_qs = base_qs.filter(
            station_id=station,
            obs_start_time__year=year,
            obs_start_time__month=month,
        )
        print(f"[{i+1}/{len(combo_list)}] {station} {year}/{month:02d} — {chunk_qs.count()} eventu", end=' ', flush=True)

        meta_map = defaultdict(list)
        for event in chunk_qs.iterator(chunk_size=2000):
            path = str(event.met_file.file_path)
            meta_paths = _meta_csv_paths(path)
            if meta_paths:
                meta_map[tuple(meta_paths)].append((event, path.split('/')[-1]))

        updated = skipped_nofile = skipped_notfound = 0

        for meta_paths, ev_list in sorted(meta_map.items(), key=lambda item: item[0]):
            tables = [t for t in map(_read_meta_csv, meta_paths) if t is not None]
            if not tables:
                skipped_nofile += len(ev_list)
                continue

            bulk = []
            for event, met_name in ev_list:
                row = next((t[met_name] for t in tables if met_name in t), None)
                if row is None:
                    skipped_notfound += 1
                    continue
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

        total_updated  += updated
        total_nofile   += skipped_nofile
        total_notfound += skipped_notfound
        print(f"→ doplneno: {updated}, bez CSV: {skipped_nofile}, nenalezeno v CSV: {skipped_notfound}")

    print(f"Backfill params hotovo: doplneno={total_updated}, bez CSV={total_nofile}, nenalezeno={total_notfound}")
    return f"backfill_params: updated={total_updated}, nofile={total_nofile}, notfound={total_notfound}"


def weekly_reindex_and_backfill():
    """Jednou tydne: poslednich 30 dni znovu zaindexuje a doplni chybejici parametry, kazdy den jako vlastni uloha.

    Ulohu delsi nez Q_CLUSTER['retry'] by django-q spustil podruhe.
    """
    from . import jobs
    if jobs.is_active('index_days'):
        return "skipped: index_days is already running"
    today = datetime.now(timezone.utc).date()
    first, last = today - timedelta(days=30), today - timedelta(days=1)
    jobs.enqueue('index_days', 'schedule', day=f'{first}', last=f'{last}', by='schedule')
    return f"index_days {first} - {last} in the queue"


def generate_statistics():
    """Pre-generate statistics and cache them in CachedStats model."""
    with task_lock('generate_statistics', timeout=1800) as acquired:
        if not acquired:
            print("generate_statistics: jiz bezi, preskakuji")
            return "skipped: already running"
        with task_timeout(1800, 'generate_statistics'):
            return _generate_statistics()


def _generate_statistics():
    from django.db.models import Count, Avg, Min, Max
    from django.db.models.functions import TruncDay, TruncWeek, TruncMonth, ExtractHour
    from .models import CachedStats

    now = datetime.now(timezone.utc)
    year_ago       = now - timedelta(days=365)
    month_ago      = now - timedelta(days=30)
    five_years_ago = now - timedelta(days=365 * 5)

    # ── Helpers ────────────────────────────────────────────────────────────────
    def _daily_series(qs, date_field='day'):
        result = {}
        for row in qs:
            key = row[date_field].strftime('%Y-%m-%d')
            sid = row.get('station__identifier', '__total__')
            result.setdefault(key, {})[sid] = row['count']
        return result

    def _monthly_series(qs, date_field='month'):
        result = {}
        for row in qs:
            key = row[date_field].strftime('%Y-%m')
            sid = row.get('station__identifier', '__total__')
            result.setdefault(key, {})[sid] = row['count']
        return result

    # ── Daily (last 365 days) ──────────────────────────────────────────────────
    daily_qs = (Event.objects
        .filter(obs_start_time__gte=year_ago)
        .annotate(day=TruncDay('obs_start_time'))
        .values('day', 'station__identifier')
        .annotate(count=Count('id'))
        .order_by('day'))
    daily_map = _daily_series(daily_qs)

    all_days = [(year_ago + timedelta(days=i)).strftime('%Y-%m-%d') for i in range(366)]
    stations_daily = sorted({sid for d in daily_map.values() for sid in d})
    daily_total = [sum(daily_map.get(d, {}).values()) for d in all_days]
    daily_by_station = {s: [daily_map.get(d, {}).get(s, 0) for d in all_days] for s in stations_daily}

    # ── Weekly (last 5 years) ──────────────────────────────────────────────────
    weekly_qs = (Event.objects
        .filter(obs_start_time__gte=five_years_ago)
        .annotate(week=TruncWeek('obs_start_time'))
        .values('week', 'station__identifier')
        .annotate(count=Count('id'))
        .order_by('week'))

    weekly_map = {}
    for row in weekly_qs:
        key = row['week'].strftime('%Y-%m-%d')
        weekly_map.setdefault(key, {})[row['station__identifier']] = row['count']

    all_weeks = []
    cur_week = five_years_ago - timedelta(days=five_years_ago.weekday())
    while cur_week <= now:
        all_weeks.append(cur_week.strftime('%Y-%m-%d'))
        cur_week += timedelta(weeks=1)

    stations_weekly = sorted({sid for w in weekly_map.values() for sid in w})
    weekly_total = [sum(weekly_map.get(w, {}).values()) for w in all_weeks]
    weekly_by_station = {s: [weekly_map.get(w, {}).get(s, 0) for w in all_weeks] for s in stations_weekly}

    # ── Monthly all-time ───────────────────────────────────────────────────────
    monthly_all_qs = (Event.objects
        .annotate(month=TruncMonth('obs_start_time'))
        .values('month', 'station__identifier')
        .annotate(count=Count('id'))
        .order_by('month'))
    monthly_map = _monthly_series(monthly_all_qs)

    first_month = Event.objects.aggregate(mn=Min('obs_start_time'))['mn']
    all_months = []
    if first_month:
        cur = first_month.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        while cur <= now:
            all_months.append(cur.strftime('%Y-%m'))
            cur = cur.replace(year=cur.year + 1, month=1) if cur.month == 12 else cur.replace(month=cur.month + 1)

    stations_monthly = sorted({sid for d in monthly_map.values() for sid in d})
    monthly_total = [sum(monthly_map.get(m, {}).values()) for m in all_months]
    monthly_by_station = {s: [monthly_map.get(m, {}).get(s, 0) for m in all_months] for s in stations_monthly}

    # ── Annual profile: activity relative to the usual level of each station ──
    # Today is not over yet, so it is left out.
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    detections = {
        (row['station'], row['day'].date()): row['count']
        for row in Event.objects
            .filter(obs_start_time__lt=today)
            .annotate(day=TruncDay('obs_start_time'))
            .values('station', 'day')
            .annotate(count=Count('id'))
            .order_by()
    }

    # ── Active stations by period ──────────────────────────────────────────────
    active_stations_5year = Event.objects.filter(obs_start_time__gte=five_years_ago).values('station').distinct().count()
    active_stations_year  = Event.objects.filter(obs_start_time__gte=year_ago).values('station').distinct().count()
    active_stations_month = Event.objects.filter(obs_start_time__gte=month_ago).values('station').distinct().count()

    # ── Hourly profile ─────────────────────────────────────────────────────────
    def _hourly_profile(since):
        qs = (Event.objects
            .filter(obs_start_time__gte=since)
            .annotate(hour=ExtractHour('obs_start_time'))
            .values('hour', 'station__identifier')
            .annotate(count=Count('id'))
            .order_by('hour'))
        by_station = {}
        total = [0] * 24
        for row in qs:
            h = int(row['hour'])
            s = row['station__identifier']
            total[h] += row['count']
            by_station.setdefault(s, [0] * 24)
            by_station[s][h] += row['count']
        return {'total': total, 'by_station': by_station}

    hourly_year  = _hourly_profile(year_ago)
    hourly_month = _hourly_profile(month_ago)

    # ── Station totals ─────────────────────────────────────────────────────────
    station_qs = (Event.objects
        .values('station__identifier', 'station__name')
        .annotate(count=Count('id'), avg_duration=Avg('duration'))
        .order_by('-count'))

    multibolid_counts = {}
    for mse in MultiStationEvent.objects.exclude(status='cancelled').defer('metadata').prefetch_related(
            Prefetch('events', queryset=Event.objects.only('station'))):
        for ev in mse.events.all():
            sid = ev.station_id
            multibolid_counts[sid] = multibolid_counts.get(sid, 0) + 1

    station_totals = [
        {
            'station': row['station__identifier'],
            'name': row['station__name'],
            'count': row['count'],
            'avg_duration': round(row['avg_duration'], 3) if row['avg_duration'] else None,
            'multibolid_count': multibolid_counts.get(row['station__identifier'], 0),
        }
        for row in station_qs
    ]

    # ── Duration histogram ─────────────────────────────────────────────────────
    durations = list(Event.objects.filter(duration__isnull=False, duration__gt=0, duration__lte=10)
                     .values_list('duration', flat=True))
    dur_bins = [round(i * 0.5, 1) for i in range(21)]
    dur_counts = [0] * 20
    for d in durations:
        idx = min(int(d / 0.5), 19)
        dur_counts[idx] += 1
    dur_labels = [f'{dur_bins[i]}-{dur_bins[i+1]}s' for i in range(20)]

    # ── Frequency histogram ────────────────────────────────────────────────────
    freqs = list(Event.objects.filter(peak_frequency__isnull=False, peak_frequency__gt=0)
                 .values_list('peak_frequency', flat=True))
    if freqs:
        fmin, fmax = min(freqs), max(freqs)
        frange = fmax - fmin or 1
        fstep = frange / 20
        freq_bins = [round(fmin + i * fstep, 1) for i in range(21)]
        freq_counts = [0] * 20
        for f in freqs:
            idx = min(int((f - fmin) / fstep), 19)
            freq_counts[idx] += 1
        freq_labels = [f'{freq_bins[i]:.0f}-{freq_bins[i+1]:.0f}Hz' for i in range(20)]
    else:
        freq_labels, freq_counts = [], []

    # ── Summary ────────────────────────────────────────────────────────────────
    total_events = Event.objects.count()
    total_multibolid = MultiStationEvent.objects.exclude(status='cancelled').count()
    active_stations = Station.objects.filter(status='active').count()
    agg = Event.objects.filter(duration__isnull=False).aggregate(avg=Avg('duration'), mn=Min('obs_start_time'), mx=Max('obs_start_time'))

    data = {
        'generated_at': now.isoformat(),
        'summary': {
            'total_events': total_events,
            'total_multibolid': total_multibolid,
            'active_stations_5year': active_stations_5year,
            'active_stations_year': active_stations_year,
            'active_stations_month': active_stations_month,
            'avg_duration': round(agg['avg'], 3) if agg['avg'] else None,
            'date_from': agg['mn'].isoformat() if agg['mn'] else None,
            'date_to': agg['mx'].isoformat() if agg['mx'] else None,
        },
        'daily': {
            'dates': all_days,
            'total': daily_total,
            'by_station': daily_by_station,
            'stations': stations_daily,
        },
        'weekly_5y': {
            'weeks': all_weeks,
            'total': weekly_total,
            'by_station': weekly_by_station,
            'stations': stations_weekly,
        },
        'monthly_all': {
            'months': all_months,
            'total': monthly_total,
            'by_station': monthly_by_station,
            'stations': stations_monthly,
        },
        'annual_profile': annual_profile(detections),
        'hourly_year':  hourly_year,
        'hourly_month': hourly_month,
        'duration_hist': {'labels': dur_labels, 'counts': dur_counts},
        'frequency_hist': {'labels': freq_labels, 'counts': freq_counts},
        'station_totals': station_totals,
    }

    CachedStats.objects.update_or_create(key='main', defaults={'data': data})
    return f"Statistics generated: {total_events} events, {total_multibolid} multibolids"
