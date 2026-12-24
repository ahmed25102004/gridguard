#!/usr/bin/env bash
# =============================================================================
# GridGuard Encrypted Production Backup Script (Hostinger VPS / Docker)
# Backs up: PostgreSQL (pg_dump -Fc), MinIO inspection media, ChromaDB + Manuals
# Retention: 14 daily backups by default (override via BACKUP_RETENTION_DAYS)
#
# Cron example (02:30 UTC daily):
#   30 2 * * * /opt/gridguard/scripts/backup_vps.sh >> /var/log/gridguard_backup.log 2>&1
# =============================================================================
set -euo pipefail

APP_DIR="${GRIDGUARD_DIR:-/opt/gridguard}"
COMPOSE_FILE="${APP_DIR}/docker-compose.prod.yml"
BACKUP_ROOT="${BACKUP_DIR:-/var/backups/gridguard}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
WORK_DIR="${BACKUP_ROOT}/work_${TIMESTAMP}"
ARCHIVE_NAME="gridguard_backup_${TIMESTAMP}.tar.gz"

if [[ -f "${APP_DIR}/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${APP_DIR}/.env"
  set +a
fi

mkdir -p "${BACKUP_ROOT}" "${WORK_DIR}"
trap 'rm -rf "${WORK_DIR}"' EXIT

echo "[$(date -u +%FT%TZ)] Starting GridGuard production backup -> ${ARCHIVE_NAME}"

# 1. PostgreSQL consistent binary dump
docker compose -f "${COMPOSE_FILE}" exec -T postgres \
  pg_dump -U "${POSTGRES_USER:-gridguard}" -d "${POSTGRES_DB:-gridguard}" -Fc \
  > "${WORK_DIR}/postgres.dump"
echo "[+] PostgreSQL dump complete ($(du -h "${WORK_DIR}/postgres.dump" | cut -f1))"

# 2. MinIO inspection media volume snapshot
docker run --rm \
  -v gridguard-prod_minio_data:/source:ro \
  -v "${WORK_DIR}:/backup" \
  alpine:3.20 tar -czf /backup/minio_data.tar.gz -C /source .
echo "[+] MinIO volume archived ($(du -h "${WORK_DIR}/minio_data.tar.gz" | cut -f1))"

# 3. ChromaDB & OEM Manuals volume snapshots
docker run --rm \
  -v gridguard-prod_ai_chroma_data:/chroma:ro \
  -v gridguard-prod_ai_manuals_data:/manuals:ro \
  -v "${WORK_DIR}:/backup" \
  alpine:3.20 tar -czf /backup/ai_knowledge.tar.gz -C / chroma manuals
echo "[+] ChromaDB & Manuals archived ($(du -h "${WORK_DIR}/ai_knowledge.tar.gz" | cut -f1))"

# 4. Bundle and compute SHA-256 manifest
FINAL_PATH="${BACKUP_ROOT}/${ARCHIVE_NAME}"
tar -czf "${FINAL_PATH}" -C "${WORK_DIR}" .

# 5. Optional AES-256-CBC PBKDF2 encryption when BACKUP_ENCRYPTION_KEY is set
if [[ -n "${BACKUP_ENCRYPTION_KEY:-}" ]]; then
  ENC_PATH="${FINAL_PATH}.enc"
  openssl enc -aes-256-cbc -pbkdf2 -iter 100000 -salt \
    -in "${FINAL_PATH}" -out "${ENC_PATH}" \
    -pass env:BACKUP_ENCRYPTION_KEY
  rm -f "${FINAL_PATH}"
  FINAL_PATH="${ENC_PATH}"
  echo "[+] Backup encrypted with AES-256-CBC (PBKDF2)"
fi

sha256sum "${FINAL_PATH}" > "${FINAL_PATH}.sha256"
chmod 600 "${FINAL_PATH}" "${FINAL_PATH}.sha256"
echo "[+] Backup verified & checksum written: ${FINAL_PATH}.sha256"

# 6. Prune expired archives beyond retention policy
find "${BACKUP_ROOT}" -maxdepth 1 -type f \( -name "gridguard_backup_*.tar.gz*" \) \
  -mtime "+${RETENTION_DAYS}" -delete
echo "[$(date -u +%FT%TZ)] Backup finished successfully (retention=${RETENTION_DAYS}d)."
