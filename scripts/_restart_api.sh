#!/usr/bin/env bash
# 只重启 uvicorn（不碰 pg/redis/celery/nginx），环境变量与 start_services.sh 一致。
#   wsl -u root -- bash /mnt/h/档案/scripts/_restart_api.sh
set -uo pipefail
STORE=/mnt/h/档案
source "$STORE/.wsl_env"
export PYTHONPATH="$STORE/backend"
export DATABASE_URL="postgresql+asyncpg://tams:${TAMS_PG_PASSWORD}@127.0.0.1:5432/tams"
export REDIS_URL="$TAMS_REDIS_URL"
export JWT_SECRET="$TAMS_JWT_SECRET"
export STORAGE_ROOT=/opt/tams/storage
export ENVIRONMENT=development
export DEBUG=false
export COOKIE_SECURE=false
export CORS_ORIGINS="http://localhost:8080,http://127.0.0.1:8080"
export INITIAL_ADMIN_USERNAME=admin
[ -f "$STORE/.wsl_admin" ] && export INITIAL_ADMIN_PASSWORD="$(cat "$STORE/.wsl_admin")"

echo "==> 停旧 uvicorn"
pkill -9 -f "uvicorn app.main:app" 2>/dev/null || true
sleep 1

echo "==> 起新 uvicorn"
cd "$STORE/backend" || exit 1
setsid nohup /opt/tams/venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 \
  > /opt/tams/backend.log 2>&1 < /dev/null &
sleep 8

echo -n "health: "
curl -sS -m 5 http://127.0.0.1:8000/health || echo FAIL
echo
echo -n "pids: "
pgrep -f "uvicorn app.main" | tr '\n' ' '
echo
