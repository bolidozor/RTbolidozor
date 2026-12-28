#!/usr/bin/env bash
# Runs the image behind the site's own nginx, switched to React the way
# docker-compose.react.yml does it, and checks the answers.
set -euo pipefail

image=$1
nginx_dir=$(cd "$(dirname "$0")/../../rtbolidozor_nginx" && pwd)
network=web-check-$$

cleanup() {
  docker rm -f "$network-web" "$network-nginx" >/dev/null 2>&1 || true
  docker network rm "$network" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker build -q -t "$network" -f "$nginx_dir/Dockerfile_nginx" "$nginx_dir" >/dev/null
docker network create "$network" >/dev/null
# nginx starts only when it can resolve the names of all the services.
docker run -d --name "$network-web" --network "$network" --network-alias web \
  --network-alias django --network-alias websocket "$image" >/dev/null
docker run -d --name "$network-nginx" --network "$network" \
  -v "$nginx_dir/frontend.react.conf:/etc/nginx/frontend.conf:ro" "$network" >/dev/null

request() {
  docker exec "$network-web" wget -q -O - "http://$network-nginx:8888$1"
}

for _ in $(seq 20); do
  request / >/dev/null 2>&1 && break
  sleep 0.5
done

for page in / /map /events /snapView '/multibolid?id=1'; do
  request "$page" | grep -q '<div id="root">' || { echo "$page is not the application"; exit 1; }
done
for file in js9.min.js js9support.min.js js9prefs.js js9plugins.js js9.css js9support.css astroemw.wasm; do
  [ "$(request "/js9/$file" | wc -c)" -gt 100 ] || { echo "/js9/$file is missing"; exit 1; }
done
if request /assets/missing.js >/dev/null 2>&1; then
  echo "a missing file must answer 404"
  exit 1
fi
echo "The image serves the site."
