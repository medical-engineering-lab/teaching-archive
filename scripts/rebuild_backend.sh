#!/usr/bin/env bash
# 重启后端（代码就在 /mnt/h/档案/backend，无需同步）：kill 旧 uvicorn → 重新拉起 → 等健康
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
export DEBUG=false
export COOKIE_SECURE=false
export CORS_ORIGINS="http://localhost:8080,http://127.0.0.1:8080"

for p in $(pgrep -f "uvicorn app.main:app" 2>/dev/null || true); do kill -9 "$p" 2>/dev/null || true; done
sleep 1
cd "$STORE/backend"
setsid nohup /opt/tams/venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 \
  > /opt/tams/backend.log 2>&1 < /dev/null &

for i in $(seq 1 40); do
  code=$(curl -s -o /dev/null -w '%{http_code}' -m 3 http://127.0.0.1:8000/api/v1/system/health || true)
  if [ "$code" = "200" ]; then echo "后端就绪（${i}s）"; exit 0; fi
  sleep 1
done
echo "后端启动超时，见 /opt/tams/backend.log"
tail -30 /opt/tams/backend.log
exit 1
