#!/usr/bin/env bash
# 启动服务并输出演示数据自检（不重建数据）
set -uo pipefail
STORE=/mnt/h/档案
bash "$STORE/scripts/start_services.sh" 2>&1 | tail -5
source "$STORE/.wsl_env" 2>/dev/null || true
export PYTHONPATH="$STORE/backend"
export DATABASE_URL="postgresql+asyncpg://tams:${TAMS_PG_PASSWORD}@127.0.0.1:5432/tams"
export JWT_SECRET="${TAMS_JWT_SECRET:-local-seed-temp-0123456789abcdef0123456789abcdef}"
export STORAGE_ROOT=/opt/tams/storage
export ENVIRONMENT=development
/opt/tams/venv/bin/python "$STORE/scripts/verify_demo.py"
