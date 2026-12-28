"""Stars of a multibolid, 0 to 5: an automatic rating together with votes of people from the portal.

The automatic part is computed whenever it is shown, so it always fits the current data and there is nothing to
recompute. Only votes are stored, and the numbers of head echoes for filtering in the database (head_counts.py).
"""
from django.db.models import Case, Count, F, FloatField, Max, OuterRef, Q, Subquery, Sum, Value, When
from django.db.models.functions import Coalesce
from django.db.models.lookups import Exact, GreaterThan

from . import reports
from .models import Event, GmnMatch, HeadCount, MultibolidVote
from .multibolids import CALIBRATED

MAX_STARS = 5
AUTOMATIC_VOTES = 2         # the automatic rating counts as this many votes

# Together at most MAX_STARS
STATIONS = {3: 1.0, 4: 1.5}
MANY_STATIONS = 2.0         # five or more
VERIFIED_TIMES = .5
CAMERAS = {'candidate': .5, 'probable': 1.0, 'confirmed': 1.5}
HEAD = {0: 0.0, 1: .5}
MORE_HEADS = 1.0            # two or more stations

PREFETCH = 'votes', 'gmn_matches'       # and events


def automatic(multibolid):
    """Stars for each thing that speaks for a real and well observed meteor."""
    events = multibolid.events.all()
    stations = len({event.station_id for event in events})
    return {
        'stations': STATIONS.get(stations, MANY_STATIONS if stations > max(STATIONS) else 0.0),
        'times': VERIFIED_TIMES if events and all(event.time_source in CALIBRATED for event in events) else 0.0,
        'cameras': max((CAMERAS[match.grade] for match in multibolid.gmn_matches.all()), default=0.0),
        'head': HEAD.get(reports.head_stations(multibolid) or 0, MORE_HEADS),
    }


def rating(multibolid):
    parts = automatic(multibolid)
    points = sum(parts.values())
    votes = [vote.stars for vote in multibolid.votes.all()]
    return {
        'stars': round((AUTOMATIC_VOTES * points + sum(votes)) / (AUTOMATIC_VOTES + len(votes)), 1),
        'automatic': points,
        'parts': parts,
        'votes': len(votes),
        'votes_average': round(sum(votes) / len(votes), 1) if votes else None,
    }


def _points(expression, table, more):
    """What `table` gives for a number computed in SQL, `more` for a number higher than all in it."""
    known = [When(Exact(expression, number), then=Value(value)) for number, value in table.items()]
    return Case(*known, When(GreaterThan(expression, max(table)), then=Value(more)), default=Value(0.0),
                output_field=FloatField())


def _per_multibolid(rows, value):
    """A value computed from all rows that belong to the multibolid (their field `owner`), 0 without them."""
    return Coalesce(Subquery(rows.filter(owner=OuterRef('pk')).order_by().values('owner').annotate(
        value=value).values('value')), Value(0.0), output_field=FloatField())


def with_at_least(multibolids, stars):
    """The same rating as `rating` in SQL: only multibolids that are shown with this many stars or more.

    Each table is asked only once for a multibolid; repeating an annotation in a condition would repeat its subquery.
    """
    shown = stars - .05         # with one decimal place, 2.95 already is 3.0
    unverified = Count('pk', filter=Q(time_source=None) | ~Q(time_source__in=CALIBRATED))
    grades = Case(*(When(grade=grade, then=Value(value)) for grade, value in CAMERAS.items()), output_field=FloatField())
    return multibolids.alias(
        r_events=_per_multibolid(
            Event.objects.annotate(owner=F('other_stations')),
            _points(Count('station', distinct=True), STATIONS, MANY_STATIONS) + _points(unverified, {0: VERIFIED_TIMES}, 0.0)),
        r_heads=_per_multibolid(
            HeadCount.objects.annotate(owner=F('multibolid')), _points(Max('stations'), HEAD, MORE_HEADS)),
        r_cameras=_per_multibolid(GmnMatch.objects.annotate(owner=F('multibolid')), Max(grades)),
        r_votes=_per_multibolid(
            MultibolidVote.objects.annotate(owner=F('multibolid')), Sum(F('stars') - Value(shown), output_field=FloatField())),
    ).filter(r_votes__gte=AUTOMATIC_VOTES * (Value(shown) - F('r_events') - F('r_heads') - F('r_cameras')))
