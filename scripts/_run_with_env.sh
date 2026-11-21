#!/usr/bin/env bash
# 一次性：带生产环境变量跑某个 backend 脚本。用完即删。
# 用法：bash scripts/_run_with_env.sh backend/scripts/xxx.py [args]
set -uo pipefail
STORE=/mnt/h/档案
# shellcheck disable=SC1091
source "$STORE/.wsl_env"
export PYTHONPATH="$STORE/backend"
export DATABASE_URL="postgresql+asyncpg://tams:${TAMS_PG_PASSWORD}@127.0.0.1:5432/tams"
export REDIS_URL="$TAMS_REDIS_URL"
export JWT_SECRET="$TAMS_JWT_SECRET"
export STORAGE_ROOT=/opt/tams/storage
export ENVIRONMENT=development
cd "$STORE/backend"
exec /opt/tams/venv/bin/python "$@"
