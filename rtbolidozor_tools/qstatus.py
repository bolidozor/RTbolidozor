"""
Django-Q status overview.
Spuštění: docker exec bolidozor-worker python3 /app/../rtbolidozor_tools/qstatus.py
nebo:     docker exec bolidozor-worker python3 manage.py shell < /app/../rtbolidozor_tools/qstatus.py
"""
import os, sys, subprocess
from datetime import datetime, timezone, timedelta

sys.path.insert(0, '/app')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'rtbolidozor_backend.settings')

import django
django.setup()

import redis as redis_lib
from django_q.models import Schedule, Success, Failure, OrmQ

NOW = datetime.now(timezone.utc)

W  = '\033[0m'     # reset
B  = '\033[1m'     # bold
GR = '\033[32m'    # green
YE = '\033[33m'    # yellow
RE = '\033[31m'    # red
CY = '\033[36m'    # cyan
DI = '\033[2m'     # dim


def hline(char='─', width=72):
    print(DI + char * width + W)

def header(title):
    print()
    print(B + CY + f'  {title}' + W)
    hline()

def ago(dt):
    if dt is None:
        return DI + 'nikdy' + W
    diff = NOW - dt
    s = int(diff.total_seconds())
    if s < 60:   return f'{s}s ago'
    if s < 3600: return f'{s//60}m ago'
    if s < 86400:return f'{s//3600}h {(s%3600)//60}m ago'
    return f'{s//86400}d ago'

def in_future(dt):
    if dt is None:
        return DI + '?' + W
    diff = dt - NOW
    s = int(diff.total_seconds())
    if s < 0:    return RE + 'overdue' + W
    if s < 60:   return GR + f'za {s}s' + W
    if s < 3600: return GR + f'za {s//60}m' + W
    return f'za {s//3600}h {(s%3600)//60}m'

def result_color(r):
    r = str(r)
    if 'skipped' in r: return DI + r[:55] + W
    if 'done' in r or 'dokoncen' in r or 'generated' in r or 'updated' in r:
        return GR + r[:55] + W
    return r[:55]

def schedule_type_label(t):
    return {'I': 'každých N min', 'H': 'hodinově', 'D': 'denně',
            'W': 'týdně', 'M': 'měsíčně', 'C': 'cron'}.get(t, t)


# ── 1. WORKERY ────────────────────────────────────────────────────────────────
header('WORKERY')
try:
    out = subprocess.check_output(
        ['docker', 'top', 'bolidozor-worker'], stderr=subprocess.DEVNULL
    ).decode()
    workers = [l for l in out.splitlines() if 'manage.py worker' in l]
    if workers:
        print(f'  {GR}{B}bolidozor-worker{W}  {len(workers)} procesů běží')
    else:
        print(f'  {RE}bolidozor-worker  žádné workery nenalezeny{W}')
except Exception:
    print(f'  {YE}(docker top nedostupný — spouštíte přímo v kontejneru?){W}')


# ── 2. FRONTA ─────────────────────────────────────────────────────────────────
header('FRONTA  (OrmQ)')
total   = OrmQ.objects.count()
locked  = OrmQ.objects.exclude(lock=None).count()
unlocked= OrmQ.objects.filter(lock=None).count()
stale   = OrmQ.objects.filter(lock__lt=NOW - timedelta(minutes=30)).count()

color = GR if total < 20 else (YE if total < 100 else RE)
print(f'  Celkem:   {color}{B}{total}{W}')
print(f'  Locked:   {locked}  (právě se zpracovávají)')
print(f'  Čekají:   {unlocked}')
if stale:
    print(f'  {YE}Stale (>30 min): {stale}{W}')


# ── 3. REDIS ZÁMKY ────────────────────────────────────────────────────────────
header('REDIS ZÁMKY  (běžící tasky)')
try:
    r = redis_lib.Redis(host='redis', port=6379, db=0)
    keys = r.keys('task_lock_*')
    if keys:
        for k in sorted(keys):
            name = k.decode().replace('task_lock_', '')
            ttl  = r.ttl(k)
            print(f'  {GR}● {B}{name}{W}  (vyprší za {ttl}s)')
    else:
        print(f'  {DI}žádný task právě neběží{W}')
except Exception as e:
    print(f'  {YE}Redis nedostupný: {e}{W}')


# ── 4. SCHEDULY ───────────────────────────────────────────────────────────────
header('SCHEDULY')
for s in Schedule.objects.order_by('schedule_type', 'func'):
    name  = s.func.split('.')[-1]
    stype = schedule_type_label(s.schedule_type)
    if s.schedule_type == 'I':
        stype = f'každých {s.minutes} min'
    nxt   = in_future(s.next_run)
    reps  = f'proběhl {abs(s.repeats)}×' if s.repeats < 0 else f'zbývá {s.repeats}×'
    print(f'  {B}{name:<35}{W} {stype:<18} příště: {nxt:<25} {DI}{reps}{W}')


# ── 5. POSLEDNÍ VÝSLEDKY ──────────────────────────────────────────────────────
header('POSLEDNÍ VÝSLEDKY  (per task)')
seen = {}
for t in Success.objects.order_by('-stopped')[:200]:
    name = t.func.split('.')[-1]
    if name not in seen:
        seen[name] = t

for name, t in sorted(seen.items()):
    duration = ''
    r = str(t.result or '')
    if 'duration' in r:
        import re
        m = re.search(r'duration (\d+:\d+:\d+)', r)
        if m: duration = f'  {DI}({m.group(1)}){W}'
    print(f'  {B}{name:<35}{W} {ago(t.stopped):<12} {result_color(t.result)}{duration}')


# ── 6. CHYBY ──────────────────────────────────────────────────────────────────
recent_failures = Failure.objects.filter(
    stopped__gte=NOW - timedelta(hours=24)
).order_by('-stopped')[:10]

if recent_failures.exists():
    header('CHYBY  (posledních 24h)')
    for t in recent_failures:
        name = t.func.split('.')[-1]
        err  = str(t.result).split('\n')[0][:70]
        print(f'  {RE}{t.stopped.strftime("%H:%M")}{W}  {B}{name}{W}  {err}')
else:
    print(f'\n  {GR}✓ žádné chyby za posledních 24h{W}')

print()
hline('═')
print(f'  {DI}Generováno: {NOW.strftime("%Y-%m-%d %H:%M:%S UTC")}{W}')
print()
