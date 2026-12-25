#!/usr/bin/env bash
# =============================================================================
# GridGuard Verified Backup Restore Script (RTO < 1 hour verification)
# Usage:
#   ./scripts/restore_vps.sh /var/backups/gridguard/gridguard_backup_YYYYMMDDTHHMMSSZ.tar.gz[.enc]
# =============================================================================
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <backup_archive.tar.gz|backup_archive.tar.gz.enc>" >&2
  exit 1
fi

BACKUP_FILE="$1"
APP_DIR="${GRIDGUARD_DIR:-/opt/gridguard}"
COMPOSE_FILE="${APP_DIR}/docker-compose.prod.yml"
RESTORE_TMP="$(mktemp -d /tmp/gridguard_restore_XXXXXX)"
trap 'rm -rf "${RESTORE_TMP}"' EXIT

if [[ -f "${APP_DIR}/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${APP_DIR}/.env"
  set +a
fi

if [[ ! -f "${BACKUP_FILE}" ]]; then
  echo "[ERROR] Backup file not found: ${BACKUP_FILE}" >&2
  exit 1
fi

START_TS="$(date +%s)"

# 1. Verify SHA-256 checksum if sidecar exists
if [[ -f "${BACKUP_FILE}.sha256" ]]; then
  echo "[*] Verifying SHA-256 integrity..."
  sha256sum -c "${BACKUP_FILE}.sha256"
fi

# 2. Decrypt if encrypted
TAR_SOURCE="${BACKUP_FILE}"
if [[ "${BACKUP_FILE}" == *.enc ]]; then
  if [[ -z "${BACKUP_ENCRYPTION_KEY:-}" ]]; then
    echo "[ERROR] BACKUP_ENCRYPTION_KEY must be set to decrypt ${BACKUP_FILE}" >&2
    exit 1
  fi
  TAR_SOURCE="${RESTORE_TMP}/decrypted.tar.gz"
  openssl enc -d -aes-256-cbc -pbkdf2 -iter 100000 \
    -in "${BACKUP_FILE}" -out "${TAR_SOURCE}" \
    -pass env:BACKUP_ENCRYPTION_KEY
  echo "[+] Decryption complete."
fi

tar -xzf "${TAR_SOURCE}" -C "${RESTORE_TMP}"

# 3. Restore PostgreSQL
echo "[*] Restoring PostgreSQL database..."
docker compose -f "${COMPOSE_FILE}" exec -T postgres \
  pg_restore -U "${POSTGRES_USER:-gridguard}" -d "${POSTGRES_DB:-gridguard}" \
  --clean --if-exists --no-owner \
  < "${RESTORE_TMP}/postgres.dump"
echo "[+] PostgreSQL restored."

# 4. Restore MinIO media volume
if [[ -f "${RESTORE_TMP}/minio_data.tar.gz" ]]; then
  echo "[*] Restoring MinIO inspection media..."
  docker run --rm \
    -v gridguard-prod_minio_data:/target \
    -v "${RESTORE_TMP}:/backup:ro" \
    alpine:3.20 sh -c "rm -rf /target/* && tar -xzf /backup/minio_data.tar.gz -C /target"
  echo "[+] MinIO restored."
fi

# 5. Restore ChromaDB & OEM Manuals
if [[ -f "${RESTORE_TMP}/ai_knowledge.tar.gz" ]]; then
  echo "[*] Restoring ChromaDB & OEM manuals..."
  docker run --rm \
    -v gridguard-prod_ai_chroma_data:/chroma \
    -v gridguard-prod_ai_manuals_data:/manuals \
    -v "${RESTORE_TMP}:/backup:ro" \
    alpine:3.20 sh -c "rm -rf /chroma/* /manuals/* && tar -xzf /backup/ai_knowledge.tar.gz -C /"
  echo "[+] ChromaDB & manuals restored."
fi

# 6. Restart services & verify health
docker compose -f "${COMPOSE_FILE}" restart backend ai-service minio
sleep 5
docker compose -f "${COMPOSE_FILE}" exec -T backend curl -sf http://127.0.0.1:8000/health > /dev/null
docker compose -f "${COMPOSE_FILE}" exec -T ai-service curl -sf http://127.0.0.1:8001/health > /dev/null

ELAPSED="$(( $(date +%s) - START_TS ))"
echo "[OK] Full GridGuard restore verified healthy in ${ELAPSED}s (RTO target < 3600s)."
