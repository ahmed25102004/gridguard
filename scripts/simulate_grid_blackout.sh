#!/usr/bin/env bash
# simulate_grid_blackout.sh
# -------------------------------------------------------------------------
# Runs the "grid_blackout" chaos scenario end to end inside the isolated
# Docker lab (security-tools/chaos/lab):
#   1. starts broker + collector + client containers (internal network)
#   2. starts the MQTT telemetry + offline delta-sync workload in the client
#   3. drops 100% of the client's traffic for the profile duration
#   4. restores the network and measures TTR, duplicates and data loss
#   5. ALWAYS removes iptables rules / tc qdiscs and (optionally) the lab
#
# Usage:  scripts/simulate_grid_blackout.sh [--duration SECONDS] [--count N] [--keep-lab]
# Needs:  docker (with compose v2), python3 (or python on Windows Git Bash)
# -------------------------------------------------------------------------
set -Eeuo pipefail
export MSYS_NO_PATHCONV=1   # Git Bash on Windows: stop it rewriting /app/... paths

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CHAOS_DIR="$REPO_ROOT/security-tools/chaos"
COMPOSE_FILE="$CHAOS_DIR/lab/docker-compose.chaos.yml"
RESULTS_DIR="${RESULTS_DIR:-$REPO_ROOT/chaos-results}"
CLIENT="chaos-client"
PROFILE="grid_blackout"
DURATION=""
COUNT=300
KEEP_LAB=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --duration) DURATION="$2"; shift 2 ;;
    --count)    COUNT="$2"; shift 2 ;;
    --keep-lab) KEEP_LAB=1; shift ;;
    -h|--help)  sed -n '2,16p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 64 ;;
  esac
done

PYTHON="$(command -v python3 || command -v python || true)"
[[ -n "$PYTHON" ]] || { echo "ERROR: python3/python not found" >&2; exit 1; }
command -v docker >/dev/null || { echo "ERROR: docker not found" >&2; exit 1; }
docker info >/dev/null 2>&1 || { echo "ERROR: docker daemon is not running" >&2; exit 1; }

SIM=("$PYTHON" "$CHAOS_DIR/network_drop_simulator.py")

cleanup() {
  local status=$?
  set +e
  echo "[cleanup] removing iptables rules and tc qdiscs from $CLIENT ..."
  if docker inspect "$CLIENT" >/dev/null 2>&1; then
    "${SIM[@]}" clear --container "$CLIENT"
    "${SIM[@]}" verify --container "$CLIENT" || echo "[cleanup] WARNING: namespace not clean"
  fi
  if [[ "$KEEP_LAB" -eq 0 ]]; then
    echo "[cleanup] stopping lab containers ..."
    docker compose -f "$COMPOSE_FILE" down -v >/dev/null 2>&1
  else
    echo "[cleanup] --keep-lab given: containers left running"
  fi
  exit "$status"
}
trap cleanup EXIT
trap 'echo "[signal] interrupted"; exit 130' INT TERM

if [[ -n "$DURATION" ]]; then
  # temporary profiles file with the overridden blackout length
  TMP_PROFILES="$(mktemp)"
  "$PYTHON" - "$CHAOS_DIR/chaos_profiles.json" "$TMP_PROFILES" "$DURATION" <<'PY'
import json, sys
src, dst, dur = sys.argv[1], sys.argv[2], float(sys.argv[3])
d = json.load(open(src, encoding="utf-8"))
d["profiles"]["grid_blackout"]["duration_s"] = dur
json.dump(d, open(dst, "w", encoding="utf-8"))
PY
  SIM+=(--profiles "$TMP_PROFILES")
fi

echo "[1/4] starting isolated chaos lab ..."
docker compose -f "$COMPOSE_FILE" up -d --build
echo "      waiting for broker/collector ..."
sleep 8

echo "[2/4] validating profiles ..."
"${SIM[@]}" validate

echo "[3/4] running $PROFILE scenario (workload + blackout + recovery) ..."
mkdir -p "$RESULTS_DIR"
OUT="$RESULTS_DIR/${PROFILE}-$(date +%Y%m%d-%H%M%S).json"
set +e
"${SIM[@]}" scenario --profile "$PROFILE" --client "$CLIENT" --count "$COUNT" --out "$OUT"
RC=$?
set -e

echo "[4/4] result saved to $OUT"
if [[ $RC -eq 0 ]]; then
  echo "RESULT: PASS (zero data loss, SQLite intact, rules cleaned up)"
else
  echo "RESULT: FAIL (exit code $RC) - see $OUT" >&2
fi
exit "$RC"