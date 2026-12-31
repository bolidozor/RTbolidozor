from datetime import datetime, timedelta, timezone

from django.apps import AppConfig


class RtbolidozorBackendConfig(AppConfig):
    name = 'rtbolidozor_backend'
    default_auto_field = 'django.db.models.BigAutoField'

    def ready(self):
        from django_q.models import Schedule
        from django_q.signals import post_execute_in_worker, pre_execute
        from . import worker_state
        pre_execute.connect(worker_state.task_started, dispatch_uid='worker_state')
        post_execute_in_worker.connect(worker_state.task_ended, dispatch_uid='worker_state')
        try:
            if not Schedule.objects.filter(func='rtbolidozor_backend.tasks.file_index').exists():
                Schedule.objects.create(
                    func='rtbolidozor_backend.tasks.file_index',
                    kwargs='{"duration": 2}',
                    schedule_type=Schedule.MINUTES,
                    minutes=15,
                    repeats=-1,
                )
                print("Scheduled: file_index (kazdych 15 minut, posledni 2 hodiny)")

            if not Schedule.objects.filter(func='rtbolidozor_backend.tasks.run_meteor_clusterer').exists():
                Schedule.objects.create(
                    func='rtbolidozor_backend.tasks.run_meteor_clusterer',
                    schedule_type=Schedule.MINUTES,
                    minutes=15,
                    repeats=-1,
                )
                print("Scheduled: run_meteor_clusterer (kazdych 15 minut)")

            if not Schedule.objects.filter(func='rtbolidozor_backend.tasks.weekly_reindex_and_backfill').exists():
                Schedule.objects.create(
                    func='rtbolidozor_backend.tasks.weekly_reindex_and_backfill',
                    schedule_type=Schedule.WEEKLY,
                    repeats=-1,
                )
                print("Scheduled: weekly_reindex_and_backfill (jednou tydne, mesic dozadu)")

            if not Schedule.objects.filter(func='rtbolidozor_backend.tasks.updateStationStatus').exists():
                Schedule.objects.create(
                    func='rtbolidozor_backend.tasks.updateStationStatus',
                    schedule_type=Schedule.MINUTES,
                    minutes=15,
                    repeats=-1,
                )
                print("Scheduled: updateStationStatus (kazdych 15 minut)")
            # Starsi databaze maji rucne zalozeny plan po hodine
            Schedule.objects.filter(
                func='rtbolidozor_backend.tasks.updateStationStatus', schedule_type=Schedule.HOURLY,
            ).update(schedule_type=Schedule.MINUTES, minutes=15)

            now = datetime.now(timezone.utc)
            # django-q jinak ukonci kazdou ulohu po Q_CLUSTER['timeout']
            if not Schedule.objects.filter(func='rtbolidozor_backend.tasks.calibrate_time').exists():
                Schedule.objects.create(
                    func='rtbolidozor_backend.tasks.calibrate_time',
                    kwargs='{"q_options": {"timeout": 2400}}',
                    schedule_type=Schedule.HOURLY,
                    next_run=now.replace(minute=30, second=0, microsecond=0) + timedelta(hours=now.minute >= 30),
                    repeats=-1,
                )
                print("Scheduled: calibrate_time (kazdou hodinu v :30, predchozi hodina)")

            if not Schedule.objects.filter(func='rtbolidozor_backend.tasks.check_time_calibration').exists():
                Schedule.objects.create(
                    func='rtbolidozor_backend.tasks.check_time_calibration',
                    kwargs='{"q_options": {"timeout": 3500}}',
                    schedule_type=Schedule.DAILY,
                    next_run=now.replace(hour=2, minute=50, second=0, microsecond=0) + timedelta(days=1),
                    repeats=-1,
                )
                print("Scheduled: check_time_calibration (kazdou noc, vcerejsi den)")

            if not Schedule.objects.filter(func='rtbolidozor_backend.tasks.match_gmn').exists():
                Schedule.objects.create(
                    func='rtbolidozor_backend.tasks.match_gmn',
                    kwargs='{"q_options": {"timeout": 3500}}',
                    schedule_type=Schedule.MINUTES,
                    minutes=360,
                    next_run=now + timedelta(hours=1),
                    repeats=-1,
                )
                print("Scheduled: match_gmn (kazdych 6 hodin, poslednich 7 noci)")

            if not Schedule.objects.filter(func='rtbolidozor_backend.tasks.make_reports').exists():
                Schedule.objects.create(
                    func='rtbolidozor_backend.tasks.make_reports',
                    kwargs='{"q_options": {"timeout": 2300}}',
                    schedule_type=Schedule.MINUTES,
                    minutes=30,
                    repeats=-1,
                )
                print("Scheduled: make_reports (kazdych 30 minut)")

            for func, minutes, timeout, delay in (
                    ('tasks.index_history', 30, 3500, 10), ('tasks.match_history', 30, 3500, 15), ('tasks.check_indexing', 30, 600, 2),
                    ('daily_counts.count_days', 60, 900, 0)):
                path = f'rtbolidozor_backend.{func}'
                # Zapis v Pythonu, ne JSON: django-q by true neprecetl a pouzil vychozich 500 s
                options = repr({'q_options': {'timeout': timeout, 'ack_failure': True}})
                if not Schedule.objects.filter(func=path).exists():
                    # Bez ack_failure by django-q chybu za hodinu opakoval navic k planu
                    Schedule.objects.create(
                        func=path,
                        kwargs=options,
                        schedule_type=Schedule.MINUTES,
                        minutes=minutes,
                        next_run=now + timedelta(minutes=delay),
                        repeats=-1,
                    )
                    print(f"Scheduled: {func} (kazdych {minutes} minut)")
                Schedule.objects.filter(func=path).exclude(kwargs=options).update(kwargs=options)

        except Exception as e:
            print(f"Chyba pri registraci scheduled tasku: {e}")
