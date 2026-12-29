#!/usr/bin/env bash
# 一次性：在 WSL 里跑后端 pytest（临时 site-packages + 生产环境变量）。
# 用法：wsl -u root bash /mnt/h/档案/scripts/_pytest.sh tests/test_bootstrap_data.py -q
set -uo pipefail
STORE=/mnt/h/档案
# shellcheck disable=SC1091
source "$STORE/.wsl_env"
export PYTHONPATH="/tmp/pytestsite:$STORE/backend"
export DATABASE_URL="postgresql+asyncpg://tams:${TAMS_PG_PASSWORD}@127.0.0.1:5432/tams"
export REDIS_URL="$TAMS_REDIS_URL"
export JWT_SECRET="$TAMS_JWT_SECRET"
export ENVIRONMENT=development
export STORAGE_ROOT=/tmp/pytest-storage
cd "$STORE/backend"
exec /opt/tams/venv/bin/python -m pytest "$@"
