"""Tasks that administrators may start on the Tasks page, and the recomputing of longer periods, one day per task."""
from datetime import date, datetime, time, timedelta, timezone
from typing import NamedTuple

from django import forms
from django_q.models import OrmQ
from django_q.tasks import async_task

from . import multibolids, tasks, time_calibration, worker_state

GROUP = 'internal:'         # and the name of who started the task


# --- longer periods ----------------------------------------------------------------------
# django-q starts everything that runs longer than an hour a second time (Q_CLUSTER['retry']), so each day is a task of
# its own. When it is done, it puts the next day in the queue; stopping it therefore stops the rest as well.

def _one_day(func, work, day, last, by, tries_left=0):
    start = datetime.combine(date.fromisoformat(day), time(), timezone.utc)
    following = start + timedelta(days=1)

    def go_on(when, **parameters):
        if when.date() <= date.fromisoformat(last):
            enqueue(func.__name__, by, day=f'{when.date()}', last=last, **parameters)

    try:
        result = work(start, following)
    except Exception:
        if tries_left:
            go_on(start, tries_left=tries_left - 1)
        else:
            go_on(following)        # one bad day must not end the whole period
        raise
    skipped = isinstance(result, str) and result.startswith('skipped')
    go_on(start if skipped else following)
    return result


def _index(start, end):
    # Not the lock of file_index, or new files would not be indexed for hours
    with tasks.task_lock('index_days', timeout=3600) as acquired:
        if not acquired:
            raise RuntimeError('Another indexing of older days is running')
        with tasks.task_timeout(3300, 'index_days'):
            indexed = tasks._file_index(date_from=start, date_to=start)
            return f'{indexed}; {tasks.backfill_params(date_from=start, date_to=end)}'


def _calibrate(start, end):
    # The hourly calibration doesn't touch days this old, so it need not wait, and several months can run side by side
    old = start < datetime.now(timezone.utc) - time_calibration.KEEP_READINGS - timedelta(days=3)
    return tasks.check_time_calibration(start, lock=f'calibrate_{start:%Y-%m}' if old else 'calibrate_time')


def _regroup(start, end):
    with tasks.task_timeout(1700, 'regroup_days'):
        return {**multibolids.recompute(start, end), 'by_chance': multibolids.store_chance_matches(start)}


def _fill_in(start, end):
    with tasks.task_timeout(1700, 'fill_in_days'):
        return tasks.backfill_params(date_from=start, date_to=end)


def _match(start, end):
    return tasks.match_gmn_night(start.date())


def index_days(day, last, by):
    return _one_day(index_days, _index, day, last, by)


def calibrate_days(day, last, by):
    return _one_day(calibrate_days, _calibrate, day, last, by)


def regroup_days(day, last, by):
    return _one_day(regroup_days, _regroup, day, last, by)


def fill_in_days(day, last, by):
    return _one_day(fill_in_days, _fill_in, day, last, by)


def match_days(day, last, by, tries_left=2):
    # GMN may be out of reach for a while
    return _one_day(match_days, _match, day, last, by, tries_left)


# --- the list ----------------------------------------------------------------------------

class NoParameters(forms.Form):
    def parameters(self, username):
        return {name: value for name, value in self.cleaned_data.items() if value not in (None, '')}


class HoursForm(NoParameters):
    duration = forms.IntegerField(label='Hours back', min_value=1, max_value=72, initial=2)


class DaysForm(NoParameters):
    first = forms.DateField(label='First day', widget=forms.DateInput(attrs={'type': 'date'}))
    last = forms.DateField(label='Last day', widget=forms.DateInput(attrs={'type': 'date'}))

    def clean(self):
        first, last = self.cleaned_data.get('first'), self.cleaned_data.get('last')
        if first and last:
            if first > last:
                raise forms.ValidationError('The first day is after the last one.')
            if last > datetime.now(timezone.utc).date():
                raise forms.ValidationError('The last day is in the future.')
            if first.year < 2010:
                raise forms.ValidationError('There are no data before 2010.')
        return self.cleaned_data

    def parameters(self, username):
        return {'day': f"{self.cleaned_data['first']}", 'last': f"{self.cleaned_data['last']}", 'by': username}


class MatchForm(NoParameters):
    since = forms.DateField(label='First night', required=False, widget=forms.DateInput(attrs={'type': 'date'}),
                            help_text='Leave empty for the recent and changed nights only.')
    nights = forms.IntegerField(label='Number of nights', required=False, min_value=1, max_value=5000,
                                help_text='Leave empty for all nights until today. One run works for 40 minutes at most, '
                                          'from the newest night to the oldest.')

    def clean_since(self):
        since = self.cleaned_data['since']
        if since and not date(2018, 1, 1) <= since <= datetime.now(timezone.utc).date():
            raise forms.ValidationError('Choose a past day, 2018 or later.')
        return since and f'{since}'

    def clean(self):
        if self.cleaned_data.get('nights') and 'since' in self.cleaned_data and not self.cleaned_data['since']:
            self.add_error('since', 'Choose the first night too.')
        return self.cleaned_data


class ReportsForm(NoParameters):
    budget = forms.IntegerField(label='Seconds to work', min_value=60, max_value=1500, initial=1500,
                                help_text='No other report is started after this time.')
    processes = forms.IntegerField(label='Reports at once', min_value=1, max_value=16, initial=8,
                                   help_text='Each needs about 1 GB of memory.')


class ResumeForm(NoParameters):
    def parameters(self, username):
        return {'resume': True}


class Job(NamedTuple):
    func: str
    title: str
    description: str
    timeout: int                    # seconds; longer than the limit inside the task, so that the task ends by itself
    form: type = NoParameters
    startable: bool = True

    @property
    def path(self):
        return f"rtbolidozor_backend.{'jobs' if self.func.endswith('_days') else 'tasks'}.{self.func}"


JOBS = {job.func: job for job in (
    Job('file_index', 'Index new files', 'Finds recordings and snapshots that came to the storage.', 1000, HoursForm),
    Job('updateStationStatus', 'Update station statuses', 'Also sends alerts to station managers.', 400),
    Job('calibrate_time', 'Calibrate time', 'The previous hour and recordings that came late.', 2400),
    Job('run_meteor_clusterer', 'Find preliminary multibolids', 'From events that are not calibrated yet.', 400),
    Job('match_gmn', 'Match with GMN', 'Pairs recordings with meteor paths from the cameras.', 3500, MatchForm),
    Job('make_reports', 'Make reports', 'Missing and changed reports of multibolids, newest first.', 2300, ReportsForm),
    Job('remake_report', 'Make one report', '', 900, startable=False),
    Job('generate_statistics', 'Update statistics', 'Numbers for the Statistics page.', 1900),
    Job('count_days', 'Count multibolids and stations', '', 0, startable=False),
    Job('index_days', 'Index older days', 'Goes through the storage day by day, and fills in missing durations.', 3500, DaysForm),
    Job('calibrate_days', 'Recompute times and multibolids', 'Calibrates each day from scratch and groups its events again.',
        3550, DaysForm),
    Job('regroup_days', 'Regroup multibolids', 'Groups events of each day again, with the times they have.', 1800, DaysForm),
    Job('index_history', 'Index older data', 'Goes on into the past from the last finished day, every half an hour on its own. '
        'Starting it here also continues after a pause or a failure.', 3500, ResumeForm),
    Job('match_history', 'Match older data', 'Times, multibolids and GMN of the days that are indexed, every half an hour on its own. '
        'Starting it here also continues after a pause or a failure.', 3500, ResumeForm),
    Job('pause_matching', 'Pause the matching of older data', 'Stops after the current day, until somebody starts it again.', 60),
    Job('pause_history', 'Pause the indexing of older data', 'Stops after the current day, until somebody starts it again.', 60),
    Job('check_indexing', 'Check the indexing', 'Compares new files on the storage with the database.', 600),
    Job('fill_in_days', 'Fill in missing durations', 'Duration, frequency and magnitude from the meta.csv files.', 1800,
        DaysForm),
    Job('match_days', 'Match older nights with GMN', 'Each night from noon UTC, in a task of its own.', 3500, DaysForm),
    Job('check_time_calibration', 'Nightly check of times', '', 0, startable=False),
    Job('weekly_reindex_and_backfill', 'Weekly indexing', '', 0, startable=False),
    Job('send_announcement', 'Message to station managers', '', 0, startable=False),
)}


def title(path):
    name = path.rpartition('.')[2]
    return JOBS[name].title if name in JOBS else name


def enqueue(name, username, task_name=None, **parameters):
    """`task_name` is for finding the task again; django-q makes one up."""
    job = JOBS[name]
    if name.endswith('_days'):
        parameters['by'] = username     # the next days are put in the queue under the same name
    # Without ack_failure django-q would repeat a failed task every hour until it succeeds
    return async_task(job.path, **parameters, q_options={
        'timeout': job.timeout, 'ack_failure': True, 'group': f'{GROUP}{username}'[:100], 'task_name': task_name})


def is_active(name):
    """Whether the task runs or waits; the second one would only be skipped, or work on the same days twice."""
    path = JOBS[name].path
    state = worker_state.published() or {'running': []}
    return any(task['func'] == path for task in state['running']) or any(row.func() == path for row in OrmQ.objects.all())
