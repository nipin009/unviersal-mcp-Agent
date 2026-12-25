#!/usr/bin/env bash
# Run on the server as root (push.sh does it). First run: installs Docker, asks for the few
# values only you have, generates every other secret, and starts Hugo with HTTPS. Later runs
# keep .env and the data, and only rebuild and restart.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
[ "$(id -u)" = 0 ] || { echo "Run this with sudo." >&2; exit 1; }

if ! docker compose version >/dev/null 2>&1; then
  echo "Installing Docker ..."
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker >/dev/null 2>&1 || true

# Oracle's Ubuntu images reject everything but SSH in the system firewall. The cloud
# console's own firewall (security list) must allow 80 and 443 as well.
if command -v iptables >/dev/null; then
  for port in 80 443; do
    iptables -C INPUT -p tcp --dport "$port" -j ACCEPT 2>/dev/null \
      || iptables -I INPUT 1 -p tcp --dport "$port" -j ACCEPT
  done
  if command -v netfilter-persistent >/dev/null; then
    netfilter-persistent save >/dev/null 2>&1 || true
  fi
fi

ask() { # variable, question, allowed pattern, "secret" to hide typing
  local value
  while true; do
    if [ "${4:-}" = secret ]; then read -rsp "$2: " value; echo; else read -rp "$2: " value; fi
    if [[ "$value" =~ ^$3$ ]]; then printf -v "$1" '%s' "$value"; return; fi
    echo "  That doesn't look right, try again."
  done
}

if [ ! -f .env ]; then
  ask domain "Site address, without https:// (e.g. my-hugo.duckdns.org)" '[a-z0-9-]+(\.[a-z0-9-]+)+'
  echo "  In Google Cloud, the redirect URI is: https://$domain/oauth/google/callback"
  ask email "Your Google email (becomes the admin)" '[^[:space:]@]+@[A-Za-z0-9.-]+'
  ask client_id "Google OAuth client ID" '[A-Za-z0-9._-]+'
  ask client_secret "Google OAuth client secret (hidden)" '[A-Za-z0-9._-]+' secret
  ask gemini_key "Gemini API key (hidden)" '[A-Za-z0-9._-]+' secret
  cat > .env.new <<ENV
HUGO_DOMAIN=$domain
NEXUS_PUBLIC_URL_PROD=https://$domain
NEXUS_SECRET_KEY=$(openssl rand -base64 32 | tr '+/' '-_')
NEXUS_JWT_SECRET=$(openssl rand -hex 48)
POSTGRES_USER=nexus
POSTGRES_PASSWORD=$(openssl rand -hex 24)
POSTGRES_DB=nexus
SEARXNG_SECRET=$(openssl rand -hex 32)
NEXUS_ADMIN_EMAIL=$email
NEXUS_ADMIN_PASSWORD=$(openssl rand -hex 24)
NEXUS_PASSWORD_LOGIN=false
NEXUS_GOOGLE_CLIENT_ID=$client_id
NEXUS_GOOGLE_CLIENT_SECRET=$client_secret
NEXUS_GOOGLE_ALLOW_ANYONE=true
GOOGLE_API_KEY=$gemini_key
NEXUS_LLM_PROVIDER=google_genai
NEXUS_LLM_MODEL=gemini-3.1-flash-lite
NEXUS_LLM_ALTERNATIVES=[]
NEXUS_VISION_MODEL=google_genai:gemini-3.1-flash-lite
NEXUS_OLLAMA_BASE_URL_DOCKER=http://ollama:11434
NEXUS_MCP_CONFIG_PATH=/app/config/mcp_servers.demo.yaml
NEXUS_SCHEDULER_ENABLED=false
NEXUS_SPEECH_MODEL=
NEXUS_USER_DAILY_MESSAGES=10
NEXUS_GUESTS_DAILY_MESSAGES=200
NEXUS_UPLOAD_RETENTION_HOURS=24
ENV
  mv .env.new .env
fi

# The containers run as other users and read these.
chmod -R a+rX config infra backend mcp_servers frontend
mkdir -p workspace
chown 10001:10001 workspace

compose() { docker compose --profile app --profile demo --profile deploy "$@"; }
echo "Starting the embedding model ..."
compose up -d --wait ollama
for _ in $(seq 30); do compose exec -T ollama ollama list >/dev/null 2>&1 && break; sleep 2; done
compose exec -T ollama ollama pull nomic-embed-text
echo "Building and starting Hugo (the first build is slow) ..."
compose up -d --build --wait
compose restart web   # nginx looks the API's address up only when it starts
docker image prune -f >/dev/null

echo
echo "Hugo is running: https://$(sed -n 's/^HUGO_DOMAIN=//p' .env)"
