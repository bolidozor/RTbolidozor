"""Multi-station events and working stations day by day, for the Statistics page. Runs every hour in the worker."""
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta, timezone

from django.db.models import Count
from django.db.models.functions import TruncDate

from .models import CachedStats, Event, MultiStationEvent, Snapshot

KEY = 'daily_counts'
DAYS = 366      # the same periods as in tasks.generate_statistics
YEARS = 5


def _monday(day):
    return day - timedelta(days=day.weekday())


def _multibolids(since, now):
    """({day: events}, {station: {day: events}}); an event with two recordings from one station counts once for it."""
    found = (MultiStationEvent.objects.exclude(status='cancelled').filter(timestamp__gte=since, timestamp__lte=now)
             .annotate(day=TruncDate('timestamp')).order_by())
    total = Counter(dict(found.values('day').annotate(count=Count('id')).values_list('day', 'count')))
    by_station = defaultdict(Counter)
    for day, station, count in (found.filter(events__isnull=False).values('day', 'events__station__identifier')
                                .annotate(count=Count('id', distinct=True))
                                .values_list('day', 'events__station__identifier', 'count')):
        by_station[station][day] = count
    return total, by_station


def _working_stations(since, now):
    """{day: stations that sent a detection or a snapshot}. A quiet station still sends snapshots."""
    pairs = set()
    for model, field in ((Event, 'obs_start_time'), (Snapshot, 'timestamp')):
        pairs.update(model.objects.filter(**{f'{field}__gte': since, f'{field}__lte': now})
                     .annotate(day=TruncDate(field)).order_by().values_list('day', 'station').distinct())
    return Counter(day for day, _ in pairs)


def counts(now):
    today = now.date()
    days = [today - timedelta(days=i) for i in reversed(range(DAYS))]
    monday = _monday(today - timedelta(days=365 * YEARS))
    weeks = [monday + timedelta(weeks=i) for i in range((_monday(today) - monday).days // 7 + 1)]
    since = datetime.combine(monday, time(), timezone.utc)

    multibolids, by_station = _multibolids(since, now)
    working = _working_stations(since, now)

    def week_days(week):
        return [week + timedelta(days=i) for i in range(7) if week + timedelta(days=i) <= today]

    def daily(count):
        return [count[day] for day in days]

    def weekly(count):
        return [sum(count[day] for day in week_days(week)) for week in weeks]

    return {
        'generated_at': now.isoformat(),
        'daily': {
            'dates': [f'{day}' for day in days],
            'multibolids': {'total': daily(multibolids), 'by_station': {s: daily(c) for s, c in sorted(by_station.items())}},
            'stations': daily(working),
        },
        'weekly': {
            'dates': [f'{week}' for week in weeks],
            'multibolids': {'total': weekly(multibolids), 'by_station': {s: weekly(c) for s, c in sorted(by_station.items())}},
            # Average of the days, because most stations of one day are there on the next one too
            'stations': [round(total / len(week_days(week)), 1) for week, total in zip(weeks, weekly(working))],
        },
    }


def count_days():
    data = counts(datetime.now(timezone.utc))
    CachedStats.objects.update_or_create(key=KEY, defaults={'data': data})
    return f"{sum(data['daily']['multibolids']['total'])} multi-station events in a year, {data['daily']['stations'][-1]} stations today"
