#!/usr/bin/env bash
# 前端一条龙：类型检查 → 构建到**全新输出目录** → 部署到 nginx。
#
# 为什么不用 dist-new：vite 构建前会 `emptyOutDir` 清空输出目录，而 Windows 侧沙箱的
# 批量删除守卫（阈值 50 个文件）会拦下 `dist-new/pdf`（191 个 cmap 文件）的删除，
# 构建在 `prepareOutDir` 阶段直接失败 —— 更坑的是此时 assets 已被清空，留下一个
# 「index.html 还在、assets 空的」空壳目录，直接部署就等于把站点发成白屏。
# 所以这里每次输出到 `dist-<时间戳>`，从根上避免"清空"这个动作。
#
# 用法（Git Bash）：bash scripts/rebuild_frontend_p.sh
#   成功时打印构建目录、index hash、部署后 assets 数量与三方校验值。
#   注意：dist-* 目录会累积（每个约 47 assets + 191 public 文件），需要清理时**手工**删，
#   不要写进脚本自动清理（同样会被守卫拦）。
set -euo pipefail
cd "$(dirname "$0")/../frontend"

OUT="dist-$(date +%m%d%H%M)"
echo "==> 1/4 类型检查"
npx vue-tsc --noEmit

echo "==> 2/4 构建到 $OUT"
npx vite build --outDir "$OUT"

[ -s "$OUT/index.html" ] || { echo "构建失败：$OUT/index.html 缺失或为空"; exit 1; }
[ -n "$(ls -A "$OUT/assets" 2>/dev/null)" ] || { echo "构建失败：$OUT/assets 为空"; exit 1; }
JS=$(basename "$(ls "$OUT"/assets/index-*.js | head -1)")
echo "    index: $JS"

echo "==> 3/4 部署（wsl -u root）"
MSYS_NO_PATHCONV=1 wsl -u root bash -lc "bash /mnt/h/档案/scripts/_deploy_dist.sh $OUT"

echo "==> 4/4 三方校验"
LOCAL=$(sha256sum "$OUT/assets/$JS" | cut -d' ' -f1)
SERVER=$(MSYS_NO_PATHCONV=1 wsl bash -lc "sha256sum /opt/tams/dist/assets/$JS" | cut -d' ' -f1)
HTTP=$(curl -s "http://127.0.0.1:8088/assets/$JS" | sha256sum | cut -d' ' -f1)
REF=$(curl -s http://127.0.0.1:8088/ | grep -o 'index-[A-Za-z0-9_-]*\.js' | head -1)
echo "    local  $LOCAL"
echo "    server $SERVER"
echo "    http   $HTTP"
echo "    首页引用: $REF"
if [ "$LOCAL" = "$SERVER" ] && [ "$LOCAL" = "$HTTP" ] && [ "$REF" = "$JS" ]; then
  echo "OK 三方一致，可演示"
else
  echo "MISMATCH 三方不一致，先别演示"
  exit 1
fi
