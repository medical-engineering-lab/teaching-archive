#!/usr/bin/env bash
# 重建前数据库备份（rebuild_real_roster.py --apply 的 --dump-file 前置）。
# 变量展开全部在本文件内完成，避免调用层的引号/展开差异。
set -euo pipefail
source /mnt/h/档案/.wsl_env
OUT="${1:-/mnt/h/档案/backups/tams-pre-rebuild-20261118.dump}"
mkdir -p "$(dirname "$OUT")"
PGPASSWORD="$TAMS_PG_PASSWORD" pg_dump -h 127.0.0.1 -U tams -Fc tams -f "$OUT"
ls -la "$OUT"
