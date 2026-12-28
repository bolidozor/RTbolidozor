import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import Permission
from django.test import SimpleTestCase, TestCase
from rest_framework.authtoken.models import Token

from rtbolidozor_backend import multibolids
from rtbolidozor_backend.metadata import MAX_BYTES, combine
from rtbolidozor_backend.models import BolidozorUser, Event, File, MultiStationEvent, Observatory, Snapshot, Station
from rtbolidozor_backend.tasks import save_indexed

from .test_multibolids import T0


class CombineTest(SimpleTestCase):
    def test_keeps_all_keys_and_prefers_the_first(self):
        self.assertEqual(combine({'a': 1, 'n': {'x': 1}}, {'a': 2, 'b': 3, 'n': {'x': 9, 'y': 2}}),
                         {'a': 1, 'b': 3, 'n': {'x': 1, 'y': 2}})
        self.assertEqual(combine(None, {'b': 3}), {'b': 3})


class MetadataTest(TestCase):
    def setUp(self):
        self.observatory = Observatory.objects.create(
            identifier='OBS', name='OBS', location='', latitude=0, longitude=0)
        for name in 'ABCDE':
            Station.objects.create(identifier=name, name=name, observatory=self.observatory)
        self.writer = BolidozorUser.objects.create_user('writer')
        self.writer.user_permissions.set(Permission.objects.filter(codename__in=[
            'change_event', 'change_multistationevent', 'change_station', 'change_observatory', 'change_snapshot']))
        self.token = Token.objects.create(user=self.writer).key

    def event(self, station, seconds):
        when = T0 + timedelta(seconds=seconds)
        return Event.objects.create(station_id=station, obs_start_time=when, corrected_start_time=when,
                                    time_source='gps', duration=5)

    def recompute(self):
        multibolids.recompute(T0 - timedelta(hours=1), T0 + timedelta(hours=1))

    def send(self, method, kind, identifier, data, token=None):
        return getattr(self.client, method)(
            f'/api/v1/metadata/{kind}/{identifier}/', data if isinstance(data, str) else json.dumps(data),
            content_type='application/json', HTTP_AUTHORIZATION=f'Token {token or self.token}')

    def test_every_kind_can_be_written_and_read(self):
        event = self.event('A', 0)
        rows = {'event': event, 'station': Station.objects.get(pk='A'), 'observatory': self.observatory,
                'multiStationEvent': MultiStationEvent.objects.create(timestamp=T0),
                'snapshot': Snapshot.objects.create(station_id='A', timestamp=T0, duration=60)}
        for kind, row in rows.items():
            url = f'/api/v1/metadata/{kind}/{row.pk}/'
            self.assertEqual(self.client.get(url).json(), {})
            self.assertEqual(self.send('patch', kind, row.pk, {'note': 'žlutý', 'fit': {'v': 59.1, 'h': 98}}).status_code, 200)
            changed = self.send('patch', kind, row.pk, {'fit': {'h': None}, 'tag': ['x']})
            self.assertEqual(changed.json(), {'note': 'žlutý', 'fit': {'v': 59.1}, 'tag': ['x']})
            self.assertEqual(self.client.get(url).json(), changed.json())
        for url, find in (('events/', lambda d: d['results'][0]), ('multiStationEvent/', lambda d: d['results'][0]),
                          ('stations/', lambda d: next(s for s in d if s['identifier'] == 'A')),
                          ('observatories/', lambda d: d[0]),
                          ('snapshots/20260812T200000/', lambda d: d[0]['snapshots'][0])):
            self.assertEqual(find(self.client.get(f'/api/v1/{url}').json())['metadata']['note'], 'žlutý', url)
        # Metadata stanice se neopakuji u kazde udalosti
        self.assertNotIn('metadata', self.client.get('/api/v1/events/').json()['results'][0]['station'])
        self.assertEqual(self.send('put', 'event', event.pk, {}).json(), {})
        event.refresh_from_db()
        self.assertIsNone(event.metadata)

    def test_only_permitted_users_write(self):
        event = self.event('A', 0)
        url = f'/api/v1/metadata/event/{event.pk}/'
        self.assertEqual(self.client.patch(url, {'a': 1}, content_type='application/json').status_code, 401)
        # Zaregistrovat se muze kdokoli
        registered = Token.objects.create(user=BolidozorUser.objects.create_user('anyone')).key
        self.assertEqual(self.send('patch', 'event', event.pk, {'a': 1}, registered).status_code, 403)
        self.writer.user_permissions.remove(Permission.objects.get(codename='change_station'))
        self.assertEqual(self.send('patch', 'station', 'A', {'a': 1}).status_code, 403)
        self.assertEqual(self.client.get(url).json(), {})

    def test_refuses_what_cannot_be_stored(self):
        event = self.event('A', 0)
        half = {'a': 'x' * (MAX_BYTES * 2 // 3)}
        for data in ([1], 'null', '{"a": NaN}', '{"a": "\\u0000"}', '{"a": "\\ud800"}', '{', {'a': 'x' * MAX_BYTES}):
            self.assertEqual(self.send('patch', 'event', event.pk, data).status_code, 400, str(data)[:30])
        self.assertEqual(self.send('patch', 'event', event.pk, half).status_code, 200)
        self.assertEqual(self.send('patch', 'event', event.pk, {'b': half['a']}).status_code, 400)
        self.assertEqual(self.send('put', 'event', event.pk, {'a': '\\u0000'}).status_code, 200)
        for kind, identifier in (('event', 0), ('event', 'x'), ('multiStationEvent', 'x'), ('user', 1)):
            self.assertEqual(self.client.get(f'/api/v1/metadata/{kind}/{identifier}/').status_code, 404)

    def test_indexing_keeps_what_was_written_meanwhile(self):
        event = self.event('A', 0)
        stale = Event.objects.get(pk=event.pk)
        self.send('patch', 'event', event.pk, {'note': 'x'})
        Event.objects.filter(pk=event.pk).update(time_error=.01)
        stale.magnitude = 7
        save_indexed(stale, 'magnitude')
        event.refresh_from_db()
        self.assertEqual((event.metadata, event.magnitude, event.time_error), ({'note': 'x'}, 7, .01))
        new = Event(station_id='A', obs_start_time=T0, met_file=File.objects.create(name='f', hash=''))
        save_indexed(new, 'magnitude')
        self.assertEqual(Event.objects.get(pk=new.pk).met_file.name, 'f')

    def test_calibration_keeps_what_was_written_meanwhile(self):
        events = [self.event(s, i / 3) for i, s in enumerate('ABCD')]
        self.recompute()
        multibolid = MultiStationEvent.objects.get()
        Event.objects.filter(pk=events[0].pk).update(corrected_start_time=T0 + timedelta(seconds=100))
        real = multibolids.group_events

        def group_events(rows):
            # Zapis prijde ve chvili, kdy uz jsou multibolidy nactene
            self.assertEqual(self.send('patch', 'multiStationEvent', multibolid.pk, {'note': 'x'}).status_code, 200)
            return real(rows)

        with patch.object(multibolids, 'group_events', group_events):
            self.recompute()
        multibolid.refresh_from_db()
        self.assertEqual((multibolid.metadata, multibolid.events.count()), ({'note': 'x'}, 3))

    def test_merged_multibolid_brings_its_metadata(self):
        first = [self.event(s, 0) for s in 'ABC']
        self.recompute()
        older = MultiStationEvent.objects.get()
        second = [self.event(s, 50) for s in 'CDE']
        self.recompute()
        newer = MultiStationEvent.objects.exclude(pk=older.pk).get()
        self.send('patch', 'multiStationEvent', older.pk, {'a': 1, 'both': 'older'})
        self.send('patch', 'multiStationEvent', newer.pk, {'b': 2, 'both': 'newer'})
        for event, seconds in ((second[1], 1), (second[2], 1), (first[0], 300)):
            Event.objects.filter(pk=event.pk).update(corrected_start_time=T0 + timedelta(seconds=seconds))
        self.recompute()
        older.refresh_from_db()
        newer.refresh_from_db()
        self.assertEqual(newer.replaced_by, older)
        self.assertEqual(older.metadata, {'a': 1, 'b': 2, 'both': 'older'})
        self.assertEqual(newer.metadata, {'b': 2, 'both': 'newer'})
        # Zapis na starou adresu patri multibolidu, ktery ji nahradil
        self.send('patch', 'multiStationEvent', newer.pk, {'c': 3})
        older.refresh_from_db()
        self.assertEqual(older.metadata['c'], 3)

    def test_admin_changes_only_metadata_of_computed_records(self):
        self.client.force_login(BolidozorUser.objects.create_superuser('root', password='x'))
        for s in 'ABC':
            self.event(s, 0)
        self.recompute()
        multibolid = MultiStationEvent.objects.get()
        snapshot = Snapshot.objects.create(station_id='A', timestamp=T0)
        for row in (Event.objects.first(), multibolid, snapshot, Station.objects.get(pk='A'), self.observatory):
            name = row._meta.model_name
            self.assertEqual(self.client.get(f'/portal/admin/rtbolidozor_backend/{name}/').status_code, 200)
            type(row).objects.filter(pk=row.pk).update(metadata={'note': 'žlutý'})
            self.assertContains(self.client.get(f'/portal/admin/rtbolidozor_backend/{name}/{row.pk}/change/'), 'žlutý')
        for row in (Event.objects.first(), multibolid, snapshot):
            url = f'/portal/admin/rtbolidozor_backend/{row._meta.model_name}/{row.pk}/change/'
            self.assertEqual(self.client.post(url, {'metadata': '[1]'}).status_code, 200)
            self.assertEqual(self.client.post(url, {'metadata': '{"a": 1}'}).status_code, 302)
            row.refresh_from_db()
            self.assertEqual(row.metadata, {'a': 1})
        self.assertEqual(multibolid.events.count(), 3)
