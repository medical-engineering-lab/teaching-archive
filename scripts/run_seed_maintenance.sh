#!/usr/bin/env bash
# 灌入教师端「维护档案」演示数据（5 张演示表 × 8 位教师 = 40 个维护项）
set -uo pipefail
STORE=/mnt/h/档案

source "$STORE/.wsl_env" 2>/dev/null || true
if [ "${#TAMS_PG_PASSWORD}" -eq 0 ]; then
  /opt/tams/venv/bin/python "$STORE/scripts/recover_env.py"
  source "$STORE/.wsl_env"
fi

export PYTHONPATH="$STORE/backend"
export DATABASE_URL="postgresql+asyncpg://tams:${TAMS_PG_PASSWORD}@127.0.0.1:5432/tams"
export JWT_SECRET="${TAMS_JWT_SECRET:-local-seed-temp-0123456789abcdef0123456789abcdef}"
export STORAGE_ROOT=/opt/tams/storage
export ENVIRONMENT=development
export HOME=/root

cd "$STORE/backend"
/opt/tams/venv/bin/python scripts/seed_maintenance_demo.py
