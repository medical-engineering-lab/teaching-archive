#!/usr/bin/env bash
# 启动 PostgreSQL 后补跑所有待转换文件（docx/xlsx → PDF）
set -uo pipefail
STORE=/mnt/h/档案
PGVER=$(ls /usr/lib/postgresql/ 2>/dev/null | sort -n | tail -1)
pg_ctlcluster "$PGVER" main start 2>/dev/null || true
for i in $(seq 1 15); do pg_isready -h 127.0.0.1 >/dev/null 2>&1 && break; sleep 1; done
exec bash "$STORE/scripts/run_with_env.sh" /opt/tams/venv/bin/python "$STORE/scripts/convert_pending.py"
