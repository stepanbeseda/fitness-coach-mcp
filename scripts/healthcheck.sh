#!/usr/bin/env bash
# Health of the whole stack. Exit code 0 = healthy, 1 = something needs attention (a problem, or with
# --notify an ntfy alert that could not be sent), 2 = bad arguments.
#
#   scripts/healthcheck.sh                     full report
#   scripts/healthcheck.sh --quiet             print only problems (for cron)
#   scripts/healthcheck.sh --quiet --notify    also send changes of the problem set to ntfy (for cron)
#
# Checks: container health, Tailscale node + Funnel, ports 8080 and 9002 of the node closed to the tailnet,
# OAuth discovery over the tailnet and through the public Funnel path, the login page not being public, Garmin
# tokens, the coach memory database, the coach nightly history, the Hevy API key, drift of the pinned Claude
# client metadata and the age of the newest backup.
#
# --notify publishes to the ntfy topic of HEALTHCHECK_NTFY_URL in .env (the full topic URL, for example
# https://ntfy.sh/<topic> or a topic of a self-hosted ntfy server) when the set of failing checks changes, and
# once when all pass again. Every problem has a key (the failing check); a changed line under the same key is
# no change. The last accepted set is kept in
# ${XDG_STATE_HOME:-~/.local/state}/fitness-coach-mcp/healthcheck-notify.state. The message is plain text with
# the title "fitness-coach-mcp healthcheck" and holds only the lines of the failing checks. An access token in
# secrets/ntfy_token (scripts/setup-secrets.sh ntfy-token) is sent as "Authorization: Bearer"; without that
# file the message goes out without authentication (a public topic). The topic URL is a secret like the token
# (whoever knows the topic can read it): both go to curl on stdin and the text in a temporary file, so none of
# them is ever on a command line or in the output.
source "$(dirname "$0")/lib.sh"

usage() {
  sed -n '2,7p' "$REPO_ROOT/scripts/healthcheck.sh" | sed 's/^# \{0,1\}//' >&2
  exit 2
}

QUIET=0
NOTIFY=0
for arg in "$@"; do
  case "$arg" in
    --quiet) QUIET=1 ;;
    --notify) NOTIFY=1 ;;
    *) usage ;;
  esac
done

require_docker
require_env

problems=0
fail_keys=()
fail_texts=()
notify_failed=0
NOTIFY_TMP=""
report_ok()   { [[ $QUIET == 1 ]] || ok "$*"; }
report_warn() { warn "$*"; }
# report_fail KEY TEXT...: KEY names the failing check (no whitespace); the notify step compares keys, not texts.
report_fail() {
  local key="$1"
  [[ -n "$key" && "$key" != *[[:space:]]* ]] || die "healthcheck.sh: report_fail needs a problem key (bug)"
  shift
  fail "$*"
  problems=$((problems + 1))
  fail_keys+=("$key")
  fail_texts+=("$*")
}

# 1. containers
for svc in ts gateway hevy-mcp garmin-mcp coach-mcp; do
  cid="$(dc ps -q "$svc" 2>/dev/null || true)"
  if [[ -z "$cid" ]]; then
    report_fail "container-$svc" "$svc: not running"
    continue
  fi
  health="$(docker inspect -f '{{.State.Status}}/{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$cid")"
  if [[ "$health" == "running/healthy" ]]; then
    report_ok "$svc: $health"
  else
    report_fail "container-$svc" "$svc: $health"
  fi
done

# 2. tailscale node and funnel
ts_json="$(dc exec -T ts tailscale --socket /tmp/tailscaled.sock status --json 2>/dev/null || true)"
state="$(jq -r '.BackendState // empty' <<<"$ts_json" 2>/dev/null || true)"
dns="$(jq -r '.Self.DNSName // empty' <<<"$ts_json" 2>/dev/null || true)"
if [[ "$state" == "Running" && "${dns%.}" == "$PUBLIC_HOST" ]]; then
  report_ok "tailscale: node ${dns%.} online"
else
  report_fail tailscale-node "tailscale: state '${state:-?}', DNS '${dns:-?}' (expected $PUBLIC_HOST)"
fi
funnel="$(dc exec -T ts tailscale --socket /tmp/tailscaled.sock serve status --json 2>/dev/null || true)"
if jq -e --arg h "${PUBLIC_HOST}:443" '.AllowFunnel[$h] == true' <<<"$funnel" >/dev/null 2>&1; then
  report_ok "funnel: on for ${PUBLIC_HOST}:443"
else
  report_fail funnel-config "funnel: not on (check the funnel nodeAttrs for the tag in the tailnet policy)"
fi

# 2b. no way around tailscale serve: in userspace mode tailscaled forwards tailnet connections for ports without a
# serve handler to 127.0.0.1:<port> in the sidecar; 8080 (gateway) and 9002 (tailscaled health) must not answer.
if [[ "$state" == "Running" ]]; then
  node_ip="$(jq -r '[.Self.TailscaleIPs[]? | select(test("^[0-9]+(\\.[0-9]+){3}$"))][0] // empty' <<<"$ts_json" 2>/dev/null || true)"
  if [[ -z "$node_ip" ]]; then
    report_warn "tailnet: no IPv4 address of the node, port probe skipped"
  else
    for port in 8080 9002; do
      probe="$(curl -s -o /dev/null --max-time 3 -w '%{time_connect} %{exitcode}' "http://$node_ip:$port/" 2>/dev/null || true)"
      connect="${probe%% *}"
      code="${probe##* }"
      if [[ -n "$connect" && ! "$connect" =~ ^0(\.0+)?$ ]]; then
        report_fail "tailnet-direct-$port" "tailnet: port $port of the node accepts connections that bypass tailscale serve → scripts/check-ingress.py; README, Security model"
      elif [[ "$code" == 7 ]]; then
        report_ok "tailnet: port $port of the node does not accept connections (refused)"
      elif [[ "$code" == 28 ]]; then
        report_ok "tailnet: port $port of the node does not accept connections (no answer)"
      else
        report_warn "tailnet: probe of port $port inconclusive (curl exit ${code:-?})"
      fi
    done
  fi
fi

# 3. discovery over the tailnet
meta="$(curl -fsS --max-time 10 "$PUBLIC_BASE_URL/.well-known/oauth-authorization-server" 2>/dev/null || true)"
if [[ "$(jq -r '.issuer // empty' <<<"$meta" 2>/dev/null)" == "$PUBLIC_BASE_URL" ]]; then
  report_ok "tailnet: OAuth metadata OK"
else
  report_fail tailnet-metadata "tailnet: OAuth metadata unreachable ($PUBLIC_BASE_URL)"
fi
for b in hevy garmin coach; do
  challenge="$(curl -sS --max-time 10 -o /dev/null -D - -X POST "$PUBLIC_BASE_URL/$b/mcp" 2>/dev/null | tr -d '\r' || true)"
  if grep -q '^HTTP/[0-9.]* 401' <<<"$challenge" && grep -qi '^www-authenticate: Bearer resource_metadata=' <<<"$challenge"; then
    report_ok "tailnet: /$b/mcp without a token returns 401 + resource_metadata"
  else
    report_fail "tailnet-mcp-$b" "tailnet: /$b/mcp does not return the expected 401 challenge"
  fi
done

# 4. public path (Funnel) resolved via public DNS. The name has several relay addresses run by Tailscale; clients
# move on to the next one when a relay does not answer, so only silence of all of them, twice, is a problem.
mapfile -t public_ips < <(curl -fsS --max-time 10 -H 'accept: application/dns-json' \
  "https://cloudflare-dns.com/dns-query?name=${PUBLIC_HOST}&type=A" 2>/dev/null \
  | jq -r '.Answer[]? | select(.type==1) | .data' 2>/dev/null || true)

# pub URL: prints "<HTTP code> <relay IP>" of the first relay that answers, "000 -" when none does. Any HTTP
# answer is final (a wrong code is never retried); only a connection without an answer moves on.
pub() {
  local round ip code
  for round in 1 2; do
    [[ $round == 1 ]] || sleep 5
    for ip in "${public_ips[@]}"; do
      code="$(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' --resolve "${PUBLIC_HOST}:443:${ip}" "$1" 2>/dev/null || true)"
      if [[ "$code" =~ ^[1-9][0-9][0-9]$ ]]; then
        printf '%s %s' "$code" "$ip"
        return 0
      fi
    done
  done
  printf '000 -'
}

if [[ ${#public_ips[@]} -eq 0 ]]; then
  report_fail funnel-dns "funnel: public DNS returns no A record for $PUBLIC_HOST"
else
  read -r prm prm_ip <<<"$(pub "$PUBLIC_BASE_URL/.well-known/oauth-protected-resource/garmin/mcp")"
  read -r authz _ <<<"$(pub "$PUBLIC_BASE_URL/authorize")"
  case "$prm" in
    200) report_ok "funnel ($prm_ip): discovery publicly reachable" ;;
    000) report_fail funnel-discovery "funnel: discovery gets no answer from any relay (${public_ips[*]})" ;;
    *) report_fail funnel-discovery "funnel ($prm_ip): discovery returns HTTP $prm" ;;
  esac
  case "$authz" in
    403) report_ok "funnel: login page not publicly reachable (403)" ;;
    000) report_fail funnel-login "funnel: /authorize gets no answer from any relay (expected 403)" ;;
    *) report_fail funnel-login "funnel: /authorize returns HTTP $authz (expected 403)" ;;
  esac
fi

# 5. Garmin tokens
if dc exec -T garmin-mcp python -m garmin_coach_mcp.login --check >/dev/null 2>&1; then
  report_ok "garmin: tokens valid"
else
  report_fail garmin-tokens "garmin: tokens missing or expired → scripts/garmin-login.sh"
fi

# 5b. coach memory database
if dc exec -T coach-mcp python -c "import json,sys,urllib.request; d=json.load(urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=5)); sys.exit(0 if d.get('db') == 'ok' else 1)" >/dev/null 2>&1; then
  report_ok "coach: database OK"
else
  report_fail coach-db "coach: database unavailable → docker compose logs coach-mcp"
fi

# 5c. nightly history (informational)
hist="$(dc exec -T coach-mcp python -c "import json,urllib.request; print(json.load(urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=5)).get('history', '?'))" 2>/dev/null || echo '?')"
case "$hist" in
  on) report_ok "coach: nightly history on" ;;
  off) report_ok "coach: nightly history off (COACH_HISTORY_ENABLED in .env)" ;;
  stopped) report_fail coach-history "coach: nightly history stopped → docker compose logs coach-mcp and docker compose restart coach-mcp" ;;
  *) report_warn "coach: nightly history state unknown" ;;
esac

# 6. Hevy API key
if [[ -r "$SECRETS_DIR/hevy_api_key" ]]; then
  code="$(printf 'api-key: %s\n' "$(tr -d '\r\n' < "$SECRETS_DIR/hevy_api_key")" | curl -sS --max-time 15 \
          -o /dev/null -w '%{http_code}' -H @- https://api.hevyapp.com/v1/user/info 2>/dev/null || echo 000)"
  case "$code" in
    200) report_ok "hevy: API key valid" ;;
    401|403) report_fail hevy-key "hevy: API key rejected → scripts/setup-secrets.sh hevy-key" ;;
    *) report_warn "hevy: API not responding (HTTP $code)" ;;
  esac
else
  report_warn "hevy: secrets/hevy_api_key not readable for $(id -un), skipping"
fi

# 7. drift of pinned Claude client metadata documents (CIMD)
drift="$(python3 - "$REPO_ROOT/gateway/config.toml" <<'PY' 2>&1
import json, sys, tomllib, urllib.request
config = tomllib.load(open(sys.argv[1], "rb"))
issues = []
for client in config["clients"]:
    cid = client["client_id"]
    if not cid.startswith("https://"):
        continue
    try:
        req = urllib.request.Request(cid, headers={"Accept": "application/json", "User-Agent": "fitness-coach-mcp-healthcheck"})
        doc = json.load(urllib.request.urlopen(req, timeout=10))
    except Exception as exc:
        issues.append(f"WARN {cid}: cannot download ({exc})")
        continue
    live = {u.split("?")[0] for u in doc.get("redirect_uris", [])}
    pinned = set(client["redirect_uris"])
    missing = sorted(live - pinned)
    if missing:
        issues.append(f"FAIL {cid}: new redirect_uris {missing} → add them to gateway/config.toml, commit, then scripts/deploy.sh")
print("\n".join(issues))
PY
)"
if [[ -z "$drift" ]]; then
  report_ok "claude CIMD: pinned metadata matches the live documents"
else
  while IFS= read -r line; do
    case "$line" in
      FAIL*)
        rest="${line#FAIL }"
        cid="${rest%%: *}"
        report_fail "cimd:$cid" "claude CIMD: $rest"
        ;;
      *) report_warn "claude CIMD: ${line#WARN }" ;;
    esac
  done <<<"$drift"
fi

# 8. age of the newest backup (scripts/backup.sh names its archives by UTC time)
backup_dir="${BACKUP_DIR:-}"
backup_max="${BACKUP_MAX_AGE_HOURS:-26}"
if [[ -z "$backup_dir" ]]; then
  report_ok "backup: BACKUP_DIR not set, backup age not checked"
elif [[ ! "$backup_max" =~ ^[1-9][0-9]{0,2}$ ]]; then
  report_fail backup "backup: BACKUP_MAX_AGE_HOURS must be a whole number of hours from 1 to 999"
elif [[ "$backup_dir" != /* || ! -d "$backup_dir" || ! -r "$backup_dir" || ! -x "$backup_dir" ]]; then
  report_fail backup "backup: BACKUP_DIR is not an absolute path to a readable directory → docs/operations.md, Backups"
else
  # `|| true`: under pipefail a grep without a match would end the script.
  newest="$(find "$backup_dir" -mindepth 1 -maxdepth 1 -type f -printf '%f\n' 2>/dev/null \
    | grep -E '^fitness-coach-backup-[0-9]{8}T[0-9]{6}Z\.tgz$' | LC_ALL=C sort | tail -n1 || true)"
  if [[ -z "$newest" ]]; then
    report_fail backup "backup: no archive in BACKUP_DIR yet → scripts/backup.sh"
  else
    stamp="${newest#fitness-coach-backup-}"
    stamp="${stamp%.tgz}"
    then_ts="$(date -u -d "${stamp:0:4}-${stamp:4:2}-${stamp:6:2} ${stamp:9:2}:${stamp:11:2}:${stamp:13:2}" +%s 2>/dev/null)" \
      || then_ts=""
    if [[ -z "$then_ts" ]]; then
      report_fail backup "backup: cannot read the time of the newest archive $newest"
    else
      age=$(( $(date +%s) - then_ts ))
      if (( age < -3600 )); then
        report_fail backup "backup: newest archive $newest lies in the future → check the clock and BACKUP_DIR"
      elif (( age > backup_max * 3600 )); then
        report_fail backup "backup: newest archive is $(( age / 3600 )) h old (limit $backup_max h) → scripts/backup.sh, docs/operations.md Troubleshooting"
      else
        report_ok "backup: newest archive $(( age / 3600 )) h old"
      fi
    fi
  fi
fi

# notify_fail REASON: a message that did not go out. The problems are repeated on stderr, because the
# recommended cron line drops stdout and cron mail must still carry them.
notify_fail() {
  notify_failed=1
  printf 'Notify failed: %s. The next run with --notify tries again.\n' "$1" >&2
  if (( problems > 0 )); then
    printf 'Current problems:\n' >&2
    local text
    for text in "${fail_texts[@]}"; do
      printf '  - %s\n' "$text" >&2
    done
  fi
}

# Sends the change of the problem set to ntfy (see the header). Every failure calls notify_fail and returns.
# No failure line ever holds the topic URL or the token.
notify_step() {
  local url="${HEALTHCHECK_NTFY_URL:-}" token_file="$SECRETS_DIR/ntfy_token" token=""
  if [[ -z "$url" ]]; then
    notify_fail "HEALTHCHECK_NTFY_URL is not set in .env (the ntfy topic URL, for example https://ntfy.sh/<topic>)"
    return 0
  fi
  if [[ ! "$url" =~ $NTFY_URL_RE ]]; then
    notify_fail "HEALTHCHECK_NTFY_URL in .env is not an ntfy topic URL (http(s)://host/topic, no query, no spaces)"
    return 0
  fi
  # The token is optional: no file means a topic without authentication.
  if [[ -e "$token_file" || -L "$token_file" ]]; then
    if [[ ! -f "$token_file" || ! -r "$token_file" ]]; then
      notify_fail "secrets/ntfy_token is not readable for $(id -un)"
      return 0
    fi
    # One line, with or without a line end (LF or CRLF). A NUL byte becomes a space, and so a refused token:
    # bash would drop it from the substitution.
    token="$(tr '\000' ' ' < "$token_file")"
    token="${token%$'\r'}"
    if [[ ! "$token" =~ $NTFY_TOKEN_RE ]]; then
      notify_fail "secrets/ntfy_token does not hold an access token (scripts/setup-secrets.sh ntfy-token, or delete the file for a topic without a token)"
      return 0
    fi
  fi

  local dir="${XDG_STATE_HOME:-${HOME:-}/.local/state}/fitness-coach-mcp"
  local state="$dir/healthcheck-notify.state"
  umask 077
  if ! mkdir -p "$dir" 2>/dev/null || ! { exec 8>>"$dir/healthcheck-notify.lock"; } 2>/dev/null; then
    notify_fail "cannot write the state file in $dir"
    return 0
  fi
  if ! flock -n 8; then
    notify_fail "another healthcheck.sh --notify run is in progress"
    return 0
  fi

  NOTIFY_TMP="$(mktemp -d 2>/dev/null)" || NOTIFY_TMP=""
  if [[ -z "$NOTIFY_TMP" ]]; then
    notify_fail "cannot create a temporary directory"
    return 0
  fi
  local i text key
  : > "$NOTIFY_TMP/current"
  for i in "${!fail_keys[@]}"; do
    key="${fail_keys[$i]}"
    text="${fail_texts[$i]}"
    text="${text//$'\t'/ }"
    text="${text//$'\n'/ }"
    printf '%s\t%s\n' "$key" "$text" >> "$NOTIFY_TMP/current"
  done

  local verdict
  verdict="$(python3 - "$state" "$NOTIFY_TMP/current" "$NOTIFY_TMP/body.txt" "$state.new" 2>/dev/null <<'PY'
import sys

# ntfy keeps a message of up to 4096 bytes as text; a longer one would arrive as an attachment.
LIMIT = 4000


def read_pairs(path):
    pairs = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh.read().split("\n"):
                key, sep, text = line.partition("\t")
                if sep and key and key not in pairs:
                    pairs[key] = text
    except FileNotFoundError:
        pass
    return pairs


state, current, body, newstate = sys.argv[1:5]
prev = read_pairs(state)
cur = read_pairs(current)
with open(newstate, "w", encoding="utf-8") as fh:
    fh.write("".join(f"{k}\t{t}\n" for k, t in cur.items()))
if set(cur) == set(prev):
    print("none")
    sys.exit(0)
new = [t for k, t in cur.items() if k not in prev]
still = [t for k, t in cur.items() if k in prev]
resolved = [t for k, t in prev.items() if k not in cur]
if cur:
    n = len(cur)
    lines = [f"⚠️ fitness-coach-mcp: {n} problem{'s' if n != 1 else ''}"]
else:
    lines = ["✅ fitness-coach-mcp: all checks pass again"]
for title, items in (("New:", new), ("Still:", still), ("Resolved:", resolved)):
    if items:
        lines.append(title)
        lines.extend(f"- {t}" for t in items)
cut = 0
while True:
    tail = f"\n… {cut} more line{'s' if cut != 1 else ''}" if cut else ""
    text = "\n".join(lines) + tail
    if len(text.encode("utf-8")) <= LIMIT or len(lines) == 1:
        break
    lines.pop()
    cut += 1
with open(body, "w", encoding="utf-8") as fh:
    fh.write(text)
print("send")
PY
)" || verdict=""
  if [[ "$verdict" != "none" && "$verdict" != "send" ]]; then
    rm -f "$state.new"
    notify_fail "the message could not be composed (python3 failed)"
    return 0
  fi

  if [[ "$verdict" == "send" ]]; then
    local code
    code="$(ntfy_post "$url" "$token" "fitness-coach-mcp healthcheck" "$NOTIFY_TMP/body.txt")"
    if [[ ! "$code" =~ ^2[0-9][0-9]$ ]]; then
      rm -f "$state.new"
      notify_fail "ntfy did not accept the message (HTTP $code)"
      return 0
    fi
  fi
  if ! mv -f "$state.new" "$state"; then
    notify_fail "cannot write the state file in $dir"
    return 0
  fi
  if [[ "$verdict" == "send" ]]; then
    report_ok "notify: ntfy message sent"
  else
    report_ok "notify: no change since the last run, nothing sent"
  fi
}

cleanup() { [[ -z "$NOTIFY_TMP" ]] || rm -rf "$NOTIFY_TMP"; }
trap cleanup EXIT
if [[ $NOTIFY == 1 ]]; then
  notify_step
fi

if [[ $problems -eq 0 ]]; then
  [[ $notify_failed == 0 ]] || exit 1
  [[ $QUIET == 1 ]] || ok "All good."
  exit 0
fi
fail "Problems: $problems"
exit 1
