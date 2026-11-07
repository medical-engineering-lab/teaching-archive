#!/usr/bin/env bash
# TAMS 恢复脚本（Phase 15，deployment.md §8/§12）。
# 用法：
#   scripts/restore.sh backups/db/tams-db-<ts>.dump backups/storage/tams-storage-<ts>.tar.gz
#
# ⚠️ 恢复会覆盖目标库与 storage 卷内容。生产恢复必须先在隔离环境演练，
#    并通过只读验收：档案数核对 + 抽样文件 SHA-256 与备份清单一致。

set -euo pipefail

DB_DUMP="${1:?用法: restore.sh <db.dump> <storage.tar.gz>}"
STORAGE_TAR="${2:?用法: restore.sh <db.dump> <storage.tar.gz>}"

POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-tams-prod-postgres-1}"
POSTGRES_USER="${POSTGRES_USER:-tams}"
POSTGRES_DB="${POSTGRES_DB:-tams}"
STORAGE_VOLUME="${STORAGE_VOLUME:-tams-prod_storage-data}"

if [ ! -f "${DB_DUMP}" ] || [ ! -f "${STORAGE_TAR}" ]; then
    echo "[restore] 备份文件不存在" >&2
    exit 1
fi

echo "[restore] 1/2 database <- ${DB_DUMP}"
docker exec -i "${POSTGRES_CONTAINER}" \
    pg_restore -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" --clean --if-exists \
    < "${DB_DUMP}"

echo "[restore] 2/2 storage volume <- ${STORAGE_TAR}"
docker run --rm \
    -v "${STORAGE_VOLUME}:/data" \
    -v "$(cd "$(dirname "${STORAGE_TAR}")" && pwd):/backup:ro" \
    alpine \
    sh -c "rm -rf /data/* && tar -xzf /backup/$(basename "${STORAGE_TAR}")" -C /data

echo "[restore] done。只读验收清单（deployment.md §13 第 8 条）："
echo "  1) SELECT count(*) FROM archive WHERE deleted_at IS NULL; 与备份前一致"
echo "  2) 抽样档案文件 SHA-256 与 archive_file.sha256 一致"
echo "  3) 应用以只读账号访问，确认业务数据完整后再恢复写入"
