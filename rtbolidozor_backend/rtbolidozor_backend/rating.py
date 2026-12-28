"""Stars of a multibolid, 0 to 5: an automatic rating together with votes of people from the portal.

The automatic part is computed whenever it is shown, so it always fits the current data and there is nothing to
recompute. Only votes are stored.
"""
from . import reports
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
