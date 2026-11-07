#!/usr/bin/env bash
# 灌入完整演示数据：85 表栏目树 + 组织/教师 + 学年要求 + 任务 + 样本档案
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
export DEMO_PASSWORD=1234567890

cd "$STORE/backend"
/opt/tams/venv/bin/python scripts/seed_demo.py "$@"
