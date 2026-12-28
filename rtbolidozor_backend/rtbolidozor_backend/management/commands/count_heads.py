from django.core.management.base import BaseCommand

from rtbolidozor_backend import head_counts


class Command(BaseCommand):
    help = "Reads from new reports at how many stations a head echo was measured. The task for reports does it too."

    def handle(self, **options):
        self.stdout.write(str(head_counts.update()))
