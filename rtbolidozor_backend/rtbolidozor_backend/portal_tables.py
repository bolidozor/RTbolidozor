"""Tables of /portal/data/, for everybody who is signed in.

The biggest have millions of rows, so a page continues from the last row of the previous one (keyset pagination).
Page numbers would make the database read everything before the page, and count all rows.
"""
import json
from datetime import datetime, time, timedelta, timezone
from functools import reduce
from urllib.parse import urlencode

from django import forms
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models import Prefetch, Q
from django.urls import reverse
from django_q.models import Task

from . import jobs, reports, worker_state
from .models import TIME_SOURCES, Event, File, GmnMatch, GmnRecording, MultiStationEvent, Snapshot, Station
from .rating import rating

SIZE = 50
COUNT_EXACTLY = 200_000     # rows


def _value(row, path):
    return reduce(lambda value, name: value and getattr(value, name), path.split('__'), row)


def _time(value, spec='milliseconds'):
    return value.astimezone(timezone.utc).replace(tzinfo=None).isoformat(' ', spec) if value else ''


def _number(value, digits=2):
    return '' if value is None else f'{value:.{digits}f}'


def _admin(row):
    return reverse(f'admin:{row._meta.app_label}_{row._meta.model_name}_change', args=[row.pk])


class Column:
    def __init__(self, label, text, link=None, number=False, edit=False):
        """`edit` is for links to the administration; without a label the column is only the link."""
        self.label, self.text, self.link, self.number, self.edit = label, text, link, number, edit

    def cell(self, row, may_edit):
        text = self.text(row)
        has_link = self.link and text and (may_edit or not self.edit)
        return {'text': '' if text is None else text, 'link': self.link(row) if has_link else None,
                'number': self.number}


class Table:
    def __init__(self, title, rows, order, columns, day_field=None, choices=(), station=None, search=None, note='',
                 staff_only=False):
        """`order` is the field to sort by, newest first; ties are decided by the primary key.

        `choices` are (field, label, choices), `station` is a function of the rows and a station.
        """
        self.title, self.rows, self.order, self.columns, self.note = title, rows, order, columns, note
        self.day_field, self.choices, self.station, self.search = day_field, choices, station, search
        self.staff_only = staff_only

    def form(self, data):
        form = forms.Form(data)
        if self.station:
            form.fields['station'] = forms.ModelChoiceField(
                Station.objects.defer('metadata').order_by('identifier'), required=False, empty_label='All')
            form.fields['station'].label_from_instance = lambda station: station.pk
        for field, label, choices in self.choices:
            form.fields[field] = forms.ChoiceField(label=label, choices=[('', 'All'), *choices], required=False)
        if self.day_field:
            day = {'required': False, 'widget': forms.DateInput(attrs={'type': 'date'})}
            form.fields['from'] = forms.DateField(label='From', **day)
            form.fields['to'] = forms.DateField(label='To', **day)
        if self.search:
            form.fields['starts'] = forms.CharField(label=self.search, required=False, min_length=6, max_length=200)
        return form

    def filtered(self, given):
        rows = self.rows()
        if given.get('station'):
            rows = self.station(rows, given['station'])
        for field, _, _ in self.choices:
            if given.get(field):
                rows = rows.filter(**{field: given[field]})
        if given.get('from'):
            rows = rows.filter(**{f'{self.day_field}__gte': datetime.combine(given['from'], time(), timezone.utc)})
        if given.get('to'):
            end = datetime.combine(given['to'], time(), timezone.utc) + timedelta(days=1)
            rows = rows.filter(**{f'{self.day_field}__lt': end})
        if given.get('starts'):
            rows = rows.filter(**{f'{self.order}__startswith': given['starts']})
        return rows

    def _position(self, row):
        value = _value(row, self.order)
        return json.dumps([value.isoformat() if isinstance(value, datetime) else str(value), str(row.pk)])

    def _beyond(self, rows, position, side):
        """Rows after (`lt`, older) or before (`gt`, newer) a position; None when it makes no sense."""
        try:
            value, pk = json.loads(position)
            condition = Q(**{f'{self.order}__{side}': value}) | Q(**{self.order: value, f'pk__{side}': pk})
            # The first condition alone lets the database start at the right place of the index
            return rows.filter(**{f'{self.order}__{side}e': value}).filter(condition)
        except (ValueError, TypeError, ValidationError):
            return None

    def _count(self, rows, is_filtered):
        if is_filtered:
            return None
        with connection.cursor() as cursor:
            cursor.execute('SELECT reltuples::bigint FROM pg_class WHERE oid = %s::regclass', [f'"{rows.model._meta.db_table}"'])
            estimate = cursor.fetchone()[0]
        if estimate < COUNT_EXACTLY:
            return f'{rows.count():,} rows'
        return f'about {round(estimate, -4):,} rows'

    def page(self, data, user):
        form = self.form(data)
        given = {name: value for name, value in form.cleaned_data.items() if value} if form.is_valid() else {}
        rows = self.filtered(given)
        newest, oldest = (f'-{self.order}', '-pk'), (self.order, 'pk')
        found = older = newer = None
        if form.is_valid() and data.get('before') and (beyond := self._beyond(rows, data['before'], 'lt')) is not None:
            found = list(beyond.order_by(*newest)[:SIZE + 1])
            older, newer = len(found) > SIZE, True
            found = found[:SIZE]
        elif form.is_valid() and (data.get('after') or 'oldest' in data):
            beyond = self._beyond(rows, data['after'], 'gt') if data.get('after') else rows
            if beyond is not None:
                found = list(beyond.order_by(*oldest)[:SIZE + 1])
                older, newer = bool(data.get('after')), len(found) > SIZE
                found = found[:SIZE][::-1]
                if data.get('after') and not newer:
                    found = None            # the first page; show it full
        if not form.is_valid():
            found, older, newer = [], False, False
        elif not found:
            found = list(rows.order_by(*newest)[:SIZE + 1])
            older, newer = len(found) > SIZE, False
            found = found[:SIZE]
        kept = {name: data[name] for name in form.fields if data.get(name)}
        links = {}
        if newer:
            links['first'] = '?' + urlencode(kept)
            links['newer'] = '?' + urlencode({**kept, 'after': self._position(found[0])})
        if older:
            links['older'] = '?' + urlencode({**kept, 'before': self._position(found[-1])})
            links['last'] = '?' + urlencode({**kept, 'oldest': 1})
        model = rows.model._meta
        may_edit = user.is_staff and user.has_perm(f'{model.app_label}.change_{model.model_name}')
        columns = [column for column in self.columns if column.label or may_edit]
        return {'form': form, 'links': links, 'count': self._count(rows, bool(kept)), 'columns': columns,
                'rows': [[column.cell(row, may_edit) for column in columns] for row in found]}


def _multibolid_page(row):
    return f'/multibolid/{row.pk}' if row else None


def _head_echoes(match):
    """Of how many recordings; the report decides, the measurement made during matching covers what is not in it."""
    in_report = reports.heads(match.multibolid) if match.multibolid else {}
    if in_report is None:
        return 'no report yet'
    return sum(in_report.get(str(row.event_id), (None, row.head_measured))[1] for row in match.recordings.all())


def _stars(row):
    if row.status == 'cancelled':
        return ''
    found = rating(row)
    votes = found['votes']
    return f"{found['stars']:.1f} ★" + (f", {votes} vote{'s' if votes > 1 else ''}" if votes else '')


STATION = Column('Station', lambda row: row.station_id)

TABLES = {
    'multibolids': Table(
        'Multibolids',
        lambda: MultiStationEvent.objects.defer('metadata').prefetch_related(
            Prefetch('events', Event.objects.only('station_id', 'time_source')), 'gmn_matches__trajectory', 'votes'),
        'timestamp', [
            Column('Time (UTC)', lambda row: _time(row.timestamp), _multibolid_page),
            Column('Stars', _stars, lambda row: reverse('multibolid', args=[row.pk])),
            Column('Status', lambda row: row.get_status_display()),
            Column('Stations', lambda row: ', '.join(sorted({event.station_id for event in row.events.all()}))),
            Column('Cameras (GMN)', lambda row: ', '.join(
                f"{match.trajectory.shower or 'sporadic'}, {match.grade}" for match in row.gmn_matches.all())),
            Column('Changed', lambda row: _time(row.changed_at, 'minutes')),
            Column('', lambda row: 'Mark heads', lambda row: f"{reverse('marks')}?multibolid={row.pk}", edit=True),
            Column('', lambda row: 'Edit', _admin, edit=True),
        ], day_field='timestamp', choices=[('status', 'Status', MultiStationEvent.STATUS_CHOICES)],
        station=lambda rows, station: rows.filter(pk__in=MultiStationEvent.events.through.objects.filter(
            event__station=station).values('multistationevent_id'))),
    'meteors': Table(
        'Meteors',
        lambda: Event.objects.select_related('met_file').defer('metadata'),
        'obs_start_time', [
            Column('Station time (UTC)', lambda row: _time(row.obs_start_time)),
            Column('Corrected time (UTC)', lambda row: _time(row.corrected_start_time)),
            Column('Time source', lambda row: row.time_source),
            STATION,
            Column('Duration (s)', lambda row: _number(row.duration), number=True),
            Column('Magnitude', lambda row: _number(row.magnitude), number=True),
            Column('Frequency (Hz)', lambda row: _number(row.peak_frequency, 1), number=True),
            Column('File', lambda row: row.met_file and row.met_file.name, lambda row: row.met_file.link()),
            Column('', lambda row: 'Edit', _admin, edit=True),
        ], day_field='obs_start_time', station=lambda rows, station: rows.filter(station=station),
        choices=[('time_source', 'Time source', TIME_SOURCES)], note='Every recording of a meteor at one station.'),
    'gmn': Table(
        'GMN matches',
        lambda: GmnMatch.objects.select_related('trajectory', 'multibolid').defer('multibolid__metadata').prefetch_related(
            Prefetch('recordings', GmnRecording.objects.only('match_id', 'event_id', 'head_measured'))),
        'trajectory__time', [
            Column('Time (UTC)', lambda row: _time(row.trajectory.time)),
            Column('GMN trajectory', lambda row: row.pk, _admin, edit=True),
            Column('Shower', lambda row: row.trajectory.shower or 'sporadic'),
            Column('Grade', lambda row: row.grade),
            Column('Bolidozor recordings', lambda row: len(row.recordings.all()), number=True),
            Column('With head echo', _head_echoes, number=True),
            Column('Radio / GMN speed', lambda row: _number(row.speed_ratio, 3), number=True),
            Column('Time shift (s)', lambda row: _number(row.time_shift), number=True),
            Column('Multibolid', lambda row: 'Open' if row.multibolid_id else '', lambda row: f'/multibolid/{row.multibolid_id}'),
        ], day_field='trajectory__time', choices=[('grade', 'Grade', [(key, key) for key, _ in GmnMatch.GRADES])],
        note='One row is one GMN meteor. Each station has at most one recording of it.'),
    'snapshots': Table(
        'Snapshots',
        lambda: Snapshot.objects.filter(timestamp__isnull=False).select_related('snap_file').defer('metadata'),
        'timestamp', [
            Column('Start (UTC)', lambda row: _time(row.timestamp)),
            STATION,
            Column('Duration (s)', lambda row: _number(row.duration, 1), number=True),
            Column('File', lambda row: row.snap_file and row.snap_file.name, lambda row: row.snap_file.link()),
            Column('', lambda row: 'Edit', _admin, edit=True),
        ], day_field='timestamp', station=lambda rows, station: rows.filter(station=station)),
    'files': Table(
        'Files', File.objects.all, 'name', [
            Column('Name', lambda row: row.name, lambda row: row.link()),
            Column('Path', lambda row: str(row.file_path)),
            Column('Added (UTC)', lambda row: _time(row.created_at, 'seconds')),
            Column('Indexed', lambda row: 'yes' if row.indexed else 'no'),
        ], search='Name starts with', note='Sorted by name, which begins with the time of the recording.'),
    'stations': Table(
        'Stations', lambda: Station.objects.defer('metadata').select_related('observatory').defer('observatory__metadata'),
        'last_active', [
            Column('Station', lambda row: row.pk, _admin, edit=True),
            Column('Name', lambda row: row.name),
            Column('Observatory', lambda row: row.observatory_id),
            Column('Status', lambda row: row.get_status_display()),
            Column('Last snapshot (UTC)', lambda row: _time(row.last_active, 'minutes') if row.last_active.year > 2000 else 'never'),
        ], choices=[('status', 'Status', Station.STATUS_CHOICES)]),
    'tasks': Table(
        'Finished tasks', Task.objects.all, 'stopped', [
            Column('Ended (UTC)', lambda row: _time(row.stopped, 'seconds'), lambda row: reverse('task', args=[row.pk])),
            Column('Task', lambda row: jobs.title(row.func)),
            Column('Parameters', lambda row: worker_state.describe(row.args, row.kwargs)),
            Column('Result', lambda row: 'done' if row.success else 'failed'),
        ], day_field='stopped', choices=[('success', 'Result', [('True', 'done'), ('False', 'failed')])],
        note='Only the last 250 successful tasks are kept.', staff_only=True),
}
