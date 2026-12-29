#!/usr/bin/env bash
# 打包可交付到服务器的部署包（Phase 344，2026-12-07）。
#
# ```text
# 为什么不是直接 tar 整个仓库：仓库里有 318MB 的 node_modules、几十份历史 dist-*、
# 37MB 的本地备份、14MB 的测试 —— 全塞进去要传 500MB+，而真正需要的不到 80MB。
#
# 前端 dist 必须是**已构建**的那份：生产 compose 的前端镜像直接 COPY dist，
# 服务器上不跑 npm（学校内网 npm registry 常不通）。
# ```
#
# 用法（Git Bash）：
#   bash scripts/pack_deploy_bundle.sh            # 产物 tmp/tams-deploy.tar.gz
#   bash scripts/pack_deploy_bundle.sh /data/tams # 只影响打印出来的提示
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$PWD"
OUT="$ROOT/tmp/tams-deploy.tar.gz"
TARGET_DIR="${1:-/data/tams}"

if [ ! -f "$ROOT/frontend/dist/index.html" ]; then
  echo "[x] frontend/dist/index.html 不存在 —— 先跑 scripts/rebuild_frontend_p.sh" >&2
  exit 1
fi
for font in simsun.ttc simkai.ttf; do
  [ -f "$ROOT/backend/fonts/$font" ] || { echo "[x] 缺字体 backend/fonts/$font（镜像构建会失败）" >&2; exit 1; }
done
[ -f "$ROOT/.env.example" ] || { echo "[x] 缺 .env.example" >&2; exit 1; }

mkdir -p "$ROOT/tmp"
rm -f "$OUT"

# 注意：路径都相对仓库根，-C 指到根再按清单收集，避免把仓库根的其他杂物带上
tar -czf "$OUT" -C "$ROOT" \
  --exclude='*/__pycache__' \
  --exclude='*.pyc' \
  --exclude='backend/tests' \
  --exclude='backend/backups' \
  --exclude='backend/storage' \
  --exclude='frontend/node_modules' \
  --exclude='frontend/dist-*' \
  --exclude='frontend/public' \
  --exclude='backups' \
  --exclude='tmp' \
  --exclude='.git' \
  --exclude='.workbuddy' \
  --exclude='.archive' \
  --exclude='*.tar.gz' \
  backend \
  frontend/dist \
  frontend/nginx-frontend.conf \
  frontend/Dockerfile \
  frontend/package.json \
  deployment \
  scripts/init_db.py \
  docker-compose.prod.yml \
  docker-compose.yml \
  DEPLOY.txt \
  DEPLOYED_VERSION.md \
  README.md \
  .env.example \
  教学档案纵表格式\(85\).docx 2>/dev/null || true

SIZE="$(du -h "$OUT" | cut -f1)"
echo "[ok] $OUT  ($SIZE)"
echo
echo "服务器上："
echo "  sudo mkdir -p $TARGET_DIR && sudo chown \$USER://$USER $TARGET_DIR"
echo "  tar -xzf tams-deploy.tar.gz -C $TARGET_DIR"
echo "  cd $TARGET_DIR && cp .env.example .env && vi .env   # 改 POSTGRES_PASSWORD / JWT_SECRET / CORS_ORIGINS"
echo "  docker compose -f docker-compose.prod.yml up -d --build"
echo "  docker compose -f docker-compose.prod.yml exec -e PYTHONPATH=/app backend python scripts/init_db.py"
