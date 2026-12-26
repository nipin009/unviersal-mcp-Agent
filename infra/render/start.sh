#!/bin/sh
# Start the API, wait until it is ready, then open the public port: Render shows its loading
# page until that port answers, so nobody meets a half-started site.
set -eu
url="${RENDER_EXTERNAL_URL:-http://localhost:${PORT:-10000}}"
export NEXUS_PUBLIC_URL="${NEXUS_PUBLIC_URL:-$url}"
export NEXUS_APP_URL="$NEXUS_PUBLIC_URL"
export NEXUS_CORS_ORIGINS="[\"$NEXUS_PUBLIC_URL\"]"
# Render's generated values are plain base64; the key must be the URL-safe kind.
NEXUS_SECRET_KEY="$(printf %s "${NEXUS_SECRET_KEY:-}" | tr '+/' '-_')"
export NEXUS_SECRET_KEY

d=/tmp/nginx
mkdir -p "$d"
sed -e "s/listen 80;/listen ${PORT:-10000};/" -e 's#http://api:8000#http://127.0.0.1:8000#' \
    -e "s#/etc/nginx/headers.conf#/app/infra/headers.conf#" /app/infra/nginx.conf > "$d/site.conf"
cat > "$d/nginx.conf" <<CONF
worker_processes 1;
pid $d/nginx.pid;
error_log /dev/stderr warn;
events { worker_connections 256; }
http {
    include /etc/nginx/mime.types;
    access_log off;
    gzip on;
    gzip_types text/css application/javascript application/json image/svg+xml;
    client_body_temp_path $d/body;
    proxy_temp_path $d/proxy;
    fastcgi_temp_path $d/f; uwsgi_temp_path $d/u; scgi_temp_path $d/s;
    include $d/site.conf;
}
CONF

nexus serve --host 127.0.0.1 --port 8000 &
api=$!
trap 'kill -TERM $api 2>/dev/null' TERM INT
until curl -fsS -o /dev/null http://127.0.0.1:8000/health/live 2>/dev/null; do
  kill -0 $api 2>/dev/null || { wait $api; exit 1; }
  sleep 1
done
nginx -c "$d/nginx.conf"
wait $api
