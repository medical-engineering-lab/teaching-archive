#!/usr/bin/env bash
# TAMS 备份脚本（Phase 15，deployment.md §8/§12）。
# 用法：
#   scripts/backup.sh                          # 本地开发默认值
#   POSTGRES_CONTAINER=tams-postgres-1 BACKUP_KEEP=14 scripts/backup.sh
#
# 产物：
#   backups/db/tams-db-<ts>.dump        （pg_dump 自定义格式）
#   backups/storage/tams-storage-<ts>.tar.gz
#
# 验收（deployment.md §13 第 8 条）：备份后必须在隔离环境用 scripts/restore.sh
# 恢复并以只读方式核对档案数与抽样文件哈希，不得直接在生成环境覆盖。

set -euo pipefail

TS="$(date +%Y%m%d%H%M%S)"
BACKUP_DIR="${BACKUP_DIR:-backups}"
KEEP="${BACKUP_KEEP:-14}"

POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-tams-prod-postgres-1}"
POSTGRES_USER="${POSTGRES_USER:-tams}"
POSTGRES_DB="${POSTGRES_DB:-tams}"

STORAGE_VOLUME="${STORAGE_VOLUME:-tams-prod_storage-data}"

DB_OUT="${BACKUP_DIR}/db/tams-db-${TS}.dump"
STORAGE_OUT="${BACKUP_DIR}/storage/tams-storage-${TS}.tar.gz"

mkdir -p "${BACKUP_DIR}/db" "${BACKUP_DIR}/storage"

echo "[backup] 1/2 database -> ${DB_OUT}"
docker exec "${POSTGRES_CONTAINER}" \
    pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Fc \
    > "${DB_OUT}"

echo "[backup] 2/2 storage volume -> ${STORAGE_OUT}"
docker run --rm \
    -v "${STORAGE_VOLUME}:/data:ro" \
    -v "$(pwd)/${BACKUP_DIR}/storage:/backup" \
    alpine \
    tar -czf "/backup/$(basename "${STORAGE_OUT}")" -C /data .

echo "[backup] pruning old backups (keep ${KEEP})"
ls -1t "${BACKUP_DIR}"/db/tams-db-*.dump 2>/dev/null | tail -n +"$((KEEP + 1))" | xargs -r rm -f
ls -1t "${BACKUP_DIR}"/storage/tams-storage-*.tar.gz 2>/dev/null | tail -n +"$((KEEP + 1))" | xargs -r rm -f

echo "[backup] done:"
ls -lh "${DB_OUT}" "${STORAGE_OUT}"
