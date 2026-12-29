#!/usr/bin/env bash
# TAMS 一键启动：pg/redis/uvicorn/celery(solo)/beat/nginx，并保持 WSL 会话存活
# 必须以常驻方式运行（保持 wsl 进程不退出），服务才不会被 WSL 回收：
#   wsl -u root -d Ubuntu-20.04 -- bash /mnt/h/档案/scripts/start_all.sh
set -uo pipefail
STORE=/mnt/h/档案
# Phase 251：先把 PATH 里的 /mnt/* 剔掉再起服务 —— 否则 LibreOffice 的 javaldx 会顺着
# Windows PATH 找 JRE，一次 60 秒（详见 scripts/lib/clean_path.sh 头注释）
# shellcheck source=lib/clean_path.sh
source "$STORE/scripts/lib/clean_path.sh"
_PATH_BEFORE=$(printf '%s' "$PATH" | tr ':' '\n' | grep -c . || true)
tams_clean_path
_PATH_AFTER=$(printf '%s' "$PATH" | tr ':' '\n' | grep -c . || true)
echo "==> PATH 已剔除 Windows 挂载点（$PATH，${_PATH_BEFORE} → ${_PATH_AFTER} 条）"
if printf '%s' "$PATH" | tr ':' '\n' | grep -q '^/mnt/'; then
  echo "    ⚠️ 仍残留 /mnt 条目 —— LibreOffice javaldx 会变慢，检查 clean_path.sh"
fi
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

echo "==> PostgreSQL"
PGVER=$(ls /usr/lib/postgresql/ 2>/dev/null | sort -n | tail -1)
mkdir -p /var/run/postgresql && chown postgres:postgres /var/run/postgresql
pg_ctlcluster "$PGVER" main start 2>/dev/null || true
for i in $(seq 1 20); do sudo -u postgres pg_isready -h 127.0.0.1 >/dev/null 2>&1 && break; sleep 1; done

echo "==> Redis"
mkdir -p /var/run/redis && chown redis:redis /var/run/redis 2>/dev/null || true
redis-server --daemonize yes 2>/dev/null || true
redis-cli ping 2>/dev/null || true

echo "==> 清理旧进程"
for p in $(pgrep -f "/opt/tams/venv/bin/celery" 2>/dev/null || true); do kill -9 "$p" 2>/dev/null || true; done
for p in $(pgrep -f "uvicorn app.main:app" 2>/dev/null || true); do kill -9 "$p" 2>/dev/null || true; done
nginx -c "$STORE/deployment/wsl-nginx.conf" -p /opt/tams -s quit 2>/dev/null || true
sleep 1

echo "==> uvicorn"
cd "$STORE/backend"
nohup /opt/tams/venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 > /opt/tams/backend.log 2>&1 &

echo "==> celery worker(solo) + beat"
nohup /opt/tams/venv/bin/celery -A app.core.celery_app.celery_app worker --loglevel=INFO --pool=solo -Q document.default,document.office,document.image,document.cleanup > /opt/tams/worker.log 2>&1 &
nohup /opt/tams/venv/bin/celery -A app.core.celery_app.celery_app beat --loglevel=INFO > /opt/tams/beat.log 2>&1 &

echo "==> nginx (:8088)"
nginx -c "$STORE/deployment/wsl-nginx.conf" -p /opt/tams 2> /opt/tams/nginx-start.log || cat /opt/tams/nginx-start.log

sleep 6
echo "==> HEALTH"
echo -n "8000 /health: "; curl -sS -m 5 http://127.0.0.1:8000/health; echo
echo -n "system health: "; curl -sS -m 5 http://127.0.0.1:8000/api/v1/system/health; echo
echo -n "8088 /health: "; curl -sS -m 5 http://127.0.0.1:8088/health; echo
echo "==> ADMIN: admin / $(cat "$STORE/.wsl_admin" 2>/dev/null)"
echo "==> 保持 WSL 会话存活中（勿关闭此后台任务）..."
exec tail -f /dev/null
