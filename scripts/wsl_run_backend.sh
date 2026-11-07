#!/usr/bin/env bash
# TAMS WSL 运行脚本：迁移 + 初始化 + 启动 uvicorn / celery worker / beat / nginx
# 以 root 执行：
#   wsl -u root -d Ubuntu-20.04 -- bash /mnt/h/档案/scripts/wsl_run_backend.sh
set -euo pipefail

STORE=/mnt/h/档案
VENV=/opt/tams/venv
BACKEND_DIR="$STORE/backend"
STORAGE=/opt/tams/storage
DIST=/opt/tams/dist

set -a
source "$STORE/.wsl_env"
set +a

mkdir -p "$STORAGE" "$DIST" /opt/tams

export PYTHONPATH="$BACKEND_DIR"
export DATABASE_URL="postgresql+asyncpg://tams:${TAMS_PG_PASSWORD}@${TAMS_PG_HOST}:${TAMS_PG_PORT}/tams"
export REDIS_URL="${TAMS_REDIS_URL}"
export JWT_SECRET="${TAMS_JWT_SECRET}"
export STORAGE_ROOT="$STORAGE"
export ENVIRONMENT=development
export DEBUG=false
export COOKIE_SECURE=false
export CORS_ORIGINS="http://localhost:8080,http://127.0.0.1:8080"
export INITIAL_ADMIN_USERNAME=admin

if [ ! -f "$STORE/.wsl_admin" ]; then
  openssl rand -hex 8 > "$STORE/.wsl_admin"
  chmod 600 "$STORE/.wsl_admin"
fi
export INITIAL_ADMIN_PASSWORD="$(cat "$STORE/.wsl_admin")"

cd "$BACKEND_DIR"

echo "==> 复制前端 dist 到本地目录"
if [ -d "$STORE/frontend/dist" ]; then
  cp -r "$STORE/frontend/dist/." "$DIST/" 2>/dev/null || true
fi
chmod -R a+rX "$DIST" 2>/dev/null || true

echo "==> alembic upgrade head"
"$VENV/bin/alembic" upgrade head

echo "==> init_db 初始化权限/角色/配置/学年/管理员"
"$VENV/bin/python" scripts/init_db.py

# 幂等重跑：停旧进程
pkill -f "uvicorn app.main:app" 2>/dev/null || true
pkill -f "celery -A app.core.celery_app" 2>/dev/null || true
nginx -c "$STORE/deployment/wsl-nginx.conf" -p /opt/tams -s quit 2>/dev/null || true
sleep 1

echo "==> 启动 uvicorn (127.0.0.1:8000)"
nohup "$VENV/bin/uvicorn" app.main:app --host 127.0.0.1 --port 8000 > /opt/tams/backend.log 2>&1 &

echo "==> 启动 celery worker"
nohup "$VENV/bin/celery" -A app.core.celery_app.celery_app worker --loglevel=INFO --concurrency=2 -Q document.default,document.office,document.image,document.cleanup > /opt/tams/worker.log 2>&1 &

echo "==> 启动 celery beat"
nohup "$VENV/bin/celery" -A app.core.celery_app.celery_app beat --loglevel=INFO > /opt/tams/beat.log 2>&1 &

echo "==> 启动 nginx (:8080)"
nginx -c "$STORE/deployment/wsl-nginx.conf" -p /opt/tams 2> /opt/tams/nginx-start.log || cat /opt/tams/nginx-start.log

sleep 3
echo "==> 健康检查 backend"
curl -sS http://127.0.0.1:8000/health || true
echo
echo "==> 健康检查 nginx 入口"
curl -sS http://127.0.0.1:8080/health || true
echo
echo "==> 管理员: admin / $(cat "$STORE/.wsl_admin")"
echo "==> 访问: http://localhost:8080"
