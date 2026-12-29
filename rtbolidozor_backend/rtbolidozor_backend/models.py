from django.contrib.auth.models import AbstractUser
from django.db import models
import uuid
from django.db.models.signals import m2m_changed, post_save
from django.dispatch import receiver
from django.utils.timezone import make_aware
from datetime import datetime

from .metadata import validate_metadata


def MetadataField():
    return models.JSONField(null=True, blank=True, validators=[validate_metadata],
                            help_text="Any JSON object, up to 16 KB. Shown publicly on the web and in the API.")


class UUIDMixin(models.Model):
    id = models.UUIDField(
        primary_key = True,
        default = uuid.uuid4,
        editable = False,
        unique = True
    )

class BolidozorUser(AbstractUser):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    phone_number = models.CharField(max_length=20, null=True, blank=True)
    address = models.CharField(max_length=255, null=True, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    profile_picture = models.ImageField(upload_to='profile_pictures/', null=True, blank=True)
    bio = models.TextField(null=True, blank=True)
    organization = models.CharField(max_length=255, null=True, blank=True)
    website = models.URLField(null=True, blank=True)
    last_active = models.DateTimeField(auto_now=True)
    station_alerts = models.BooleanField(default=True, help_text="E-mail me when a station I manage stops working, and when it works again")
    announcements = models.BooleanField(default=True, help_text="E-mail me messages for station managers from the administrators")

    def __str__(self):
        return self.username
    
    def get_full_name(self) -> str:
        return super().get_full_name()

class Observatory(models.Model):
    identifier = models.CharField(max_length=100, unique=True, primary_key=True)
    name = models.CharField(max_length=255)
    location = models.CharField(max_length=255)
    latitude = models.DecimalField(max_digits=9, decimal_places=6)
    longitude = models.DecimalField(max_digits=9, decimal_places=6)
    altitude = models.FloatField(null=True, blank=True, help_text="Metres above sea level, for the geometry of meteor paths")
    metadata = MetadataField()


    def get_stations(self):
        return self.stations.all()

    def __str__(self):
        return f"Observatory {self.identifier}"

    def get_absolute_url(self):
        return f"/o/{self.identifier}/"



class Station(models.Model):
    STATUS_CHOICES = [
        ('active', 'Active'),
        ('inactive', 'Inactive'),
        ('offline', 'Offline'),
        ('maintenance', 'Maintenance'),
        ('retired', 'Retired'),
        ('pending', 'Pending'),
        ('error', 'Error'),
        ('replaced', 'Replaced'),
    ]

    identifier = models.CharField(max_length=100, unique=True, primary_key=True)
    name = models.CharField(max_length=255)
    location = models.CharField(max_length=255)
    observatory = models.ForeignKey(Observatory, on_delete=models.CASCADE, related_name='stations')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    last_active = models.DateTimeField(default=datetime(2000, 1, 1, 0, 0, 0))
    mark_threshold = models.FloatField(default=3.0, help_text="Minimum score of a GPS mark; noisy stations need less")
    write_delay = models.FloatField(default=0.89, help_text="Delay between the end of a snapshot and its DATE, in seconds")
    metadata = MetadataField()
    managers = models.ManyToManyField(BolidozorUser, blank=True, related_name='managed_stations', help_text="May edit the station and get its alerts. Not shown publicly.")
    alert_problem = models.BooleanField(null=True, editable=False, help_text="Whether the managers last heard of a problem; empty when the status is set by hand")
    alerted_at = models.DateTimeField(null=True, editable=False)

    def __str__(self):
        return f"Station {self.identifier} - {self.name}"

    def get_absolute_url(self):
        return f"/o/{self.observatory.identifier}/{self.identifier}/"

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['identifier', 'observatory'], name='unique_station')
        ]

class Announcement(models.Model):
    """A message from the administrators to station managers."""
    subject = models.CharField(max_length=200)
    body = models.TextField(help_text="Plain text")
    stations = models.ManyToManyField(Station, blank=True, help_text="Managers of these stations get it; leave empty for the managers of all stations")
    author = models.ForeignKey(BolidozorUser, on_delete=models.SET_NULL, null=True, editable=False, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, editable=False)
    delivered_to = models.ManyToManyField(BolidozorUser, editable=False, related_name='+')

    def __str__(self):
        return self.subject


class File(UUIDMixin):
    name = models.CharField(max_length=255, unique=True)
    hash = models.CharField(max_length=255)
    file_path = models.FileField()
    created_at = models.DateTimeField(auto_now_add=True)
    server = models.CharField(max_length=255, null=True, blank=True)
    online = models.BooleanField(default=True)
    indexed = models.BooleanField(default=False)

    def link(self):
        lf = str(self.file_path)[9:]
        return f"http://space.astro.cz/bolidozor/{lf}"

    class Meta:
        indexes = [
            models.Index(fields=['name']),
        ]

    def __str__(self):
        return self.name
    
    # class Meta:
    #     constraints = [
    #         models.UniqueConstraint(fields=['file_path'], name='unique_file')
    #     ]


# class EventMetadata(UUIDMixin):
#     peak_frequency = models.FloatField()
#     magnitude = models.FloatField()
#     duration = models.FloatField(help_text="Duration of the event in seconds")
#     corrected_time_flag = models.BooleanField(default=False, help_text="Flag indicating if the time is corrected")
#     corrected_start_time = models.DateTimeField(help_text="Corrected start time of the event")


#     def __str__(self):
#         return f"Metadata for Event"
    
#     class Meta:
#         constraints = [
#             models.UniqueConstraint(fields=['event'], name='unique_event_metadata')
#         ]


TIME_SOURCES = [
    ('gps', 'GPS mark in the recording'),
    ('gps_interp', 'Interpolated between GPS marks'),
    ('ntp', 'System (NTP) time'),
    ('estimate', 'Quick estimate, not calibrated yet'),
    ('none', 'Could not be corrected'),
]


class Snapshot(models.Model):
    id = models.BigAutoField(primary_key=True, auto_created=True, unique=True)
    snap_file = models.OneToOneField(File, on_delete=models.CASCADE, related_name='snapshots', null=True, blank=True, unique=True)
    station = models.ForeignKey('Station', on_delete=models.CASCADE, related_name='snapshot')
    timestamp = models.DateTimeField("Snapshot timestamp, start of the observation", null=True, blank=True)
    duration = models.FloatField(help_text="Duration of the snapshot in seconds", null=True, blank=True)
    metadata = MetadataField()
#TODO: Pridat metadata (peakf, magnitude, noise)

    class Meta:
        indexes = [models.Index(fields=['timestamp', 'id'], name='snapshot_time')]

class Event(models.Model):
    id = models.BigAutoField(primary_key=True, auto_created=True, unique=True)  
    met_file = models.OneToOneField(File, on_delete=models.CASCADE, related_name='event_met', null=True, blank=True, unique=True)
    raw_file = models.OneToOneField(File, on_delete=models.CASCADE, related_name='event_raw', null=True, blank=True)
    obs_start_time = models.DateTimeField(help_text="System start time of the event")
    station = models.ForeignKey('Station', on_delete=models.CASCADE, related_name='events')
    #metadata = models.OneToOneField('EventMetadata', on_delete=models.CASCADE, related_name='event', null=True, blank=True)
    peak_frequency = models.FloatField(null=True)
    magnitude = models.FloatField(null=True)
    duration = models.FloatField(null=True, help_text="Duration of the event in seconds")
    noise = models.FloatField(null=True, blank=True, help_text="Noise of the station at the time of the detection, from meta.csv")
    corrected_time_flag = models.BooleanField(null=True, default=False, help_text="Flag indicating if the time is corrected")
    corrected_start_time = models.DateTimeField(null=True, db_index=True, help_text="Corrected start time of the event")
    time_source = models.CharField(max_length=12, choices=TIME_SOURCES, null=True, blank=True, db_index=True, help_text="Where the corrected time comes from; empty until the first attempt")
    time_error = models.FloatField(null=True, blank=True, help_text="Estimated error of the corrected time in seconds")
    metadata = MetadataField()

    class Meta:
        indexes = [models.Index(fields=['obs_start_time', 'id'], name='event_time')]

    def __str__(self):
        return f"Event from {self.station}"
    
    # class Meta:
    #     constraints = [
    #         models.UniqueConstraint(fields=['obs_start_time', 'station'], name='unique_event')
    #     ]

class ClockReading(models.Model):
    """Sample time and system time of one snapshot. Kept only for a limited time."""
    id = models.BigAutoField(primary_key=True)
    station = models.ForeignKey('Station', on_delete=models.CASCADE, related_name='clock_readings')
    start_ms = models.BigIntegerField(help_text="CRVAL2, sample time of the first row in ms")
    rows = models.IntegerField(help_text="Number of FFT rows (NAXIS2)")
    written = models.BigIntegerField(help_text="DATE, system time of writing in whole seconds")

    class Meta:
        constraints = [models.UniqueConstraint(fields=['station', 'start_ms'], name='unique_clock_reading')]


class ClockSegment(models.Model):
    """Time between two restarts of the radio-observer. A correction never crosses its border."""
    id = models.BigAutoField(primary_key=True)
    station = models.ForeignKey('Station', on_delete=models.CASCADE, related_name='clock_segments')
    start_ms = models.BigIntegerField(help_text="Sample time of the first snapshot in ms")
    end_ms = models.BigIntegerField(help_text="Sample time of the last known snapshot in ms")
    mark_phase = models.FloatField(default=0, help_text="Position of the marks against whole 10 s UTC in seconds; 0 when they are aligned")
    last_mark = models.FloatField(null=True, blank=True, help_text="Sample time of the last good mark, unix seconds")
    last_correction = models.FloatField(null=True, blank=True, help_text="UTC minus sample time at the last good mark, in seconds")
    drift = models.FloatField(default=0, help_text="Change of the correction in seconds per second")
    system_offset = models.FloatField(null=True, blank=True, help_text="System time minus GPS time in seconds")
    system_scatter = models.FloatField(null=True, blank=True, help_text="Scatter of the system time in seconds")

    class Meta:
        constraints = [models.UniqueConstraint(fields=['station', 'start_ms'], name='unique_clock_segment')]

    def __str__(self):
        return f"{self.station_id} from {self.start_ms}"


class RecordingTime(models.Model):
    """Time calibration of one recording: UTC(n) = start_ms / 1000 + correction + n / sample_rate."""
    name = models.CharField(max_length=200, primary_key=True, help_text="File name without _raws.fits or _met.fits")
    station = models.ForeignKey('Station', on_delete=models.CASCADE, related_name='recording_times')
    segment = models.ForeignKey(ClockSegment, on_delete=models.SET_NULL, null=True, blank=True, related_name='recordings')
    start_ms = models.BigIntegerField(help_text="Sample time from the file name in ms")
    samples = models.IntegerField(default=0, help_text="Number of I/Q samples; 0 without raws.fits")
    marks_read = models.BooleanField(default=False)
    correction = models.FloatField(null=True, blank=True)
    sample_rate = models.FloatField(null=True, blank=True)
    error = models.FloatField(null=True, blank=True, help_text="95 % error in seconds, empty when unknown")
    source = models.CharField(max_length=12, choices=TIME_SOURCES, default='none')
    final = models.BooleanField(default=False, help_text="False until a later GPS mark is known")
    lo_disturbed = models.BooleanField(default=False, help_text="Local oscillator was unstable")
    algorithm = models.PositiveSmallIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=['station', 'start_ms'])]

    def __str__(self):
        return self.name


class TimeMark(models.Model):
    """One GPS mark found in a recording."""
    id = models.BigAutoField(primary_key=True)
    recording = models.ForeignKey(RecordingTime, on_delete=models.CASCADE, related_name='marks')
    sample = models.FloatField(help_text="Position of the rising edge in samples")
    utc = models.FloatField(help_text="Time of the mark, unix seconds")
    score = models.FloatField()
    correction = models.FloatField(null=True, help_text="UTC minus sample time in seconds")
    rejected = models.BooleanField(default=False)
    lo_disturbed = models.BooleanField(default=False)


class TimeStatistics(models.Model):
    """Offsets of both clocks of a station from the GPS marks in one hour (clock minus GPS, seconds)."""
    id = models.BigAutoField(primary_key=True)
    station = models.ForeignKey('Station', on_delete=models.CASCADE, related_name='time_statistics')
    hour = models.DateTimeField(db_index=True)
    sample_offset = models.FloatField(null=True, help_text="Sample time minus GPS")
    sample_scatter = models.FloatField(null=True, help_text="95 % deviation of a mark from its neighbours")
    drift = models.FloatField(null=True, help_text="Drift of the sample clock in ppm")
    system_offset = models.FloatField(null=True, help_text="System (NTP) time minus GPS")
    system_scatter = models.FloatField(null=True, help_text="Scatter of the system time")
    marks = models.IntegerField(default=0)
    marks_rejected = models.IntegerField(default=0)
    marks_on_utc = models.BooleanField(default=True)
    recordings = models.IntegerField(default=0)
    recordings_gps = models.IntegerField(default=0, help_text="Recordings with a time from GPS marks")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['station', 'hour'], name='unique_time_statistics')]
        verbose_name_plural = 'Time statistics'


class CachedStats(models.Model):
    key = models.CharField(max_length=64, unique=True, default='main')
    generated_at = models.DateTimeField(auto_now=True)
    data = models.JSONField()

    class Meta:
        verbose_name = 'Cached Stats'

    def __str__(self):
        return f"Stats '{self.key}' generated {self.generated_at}"


class MultiStationEvent(UUIDMixin):
    STATUS_CHOICES = [
        ('preliminary', 'Preliminary'),
        ('precise', 'Precise'),
        ('cancelled', 'Cancelled'),
    ]

    timestamp = models.DateTimeField(help_text="Mean start of the recordings")
    events = models.ManyToManyField('Event', related_name='other_stations')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='preliminary', db_index=True)
    replaced_by = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='replaces', help_text="The multi-station event this one was merged into")
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    changed_at = models.DateTimeField(null=True, blank=True, db_index=True, help_text="Last change of the recordings, times or status")
    metadata = MetadataField()

    class Meta:
        indexes = [models.Index(fields=['timestamp'], name='multibolid_time')]

    def __str__(self):
        return f"MultiStationEvent at {self.timestamp}"
    
@receiver(m2m_changed, sender=MultiStationEvent.events.through)
def update_timestamp(sender, instance, action, **kwargs):
    if action in ['post_add', 'post_remove', 'post_clear']:
        events = instance.events.all()
        if events.exists():
            avg_timestamp = sum((event.corrected_start_time or event.obs_start_time).timestamp() for event in events) / events.count()
            instance.timestamp = make_aware(datetime.fromtimestamp(avg_timestamp))
            instance.save()


class MultibolidVote(models.Model):
    """Stars that one person gave to a multi-station event; see rating.py."""
    id = models.BigAutoField(primary_key=True)
    multibolid = models.ForeignKey(MultiStationEvent, on_delete=models.CASCADE, related_name='votes')
    user = models.ForeignKey(BolidozorUser, on_delete=models.CASCADE, related_name='multibolid_votes')
    stars = models.PositiveSmallIntegerField(help_text="0 to 5")
    changed_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['multibolid', 'user'], name='unique_multibolid_vote'),
            models.CheckConstraint(condition=models.Q(stars__lte=5), name='multibolid_vote_stars'),
        ]


@receiver(post_save, sender=MultiStationEvent)
def move_votes(sender, instance, **kwargs):
    """Votes follow an event that was merged into another. Who voted for both keeps the vote for the other."""
    if instance.replaced_by_id:
        voted = MultibolidVote.objects.filter(multibolid=instance.replaced_by_id).values('user')
        MultibolidVote.objects.filter(multibolid=instance.pk).exclude(user__in=voted).update(
            multibolid=instance.replaced_by_id)


class HeadCount(models.Model):
    """At how many stations the report of a multi-station event has a head echo, for filtering; see head_counts.py."""
    multibolid = models.OneToOneField(MultiStationEvent, on_delete=models.CASCADE, primary_key=True, related_name='head_count')
    stations = models.PositiveSmallIntegerField(db_index=True)
    checked_at = models.DateTimeField(help_text="Time of the report.json that was read")


class GmnTrajectory(models.Model):
    """Meteor path from the Global Meteor Network that at least two of our stations heard. Data: CC BY 4.0."""
    identifier = models.CharField(max_length=64, primary_key=True)
    time = models.DateTimeField(db_index=True, help_text="Start of the optical path")
    begin_latitude = models.FloatField()
    begin_longitude = models.FloatField()
    begin_height = models.FloatField(help_text="Kilometres")
    end_latitude = models.FloatField()
    end_longitude = models.FloatField()
    end_height = models.FloatField(help_text="Kilometres")
    initial_speed = models.FloatField(help_text="Kilometres per second")
    average_speed = models.FloatField(help_text="Kilometres per second")
    length = models.FloatField(help_text="Length of the optical path in kilometres")
    shower = models.CharField(max_length=8, blank=True, help_text="IAU code; empty for sporadic meteors")
    magnitude = models.FloatField(null=True, blank=True, help_text="Absolute magnitude at the brightest point")
    duration = models.FloatField(null=True, blank=True)
    cameras = models.IntegerField()
    convergence = models.FloatField(null=True, blank=True, help_text="Convergence angle in degrees")
    fit_error = models.FloatField(null=True, blank=True, help_text="Median error of the fit in arc seconds")
    downloaded_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'GMN trajectory'
        verbose_name_plural = 'GMN trajectories'

    def __str__(self):
        return self.identifier


class GmnMatch(models.Model):
    """A GMN trajectory and our recordings of the same meteor."""
    GRADES = [
        ('confirmed', 'Confirmed: three stations and the measured speed agrees'),
        ('probable', 'Probable: three stations at the right time, speed not measurable'),
        ('candidate', 'Candidate: two stations, or the speed or place does not fit'),
    ]
    trajectory = models.OneToOneField(GmnTrajectory, on_delete=models.CASCADE, primary_key=True, related_name='match')
    multibolid = models.ForeignKey(MultiStationEvent, on_delete=models.SET_NULL, null=True, blank=True, related_name='gmn_matches')
    grade = models.CharField(max_length=12, choices=GRADES, db_index=True)
    stations = models.IntegerField()
    speed_ratio = models.FloatField(null=True, blank=True, help_text="Speed of the head echo divided by the speed from GMN")
    time_shift = models.FloatField(null=True, blank=True, help_text="Radio time minus GMN time in seconds, from the head echo")
    outside_optical = models.BooleanField(default=False, help_text="All reflections lie outside the path seen by the cameras")
    optical_lead = models.FloatField(null=True, blank=True, help_text="How many seconds before the start of the optical path the first reflection happened")
    inputs = models.CharField(max_length=64, blank=True, help_text="Fingerprint of the inputs, so that unchanged matches are not measured again")
    changed_at = models.DateTimeField(auto_now=True, db_index=True)

    class Meta:
        verbose_name = 'GMN match'
        verbose_name_plural = 'GMN matches'

    def __str__(self):
        return f"{self.trajectory_id} ({self.grade})"


class GmnRecording(models.Model):
    """One recording of a matched meteor and the point where GRAVES was reflected to its station."""
    id = models.BigAutoField(primary_key=True)
    match = models.ForeignKey(GmnMatch, on_delete=models.CASCADE, related_name='recordings')
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='gmn_recordings')
    reflection_time = models.DateTimeField(help_text="When the reflection reaches the station according to GMN")
    distance = models.FloatField(help_text="Kilometres along the path from the start of its optical part")
    height = models.FloatField(help_text="Kilometres")
    azimuth = models.FloatField(help_text="Azimuth from GRAVES in degrees")
    elevation = models.FloatField(help_text="Elevation from GRAVES in degrees")
    strength = models.FloatField(null=True, blank=True, help_text="Strength of the head echo along the computed curve")
    noise = models.FloatField(null=True, blank=True, help_text="The same along the mirrored curve, where nothing is")
    head_measured = models.BooleanField(default=False)
    speed_ratio = models.FloatField(null=True, blank=True)
    time_shift = models.FloatField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['match', 'event'], name='unique_gmn_recording')]


class HeadMark(models.Model):
    """What one person saw in the spectrogram of one recording, and what was then measured around it."""
    KINDS = [
        ('head', 'Head'),
        ('trail', 'Only a trail'),
        ('nothing', 'Nothing'),
        ('unknown', 'Cannot tell'),
    ]
    ORIGINS = [
        ('random', 'Blind, picked at random'),
        ('disputed', 'Blind, the detector found the head at some stations only'),
        ('chosen', 'Chosen by the person, who may have seen the report'),
        ('corrected', 'Marked again after seeing the result'),
    ]
    id = models.BigAutoField(primary_key=True)
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='head_marks')
    author = models.ForeignKey(BolidozorUser, on_delete=models.SET_NULL, null=True, editable=False, related_name='head_marks')
    kind = models.CharField(max_length=8, choices=KINDS)
    sure = models.BooleanField(default=True)
    points = models.JSONField(default=list, blank=True, help_text="Two or three points of the head: [sample of the recording at 96 kHz, shift from GRAVES in Hz]")
    origin = models.CharField(max_length=10, choices=ORIGINS, db_index=True)
    view = models.CharField(max_length=8, blank=True, help_text="Picture in which the answer was given")
    result = models.JSONField(null=True, blank=True, help_text="Measured in the I/Q recording around the mark")
    fits = models.BooleanField(null=True, blank=True, help_text="Whether the measured line lies on the echo according to the author, who has seen the result")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    def __str__(self):
        return f"{self.get_kind_display()} in event {self.event_id}"
