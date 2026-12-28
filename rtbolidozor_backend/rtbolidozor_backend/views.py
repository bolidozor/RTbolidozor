from django.shortcuts import render

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.pagination import PageNumberPagination

from .models import Observatory, Station, Snapshot, MultiStationEvent, Event, TimeStatistics
from .serializers import ObservatorySerializer, StationSerializer, SnapshotSerializer, MultiStationEventSerializer, EventSerializer, TimeStatisticsSerializer
from rest_framework import generics
from django.db.models import F, ExpressionWrapper, DurationField

from django.utils import timezone
from datetime import timedelta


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
        serializer = StationSerializer(observatory.stations, many=True)
        return Response(serializer.data)

class StationList(APIView):
    def get(self, request):
        status = request.query_params.get('status', None)

        if status:
            stations = Station.objects.filter(status=status)
        else:
            stations = Station.objects.all()

        serializer = StationSerializer(stations, many=True)
        return Response(serializer.data)


class StationDetail(APIView):
    def get(self, request, identifier):
        station = Station.objects.get(identifier=identifier)
        serializer = StationSerializer(station)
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
        
        snapshots = Snapshot.objects.filter(
            #station_id=station_id,
            # Web ukazuje 1,5 minuty na obe strany; timestamp je zacatek minutoveho snimku
            timestamp__gte=timestamp - timedelta(seconds=150),
            timestamp__lte=timestamp + timedelta(seconds=90)
            #timestamp__lte=ExpressionWrapper(
            #    F('timestamp') + 60 * timedelta(seconds=1), 
            #    output_field=DurationField()
            #)
            
        ).order_by('-timestamp', 'station')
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


class MultiStationEventViewSet(APIView):
    """
    API endpoint that allows MultiStationEvents to be viewed.
    """
    queryset = MultiStationEvent.objects.all().prefetch_related('events').order_by('-timestamp')
    serializer_class = MultiStationEventSerializer
    pagination_class = CustomPagination

    def get(self, request):
        paginator = PageNumberPagination()
        paginator.page_size = int(request.query_params.get('page_size', 10))

        events = MultiStationEvent.objects.prefetch_related(
            'events__station', 'events__met_file', 'events__raw_file').order_by('-timestamp')
        from_param = request.query_params.get('from')
        to_param   = request.query_params.get('to')
        id_param   = request.query_params.get('id')
        if from_param:
            events = events.filter(timestamp__gte=from_param)
        if to_param:
            events = events.filter(timestamp__lte=to_param)
        if id_param:
            # Stara adresa vede na multibolid, se kterym se spojila; zruseny se vraci se svym stavem
            events = events.filter(id=self.current_id(id_param))
        else:
            events = events.exclude(status='cancelled')
        result_page = paginator.paginate_queryset(events, request)
        serializer = MultiStationEventSerializer(result_page, many=True)
        return paginator.get_paginated_response(serializer.data)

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
        qs = Event.objects.select_related('station', 'met_file', 'raw_file').order_by('obs_start_time')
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
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class StatsView(APIView):
    def get(self, request):
        from .models import CachedStats
        from .tasks import generate_statistics
        try:
            obj = CachedStats.objects.get(key='main')
            return Response(obj.data)
        except CachedStats.DoesNotExist:
            generate_statistics()
            obj = CachedStats.objects.get(key='main')
            return Response(obj.data)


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
