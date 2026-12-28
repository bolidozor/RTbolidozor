#!/bin/bash
# Zkalibruje čas a znovu najde multibolidy za zadané období, den po dni.
# Použití: ./run_multibolid_history.sh YYYY-MM-DD [YYYY-MM-DD]
# Příklad: ./run_multibolid_history.sh 2026-02-01
#          ./run_multibolid_history.sh 2026-02-01 2026-04-30
#
# Poznámka: Nejdřív musí být období zaindexované (reindex_history.sh).

DATE_FROM="${1:?Chybi parametr date_from, napr. 2026-02-01}"
DATE_TO="${2:-$(date -u +%Y-%m-%d)}"

docker exec bolidozor-worker python3 -c "
import django, os
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'rtbolidozor_backend.settings')
django.setup()

from datetime import datetime, timedelta, timezone
from rtbolidozor_backend.tasks import check_time_calibration

day = datetime.strptime('$DATE_FROM', '%Y-%m-%d').replace(tzinfo=timezone.utc)
last = datetime.strptime('$DATE_TO', '%Y-%m-%d').replace(tzinfo=timezone.utc)
while day <= last:
    print(day.date(), check_time_calibration(day), flush=True)
    day += timedelta(days=1)
"
