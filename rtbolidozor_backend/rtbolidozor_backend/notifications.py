"""E-maily spravcum stanic: upozorneni na stav stanice a hromadne zpravy.

Kazdy prijemce dostane vlastni zpravu s vlastnim odkazem na odhlaseni, takze se
prijemci navzajem nevidi. Posila se na pozadi pres django-q.
"""
import email.policy
import logging
import smtplib
from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.core import signing
from django.core.mail import EmailMessage
from django.db.models import Q
from django.template.loader import render_to_string
from django.urls import reverse
from django_q.tasks import async_task

from .models import Announcement, BolidozorUser, Station
from .station_status import PROBLEM_STATUSES

logger = logging.getLogger(__name__)

ALERT_INTERVAL = timedelta(hours=6)     # nejvys jedno upozorneni na stanici, aby kolisani nezahltilo schranky
ALERT_LIFETIME = timedelta(hours=24)    # starsi upozorneni, ktere se nepodarilo odeslat, uz nema smysl

KINDS = ('station_alerts', 'announcements')     # pole uzivatele, ktera e-maily vypinaji
UNSUBSCRIBE_SALT = 'rtbolidozor.unsubscribe'


def unsubscribe_token(user, kind):
    return signing.dumps([kind, str(user.pk)], salt=UNSUBSCRIBE_SALT)


def read_unsubscribe_token(token):
    try:
        kind, pk = signing.loads(token, salt=UNSUBSCRIBE_SALT)
    except signing.BadSignature:
        return None
    return (kind, pk) if kind in KINDS else None


def recipients(kind):
    return BolidozorUser.objects.filter(is_active=True, **{kind: True}).exclude(email='')


class LongHeaderMessage(EmailMessage):
    """Odkaz v List-Unsubscribe se nesmi zalomit ani zakodovat, postovni programy by ho nenasly."""
    def message(self, *, policy=email.policy.default):
        return super().message(policy=policy.clone(max_line_length=998))


def send_to(user, kind, subject, body):
    link = settings.SITE_URL + reverse('account_unsubscribe', args=[unsubscribe_token(user, kind)])
    LongHeaderMessage(
        # Radkovani v predmetu by zpravu shodilo
        subject=' '.join(subject.split()),
        body=f'{body.rstrip()}\n\n-- \nRTbolidozor, {settings.SITE_URL}\nStop these e-mails: {link}\n',
        to=[user.email],
        headers={'List-Unsubscribe': f'<{link}>', 'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
                 'Auto-Submitted': 'auto-generated'},
    ).send()


def is_permanent(error):
    """Server zpravu odmitl natrvalo, dalsi pokus nepomuze."""
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        return all(code >= 500 for code, _ in error.recipients.values())
    # Spatne prihlaseni je chyba nastaveni, po oprave se ma zprava poslat
    return (isinstance(error, smtplib.SMTPResponseException) and error.smtp_code >= 500
            and not isinstance(error, smtplib.SMTPAuthenticationError))


# ── Upozorneni ────────────────────────────────────────────────────────────────

def check_alerts(now=None):
    """Zaradi upozorneni o stanicich, ktere prestaly nebo zase zacaly fungovat. Vrati {stanice: stav}."""
    now = now or datetime.now(timezone.utc)
    # Rucne nastaveny stav (udrzba, vyrazena) upozorneni vypina
    Station.objects.exclude(status__in=('active', *PROBLEM_STATUSES)).exclude(alert_problem=None).update(alert_problem=None)

    alerts = {}
    for station in Station.objects.filter(status__in=('active', *PROBLEM_STATUSES)):
        problem = station.status in PROBLEM_STATUSES
        if problem == station.alert_problem:
            continue
        if station.alert_problem is None:
            # Prvni zjisteny stav neni zmena
            Station.objects.filter(pk=station.pk).update(alert_problem=problem)
            continue
        if station.alerted_at and now - station.alerted_at < ALERT_INTERVAL:
            continue
        Station.objects.filter(pk=station.pk).update(alert_problem=problem, alerted_at=now)
        alerts[station.pk] = station.status
        if settings.MAIL_ENABLED:
            for user in recipients('station_alerts').filter(managed_stations=station):
                async_task('rtbolidozor_backend.notifications.send_alert', user.pk, station.pk, station.status, now)
    return alerts


def send_alert(user_id, station_id, status, when):
    """Docasnou chybu preda dal, django-q pak ulohu za hodinu zopakuje."""
    if datetime.now(timezone.utc) - when > ALERT_LIFETIME:
        return 'skipped: too old'
    user = recipients('station_alerts').filter(pk=user_id, managed_stations=station_id).first()
    if not user:
        return 'skipped: no longer wanted'
    station = Station.objects.get(pk=station_id)
    problem = status in PROBLEM_STATUSES
    body = render_to_string('email/station_alert.txt', {
        'station': station, 'status': status, 'problem': problem, 'when': when,
        'never': station.last_active.year <= 2000,
        'link': settings.SITE_URL + reverse('account_station', args=[station.pk])})
    subject = f'{station.pk} has a problem: {status}' if problem else f'{station.pk} works again'
    try:
        send_to(user, 'station_alerts', subject, body)
    except (smtplib.SMTPException, OSError) as error:
        if not is_permanent(error):
            raise
        logger.warning('Upozorneni pro uzivatele %s server odmitl: %s', user.pk, error)
        return 'refused'
    return 'sent'


# ── Hromadne zpravy ───────────────────────────────────────────────────────────

def announcement_recipients(announcement):
    """Spravci, kterym se zprava jeste neposlala."""
    stations = announcement.stations.all()
    managed = Q(managed_stations__in=stations) if stations else Q(managed_stations__isnull=False)
    return recipients('announcements').filter(managed).exclude(
        pk__in=announcement.delivered_to.values('pk')).order_by('username').distinct()


def send_announcement(announcement_id):
    """Doruceni se zapisuje po jednom, takze dalsi pokus posle zpravu jen tem, kdo ji nemaji."""
    announcement = Announcement.objects.get(pk=announcement_id)
    sent = failed = 0
    for user in announcement_recipients(announcement):
        try:
            send_to(user, 'announcements', announcement.subject, announcement.body)
        except (smtplib.SMTPException, OSError) as error:
            logger.warning('Zpravu %s pro uzivatele %s se nepodarilo odeslat: %s', announcement.pk, user.pk, error)
            failed += 1
            continue
        announcement.delivered_to.add(user)
        sent += 1
    return f'sent: {sent}, failed: {failed}'
