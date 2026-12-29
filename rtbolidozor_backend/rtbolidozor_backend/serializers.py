from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from .models import GmnMatch, GmnRecording, GmnTrajectory, Observatory, Station, BolidozorUser, Snapshot, File, MultiStationEvent, Event, TimeStatistics
from . import gmn, reports
from .rating import rating
from .snapshot_times import shown_time



class MetadataField(serializers.JSONField):
    """Prazdna metadata jsou v API vzdy {}."""
    def __init__(self, **kwargs):
        super().__init__(read_only=True, **kwargs)

    def get_attribute(self, instance):
        return super().get_attribute(instance) or {}


class StationSerializer(serializers.ModelSerializer):
    # Meta class to specify the model and fields to be used in the serializer
    class Meta:
        model = Station
        fields = [
            'identifier',
            'name',
            'location',
            'observatory',
            'status',
        ]


class StationWithMetadataSerializer(StationSerializer):
    """Pro vypisy stanic. U udalosti by se metadata stanice opakovala v kazdem radku."""
    metadata = MetadataField()

    class Meta(StationSerializer.Meta):
        fields = [*StationSerializer.Meta.fields, 'metadata']


class ObservatorySerializer(serializers.ModelSerializer):
    stations = serializers.SerializerMethodField()
    metadata = MetadataField()
    #stations = StationSerializer(many=True, read_only=True)
    class Meta:
        model = Observatory
        fields = [
            'identifier',
            'name',
            'location',
            'latitude',
            'longitude',
            'stations',
            'metadata',
        ]
    
    def get_stations(self, obj):
        stations = obj.stations.order_by('name', 'status')
        return StationWithMetadataSerializer(stations, many=True).data

class FileSerializer(serializers.ModelSerializer):
    class Meta:
        model = File
        fields = ['id', 'name', 'link']


class SnapshotSerializer(serializers.ModelSerializer):
    snap_file = FileSerializer()
    metadata = MetadataField()

    class Meta:
        model = Snapshot
        fields = ['id', 'snap_file', 'station', 'timestamp', 'duration', 'metadata']

    def to_representation(self, snapshot):
        data = super().to_representation(snapshot)
        start, data['duration'] = shown_time(snapshot)
        data['timestamp'] = self.fields['timestamp'].to_representation(start) if start else None
        return data


class EventSerializer(serializers.ModelSerializer):
    station = StationSerializer()
    met_file = FileSerializer()
    raw_file = FileSerializer()
    metadata = MetadataField()

    class Meta:
        model = Event
        fields = ['id', 'obs_start_time', 'corrected_start_time', 'time_source', 'time_error', 'peak_frequency', 'magnitude', 'duration', 'station', 'met_file', 'raw_file', 'metadata']



class GmnTrajectorySerializer(serializers.ModelSerializer):
    class Meta:
        model = GmnTrajectory
        exclude = ['downloaded_at']


class GmnRecordingSerializer(serializers.ModelSerializer):
    station = serializers.CharField(source='event.station_id')
    curve = serializers.SerializerMethodField(help_text="Expected Doppler shift of the head: [seconds from the reflection, Hz, inside the optical path]")
    signal_path = serializers.SerializerMethodField(help_text="Kilometres from GRAVES over the reflection point to the station")

    class Meta:
        model = GmnRecording
        fields = ['event', 'station', 'reflection_time', 'distance', 'height', 'azimuth', 'elevation',
                  'head_measured', 'speed_ratio', 'time_shift', 'signal_path', 'curve']

    def get_curve(self, recording):
        if not self.context.get('curves', True):
            return []
        observatory = recording.event.station.observatory
        return gmn.curve(recording.match, recording, gmn.position(observatory))

    def get_signal_path(self, recording):
        if not self.context.get('curves', True):
            return None
        return round(gmn.signal_path(recording.match, recording, gmn.position(recording.event.station.observatory)), 1)


class GmnMatchSerializer(serializers.ModelSerializer):
    trajectory = GmnTrajectorySerializer()
    recordings = GmnRecordingSerializer(many=True)

    class Meta:
        model = GmnMatch
        fields = ['trajectory', 'multibolid', 'grade', 'stations', 'speed_ratio', 'time_shift', 'outside_optical',
                  'optical_lead', 'changed_at', 'recordings']


class MultiStationEventSerializer(serializers.ModelSerializer):
    events = EventSerializer(many=True)
    gmn = GmnMatchSerializer(source='gmn_matches', many=True)
    metadata = MetadataField()

    class Meta:
        model = MultiStationEvent
        fields = ['id', 'timestamp', 'status', 'changed_at', 'metadata', 'events', 'gmn']


class MultiStationEventWithDopplerSerializer(MultiStationEventSerializer):
    """S poctem zmerenych stanic, ktery se cte z uloziste; jen kdyz si o nej web rekne."""
    doppler_stations = serializers.SerializerMethodField(
        help_text="At how many stations the head echo was measured, null until the report is made")

    rating = serializers.SerializerMethodField(
        help_text="Stars from 0 to 5: the automatic rating, which counts as two votes, together with votes of people")

    class Meta(MultiStationEventSerializer.Meta):
        fields = MultiStationEventSerializer.Meta.fields + ['doppler_stations', 'rating']

    def get_doppler_stations(self, multibolid) -> int | None:
        return reports.head_stations(multibolid)

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_rating(self, multibolid):
        return rating(multibolid)


class MultiStationEventDetailSerializer(MultiStationEventWithDopplerSerializer):
    """Jeden multibolid; jen u nej se na ulozisti hleda report."""
    report = serializers.SerializerMethodField(help_text="Address of report.json with the measurements, null until it is made")
    recording_lengths = serializers.SerializerMethodField(
        help_text="Seconds of the whole recording by event id, longer than the duration of the echo")

    class Meta(MultiStationEventWithDopplerSerializer.Meta):
        fields = MultiStationEventWithDopplerSerializer.Meta.fields + ['report', 'recording_lengths']

    def get_report(self, multibolid):
        return reports.link(multibolid)

    def get_recording_lengths(self, multibolid) -> dict[str, float]:
        return reports.lengths(multibolid.events.all())


class TimeStatisticsSerializer(serializers.ModelSerializer):
    class Meta:
        model = TimeStatistics
        fields = ['station', 'hour', 'sample_offset', 'sample_scatter', 'drift', 'system_offset', 'system_scatter',
                  'marks', 'marks_rejected', 'marks_on_utc', 'recordings', 'recordings_gps']
