#!/usr/bin/env bash
# 恢复环境 + 创建快捷测试账号 + 验证登录
set -uo pipefail
STORE=/mnt/h/档案

/opt/tams/venv/bin/python "$STORE/scripts/recover_env.py"

source "$STORE/.wsl_env"
echo "env: pg_len=${#TAMS_PG_PASSWORD} jwt_len=${#TAMS_JWT_SECRET}"

export PYTHONPATH="$STORE/backend"
export DATABASE_URL="postgresql+asyncpg://tams:${TAMS_PG_PASSWORD}@127.0.0.1:5432/tams"
export JWT_SECRET="${TAMS_JWT_SECRET:-local-seed-temp-0123456789abcdef0123456789abcdef}"
export STORAGE_ROOT=/opt/tams/storage
export ENVIRONMENT=development

cd "$STORE/backend"
/opt/tams/venv/bin/python scripts/seed_quick_users.py

echo "=== login wangxm ==="
curl -s -X POST http://127.0.0.1:8000/api/v1/auth/login -H "Content-Type: application/json" -H "Origin: http://localhost:8088" --data '{"username":"wangxm","password":"1234567890"}'
echo
echo "=== login GM ==="
curl -s -X POST http://127.0.0.1:8000/api/v1/auth/login -H "Content-Type: application/json" -H "Origin: http://localhost:8088" --data '{"username":"GM","password":"1234567890"}'
echo
