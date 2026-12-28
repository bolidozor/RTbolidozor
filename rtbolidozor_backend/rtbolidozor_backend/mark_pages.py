"""/portal/marks/: people mark echoes of meteor heads in spectrograms."""
import io
import json
import math

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Count
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import head_marks
from .models import Event, HeadMark
from .portal import staff_only
from .portal_tables import TABLES

SESSION = 'marks_picked'        # recording picked for the person: only then is the mark blind


class MarkForm(forms.ModelForm):
    points = forms.CharField(required=False, widget=forms.HiddenInput)
    view = forms.ChoiceField(choices=[(name, name) for name in head_marks.VIEWS], widget=forms.HiddenInput)
    kind = forms.ChoiceField(choices=HeadMark.KINDS, widget=forms.RadioSelect, label='What do you see?',
                             error_messages={'required': 'Choose what you see.'})
    sure = forms.TypedChoiceField(choices=[('1', 'I am sure'), ('0', 'Maybe')], coerce=lambda value: value == '1',
                                  widget=forms.RadioSelect, initial='1', label='How sure are you?')

    class Meta:
        model = HeadMark
        fields = ['kind', 'sure', 'points', 'view']

    def clean_points(self):
        if self.data.get('kind') != 'head':
            return []
        try:
            points = [[float(sample), float(shift)] for sample, shift in json.loads(self.cleaned_data['points'] or '[]')]
        except (ValueError, TypeError):
            raise ValidationError('The line could not be read. Draw it again.')
        if len(points) < 2:
            raise ValidationError('Draw a line along the head.')
        last = head_marks.SECONDS * head_marks.SAMPLE_RATE
        if len(points) > 3 or not all(math.isfinite(x) and 0 <= x <= last and abs(y) <= 6000 for x, y in points):
            raise ValidationError('The line lies outside the recording. Draw it again.')
        points.sort()
        seconds = (points[-1][0] - points[0][0]) / head_marks.SAMPLE_RATE
        if not head_marks.SHORTEST <= seconds <= head_marks.LONGEST:
            raise ValidationError('The line is too short or too long. A head lasts from 0.02 s to 1.5 s.')
        slope = (points[0][1] - points[-1][1]) / seconds
        if any(a[1] < b[1] for a, b in zip(points, points[1:])) or not head_marks.SLOPES[0] <= slope <= head_marks.SLOPES[1]:
            raise ValidationError('The line must fall from left to right, as the echo of a head does.')
        return [[round(x, 1), round(y, 1)] for x, y in points]


def _event(pk):
    return get_object_or_404(Event.objects.select_related('station', 'raw_file', 'met_file').defer(
        'metadata', 'station__metadata'), pk=pk)


def _signal(event):
    signal = head_marks.load(event)
    if signal is None:
        raise Http404('The recording is missing or too short.')
    return signal


def _plot(event, begin):
    """What the script needs to draw the pictures."""
    return {'picture': reverse('marks_picture', args=[event.pk]), 'begin': round(begin, 3),
            'rate': head_marks.SAMPLE_RATE, 'first': head_marks.FIRST_SAMPLE, 'length': head_marks.SECONDS,
            'views': {name: {'seconds': seconds, 'low': low, 'high': high}
                      for name, (seconds, low, high, _) in head_marks.VIEWS.items()}}


@staff_only
def next_picture(request):
    multibolid = request.GET.get('multibolid', '')
    try:
        event, origin = head_marks.next_event(request.user, multibolid)
    except ValidationError:         # not a UUID
        raise Http404
    if not event:
        counts = dict(HeadMark.objects.filter(author=request.user).values_list('kind').annotate(Count('pk')))
        return render(request, 'portal/marks_none.html', {
            'tables': TABLES, 'marks_page': True, 'multibolid': multibolid, 'count': sum(counts.values())})
    request.session[SESSION] = {'event': event.pk, 'origin': origin, 'multibolid': multibolid}
    return redirect('marks_event', event.pk)


def _origin(request, event):
    picked = request.session.get(SESSION) or {}
    if HeadMark.objects.filter(event=event, author=request.user).exists():
        return 'corrected'
    return picked['origin'] if picked.get('event') == event.pk else 'chosen'


@staff_only
def mark(request, pk):
    event = _event(pk)
    signal = _signal(event)
    form = MarkForm(request.POST or None, initial={'view': 'near'})
    if request.method == 'POST' and form.is_valid():
        row = form.save(commit=False)
        row.event, row.author, row.origin = event, request.user, _origin(request, event)
        if row.kind == 'head':
            row.result = head_marks.refine(signal, row.points)
        row.save()
        return redirect('marks_result', row.pk)
    return render(request, 'portal/mark.html', {
        'tables': TABLES, 'marks_page': True, 'event': event, 'form': form, 'again': _origin(request, event) == 'corrected',
        'count': HeadMark.objects.filter(author=request.user).count(),
        'plot': _plot(event, head_marks.first_view(signal))}, status=400 if form.errors else 200)


@staff_only
def result(request, pk):
    row = get_object_or_404(HeadMark, pk=pk, author=request.user)
    event = _event(row.event_id)
    plot = _plot(event, head_marks.first_view(_signal(event)))
    if row.points:      # the person may have moved the picture
        begin, end = (head_marks.to_seconds(row.points[i][0]) for i in (0, -1))
        plot['begin'] = round(max(0, (begin + end - head_marks.VIEWS[row.view][0]) / 2), 3)
    picked = request.session.get(SESSION) or {}
    return render(request, 'portal/mark_result.html', {
        'tables': TABLES, 'marks_page': True, 'mark': row, 'event': event, 'detected': head_marks.detected(event),
        'multibolid': picked.get('multibolid') if picked.get('event') == event.pk else '',
        'plot': {**plot, 'points': row.points, 'result': row.result, 'view': row.view}})


@staff_only
@require_POST
def judge(request, pk):
    row = get_object_or_404(HeadMark, pk=pk, author=request.user)
    if request.POST.get('fits') in ('yes', 'no') and (row.result or {}).get('status') == 'measured':
        row.fits = request.POST['fits'] == 'yes'
        row.save(update_fields=['fits'])
    return redirect('marks_result', row.pk)


@staff_only
def picture(request, pk):
    try:
        begin = float(request.GET['begin'])
        view = request.GET['view']
        head_marks.VIEWS[view]
    except (KeyError, ValueError):
        raise Http404
    image = 0 <= begin < head_marks.SECONDS and head_marks.picture(_signal(_event(pk)), view, begin)
    if not image:
        raise Http404
    file = io.BytesIO()
    image.save(file, 'WEBP', quality=80, method=2)
    return HttpResponse(file.getvalue(), content_type='image/webp')
