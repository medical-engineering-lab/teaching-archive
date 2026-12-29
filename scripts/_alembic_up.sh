#!/usr/bin/env bash
# 一次性：在 WSL 里跑 alembic 迁移（带生产环境变量）。
# 用法：wsl -u root bash /mnt/h/档案/scripts/_alembic_up.sh
set -uo pipefail
STORE=/mnt/h/档案
# shellcheck disable=SC1091
source "$STORE/.wsl_env"
export PYTHONPATH="$STORE/backend"
export DATABASE_URL="postgresql+asyncpg://tams:${TAMS_PG_PASSWORD}@127.0.0.1:5432/tams"
export JWT_SECRET="$TAMS_JWT_SECRET"
export ENVIRONMENT=development
cd "$STORE/backend"
exec /opt/tams/venv/bin/alembic upgrade head
