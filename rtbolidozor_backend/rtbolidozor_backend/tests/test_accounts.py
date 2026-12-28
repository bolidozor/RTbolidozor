import smtplib
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

from django.core import mail
from django.test import TestCase, override_settings

from rtbolidozor_backend import notifications
from rtbolidozor_backend.models import Announcement, BolidozorUser, Observatory, Station

GITHUB = {'github': {'SCOPE': ['user:email'], 'APPS': [{'client_id': 'id', 'secret': 'tajne'}]}}
HOST = {'HTTP_HOST': 'rtbolidozor.astro.cz'}


def run_now(func, *args):
    return getattr(notifications, func.rsplit('.', 1)[1])(*args)


class Base(TestCase):
    def setUp(self):
        self.observatory = Observatory.objects.create(
            identifier='OBS', name='OBS', location='', latitude=49, longitude=14)
        for name in 'AB':
            Station.objects.create(identifier=name, name=name, location='x', observatory=self.observatory, status='active')
        self.manager = BolidozorUser.objects.create_user('jana', 'jana@example.org')
        self.a = Station.objects.get(pk='A')
        self.a.managers.add(self.manager)


@override_settings(SOCIALACCOUNT_PROVIDERS=GITHUB, GITHUB_CLIENT_ID='id')
class GitHubSignInTest(Base):
    def github(self, uid=7, login='petr', email='petr@example.org', verified=True, process='login', state=None):
        start = self.client.post(f'/portal/account/github/login/?process={process}', **HOST)
        query = parse_qs(urlparse(start['Location']).query)
        self.assertEqual(query['redirect_uri'], ['https://rtbolidozor.astro.cz/account/github/login/callback/'])
        self.assertEqual(query['scope'], ['user:email'])

        def answer(data):
            return Mock(status_code=200, json=lambda: data, headers={'content-type': 'application/json'})

        def get(url, **kwargs):
            if url.endswith('/emails'):
                return answer([{'email': 'jiny@example.org', 'primary': False, 'verified': True},
                               {'email': email, 'primary': True, 'verified': verified}][0 if verified else 1:])
            return answer({'id': uid, 'login': login, 'name': 'Petr Novák', 'email': 'verejny@example.org'})

        with patch('requests.Session.request', return_value=answer({'access_token': 'x', 'token_type': 'bearer'})), \
                patch('requests.Session.get', side_effect=get):
            return self.client.get('/account/github/login/callback/',
                                   {'code': 'c', 'state': state or query['state'][0]}, **HOST)

    def signed_in(self):
        pk = self.client.session.get('_auth_user_id')
        return pk and BolidozorUser.objects.get(pk=pk)

    def test_new_account_can_do_nothing(self):
        self.assertRedirects(self.github(), '/portal/', fetch_redirect_response=False)
        user = self.signed_in()
        self.assertEqual((user.username, user.email), ('petr', 'petr@example.org'))
        self.assertFalse(user.is_staff or user.is_superuser or user.has_usable_password())
        self.assertFalse(user.get_all_permissions())
        self.assertContains(self.client.get('/portal/account/'), 'No station is assigned')
        for station in 'AB':
            self.assertEqual(self.client.post(f'/portal/account/station/{station}/', {'name': 'x'}).status_code, 404)
        self.assertEqual(self.client.get('/portal/admin/').status_code, 302)

    def test_same_person_comes_back_and_address_follows(self):
        self.github()
        first = self.signed_in()
        self.client.logout()
        self.github(login='petr-novy', email='novy@example.org')
        self.assertEqual(self.signed_in(), first)
        self.assertEqual(self.signed_in().email, 'novy@example.org')

    def test_same_name_or_address_is_not_the_same_person(self):
        root = BolidozorUser.objects.create_superuser('petr', 'root@example.org', 'heslo')
        self.github(email='root@example.org')
        self.assertIsNone(self.signed_in())
        self.assertContains(self.client.get('/portal/account/'), 'already is an account')
        self.github()
        self.assertNotIn(self.signed_in(), (None, root))
        self.assertNotEqual(self.signed_in().username, 'petr')

    def test_unverified_address_is_not_used(self):
        self.github(verified=False)
        self.assertEqual(self.signed_in().email, '')

    def test_wrong_state_is_refused(self):
        self.github(state='cizi')
        self.assertIsNone(self.signed_in())

    def test_admin_connects_github(self):
        root = BolidozorUser.objects.create_superuser('root', 'root@example.org', 'heslo')
        self.client.force_login(root, 'django.contrib.auth.backends.ModelBackend')
        self.assertContains(self.client.get('/portal/account/'), 'Connect GitHub')
        self.assertRedirects(self.github(process='connect'), '/portal/account/', fetch_redirect_response=False)
        self.client.logout()
        self.github()
        self.assertEqual(self.signed_in(), root)
        self.assertEqual(self.signed_in().email, 'root@example.org')

    def test_only_github_opens_an_account(self):
        for url in ('/portal/account/signup/', '/portal/account/password/reset/'):
            self.assertEqual(self.client.get(url).status_code, 404, url)
        data = {'username': 'x', 'password': 'dlouhe-heslo-1', 'email': 'x@example.org'}
        self.assertEqual(self.client.post('/api/v1/users/', data).status_code, 403)
        self.assertEqual(self.client.post('/api/v1/users/reset_password/', {'email': 'jana@example.org'}).status_code, 403)
        self.manager.set_password('heslo')
        self.manager.save()
        token = self.client.post('/api/v1/token/login/', {'username': 'jana', 'password': 'heslo'})
        self.assertIn('auth_token', token.json())


class StationPagesTest(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.manager, 'django.contrib.auth.backends.ModelBackend')

    def save(self, station='A', **changes):
        data = {'name': 'A', 'location': 'x', 'metadata': 'null', 'mode': 'automatic', **changes}
        response = self.client.post(f'/portal/account/station/{station}/', data)
        self.a.refresh_from_db()
        return response

    def test_manager_edits_only_own_stations(self):
        self.assertContains(self.client.get('/portal/account/'), '/portal/account/station/A/')
        self.assertNotContains(self.client.get('/portal/account/'), '/portal/account/station/B/')
        self.assertEqual(self.save(name='Nová', metadata='{"anténa": "yagi"}').status_code, 302)
        self.assertEqual((self.a.name, self.a.metadata, self.a.status), ('Nová', {'anténa': 'yagi'}, 'active'))
        self.assertEqual(self.save('B', name='cizi').status_code, 404)
        self.a.managers.clear()
        self.assertEqual(self.save(name='cizi').status_code, 404)

    def test_mode(self):
        self.save(mode='maintenance')
        self.assertEqual(self.a.status, 'maintenance')
        self.save(mode='automatic')
        self.assertEqual(self.a.status, 'offline')
        self.assertEqual(self.save(mode='replaced').status_code, 200)
        Station.objects.filter(pk='A').update(status='replaced')
        self.save(mode='automatic', name='Jiná')
        self.assertEqual((self.a.name, self.a.status), ('Jiná', 'replaced'))

    def test_saving_keeps_newer_results_and_protected_fields(self):
        real_save = Station.save

        def save(station, **kwargs):
            Station.objects.filter(pk='A').update(status='error')      # the status task in between
            real_save(station, **kwargs)
        with patch.object(Station, 'save', save):
            self.save(name='Nová', mark_threshold='9', observatory='X', managers='')
        self.assertEqual((self.a.name, self.a.status, self.a.mark_threshold), ('Nová', 'error', 3))
        self.assertEqual(self.a.managers.count(), 1)

    def test_invalid_metadata(self):
        for text in ('[1]', '{', '{"a": NaN}'):
            response = self.save(name='', metadata=text)
            self.assertEqual(response.status_code, 200, text)
            self.assertIn('metadata', response.context['form'].errors)
        self.assertIsNone(self.a.metadata)

    def test_anonymous_is_sent_to_sign_in(self):
        self.client.logout()
        self.assertRedirects(self.client.get('/portal/account/station/A/'), '/portal/account/?next=/portal/account/station/A/')
        self.assertEqual(self.client.post('/portal/account/settings/').status_code, 302)

    def test_managers_are_not_public(self):
        self.client.logout()
        for url in ('stations/', 'station/A/', 'observatories/', 'observatory/OBS/stations/'):
            text = self.client.get(f'/api/v1/{url}').content.decode()
            self.assertNotIn('jana', text, url)
            self.assertNotIn('manager', text, url)


@override_settings(MAIL_ENABLED=True, SITE_URL='https://rtbolidozor.astro.cz')
@patch('rtbolidozor_backend.notifications.async_task', side_effect=run_now)
class AlertTest(Base):
    now = datetime.now(timezone.utc)

    def check(self, status, hours, station='A'):
        Station.objects.filter(pk=station).update(status=status)
        mail.outbox.clear()
        with patch('rtbolidozor_backend.notifications.ALERT_LIFETIME', timedelta(days=9)):
            notifications.check_alerts(self.now + timedelta(hours=hours))
        return [m.subject for m in mail.outbox]

    def test_problem_and_recovery(self, _):
        self.assertEqual(self.check('active', 0), [])
        self.assertEqual(self.check('error', 1), ['A has a problem: error'])
        self.assertEqual(self.check('offline', 20), [])
        self.assertEqual(self.check('active', 21), ['A works again'])
        self.assertEqual(self.check('error', 22), [])       # too soon after the last one
        self.assertEqual(self.check('active', 23), [])
        self.assertEqual(self.check('inactive', 24), [])
        self.assertEqual(self.check('inactive', 28), ['A has a problem: inactive'])

    def test_first_status_and_maintenance_are_quiet(self, _):
        self.assertEqual(self.check('offline', 0), [])
        self.assertEqual(self.check('active', 1), ['A works again'])
        self.assertEqual(self.check('maintenance', 10), [])
        self.assertEqual(self.check('offline', 20), [])

    def test_only_willing_managers_get_their_own_message(self, _):
        others = [BolidozorUser.objects.create_user(name, email, **more) for name, email, more in (
            ('petr', 'petr@example.org', {}), ('ne', 'ne@example.org', {'station_alerts': False}),
            ('bez', '', {}), ('pryc', 'pryc@example.org', {'is_active': False}))]
        self.a.managers.add(*others)
        self.check('active', 0)
        self.check('error', 1)
        self.assertEqual(sorted(m.to for m in mail.outbox), [['jana@example.org'], ['petr@example.org']])
        self.assertIn('https://rtbolidozor.astro.cz/portal/account/station/A/', mail.outbox[0].body)

    def test_unsubscribe(self, _):
        self.check('active', 0)
        self.check('error', 1)
        link = mail.outbox[0].extra_headers['List-Unsubscribe'].strip('<>')
        self.assertIn(link, mail.outbox[0].body)
        self.assertIn(f'List-Unsubscribe: <{link}>'.encode(), mail.outbox[0].message().as_bytes())
        url = urlparse(link).path
        self.assertContains(self.client.get(url), 'Do you want')
        self.manager.refresh_from_db()
        self.assertTrue(self.manager.station_alerts)
        self.client.post(url, {'List-Unsubscribe': 'One-Click'})
        self.manager.refresh_from_db()
        self.assertFalse(self.manager.station_alerts)
        self.assertTrue(self.manager.announcements)
        self.assertEqual(self.client.post(url[:-3] + 'xx/').status_code, 404)

    def test_failures(self, _):
        send = lambda when=None: notifications.send_alert(self.manager.pk, 'A', 'error', when or datetime.now(timezone.utc))
        with patch('rtbolidozor_backend.notifications.LongHeaderMessage.send') as mock:
            mock.side_effect = smtplib.SMTPRecipientsRefused({'x': (550, b'unknown')})
            self.assertEqual(send(), 'refused')
            for error in (ConnectionRefusedError(), smtplib.SMTPRecipientsRefused({'x': (451, b'later')}),
                          smtplib.SMTPAuthenticationError(535, b'bad')):
                mock.side_effect = error
                with self.assertRaises(type(error)):
                    send()      # django-q tries again in an hour
            self.assertEqual(send(datetime.now(timezone.utc) - timedelta(hours=25)), 'skipped: too old')

    def test_nothing_is_queued_without_smtp(self, async_task):
        with override_settings(MAIL_ENABLED=False):
            self.check('active', 0)
            self.check('error', 1)
        async_task.assert_not_called()
        self.assertEqual(self.check('error', 20), [])


@override_settings(MAIL_ENABLED=True)
class AnnouncementTest(Base):
    def setUp(self):
        super().setUp()
        self.petr = BolidozorUser.objects.create_user('petr', 'petr@example.org')
        Station.objects.get(pk='B').managers.add(self.petr, self.manager)
        BolidozorUser.objects.create_user('nikdo', 'nikdo@example.org')
        self.root = BolidozorUser.objects.create_superuser('root', 'root@example.org')
        self.client.force_login(self.root, 'django.contrib.auth.backends.ModelBackend')
        patcher = patch('rtbolidozor_backend.admin.async_task', side_effect=run_now)
        self.async_task = patcher.start()
        self.addCleanup(patcher.stop)

    def create(self, *stations):
        response = self.client.post('/portal/admin/rtbolidozor_backend/announcement/add/',
                                    {'subject': 'Údržba', 'body': 'Zítra & pozítří', 'stations': stations})
        return response['Location']

    def test_preview_then_send_once(self):
        url = self.create()
        page = self.client.get(url)
        self.assertContains(page, 'Send to 2 people')
        self.assertContains(page, 'petr@example.org')
        self.assertNotContains(page, 'nikdo@example.org')
        self.assertEqual(mail.outbox, [])
        self.client.post(url)
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ['jana@example.org', 'petr@example.org'])
        self.assertIn('Zítra & pozítří', mail.outbox[0].body)
        self.client.post(url)
        self.assertEqual(len(mail.outbox), 2)
        change = self.client.get(url.replace('send/', 'change/'))
        self.assertNotContains(change, '<textarea')

    def test_chosen_stations_and_those_left(self):
        url = self.create('B')
        real = notifications.send_to

        def fail_for_petr(user, *args):
            if user == self.petr:
                raise smtplib.SMTPServerDisconnected()
            real(user, *args)
        with patch('rtbolidozor_backend.notifications.send_to', fail_for_petr):
            self.client.post(url)
        self.assertEqual([m.to for m in mail.outbox], [['jana@example.org']])
        Announcement.objects.update(sent_at=datetime.now(timezone.utc) - timedelta(minutes=11))
        self.client.post(url)
        self.assertEqual([m.to for m in mail.outbox][1:], [['petr@example.org']])

    def test_only_permitted_staff(self):
        url = self.create()
        self.petr.is_staff = True
        self.petr.save()
        self.client.force_login(self.petr, 'django.contrib.auth.backends.ModelBackend')
        self.assertEqual(self.client.post(url).status_code, 403)
        self.async_task.assert_not_called()

    def test_admin_pages(self):
        for url in ('bolidozoruser/', f'bolidozoruser/{self.petr.pk}/change/', 'bolidozoruser/add/',
                    'station/', 'station/A/change/', 'announcement/'):
            self.assertEqual(self.client.get(f'/portal/admin/rtbolidozor_backend/{url}').status_code, 200, url)
