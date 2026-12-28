"""Hledani multibolidu: meteoru, ktere ve stejnou chvili zachytilo vic stanic.

Porovnavaji se opravene zacatky zaznamu. Po kazde kalibraci casu se prepocita jen
dotcene obdobi a multibolidy, ktere v nem uz jsou, si pritom nechaji svou adresu.
"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from django.db import connection, transaction
from django.db.models import Max, Min, Prefetch

from .metadata import combine
from .models import CachedStats, Event, GmnMatch, GmnRecording, MultiStationEvent

MIN_STATIONS = 3
EXACT_SPREAD = 1.0          # [s] mezi prvnim a poslednim zacatkem, kdyz maji vsechny zaznamy overeny cas
EXACT_LONGEST = 0.5         # [s] aspon jeden z nich musi byt takhle dlouhy

# Kdyz ma nektery zaznam jen rychly odhad casu:
MAX_SPREAD = 2.0            # [s]
MIN_LONGEST = 3.0           # [s] aspon jeden zaznam musi byt delsi, kratkych je na nahodne shody moc

# [s] o kolik pozdeji nez ostatni zacina stanice nahravat; zmereno na srpnu a prosinci 2026, hodiny jdou spravne
START_LAG = {'DDMTREBIC-R4': 1.0, 'JHSPILKA-R1': 1.0}

MARGIN = timedelta(seconds=30)
CALIBRATED = ('gps', 'gps_interp', 'ntp')
TIMED = CALIBRATED + ('estimate',)

GRADES = [grade for grade, _ in GmnMatch.GRADES]     # od nejjistejsiho

LOCK_KEY = 0x626f6c69       # pg_advisory_xact_lock, spolecny pro vsechny ulohy
CHANCE_SHIFTS = (3, 7, 11)  # [min]
CHANCE_DAYS = 400


def group_events(events):
    """Rozdeli udalosti [(cas, stanice, delka, cokoli, overeny cas)] do skupin ze stejne chvile.

    Prednost ma skupina s vic stanicemi, pri shode ta uzsi. Z kazde stanice je ve
    skupine jen zaznam nejbliz ke stredu.
    """
    events = sorted(events, key=_start)
    groups, start = [], 0
    for i in range(1, len(events) + 1):
        if i == len(events) or _start(events[i]) - _start(events[i - 1]) > MAX_SPREAD:
            groups += _group_chunk(events[start:i])
            start = i
    return groups


def _start(event):
    """Cas, kdy by zaznam zacal, kdyby vsechny stanice nahravaly stejne."""
    return event[0] - START_LAG.get(event[1], 0)


def _is_multibolid(events):
    if len({e[1] for e in events}) < MIN_STATIONS:
        return False
    longest = max(e[2] or 0 for e in events)
    if all(e[4] for e in events):
        return _start(events[-1]) - _start(events[0]) <= EXACT_SPREAD and longest >= EXACT_LONGEST
    return longest > MIN_LONGEST


def _group_chunk(events):
    groups = []
    while len(events) >= MIN_STATIONS:
        best, best_score = None, None
        for i, first in enumerate(events):
            near = [e for e in events[i:] if _start(e) - _start(first) <= MAX_SPREAD]
            exact = [e for e in near if e[4] and _start(e) - _start(first) <= EXACT_SPREAD]
            for window in near, exact:
                if not _is_multibolid(window):
                    continue
                score = len({e[1] for e in window}), -(_start(window[-1]) - _start(window[0]))
                if best is None or score > best_score:
                    best, best_score = window, score
        if best is None:
            break
        middle = _start(best[len(best) // 2])
        closest = {}
        for event in sorted(best, key=lambda e: abs(_start(e) - middle)):
            closest.setdefault(event[1], event)
        chosen = sorted(closest.values(), key=_start)
        if _is_multibolid(chosen):
            groups.append(chosen)
        events = [e for e in events if e not in best]
    return groups


def _timed_events(start, end):
    return Event.objects.filter(time_source__in=TIMED, corrected_start_time__range=(start, end)).defer('metadata')


def _add_gmn_groups(groups, events):
    """Prida meteory videne kamerami GMN, ktere obycejne pravidlo nenaslo. Staci dve stanice a jakykoli stupen."""
    matches = defaultdict(list)
    for match, grade, event_id in GmnRecording.objects.filter(event__in=list(events)).order_by(
            'event__corrected_start_time', 'event').values_list('match', 'match__grade', 'event'):
        matches[GRADES.index(grade), match].append(event_id)
    # Na okraji obdobi muze cast nahravek chybet; takovou shodu zaradi prepocet, ktery vidi vsechny
    crossing = set(GmnRecording.objects.filter(
        match__in=[match for _, match in matches], event__time_source__in=TIMED,
    ).exclude(event__in=list(events)).values_list('match', flat=True))
    used = {event_id for group in groups for event_id in group}
    for (_, match), group in sorted(matches.items(), key=lambda m: (m[0][0], -len(m[1]), m[0][1])):
        # Zaznam patri nejvys do jednoho multibolidu, prednost ma jistejsi shoda
        if len(group) >= 2 and match not in crossing and used.isdisjoint(group):
            groups.append(group)
            used.update(group)


def _match_old(groups, old):
    """Priradi stare multibolidy novym skupinam podle spolecnych zaznamu.

    Vraci {poradi skupiny: [multibolidy, prvni si nechava adresu]}.
    """
    owner = {event_id: i for i, group in enumerate(groups) for event_id in group}
    result = defaultdict(list)
    for multibolid, event_ids in old:
        shared = defaultdict(int)
        for event_id in event_ids:
            if event_id in owner:
                shared[owner[event_id]] += 1
        if shared:
            result[max(shared, key=lambda i: (shared[i], -i))].append(multibolid)
    for multibolids in result.values():
        # Zruseny multibolid ozije, jen kdyz neni jiny; jinak vyhrava starsi adresa
        multibolids.sort(key=lambda m: (m.status == 'cancelled', m.created_at is not None,
                                        m.created_at or m.timestamp))
    return result


def _take_metadata(multibolid, other):
    """Prida k multibolidu metadata toho, ktery se s nim spojil; tomu zustanou taky."""
    found = dict(MultiStationEvent.objects.select_for_update().filter(
        pk__in=[multibolid.pk, other.pk]).order_by('pk').values_list('pk', 'metadata'))
    if found[other.pk]:
        MultiStationEvent.objects.filter(pk=multibolid.pk).update(
            metadata=combine(found[multibolid.pk], found[other.pk]))


def recompute(start, end):
    """Znovu seskupi udalosti s opravenym zacatkem mezi start a end."""
    low, high = start - MARGIN, end + MARGIN
    now = datetime.now(timezone.utc)
    counts = {'created': 0, 'changed': 0, 'unchanged': 0, 'cancelled': 0, 'merged': 0}
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(%s)', [LOCK_KEY])

        events = {e.pk: e for e in _timed_events(low, high)}
        old = []
        for multibolid in MultiStationEvent.objects.filter(
                events__in=list(events), replaced_by__isnull=True).distinct().defer('metadata').prefetch_related(
                    Prefetch('events', queryset=Event.objects.defer('metadata'))):
            members = list(multibolid.events.all())
            if any(e.time_source in TIMED and e.pk not in events for e in members):
                # Zasahuje za okraj obdobi, takze by se tu rozdelil
                if multibolid.status != 'cancelled':
                    for member in members:
                        events.pop(member.pk, None)
                continue
            old.append((multibolid, [e.pk for e in members]))

        groups = [[e[3] for e in group] for group in group_events(
            [(e.corrected_start_time.timestamp(), e.station_id, e.duration, e.pk, e.time_source in CALIBRATED)
             for e in events.values()])]
        _add_gmn_groups(groups, events)
        matched = _match_old(groups, old)
        kept = set()
        for i, group in enumerate(groups):
            members = [events[pk] for pk in group]
            mean = sum(e.corrected_start_time.timestamp() for e in members) / len(members)
            timestamp = datetime.fromtimestamp(mean, timezone.utc)
            status = 'precise' if all(e.time_source in CALIBRATED for e in members) else 'preliminary'
            previous = matched.get(i, [])
            if previous:
                multibolid = previous[0]
                has_changed = (set(multibolid.events.values_list('pk', flat=True)) != set(group)
                               or multibolid.status != status
                               or abs((multibolid.timestamp - timestamp).total_seconds()) > .001)
            else:
                multibolid, has_changed = MultiStationEvent(timestamp=timestamp), True
                multibolid.save()
            if has_changed:
                multibolid.events.set(group)
                multibolid.timestamp, multibolid.status = timestamp, status
                multibolid.changed_at = now
                multibolid.save()
            counts['created' if not previous else 'changed' if has_changed else 'unchanged'] += 1
            kept.add(multibolid.pk)
            for other in previous[1:]:
                if other.status != 'cancelled':
                    counts['merged'] += 1
                other.status, other.replaced_by, other.changed_at = 'cancelled', multibolid, now
                other.save()
                _take_metadata(multibolid, other)
                kept.add(other.pk)

        for multibolid, _ in old:
            if multibolid.pk not in kept and multibolid.status != 'cancelled':
                multibolid.status, multibolid.changed_at = 'cancelled', now
                multibolid.save()
                counts['cancelled'] += 1
    return counts


def recompute_estimated(now=None):
    """Zaradi nove udalosti, ktere maji zatim jen rychly odhad casu."""
    now = now or datetime.now(timezone.utc)
    bounds = Event.objects.filter(
        time_source='estimate', corrected_start_time__range=(now - timedelta(days=1), now),
    ).aggregate(first=Min('corrected_start_time'), last=Max('corrected_start_time'))
    if bounds['first'] is None:
        return None
    return recompute(bounds['first'], bounds['last'])


def store_chance_matches(day):
    """Ulozi, kolik multibolidu by za den vzniklo nahodou.

    Casy stanic se proti sobe posunou o nekolik minut, takze zadna skupina neni skutecna.
    """
    start = day.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    events = [(when.timestamp(), station, duration, source in CALIBRATED)
              for when, station, duration, source in _timed_events(start, end).values_list(
                  'corrected_start_time', 'station_id', 'duration', 'time_source')]
    order = {station: i for i, station in enumerate(sorted({e[1] for e in events}))}
    # Kvadraty, aby i rozdil posunu byl u kazde dvojice stanic jiny
    chance = sum(len(group_events([(t + 60 * shift * order[s] ** 2, s, d, i, exact)
                                   for i, (t, s, d, exact) in enumerate(events)]))
                 for shift in CHANCE_SHIFTS) / len(CHANCE_SHIFTS)
    found = MultiStationEvent.objects.filter(timestamp__range=(start, end)).exclude(status='cancelled').count()
    result = {'found': found, 'by_chance': round(chance, 2)}
    CachedStats.objects.get_or_create(key='multibolid_chance', defaults={'data': {}})
    with transaction.atomic():      # ruzne mesice se mohou pocitat soucasne
        row = CachedStats.objects.select_for_update().get(key='multibolid_chance')
        row.data[f'{start:%Y-%m-%d}'] = result
        row.data = dict(sorted(row.data.items())[-CHANCE_DAYS:])
        row.save()
    return result
