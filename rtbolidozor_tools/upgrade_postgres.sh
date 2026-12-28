#!/bin/bash
# Prevede databazi z PostgreSQL 13 do 18. Bezici databazi jen cte, jeji adresar se nemeni.
#
#   ./upgrade_postgres.sh trial   zkouska za provozu: zmeri cas, porovna pocty radku a kopii smaze
#   ./upgrade_postgres.sh final   ostry prevod do /data/bolidozor/postgres18, web a worker musi byt zastavene
#
# Prihlasovaci udaje bere z .env. Potrebuje misto asi jako databaze a jeji zaloha dohromady.
set -euo pipefail

MODE="${1:-}"
DATA="${DATA:-/data/bolidozor}"
SOURCE="${SOURCE:-bolidozor-postgres}"
TARGET=bolidozor-postgres18-new
JOBS="${JOBS:-4}"
APPS="bolidozor-django bolidozor-websocket bolidozor-worker"

case "$MODE" in
  trial) DIR="$DATA/postgres18-trial" ;;
  final) DIR="$DATA/postgres18" ;;
  *) sed -n '2,8p' "$0"; exit 1 ;;
esac

if [ -e "$DIR" ]; then
  echo "$DIR uz existuje. Zkontroluj ho a pred dalsim pokusem presun jinam."
  exit 1
fi
if [ "$MODE" = final ]; then
  for app in $APPS; do
    if [ "$(docker inspect -f '{{.State.Running}}' "$app" 2>/dev/null)" = true ]; then
      echo "$app jeste bezi, zmeny by se ztratily. Nejdriv ho zastav."
      exit 1
    fi
  done
fi

NETWORK=$(docker inspect -f '{{range $name, $_ := .NetworkSettings.Networks}}{{$name}}{{"\n"}}{{end}}' "$SOURCE" | head -1)

cleanup() { docker rm -f "$TARGET" >/dev/null 2>&1 || true; }
trap cleanup EXIT

docker run -d --name "$TARGET" --network "$NETWORK" --env-file "$DATA/.env" --shm-size=1g \
  -v "$DIR:/var/lib/postgresql" postgres:18 >/dev/null
# Pri zakladani databaze bezi server jen na socketu, -h pocka az na ten konecny
for _ in $(seq 60); do
  docker exec "$TARGET" pg_isready -q -h 127.0.0.1 && break
  sleep 1
done

inside() { docker exec -e SOURCE="$SOURCE" -e JOBS="$JOBS" "$TARGET" bash -euo pipefail -c "
  export PGUSER=\${POSTGRES_USER:-postgres} PGPASSWORD=\${POSTGRES_PASSWORD:-}
  export PGDATABASE=\${POSTGRES_DB:-\$PGUSER} DUMP=/var/lib/postgresql/dump
  $1"; }

COUNTS="select format('select %L, count(*) from %I.%I;', c.relname, n.nspname, c.relname)
  from pg_class c join pg_namespace n on n.oid = c.relnamespace
  where c.relkind = 'r' and n.nspname = 'public' order by c.relname"

echo "$(date +%T) zaloha"
inside 'pg_dump -h "$SOURCE" -Fd -j "$JOBS" -f "$DUMP"; du -sh "$DUMP"'
echo "$(date +%T) nahrani do PostgreSQL 18"
inside 'pg_restore --exit-on-error -j "$JOBS" -d "$PGDATABASE" "$DUMP"; vacuumdb -q --analyze-only -j "$JOBS"'
echo "$(date +%T) kontrola poctu radku"
if [ "$MODE" = final ]; then
  inside "
    psql -h \"\$SOURCE\" -Atc \"$COUNTS\" | psql -h \"\$SOURCE\" -At > /tmp/old
    psql -Atc \"$COUNTS\" | psql -At > /tmp/new
    diff /tmp/old /tmp/new && echo \"Vsechny tabulky souhlasi: \$(wc -l < /tmp/new)\""
else
  # Za provozu mezitim pribyvaji radky, takze se jen vypise rozdil
  inside "
    psql -h \"\$SOURCE\" -Atc \"$COUNTS\" | psql -h \"\$SOURCE\" -At > /tmp/old
    psql -Atc \"$COUNTS\" | psql -At > /tmp/new
    diff /tmp/old /tmp/new || true"
fi
echo "$(date +%T) hotovo"

docker stop -t 60 "$TARGET" >/dev/null
if [ "$MODE" = trial ]; then
  docker run --rm -v "$DATA:/data" postgres:18 rm -rf /data/postgres18-trial
else
  echo "Zaloha zustala v $DIR/dump. Ted spust novou verzi: docker compose up -d --build"
fi
