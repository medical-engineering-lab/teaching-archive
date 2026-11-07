#!/usr/bin/env bash
# 带上 TAMS 运行环境后执行任意命令，例如：
#   bash scripts/run_with_env.sh /opt/tams/venv/bin/python /mnt/h/档案/scripts/convert_pending.py
set -uo pipefail
STORE=/mnt/h/档案
source "$STORE/.wsl_env" 2>/dev/null || true
if [ "${#TAMS_PG_PASSWORD}" -eq 0 ]; then
  /opt/tams/venv/bin/python "$STORE/scripts/recover_env.py"
  source "$STORE/.wsl_env"
fi
export PYTHONPATH="$STORE/backend"
export DATABASE_URL="postgresql+asyncpg://tams:${TAMS_PG_PASSWORD}@127.0.0.1:5432/tams"
export REDIS_URL="${TAMS_REDIS_URL:-redis://127.0.0.1:6379/0}"
export JWT_SECRET="${TAMS_JWT_SECRET:-local-seed-temp-0123456789abcdef0123456789abcdef}"
export STORAGE_ROOT=/opt/tams/storage
export ENVIRONMENT=development
export HOME=/root
# 本地 PostgreSQL 未启用 SSL；不显式关闭时 asyncpg 会去 stat /root/.postgresql/postgresql.key
# （非 root 用户运行必然 PermissionError），因此统一置为 disable。
export PGSSLMODE=disable
exec "$@"
