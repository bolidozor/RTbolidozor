from django.db import migrations, models

import rtbolidozor_backend.metadata

HELP = 'Any JSON object, up to 16 KB. Shown publicly on the web and in the API.'


class Migration(migrations.Migration):

    dependencies = [
        ('rtbolidozor_backend', '0006_gmn_matches'),
    ]

    # A nullable column without a default only changes the catalogue, the tables are not rewritten.
    # It still needs a short exclusive lock. Rather than block the site behind a long query, the
    # migration gives up after 5 seconds; nothing is changed then and it can be run again.
    operations = [
        migrations.RunSQL("SET LOCAL lock_timeout = '5s'", migrations.RunSQL.noop),
    ] + [
        migrations.AddField(
            model_name=model,
            name='metadata',
            field=models.JSONField(blank=True, help_text=HELP, null=True,
                                   validators=[rtbolidozor_backend.metadata.validate_metadata]),
        )
        for model in ('observatory', 'station', 'snapshot', 'event', 'multistationevent')
    ]
