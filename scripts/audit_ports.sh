#!/usr/bin/env bash
# GridGuard - Sprint 6 / Lane 7: open-port audit (attack-surface minimisation).
#
# Three independent checks, each exits non-zero on a violation:
#   --static           render docker-compose.prod.yml + the security overlay and inspect every published port
#   --live  [PROJECT]  inspect the ports of RUNNING containers of a compose project (default gridguard-prod)
#   --scan  HOST       nmap the host from outside the stack; only allow-listed ports may be open
# Default (no flag): --static and --live.
#
# Options: --allow "80 443 8883"   change the allow-list (the netlab publishes only 8883)
#          --ignore "111"          --scan only: ports of the scanned host that are not part of this stack
#          --project NAME          compose project for --live
# Policy: PostgreSQL 5432, Redis 6379, MQTT 1883, the AI service/vector store, backend 8000 and the
# EMQX dashboard/Erlang ports must never be reachable from outside. Only Caddy (80/443) and the
# hardened EMQX mTLS listener (8883) may be published.

set -uo pipefail
cd "$(dirname "$0")/.."

PROJECT="${COMPOSE_PROJECT:-gridguard-prod}"
ALLOWED_PORTS=(80 443 8883)
FORBIDDEN_PORTS=(1883 3000 4370 5369 5432 6379 8000 8001 8083 8084 8888 18083)
FILES=(docker-compose.prod.yml deployments/networks/docker-compose.security.yml)
AUDITOR_IMAGE="${AUDITOR_IMAGE:-gridguard-iot-auditor:latest}"
FAILS=0
IGNORED_PORTS=()
DO_STATIC=0; DO_LIVE=0; SCAN_HOST=""

ok()   { echo "  [ OK ] $*"; }
warn() { echo "  [WARN] $*"; }
fail() { echo "  [FAIL] $*"; FAILS=$((FAILS + 1)); }
in_list() { local n="$1"; shift; local x; for x in "$@"; do [[ "$x" == "$n" ]] && return 0; done; return 1; }

read -r -d '' PYCODE <<'PY' || true
import json, os
d = json.loads(os.environ["GG_JSON"])
allowed = {int(x) for x in os.environ["ALLOWED"].split()}
forbidden = {int(x) for x in os.environ["FORBIDDEN"].split()}
private_tier = ("postgres", "redis", "chroma", "qdrant", "ai-service", "backend", "web-dashboard", "crl")
for name, s in sorted(d["services"].items()):
    if s.get("privileged"):
        print(f"FAIL {name}: runs privileged")
    if s.get("network_mode") == "host":
        print(f"FAIL {name}: network_mode host bypasses every network boundary")
    ports = s.get("ports") or []
    if not ports:
        print(f"OK {name}: no published ports")
        continue
    for p in ports:
        pub, tgt = int(p["published"]), int(p["target"])
        tag = f"{name}: {p.get('host_ip') or '0.0.0.0'}:{pub}->{tgt}/{p.get('protocol', 'tcp')}"
        if any(k in name for k in private_tier):
            print(f"FAIL {tag} (private tier must not publish ports in production)")
        elif pub in forbidden or tgt in forbidden:
            print(f"FAIL {tag} (forbidden port)")
        elif pub not in allowed:
            print(f"FAIL {tag} (not in allow-list {sorted(allowed)})")
        else:
            print(f"OK {tag}")
PY

static_audit() {
  echo "== static: ports published by the rendered compose files =="
  command -v docker >/dev/null 2>&1 || { fail "docker CLI not found"; return; }
  command -v python3 >/dev/null 2>&1 || { fail "python3 not found"; return; }
  local envf args=() f json out line made_env=0
  envf="$(mktemp)"
  if [[ ! -f .env ]]; then : > .env; made_env=1; fi
  cat "${FILES[@]}" | grep -oE '\$\{[A-Za-z0-9_]+:\?' | sed -E 's/^\$\{//; s/:\?$//' | sort -u | sed 's/$/=dummy/' > "$envf"
  for f in "${FILES[@]}"; do args+=(-f "$f"); done
  if ! json="$(docker compose --env-file "$envf" "${args[@]}" config --format json 2>&1)"; then
    rm -f "$envf"; [[ "$made_env" == 1 ]] && rm -f .env; fail "docker compose config failed: ${json:0:300}"; return
  fi
  rm -f "$envf"; [[ "$made_env" == 1 ]] && rm -f .env
  out="$(GG_JSON="$json" ALLOWED="${ALLOWED_PORTS[*]}" FORBIDDEN="${FORBIDDEN_PORTS[*]}" python3 -c "$PYCODE")"
  while IFS= read -r line; do
    case "$line" in
      FAIL*) fail "${line#FAIL }" ;;
      OK*)   ok "${line#OK }" ;;
    esac
  done <<< "$out"
}

live_audit() {
  echo "== live: ports of running containers (project: $PROJECT) =="
  command -v docker >/dev/null 2>&1 || { fail "docker CLI not found"; return; }
  local rows name ports tok hostpart port ip count=0
  rows="$(docker ps --filter "label=com.docker.compose.project=$PROJECT" --format '{{.Names}}|{{.Ports}}')"
  if [[ -z "$rows" ]]; then warn "no running containers for project $PROJECT (start the stack, or pass --project)"; return; fi
  while IFS='|' read -r name ports; do
    count=$((count + 1))
    local published=0
    IFS=',' read -ra toks <<< "$ports"
    for tok in "${toks[@]}"; do
      tok="${tok// /}"
      [[ "$tok" == *"->"* ]] || continue
      published=1
      hostpart="${tok%%->*}"; port="${hostpart##*:}"; ip="${hostpart%:*}"
      if ! [[ "$port" =~ ^[0-9]+$ ]]; then fail "$name: unparsable/range binding '$tok'"; continue; fi
      if in_list "$port" "${FORBIDDEN_PORTS[@]}"; then fail "$name: forbidden port $port published on $ip"
      elif in_list "$port" "${ALLOWED_PORTS[@]}"; then ok "$name: $ip:$port allowed"
      else fail "$name: $ip:$port is not in the allow-list"; fi
    done
    [[ $published == 0 ]] && ok "$name: nothing published to the host"
  done <<< "$rows"
  ok "$count container(s) inspected"
}

scan_audit() {
  local host="$1" spec="${SCAN_PORTS:-1-10000,18083}" nm open p
  echo "== scan: nmap $host ports $spec (from outside the stack) =="
  if command -v nmap >/dev/null 2>&1; then nm=(nmap)
  elif command -v docker >/dev/null 2>&1; then nm=(docker run --rm --network host "$AUDITOR_IMAGE" nmap)
  else fail "neither nmap nor docker available"; return; fi
  open="$("${nm[@]}" -n -Pn -sT -T4 --max-retries 1 --min-rate 1500 -p "$spec" -oG - "$host" 2>/dev/null \
          | grep -oE '[0-9]+/open/' | cut -d/ -f1 | sort -un)"
  if [[ -z "$open" ]]; then warn "no open port found on $host (is the stack running?)"; return; fi
  for p in $open; do
    if in_list "$p" "${ALLOWED_PORTS[@]}"; then ok "port $p open (allow-listed)"
    elif in_list "$p" ${IGNORED_PORTS[@]+"${IGNORED_PORTS[@]}"}; then warn "port $p open but ignored (--ignore): service of the scanned host, not of this stack"
    else fail "port $p is OPEN but not allow-listed"; fi
  done
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --static) DO_STATIC=1; shift ;;
    --live) DO_LIVE=1; shift ;;
    --scan) SCAN_HOST="${2:?--scan needs a host}"; shift 2 ;;
    --project) PROJECT="$2"; shift 2 ;;
    --allow) read -ra ALLOWED_PORTS <<< "$2"; shift 2 ;;
    --ignore) read -ra IGNORED_PORTS <<< "$2"; shift 2 ;;
    -h|--help) sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
done
if [[ $DO_STATIC == 0 && $DO_LIVE == 0 && -z "$SCAN_HOST" ]]; then DO_STATIC=1; DO_LIVE=1; fi

[[ $DO_STATIC == 1 ]] && static_audit
[[ $DO_LIVE == 1 ]] && live_audit
[[ -n "$SCAN_HOST" ]] && scan_audit "$SCAN_HOST"

echo
if [[ $FAILS -eq 0 ]]; then echo "PORT AUDIT PASSED"; exit 0; fi
echo "PORT AUDIT FAILED: $FAILS violation(s)"; exit 1