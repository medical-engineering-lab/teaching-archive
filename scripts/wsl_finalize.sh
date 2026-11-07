#!/usr/bin/env bash
# TAMS WSL 收尾：字体 + 启动 pg/redis + 建库 + 写 .wsl_env
set -euo pipefail
STORE=/mnt/h/档案

echo "==> [1/5] 拷贝中文字体"
FONT_SRC="$STORE/backend/fonts"
FONT_DST=/usr/share/fonts/truetype/tams
mkdir -p "$FONT_DST"
if [ -d "$FONT_SRC" ]; then
  cp -f "$FONT_SRC"/simsun.ttc "$FONT_SRC"/simsunb.ttf "$FONT_SRC"/simkai.ttf "$FONT_SRC"/times*.ttf "$FONT_DST"/ 2>/dev/null || true
  cp -f "$STORE/backend/deploy/fonts"/*.conf /etc/fonts/conf.d/ 2>/dev/null || true
fi
fc-cache -fv >/dev/null 2>&1 || true

echo "==> [2/5] 启动 PostgreSQL"
PGVER=$(ls /usr/lib/postgresql/ 2>/dev/null | sort -n | tail -1)
mkdir -p /var/run/postgresql && chown postgres:postgres /var/run/postgresql
pg_ctlcluster "$PGVER" main start 2>/dev/null || service postgresql start 2>/dev/null || true
for i in $(seq 1 30); do
  if sudo -u postgres pg_isready -h 127.0.0.1 >/dev/null 2>&1; then break; fi
  sleep 1
done
sudo -u postgres pg_isready -h 127.0.0.1 || true

echo "==> [3/5] 建 tams 角色/库（幂等）"
PGPW=$(openssl rand -hex 16)
cat > /tmp/tams_init.sql <<SQL
CREATE ROLE tams LOGIN PASSWORD '$PGPW' SUPERUSER;
CREATE DATABASE tams OWNER tams;
SQL
sudo -u postgres psql -f /tmp/tams_init.sql 2>/dev/null || true
cat > /tmp/tams_alter.sql <<SQL
ALTER ROLE tams WITH PASSWORD '$PGPW' SUPERUSER;
SQL
sudo -u postgres psql -f /tmp/tams_alter.sql 2>/dev/null || true

echo "==> [4/5] 启动 Redis"
mkdir -p /var/run/redis && chown redis:redis /var/run/redis 2>/dev/null || true
redis-server --daemonize yes 2>/dev/null || service redis-server start 2>/dev/null || true
sleep 1
redis-cli ping || true

echo "==> [5/5] 写 .wsl_env"
JWT=$(openssl rand -hex 32)
cat > "$STORE/.wsl_env" <<ENV
TAMS_PG_HOST=127.0.0.1
TAMS_PG_PORT=5432
TAMS_PG_PASSWORD=$PGPW
TAMS_REDIS_URL=redis://127.0.0.1:6379/0
TAMS_JWT_SECRET=$JWT
ENV
chmod 600 "$STORE/.wsl_env"
echo "FINALIZE_DONE pg=$PGVER"
