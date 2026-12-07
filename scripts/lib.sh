# Shared helpers for the scripts in this directory (source, don't execute).
# shellcheck shell=bash

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

APP_UID="${APP_UID:-10001}"
APP_GID="${APP_GID:-10001}"
TS_HOSTNAME="${TS_HOSTNAME:-fitness-mcp}"
PUBLIC_BASE_URL="${PUBLIC_BASE_URL:-}"
SECRETS_DIR="${SECRETS_DIR:-$REPO_ROOT/secrets}"
PUBLIC_HOST="${PUBLIC_BASE_URL#https://}"
PUBLIC_HOST="${PUBLIC_HOST%%/*}"

if [[ -t 1 ]]; then
  C_OK=$'\e[32m' C_WARN=$'\e[33m' C_ERR=$'\e[31m' C_DIM=$'\e[2m' C_OFF=$'\e[0m'
else
  C_OK="" C_WARN="" C_ERR="" C_DIM="" C_OFF=""
fi

info() { printf '%s\n' "$*" >&2; }
ok()   { printf '%s✔%s %s\n' "$C_OK" "$C_OFF" "$*"; }
warn() { printf '%s!%s %s\n' "$C_WARN" "$C_OFF" "$*"; }
fail() { printf '%s✘%s %s\n' "$C_ERR" "$C_OFF" "$*"; }
die()  { printf '%sError:%s %s\n' "$C_ERR" "$C_OFF" "$*" >&2; exit 1; }

require_docker() {
  if ! docker info >/dev/null 2>&1; then
    die "Docker is not available to user $(id -un). Log in again (docker group) or run: sg docker -c \"$0 $*\""
  fi
}

dc() { docker compose "$@"; }

# compose_image SERVICE: the image reference docker compose resolves for SERVICE (FCM_VERSION from .env).
compose_image() {
  dc config --format json | python3 -c 'import json, sys; print(json.load(sys.stdin)["services"][sys.argv[1]]["image"])' "$1"
}

require_env() {
  [[ -n "$PUBLIC_BASE_URL" ]] || die "Missing .env with PUBLIC_BASE_URL (cp .env.example .env && chmod 600 .env)."
}

# Shapes of the ntfy settings of `healthcheck.sh --notify`. Both values end up inside a quoted string of a curl
# config (see ntfy_post), so neither may hold whitespace, a quote or a backslash.
# The topic URL: http(s)://host[:port]/[prefix/]topic, without user info, query or fragment.
NTFY_URL_RE='^https?://[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:[0-9]{1,5})?(/[A-Za-z0-9._~%-]+)+$'
# The access token: the characters of an HTTP Bearer token (ntfy's own look like tk_...).
NTFY_TOKEN_RE='^[A-Za-z0-9._~+/=-]{1,256}$'

# ntfy_post URL TOKEN TITLE BODY: publishes the plain-text file BODY to the ntfy topic URL and prints the HTTP
# status (000 = no answer). An empty TOKEN sends no Authorization header. The topic URL and the token are both
# secrets: they reach curl through a config on stdin, so neither is ever on a command line. The caller checks
# URL against NTFY_URL_RE and TOKEN against NTFY_TOKEN_RE first.
ntfy_post() {
  {
    printf 'url = "%s"\n' "$1"
    [[ -z "$2" ]] || printf 'header = "Authorization: Bearer %s"\n' "$2"
  } | curl -s --max-time 15 -o /dev/null -w '%{http_code}' -H "Title: $3" \
        -H 'Content-Type: text/plain; charset=utf-8' --data-binary "@$4" -K - || true
}
