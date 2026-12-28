import os
from datetime import datetime, timedelta, timezone

from django.contrib import admin
from django.contrib import messages
from django.contrib.auth.admin import UserAdmin
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import models
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django_q.tasks import async_task
from .gmn import raw_path
from .metadata import MetadataFormField
from .models import Announcement, Station, Observatory, BolidozorUser, Event, File, MultiStationEvent, Snapshot, CachedStats, ClockSegment, GmnMatch, GmnRecording, HeadMark, RecordingTime, TimeStatistics

from .notifications import announcement_recipients
from import_export.admin import ExportMixin, ImportExportModelAdmin
from import_export import resources


class MetadataAdmin(admin.ModelAdmin):
    formfield_overrides = {models.JSONField: {'form_class': MetadataFormField}}


class ComputedAdmin(MetadataAdmin):
    """Zaznam, ktery plni indexace a kalibrace: rucne se u nej meni jen metadata.

    Uklada se jen zmenene pole, takze dlouho otevreny formular neprepise novejsi vysledek kalibrace.
    """
    def get_readonly_fields(self, request, obj=None):
        if obj is None:
            return self.readonly_fields
        return [f.name for f in (*obj._meta.fields, *obj._meta.many_to_many) if f.name != 'metadata']

    def save_model(self, request, obj, form, change):
        if change:
            obj.save(update_fields=form.changed_data)
        else:
            super().save_model(request, obj, form, change)


# Resource třídy pro Import-Export
class ObservatoryResource(resources.ModelResource):
    class Meta:
        model = Observatory
        fields = ('identifier', 'name', 'location', 'latitude', 'longitude')


from import_export import resources, fields
from import_export.widgets import ForeignKeyWidget
from .models import Observatory, Station

class StationResource(resources.ModelResource):
    observatory_identifier = fields.Field(
        column_name='observatory_identifier',
        attribute='observatory',
        widget=ForeignKeyWidget(Observatory, 'identifier')
    )
    observatory_name = fields.Field(
        column_name='observatory_name',
        attribute='observatory__name'
    )
    observatory_location = fields.Field(
        column_name='observatory_location',
        attribute='observatory__location'
    )
    observatory_latitude = fields.Field(
        column_name='observatory_latitude',
        attribute='observatory__latitude'
    )
    observatory_longitude = fields.Field(
        column_name='observatory_longitude',
        attribute='observatory__longitude'
    )

    class Meta:
        model = Station
        fields = ('identifier', 'name', 'location', 'status', 'last_active',
                  'observatory_identifier', 'observatory_name', 'observatory_location', 
                  'observatory_latitude', 'observatory_longitude')



@admin.register(Observatory)
class ObservatoryAdmin(ExportMixin, MetadataAdmin):
    resource_class = ObservatoryResource
    search_help_text = ""
    list_display = ('identifier', 'name', 'location', 'latitude', 'longitude', 'station_count')
    search_fields = ('identifier', 'name', 'location')
    list_filter = ('location',)
    ordering = ('identifier',)

    def station_count(self, obj):
        return obj.stations.count()
    station_count.short_description = "Number of Stations"


@admin.register(Station)
class StationAdmin(ExportMixin, MetadataAdmin):
    resource_class = StationResource
    list_display = ('identifier', 'name', 'observatory', 'status', 'last_active', 'managed_by')
    search_help_text = ""
    search_fields = ('identifier', 'name', 'location', 'observatory__name')
    list_filter = ('status', 'observatory')
    ordering = ('identifier',)
    autocomplete_fields = ('observatory', 'managers')

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related('managers')

    @admin.display(description='Managers')
    def managed_by(self, station):
        return ', '.join(user.username for user in station.managers.all())


class ManagedStationInline(admin.TabularInline):
    model = Station.managers.through
    extra = 1
    autocomplete_fields = ('station',)
    verbose_name = 'managed station'
    verbose_name_plural = 'managed stations'


@admin.register(BolidozorUser)
class BolidozorUserAdmin(UserAdmin):
    list_display = ('username', 'email', 'first_name', 'last_name', 'stations', 'is_staff', 'date_joined')
    ordering = ('-date_joined',)
    fieldsets = (
        *UserAdmin.fieldsets,
        ('E-mails', {'fields': ('station_alerts', 'announcements')}),
        ('Profile', {'classes': ('collapse',), 'fields': (
            'phone_number', 'address', 'date_of_birth', 'profile_picture', 'bio', 'organization', 'website')}),
    )
    inlines = (ManagedStationInline,)

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related('managed_stations')

    def get_inlines(self, request, obj):
        return self.inlines if obj else ()

    @admin.display(description='Manages')
    def stations(self, user):
        return ', '.join(station.pk for station in user.managed_stations.all())


@admin.register(Announcement)
class AnnouncementAdmin(admin.ModelAdmin):
    """Zprava se nejdriv ulozi, pak se na strance s nahledem odesle."""
    list_display = ('subject', 'author', 'created_at', 'sent_at', 'delivered')
    filter_horizontal = ('stations',)
    readonly_fields = ('sent_at', 'delivered')
    change_form_template = 'admin/announcement_form.html'

    @admin.display(description='Delivered to')
    def delivered(self, announcement):
        return announcement.delivered_to.count() if announcement.pk else 0

    def get_readonly_fields(self, request, obj=None):
        # Odeslana zprava uz se nemeni, zbyvajici prijemci maji dostat stejnou
        sent = ('subject', 'body', 'stations') if obj and obj.sent_at else ()
        return (*sent, *self.readonly_fields)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.author = request.user
        super().save_model(request, obj, form, change)

    def get_urls(self):
        return [path('<int:pk>/send/', self.admin_site.admin_view(self.send), name='announcement_send'),
                *super().get_urls()]

    def response_add(self, request, obj, post_url_continue=None):
        return redirect('admin:announcement_send', obj.pk)

    def send(self, request, pk):
        announcement = get_object_or_404(Announcement, pk=pk)
        if not self.has_change_permission(request, announcement):
            raise PermissionDenied
        users = list(announcement_recipients(announcement))
        now = datetime.now(timezone.utc)
        # Druhe odeslani soucasne s prvnim by zpravu poslalo dvakrat
        sending = announcement.sent_at and now - announcement.sent_at < timedelta(minutes=10)
        if request.method == 'POST' and users and not sending and settings.MAIL_ENABLED:
            free = Announcement.objects.filter(pk=pk, sent_at=announcement.sent_at).update(sent_at=now)
            if free:
                async_task('rtbolidozor_backend.notifications.send_announcement', pk)
                messages.success(request, f'The message is being sent to {len(users)} people.')
            return redirect('admin:rtbolidozor_backend_announcement_changelist')
        return render(request, 'admin/announcement_send.html', {
            **self.admin_site.each_context(request), 'title': 'Send to station managers', 'opts': self.opts,
            'announcement': announcement, 'users': users, 'sending': sending, 'configured': bool(settings.MAIL_ENABLED)})


@admin.register(Event)
class EventAdmin(ComputedAdmin):
    list_display = ('id', 'station', 'obs_start_time', 'corrected_start_time', 'duration', 'magnitude')
    list_filter = ('station',)
    list_select_related = ('station',)
    ordering = ('-id',)
    raw_id_fields = ('met_file', 'raw_file')
    show_full_result_count = False


@admin.register(Snapshot)
class SnapshotAdmin(ComputedAdmin):
    list_display = ('id', 'station', 'timestamp', 'duration')
    list_filter = ('station',)
    list_select_related = ('station',)
    ordering = ('-id',)
    raw_id_fields = ('snap_file',)
    show_full_result_count = False


#admin.site.register(EventMetadata)

admin.site.register(File)


@admin.register(CachedStats)
class CachedStatsAdmin(admin.ModelAdmin):
    list_display = ('key', 'generated_at')
    actions = ['regenerate']

    @admin.action(description='Regenerate statistics')
    def regenerate(self, request, queryset):
        from .tasks import generate_statistics
        result = generate_statistics()
        self.message_user(request, result, messages.SUCCESS)


@admin.register(MultiStationEvent)
class MultiStationEventAdmin(ComputedAdmin):
    list_display = ('timestamp', 'status', 'created_at', 'changed_at')
    list_filter = ('status',)
    ordering = ('-timestamp',)
    raw_id_fields = ('events', 'replaced_by')


class GmnRecordingInline(admin.TabularInline):
    model = GmnRecording
    extra = 0
    raw_id_fields = ('event',)


@admin.register(GmnMatch)
class GmnMatchAdmin(admin.ModelAdmin):
    list_display = ('trajectory', 'time', 'shower', 'grade', 'stations', 'speed_ratio', 'time_shift', 'outside_optical')
    list_filter = ('grade', 'stations', 'outside_optical')
    list_select_related = ('trajectory',)
    ordering = ('-trajectory__time',)
    raw_id_fields = ('trajectory', 'multibolid')
    inlines = (GmnRecordingInline,)

    def time(self, obj):
        return obj.trajectory.time

    def shower(self, obj):
        return obj.trajectory.shower


@admin.register(TimeStatistics)
class TimeStatisticsAdmin(admin.ModelAdmin):
    list_display = ('station', 'hour', 'sample_offset', 'drift', 'system_offset', 'system_scatter',
                    'marks', 'marks_rejected', 'marks_on_utc', 'recordings', 'recordings_gps')
    list_filter = ('station', 'marks_on_utc')
    ordering = ('-hour', 'station')


@admin.register(ClockSegment)
class ClockSegmentAdmin(admin.ModelAdmin):
    list_display = ('station', 'start', 'end', 'mark_phase', 'last_correction', 'system_offset')
    list_filter = ('station',)
    ordering = ('-start_ms',)

    def start(self, obj):
        return datetime.fromtimestamp(obj.start_ms / 1000, timezone.utc)

    def end(self, obj):
        return datetime.fromtimestamp(obj.end_ms / 1000, timezone.utc)


@admin.register(RecordingTime)
class RecordingTimeAdmin(admin.ModelAdmin):
    list_display = ('name', 'correction', 'error', 'source', 'final', 'lo_disturbed')
    list_filter = ('source', 'final', 'station')
    search_fields = ('name',)
    ordering = ('-start_ms',)
    raw_id_fields = ('segment',)


class HeadMarkResource(resources.ModelResource):
    author = fields.Field(column_name='author', attribute='author__username')
    station = fields.Field(column_name='station', attribute='event__station_id')
    file = fields.Field(column_name='file')

    class Meta:
        model = HeadMark
        fields = ('id', 'event', 'station', 'file', 'author', 'kind', 'sure', 'points', 'origin', 'view', 'result', 'fits', 'created_at')

    def dehydrate_file(self, mark):
        path = raw_path(mark.event)
        return path and os.path.basename(path)


@admin.register(HeadMark)
class HeadMarkAdmin(ExportMixin, admin.ModelAdmin):
    """Znacky delaji lide na /portal/marks/, tady se jen prohlizeji, exportuji a mazou."""
    resource_classes = [HeadMarkResource]
    list_display = ('created_at', 'author', 'station', 'kind', 'sure', 'origin', 'status', 'fits')
    list_filter = ('kind', 'sure', 'origin', 'fits', 'event__station')
    list_select_related = ('author', 'event')
    ordering = ('-created_at',)

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('author', 'event__raw_file', 'event__met_file')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description='Station')
    def station(self, mark):
        return mark.event.station_id

    @admin.display(description='Measured')
    def status(self, mark):
        return (mark.result or {}).get('status', '')
