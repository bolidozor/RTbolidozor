from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import migrations, models


class Migration(migrations.Migration):
    # Builds the indexes without blocking the indexing of new files; that cannot run in a transaction.
    atomic = False

    dependencies = [
        ("rtbolidozor_backend", "0008_station_managers"),
    ]

    operations = [
        AddIndexConcurrently(
            model_name="event",
            index=models.Index(fields=["obs_start_time", "id"], name="event_time"),
        ),
        AddIndexConcurrently(
            model_name="snapshot",
            index=models.Index(fields=["timestamp", "id"], name="snapshot_time"),
        ),
    ]
