import csv

from django.shortcuts import render

from rest_framework.authentication import SessionAuthentication, TokenAuthentication
from rest_framework.exceptions import ValidationError as InvalidRequest
from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.pagination import PageNumberPagination

from .gmn import best_first
from .metadata import patch, validate_metadata
from . import index_history, rating
from .models import GmnMatch, GmnRecording, Observatory, Station, Snapshot, MultiStationEvent, Event, TimeStatistics
from .serializers import GmnMatchSerializer, ObservatorySerializer, StationSerializer, StationWithMetadataSerializer, SnapshotSerializer, MultiStationEventSerializer, MultiStationEventWithDopplerSerializer, MultiStationEventDetailSerializer, EventSerializer, TimeStatisticsSerializer
from .snapshot_times import snapshots_between
from rest_framework import generics
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, Prefetch, prefetch_related_objects

from django.utils import timezone
from datetime import timedelta, timezone as datetime_timezone


from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema

from django.http import JsonResponse, HttpResponse, Http404
from channels.layers import get_channel_layer
from asgiref.sync import async_to_sync
import urllib.request


class ObservatoryList(APIView):
    def get(self, request):
        observatories = Observatory.objects.all()
        serializer = ObservatorySerializer(observatories, many=True)
        return Response(serializer.data)

class ObservatoryDetail(APIView):
    def get(self, request, identifier):
        observatory = Observatory.objects.get(identifier=identifier)
        serializer = ObservatorySerializer(observatory)
        return Response(serializer.data)

class ObservatoryStations(APIView):
    def get(self, request, identifier):
        observatory = Observatory.objects.get(identifier=identifier)
        serializer = StationWithMetadataSerializer(observatory.stations, many=True)
        return Response(serializer.data)

class StationList(APIView):
    def get(self, request):
        status = request.query_params.get('status', None)

        if status:
            stations = Station.objects.filter(status=status)
        else:
            stations = Station.objects.all()

        serializer = StationWithMetadataSerializer(stations, many=True)
        return Response(serializer.data)


class StationDetail(APIView):
    def get(self, request, identifier):
        station = Station.objects.get(identifier=identifier)
        serializer = StationWithMetadataSerializer(station)
        return Response(serializer.data)


class SnapshotListAtTime(APIView):
    def get(self, request, timestamp_str):
        print("SnapshotListAtTime")
        print("Request: ", timestamp_str)
        # Získání časového okamžiku z query parametru
        #timestamp_str = request.query_params.get('timestamp', None)
        if not timestamp_str:
            return Response({"error": "Timestamp is required"}, status=400)

        try:
            timestamp = timezone.datetime.fromisoformat(timestamp_str)

        except ValueError:
            return Response({"error": "Invalid timestamp format"}, status=400)

        # Web posila cas bez pasma, mysli tim UTC
        if timezone.is_naive(timestamp):
            timestamp = timezone.make_aware(timestamp, datetime_timezone.utc)

        # Web ukazuje 1,5 minuty na obe strany; snimek trva minutu
        snapshots = snapshots_between(timestamp - timedelta(seconds=150), timestamp + timedelta(seconds=90))
        station_snapshots = {}
        for snap in snapshots:
            station_id = snap.station.identifier
            if station_id not in station_snapshots:
                station_snapshots[station_id] = {
                    'station_info': StationSerializer(snap.station).data,
                    'snapshots': []
                }
            station_snapshots[station_id]['snapshots'].append(SnapshotSerializer(snap).data)

        obj = list(station_snapshots.values())
        
        return Response(obj)
        # Získání seznamu stanic
        stations = Station.objects.all()
        station_serializer = StationSerializer(stations, many=True)

        # Vytvoření odpovědi s metadaty a daty
        response_data = {
            "metadata": {
            "stations": station_serializer.data
            },
            "data": SnapshotSerializer(snapshots, many=True).data
        }

        return Response(response_data)


class CustomPagination(PageNumberPagination):
    page_size = 5  # Definice vlastního počtu položek na stránku
    page_size_query_param = 'page_size'  # Uživatel může specifikovat velikost stránky pomocí dotazu ?page_size=
    max_page_size = 100  # Maximální povolený počet položek na stránku


def matches_with_recordings():
    return GmnMatch.objects.select_related('trajectory').prefetch_related(
        Prefetch('recordings', queryset=GmnRecording.objects.select_related(
            'match__trajectory', 'event__station__observatory').order_by('event__station_id'))).order_by('-trajectory__time')


class MultiStationEventViewSet(APIView):
    """
    Multi-station events, newest first.

    Filters: `from`, `to`, `gmn=1` (seen by cameras), `min_stars` (rating) and `min_doppler` (stations with a measured
    head echo). `doppler=1` adds the rating and the number of these stations.
    """
    queryset = MultiStationEvent.objects.all().prefetch_related('events').order_by('-timestamp')
    serializer_class = MultiStationEventSerializer
    pagination_class = CustomPagination

    def get(self, request):
        paginator = PageNumberPagination()
        paginator.page_size = int(request.query_params.get('page_size', 10))

        events = MultiStationEvent.objects.prefetch_related(
            'events__station', 'events__met_file', 'events__raw_file', Prefetch(
                'gmn_matches', queryset=matches_with_recordings().order_by(*best_first()))).order_by('-timestamp')
        from_param = request.query_params.get('from')
        to_param   = request.query_params.get('to')
        id_param   = request.query_params.get('id')
        if from_param:
            events = events.filter(timestamp__gte=from_param)
        if to_param:
            events = events.filter(timestamp__lte=to_param)
        if request.query_params.get('gmn'):
            events = events.filter(Exists(GmnMatch.objects.filter(multibolid=OuterRef('pk'))))
        min_doppler, min_stars = (self.whole_number(request, name) for name in ('min_doppler', 'min_stars'))
        if min_doppler:
            events = events.filter(head_count__stations__gte=min_doppler)
        if min_stars:
            events = rating.with_at_least(events, min_stars)
        if id_param:
            # Stara adresa vede na multibolid, se kterym se spojila; zruseny se vraci se svym stavem
            try:
                events = events.filter(id=self.current_id(id_param))
            except ValidationError:     # neplatna adresa stranky, ne chyba serveru
                events = events.none()
        else:
            events = events.exclude(status='cancelled')
        result_page = paginator.paginate_queryset(events, request)
        # Dlouhy seznam pro casovou osu by z uloziste cetl zbytecne moc
        with_doppler = request.query_params.get('doppler') and paginator.page_size <= 100
        kind = (MultiStationEventDetailSerializer if id_param else
                MultiStationEventWithDopplerSerializer if with_doppler else MultiStationEventSerializer)
        if kind is not MultiStationEventSerializer:
            prefetch_related_objects(result_page, *rating.PREFETCH)
        # Tabulka na webu krivky nekresli a jejich vypocet je z odpovedi nejdrazsi
        serializer = kind(result_page, many=True, context={'curves': request.query_params.get('curves') != '0'})
        return paginator.get_paginated_response(serializer.data)

    @staticmethod
    def whole_number(request, name):
        value = request.query_params.get(name) or '0'
        if not (value.isascii() and value.isdigit() and len(value) < 4):
            raise InvalidRequest({name: 'Not a whole number from 0 to 999.'})
        return int(value)

    @staticmethod
    def current_id(multibolid_id):
        seen = set()
        while multibolid_id not in seen:
            seen.add(multibolid_id)
            target = MultiStationEvent.objects.filter(
                id=multibolid_id, replaced_by__isnull=False).values_list('replaced_by', flat=True).first()
            if target is None:
                break
            multibolid_id = target
        return multibolid_id


class EventPagination(PageNumberPagination):
    page_size = 500
    page_size_query_param = 'page_size'
    max_page_size = 1000


class EventListView(generics.ListAPIView):
    serializer_class = EventSerializer
    pagination_class = EventPagination

    def get_queryset(self):
        qs = Event.objects.select_related('station', 'met_file', 'raw_file').defer('station__metadata').order_by('obs_start_time')
        from_param = self.request.query_params.get('from')
        to_param   = self.request.query_params.get('to')
        station    = self.request.query_params.get('station')
        if from_param:
            qs = qs.filter(obs_start_time__gte=from_param)
        if to_param:
            qs = qs.filter(obs_start_time__lte=to_param)
        if station:
            qs = qs.filter(station__identifier=station)
        return qs


class MayChangeObject(BasePermission):
    """Kazdy smi cist. Registrace je otevrena, takze zapis chce pravo menit dany druh zaznamu."""
    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        model = view.model()
        return request.user.has_perm(f'{model._meta.app_label}.change_{model._meta.model_name}')


class MetadataView(APIView):
    """
    Free-form JSON metadata of one record.

    `kind` is `event`, `multiStationEvent`, `station`, `observatory` or `snapshot`, `identifier` is its id.
    Anyone may read. Writing needs a token of a user who may change such records.
    """
    KINDS = {'event': Event, 'multiStationEvent': MultiStationEvent, 'station': Station,
             'observatory': Observatory, 'snapshot': Snapshot}
    authentication_classes = [TokenAuthentication, SessionAuthentication]
    permission_classes = [MayChangeObject]

    def model(self):
        try:
            return self.KINDS[self.kwargs['kind']]
        except KeyError:
            raise Http404

    def find(self, rows):
        identifier = self.kwargs['identifier']
        try:
            if rows.model is MultiStationEvent:
                identifier = MultiStationEventViewSet.current_id(identifier)
            row = rows.filter(pk=identifier).only('pk', 'metadata').first()
        except (ValueError, ValidationError):
            row = None
        if row is None:
            raise Http404
        return row

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request, kind, identifier):
        return Response(self.find(self.model().objects).metadata or {})

    @extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def patch(self, request, kind, identifier):
        """Change the keys that are sent and keep the others; null deletes a key (JSON Merge Patch)."""
        return self.write(request.data, patch)

    @extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def put(self, request, kind, identifier):
        """Replace all metadata; {} deletes them."""
        return self.write(request.data, lambda old, new: new)

    def write(self, data, change):
        try:
            validate_metadata(data)
            with transaction.atomic():
                row = self.find(self.model().objects.select_for_update())
                metadata = change(row.metadata, data)
                validate_metadata(metadata)
                row.metadata = metadata or None
                row.save(update_fields=['metadata'])
        except ValidationError as e:
            raise InvalidRequest({'error': e.messages[0]})
        return Response(metadata)


class TimeStatisticsList(APIView):
    """
    Hourly offsets of the sample time and of the system time from the GPS marks (clock minus GPS, in seconds).

    With `station`, all hours between `from` and `to` (the last 7 days by default).
    Without it, the latest hour of every station.
    """
    def get(self, request):
        station = request.query_params.get('station')
        if not station:
            latest = TimeStatistics.objects.order_by('station', '-hour').distinct('station')
            return Response(TimeStatisticsSerializer(latest, many=True).data)
        try:
            time_to = self.parse(request.query_params.get('to')) or timezone.now()
            time_from = self.parse(request.query_params.get('from')) or time_to - timedelta(days=7)
        except ValueError:
            return Response({"error": "Invalid time format"}, status=400)
        rows = TimeStatistics.objects.filter(station=station, hour__range=(time_from, time_to)).order_by('hour')
        return Response(TimeStatisticsSerializer(rows, many=True).data)

    @staticmethod
    def parse(value):
        if not value:
            return None
        parsed = timezone.datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=datetime_timezone.utc)


class GmnMatchList(APIView):
    """
    Meteors heard by our stations and seen by the Global Meteor Network, newest first.

    Filters: `from`, `to`, `shower`, `grade`. `curves=0` leaves out the expected Doppler shifts. Trajectories: Global Meteor Network, CC BY 4.0.
    `matched_since` is the first day from which recordings have been matched; the work goes into the past.
    """
    def get(self, request):
        try:
            matches = self.matches(request.query_params)
        except ValueError:
            return Response({"error": "Invalid time format"}, status=400)
        paginator = CustomPagination()
        page = paginator.paginate_queryset(matches, request)
        context = {'curves': request.query_params.get('curves') != '0'}
        response = paginator.get_paginated_response(GmnMatchSerializer(page, many=True, context=context).data)
        response.data['matched_since'] = index_history.MATCH.done_since()
        return response

    @staticmethod
    def matches(params):
        matches = matches_with_recordings()
        for name, lookup in (('from', 'trajectory__time__gte'), ('to', 'trajectory__time__lte')):
            when = TimeStatisticsList.parse(params.get(name))
            if when:
                matches = matches.filter(**{lookup: when})
        if params.get('shower'):
            matches = matches.filter(trajectory__shower=params['shower'])
        if params.get('grade'):
            matches = matches.filter(grade=params['grade'])
        return matches


def gmn_matches_csv(request):
    """Totez jako GmnMatchList v CSV, jeden radek na nahravku."""
    try:
        matches = GmnMatchList.matches(request.GET)
    except ValueError:
        return HttpResponse('Invalid time format', status=400)
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="bolidozor-gmn.csv"'
    response.write('# Trajectories: Global Meteor Network (globalmeteornetwork.org), CC BY 4.0\n')
    writer = csv.writer(response)
    writer.writerow([
        'gmn_id', 'gmn_time_utc', 'shower', 'initial_speed_km_s', 'magnitude', 'cameras', 'begin_height_km',
        'end_height_km', 'grade', 'stations', 'outside_optical', 'multibolid', 'station', 'recording',
        'recording_start_utc', 'reflection_time_utc', 'reflection_height_km', 'distance_from_begin_km',
        'azimuth_from_graves', 'elevation_from_graves', 'speed_ratio', 'time_shift_s'])
    for match in matches.prefetch_related('recordings__event__met_file'):
        t = match.trajectory
        for r in match.recordings.all():
            writer.writerow([
                t.identifier, t.time.isoformat(), t.shower, t.initial_speed, t.magnitude, t.cameras, t.begin_height,
                t.end_height, match.grade, match.stations, match.outside_optical, match.multibolid_id or '',
                r.event.station_id, r.event.met_file.name if r.event.met_file else '',
                r.event.corrected_start_time.isoformat() if r.event.corrected_start_time else '',
                r.reflection_time.isoformat(), round(r.height, 2), round(r.distance, 2), round(r.azimuth, 1),
                round(r.elevation, 1), '' if r.speed_ratio is None else round(r.speed_ratio, 2),
                '' if r.time_shift is None else round(r.time_shift, 2)])
    return response


class StatsView(APIView):
    def get(self, request):
        from . import daily_counts
        from .models import CachedStats
        from .tasks import generate_statistics
        if not CachedStats.objects.filter(key='main').exists():
            generate_statistics()
        data = CachedStats.objects.get(key='main').data
        counts = CachedStats.objects.filter(key=daily_counts.KEY).first()
        return Response({**data, 'day_counts': counts.data} if counts else data)


def fits_proxy(request):
    url = request.GET.get('url', '')
    if not url.startswith('http://space.astro.cz/bolidozor/'):
        raise Http404
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            data = r.read()
        response = HttpResponse(data, content_type='application/fits')
        response['Access-Control-Allow-Origin'] = '*'
        return response
    except Exception:
        raise Http404


def realtime_event(request):
    msg = request.GET.get('msg', '')
    station_identifier = request.GET.get('station', '')
    observatory = request.GET.get('observatory', '')

    print("Event", request)

    #station = Station.objects.get(identifier=station_identifier)


    message = {
        'type': 'event',
        'station': station_identifier,
        'observatory': observatory,
    }

    channel_layer = get_channel_layer()
    print("Sending message: ", message)
    print("Channel layer: ", channel_layer)

    # Vysílání zprávy do skupiny "broadcast_group"
    async_to_sync(channel_layer.group_send)('rtmap_group',
        {
            "type": "bz_event",
            "message": message,
        }
    )
    return JsonResponse({'status': 'OK'})
