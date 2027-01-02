#!/usr/bin/env bash
# GridGuard AI - Automated ML Retraining Trigger Script (Sprint 8, Student 3)
#
# Triggers POST /retraining/trigger-manual against the GridGuard AI Service and
# optionally polls GET /retraining/status until completion.
#
# Usage:
#   ./scripts/trigger_retraining.sh
#   ./scripts/trigger_retraining.sh --wait --reason "Scheduled weekly refresh"
#   AI_SERVICE_URL=http://ai-service:8001 RETRAINING_API_KEY=secret ./scripts/trigger_retraining.sh --wait
#
# Exit Codes:
#   0  - Retraining job accepted (or succeeded & promoted when --wait is enabled)
#   2  - Retraining completed, but Automated Rollback Guard rejected candidate (Macro F1 drop > 0.02)
#   1  - Request error, timeout, or job failed

set -euo pipefail

AI_SERVICE_URL="${AI_SERVICE_URL:-http://127.0.0.1:8001}"
RETRAINING_API_KEY="${RETRAINING_API_KEY:-}"
REASON="CLI scheduled retraining trigger"
ACTOR="${USER:-mlops-cli}"
WAIT_FOR_COMPLETION=0
TIMEOUT_SECONDS=300
POLL_INTERVAL=3
DATASET_PATH=""

usage() {
  cat <<'EOF'
Usage: trigger_retraining.sh [OPTIONS]

Options:
  --url <URL>           AI Service base URL (default: $AI_SERVICE_URL or http://127.0.0.1:8001)
  --reason <TEXT>       Audit reason recorded in immutable model transition log
  --actor <NAME>        Actor label for audit trail (default: $USER or mlops-cli)
  --dataset <PATH>      Optional explicit dataset CSV/XLSX path inside ai-service
  --wait                Poll GET /retraining/status until the background worker finishes
  --timeout <SECONDS>   Max wait duration when --wait is enabled (default: 300)
  --poll <SECONDS>      Poll interval in seconds (default: 3)
  -h, --help            Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --url)
      AI_SERVICE_URL="$2"
      shift 2
      ;;
    --reason)
      REASON="$2"
      shift 2
      ;;
    --actor)
      ACTOR="$2"
      shift 2
      ;;
    --dataset)
      DATASET_PATH="$2"
      shift 2
      ;;
    --wait)
      WAIT_FOR_COMPLETION=1
      shift
      ;;
    --timeout)
      TIMEOUT_SECONDS="$2"
      shift 2
      ;;
    --poll)
      POLL_INTERVAL="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "[ERROR] Unknown argument: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

AI_SERVICE_URL="${AI_SERVICE_URL%/}"
TRIGGER_ENDPOINT="${AI_SERVICE_URL}/retraining/trigger-manual"
STATUS_ENDPOINT="${AI_SERVICE_URL}/retraining/status"

json_escape() {
  local raw="$1"
  raw="${raw//\\/\\\\}"
  raw="${raw//\"/\\\"}"
  raw="${raw//$'\n'/ }"
  printf '%s' "$raw"
}

ESCAPED_REASON="$(json_escape "$REASON")"
ESCAPED_ACTOR="$(json_escape "$ACTOR")"

if [[ -n "$DATASET_PATH" ]]; then
  ESCAPED_DATASET="$(json_escape "$DATASET_PATH")"
  PAYLOAD="{\"reason\":\"${ESCAPED_REASON}\",\"actor\":\"${ESCAPED_ACTOR}\",\"dataset_path\":\"${ESCAPED_DATASET}\"}"
else
  PAYLOAD="{\"reason\":\"${ESCAPED_REASON}\",\"actor\":\"${ESCAPED_ACTOR}\"}"
fi

CURL_HEADERS=(-H "Content-Type: application/json")
if [[ -n "$RETRAINING_API_KEY" ]]; then
  CURL_HEADERS+=(-H "X-Retraining-Key: ${RETRAINING_API_KEY}")
fi

echo "[GridGuard MLOps] Triggering isolated retraining job at ${TRIGGER_ENDPOINT} ..."
HTTP_RESPONSE="$(curl -sS -w '\n%{http_code}' -X POST "${TRIGGER_ENDPOINT}" "${CURL_HEADERS[@]}" -d "${PAYLOAD}")"
HTTP_CODE="$(printf '%s\n' "$HTTP_RESPONSE" | tail -n 1)"
HTTP_BODY="$(printf '%s\n' "$HTTP_RESPONSE" | sed '$d')"

if [[ "$HTTP_CODE" -lt 200 || "$HTTP_CODE" -ge 300 ]]; then
  echo "[ERROR] Retraining trigger failed (HTTP ${HTTP_CODE}): ${HTTP_BODY}" >&2
  exit 1
fi

echo "[GridGuard MLOps] Trigger accepted (HTTP ${HTTP_CODE}): ${HTTP_BODY}"

if [[ "$WAIT_FOR_COMPLETION" -eq 0 ]]; then
  exit 0
fi

echo "[GridGuard MLOps] Polling ${STATUS_ENDPOINT} (timeout=${TIMEOUT_SECONDS}s) ..."
START_TS="$(date +%s)"

while true; do
  NOW_TS="$(date +%s)"
  ELAPSED=$((NOW_TS - START_TS))
  if [[ "$ELAPSED" -ge "$TIMEOUT_SECONDS" ]]; then
    echo "[ERROR] Timed out waiting for retraining job after ${TIMEOUT_SECONDS}s." >&2
    exit 1
  fi

  STATUS_BODY="$(curl -sS "${STATUS_ENDPOINT}")"
  JOB_STATUS="$(printf '%s' "$STATUS_BODY" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("job",{}).get("status","unknown"))' 2>/dev/null || echo "unknown")"
  JOB_STAGE="$(printf '%s' "$STATUS_BODY" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("job",{}).get("stage","unknown"))' 2>/dev/null || echo "unknown")"

  echo "[GridGuard MLOps] elapsed=${ELAPSED}s status=${JOB_STATUS} stage=${JOB_STAGE}"

  case "$JOB_STATUS" in
    succeeded)
      echo "[GridGuard MLOps] Retraining succeeded and promoted candidate to production."
      exit 0
      ;;
    rejected_by_guard)
      echo "[GridGuard MLOps] Automated Rollback Guard rejected candidate (Macro F1 drop > 0.02); production preserved." >&2
      exit 2
      ;;
    failed)
      echo "[ERROR] Retraining job failed: ${STATUS_BODY}" >&2
      exit 1
      ;;
    *)
      sleep "$POLL_INTERVAL"
      ;;
  esac
done
