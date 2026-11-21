#!/usr/bin/env bash
# 部署前端产物到 nginx 目录。
#
# 用法：bash /mnt/h/档案/scripts/_deploy_dist.sh [源目录名]
#   默认 dist-new；可传 dist-p217 等其他构建目录。
#
# 背景：vite 构建前会 `emptyOutDir` 清空输出目录，而 Windows 侧沙箱的批量删除守卫
# （阈值 50 个文件）会拦下 `dist-new/pdf`（191 个 cmap 文件）的删除，导致 build 在
# prepareOutDir 阶段就失败、dist-new/assets 被清成空目录。因此改为**每次构建输出到
# 全新目录**（dist-pNNN），部署时用本脚本指定源目录；多一道产物自检，避免把空壳发上线。
set -euo pipefail
SRC_NAME="${1:-dist-new}"
SRC="/mnt/h/档案/frontend/${SRC_NAME}"
DST=/opt/tams/dist
[ -d "$SRC" ] || { echo "NO_SRC: $SRC"; exit 1; }
[ -f "$SRC/index.html" ] || { echo "NO_INDEX: $SRC/index.html"; exit 1; }
if [ ! -d "$SRC/assets" ] || [ -z "$(ls -A "$SRC/assets")" ]; then
  echo "EMPTY_ASSETS: $SRC/assets"; exit 1
fi
rm -rf "$DST"
mkdir -p "$DST"
cp -r "$SRC/." "$DST/"
echo "部署完成（源：$SRC_NAME），assets 数量: $(ls "$DST/assets" | wc -l)"
ls "$DST" | head
