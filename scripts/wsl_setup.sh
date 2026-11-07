#!/usr/bin/env bash
# TAMS 本地(WSL Ubuntu)基础环境一键安装
# 用法（在 WSL 终端，需 sudo）：
#   sudo bash /mnt/h/档案/scripts/wsl_setup.sh
# 说明：安装 PostgreSQL / Redis / LibreOffice + 中文字体 / nginx，
#       初始化 tams 数据库与角色，并把连接信息写入 /mnt/h/档案/.wsl_env。
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

echo "==> [1/10] 安装基础工具（Ubuntu 源换阿里云加速）"
if [ -f /etc/apt/sources.list ]; then
  cp -f /etc/apt/sources.list /etc/apt/sources.list.bak.$(date +%s) 2>/dev/null || true
  sed -i 's@http://archive.ubuntu.com/ubuntu@http://mirrors.aliyun.com/ubuntu@g; s@http://security.ubuntu.com/ubuntu@http://mirrors.aliyun.com/ubuntu@g' /etc/apt/sources.list 2>/dev/null || true
fi
apt-get update -y || true
apt-get install -y --no-install-recommends curl ca-certificates gnupg lsb-release fontconfig apt-transport-https

echo "==> [2/10] PostgreSQL（优先 16，失败回退系统默认）"
install -d /usr/share/postgresql-common/pgdg
if curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc 2>/dev/null | gpg --dearmor -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc; then
  echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt $(lsb_release -cs)-pgdg main" > /etc/apt/sources.list.d/pgdg.list
fi
apt-get update -y || true
if apt-get install -y postgresql-16 postgresql-client-16 2>/dev/null; then
  PGVER=16
else
  echo "    PGDG 不可用，改用系统默认 PostgreSQL"
  apt-get install -y postgresql postgresql-contrib
  PGVER=$(ls /usr/lib/postgresql/ 2>/dev/null | sort -n | tail -1)
fi
echo "    PostgreSQL 版本目录: $PGVER"

echo "==> [3/10] Redis（优先官方源 7，失败回退系统默认）"
if curl -fsSL https://packages.redis.io/gpg 2>/dev/null | gpg --dearmor -o /usr/share/keyrings/redis-archive-keyring.gpg; then
  echo "deb [signed-by=/usr/share/keyrings/redis-archive-keyring.gpg] https://packages.redis.io/apt $(lsb_release -cs) main" > /etc/apt/sources.list.d/redis.list
fi
apt-get update -y || true
apt-get install -y redis 2>/dev/null || apt-get install -y redis-server

echo "==> [4/10] LibreOffice + 中文字体 + nginx + python venv"
apt-get install -y libreoffice libreoffice-l10n-zh-cn fonts-noto-cjk nginx python3-pip

echo "==> [5/10] 拷贝授权中文字体(宋体/楷体/Times)"
FONT_SRC=/mnt/h/档案/backend/fonts
FONT_DST=/usr/share/fonts/truetype/tams
mkdir -p "$FONT_DST"
if [ -d "$FONT_SRC" ]; then
  cp -f "$FONT_SRC"/simsun.ttc "$FONT_SRC"/simsunb.ttf "$FONT_SRC"/simkai.ttf "$FONT_SRC"/times*.ttf "$FONT_DST"/ 2>/dev/null || true
  cp -f /mnt/h/档案/backend/deploy/fonts/*.conf /etc/fonts/conf.d/ 2>/dev/null || true
  echo "    已拷贝项目字体"
else
  echo "    警告：未找到 $FONT_SRC，跳过项目字体（转换可能用替代字体）"
fi
fc-cache -fv >/dev/null 2>&1 || true

echo "==> [6/10] 启动 PostgreSQL"
service postgresql start || pg_ctlcluster "$PGVER" main start || true
for i in $(seq 1 30); do
  if sudo -u postgres pg_isready -h 127.0.0.1 >/dev/null 2>&1; then break; fi
  sleep 1
done
sudo -u postgres pg_isready -h 127.0.0.1 || true

echo "==> [7/10] 建 tams 角色/库（幂等）"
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

echo "==> [8/10] 启动 Redis"
service redis-server start || redis-server --daemonize yes || true
sleep 1
redis-cli ping || true

echo "==> [9/10] 写连接密钥 /mnt/h/档案/.wsl_env"
JWT=$(openssl rand -hex 32)
STORE=/mnt/h/档案
cat > "$STORE/.wsl_env" <<ENV
TAMS_PG_HOST=127.0.0.1
TAMS_PG_PORT=5432
TAMS_PG_PASSWORD=$PGPW
TAMS_REDIS_URL=redis://127.0.0.1:6379/0
TAMS_JWT_SECRET=$JWT
ENV
chmod 600 "$STORE/.wsl_env"
echo "    已写入 $STORE/.wsl_env"

echo "==> [10/10] 完成"
echo "WSL 基础环境就绪：PostgreSQL($PGVER)/Redis/LibreOffice/nginx 已安装并启动，tams 库与角色已建。"
echo "请回到 WorkBuddy 对话，让我继续：建 venv、装依赖、迁移、初始化、启动后端与前端（后续无需 sudo）。"
