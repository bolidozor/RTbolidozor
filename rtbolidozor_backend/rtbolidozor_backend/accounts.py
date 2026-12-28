"""Sign-in with GitHub and the pages of station managers under /portal/account/."""
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .metadata import MetadataFormField
from .models import BolidozorUser, Station
from .notifications import read_unsubscribe_token
from .station_status import AUTOMATIC_STATUSES, PROBLEM_STATUSES


class GitHubAdapter(DefaultSocialAccountAdapter):
    """Accounts are matched by the GitHub id only, never by a name or an e-mail address."""

    @staticmethod
    def verified_email(sociallogin):
        verified = [e for e in sociallogin.email_addresses if e.verified]
        return next((e.email for e in sorted(verified, key=lambda e: not e.primary)), '')

    def save_user(self, request, sociallogin, form=None):
        user = super().save_user(request, sociallogin, form)
        # allauth would also take the public address of the profile, or one that is not verified
        user.email = self.verified_email(sociallogin)
        user.save(update_fields=['email'])
        return user

    def pre_social_login(self, request, sociallogin):
        email = self.verified_email(sociallogin)
        if sociallogin.is_existing:
            user = sociallogin.user
            # The address follows GitHub, except for people who also have a password here
            if email and email != user.email and (not user.email or not user.has_usable_password()):
                user.email = email
                user.save(update_fields=['email'])
        elif (not request.user.is_authenticated and email
              and BolidozorUser.objects.filter(email__iexact=email).exists()):
            messages.error(request, 'There already is an account with your e-mail address. Administrators sign in to it '
                                    'with the password in the administration and then connect GitHub here. '
                                    'Otherwise ask an administrator for help.')
            raise ImmediateHttpResponse(redirect('account'))

    def get_connect_redirect_url(self, request, socialaccount):
        return reverse('account')


class StationForm(forms.ModelForm):
    AUTOMATIC = 'automatic'
    mode = forms.ChoiceField(choices=[
        (AUTOMATIC, 'In operation (the status is detected from its data)'),
        ('maintenance', 'Maintenance (no alerts)'),
        ('retired', 'Retired (no alerts)'),
    ])
    metadata = MetadataFormField(required=False, widget=forms.Textarea(attrs={'rows': 10, 'spellcheck': 'false'}),
                                 help_text='Any JSON object, up to 16 KB. Everybody can see it on the web and in the API.')

    class Meta:
        model = Station
        fields = ['name', 'location', 'metadata']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        status = self.instance.status
        self.fields['mode'].initial = self.AUTOMATIC if status in AUTOMATIC_STATUSES else status
        if status == 'replaced':
            del self.fields['mode']     # only an administrator can bring it back

    def save(self, commit=True):
        station = self.instance
        changed = [name for name in self.changed_data if name != 'mode']
        if 'mode' in self.changed_data:
            mode = self.cleaned_data['mode']
            # The status task finds out within 15 minutes whether the station works
            station.status = 'offline' if mode == self.AUTOMATIC else mode
            changed.append('status')
        # Only what was changed, so that newer results of the background tasks stay
        if changed:
            station.save(update_fields=changed)
        return station


class EmailSettingsForm(forms.ModelForm):
    class Meta:
        model = BolidozorUser
        fields = ['station_alerts', 'announcements']


def home(request):
    context = {'configured': bool(settings.GITHUB_CLIENT_ID), 'next': request.GET.get('next', ''),
               'problems': PROBLEM_STATUSES}
    if request.user.is_authenticated:
        context |= {
            'stations': request.user.managed_stations.select_related('observatory').order_by('identifier'),
            'github': request.user.socialaccount_set.filter(provider='github').first(),
            'form': EmailSettingsForm(instance=request.user),
        }
    return render(request, 'account/home.html', context)


@login_required
@require_http_methods(['POST'])
def email_settings(request):
    form = EmailSettingsForm(request.POST, instance=request.user)
    if form.is_valid():
        request.user.save(update_fields=form.fields)
        messages.success(request, 'Your settings are saved.')
    return redirect('account')


@login_required
def station(request, identifier):
    stations = Station.objects.all() if request.user.is_superuser else request.user.managed_stations.all()
    row = get_object_or_404(stations, pk=identifier)
    form = StationForm(request.POST or None, instance=row)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, f'{row.identifier} is saved.')
        return redirect('account_station', identifier=row.pk)
    # An invalid form has already changed the row
    current = Station.objects.select_related('observatory').get(pk=row.pk)
    return render(request, 'account/station.html',
                  {'form': form, 'station': current, 'problem': current.status in PROBLEM_STATUSES})


@csrf_exempt    # mail programs send the POST themselves; the signed token says whose it is
@require_http_methods(['GET', 'POST'])
def unsubscribe(request, token):
    """The link from e-mails, works without signing in. GET changes nothing, because mail filters open links."""
    kind, pk = read_unsubscribe_token(token) or (None, None)
    if not kind:
        raise Http404
    if request.method == 'POST':
        BolidozorUser.objects.filter(pk=pk).update(**{kind: False})
    return render(request, 'account/unsubscribe.html', {'kind': kind, 'done': request.method == 'POST'})
