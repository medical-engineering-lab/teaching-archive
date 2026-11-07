#!/usr/bin/env bash
# 重启 celery worker(solo) + beat，按 PID 精确清理避免误杀执行脚本
set -uo pipefail
STORE=/mnt/h/档案
source "$STORE/.wsl_env"
export PYTHONPATH="$STORE/backend"
export DATABASE_URL="postgresql+asyncpg://tams:${TAMS_PG_PASSWORD}@127.0.0.1:5432/tams"
export REDIS_URL="$TAMS_REDIS_URL"
export JWT_SECRET="$TAMS_JWT_SECRET"
export STORAGE_ROOT=/opt/tams/storage
export ENVIRONMENT=development
cd "$STORE/backend"

for p in $(pgrep -f "/opt/tams/venv/bin/celery" 2>/dev/null || true); do
  if [ "$p" != "$$" ]; then kill -9 "$p" 2>/dev/null || true; fi
done
sleep 1

nohup /opt/tams/venv/bin/celery -A app.core.celery_app.celery_app worker --loglevel=INFO --pool=solo -Q document.default,document.office,document.image,document.cleanup > /opt/tams/worker.log 2>&1 &
nohup /opt/tams/venv/bin/celery -A app.core.celery_app.celery_app beat --loglevel=INFO > /opt/tams/beat.log 2>&1 &
sleep 6

echo "=== worker.log tail ==="; tail -n 20 /opt/tams/worker.log
echo "=== 进程 ==="; ps -eo pid,cmd | grep -E "uvicorn|celery" | grep -v grep
echo "=== 前端首页 ==="; curl -sS -m 5 http://127.0.0.1:8080/ | head -c 300; echo
