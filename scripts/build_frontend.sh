#!/usr/bin/env bash
# 前端构建（在 Linux 原生盘上装依赖，避开 /mnt/h 的 9p 慢盘），产物同步回项目与 nginx 目录
set -uo pipefail
STORE=/mnt/h/档案
WORK=/tmp/tams-fe

echo "==> 同步源码到 $WORK"
rm -rf "$WORK"
mkdir -p "$WORK"
cp -a "$STORE/frontend/." "$WORK/"
rm -rf "$WORK/node_modules" "$WORK/dist"

echo "==> npm ci（npmmirror）"
cd "$WORK"
npm ci --registry=https://registry.npmmirror.com --no-audit --no-fund 2>&1 | tail -5

echo "==> npm run build"
npm run build 2>&1 | tail -25

echo "==> 同步 dist"
if [ -d "$WORK/dist" ]; then
  rm -rf /opt/tams/dist
  mkdir -p /opt/tams/dist
  cp -r "$WORK/dist/." /opt/tams/dist/
  rm -rf "$STORE/frontend/dist"
  mkdir -p "$STORE/frontend/dist"
  cp -r "$WORK/dist/." "$STORE/frontend/dist/"
  echo "BUILD_OK assets:"
  ls /opt/tams/dist/assets | head -6
else
  echo "BUILD_FAILED: 未生成 dist"
  exit 1
fi
