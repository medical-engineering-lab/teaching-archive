#!/usr/bin/env bash
# 体检用：前端产物三方一致性比对（只读）
set -u
echo "== [1] 本地构建源 frontend/dist-new"
echo -n "assets 数量: "; ls -1 /mnt/h/档案/frontend/dist-new/assets 2>/dev/null | wc -l
sha256sum /mnt/h/档案/frontend/dist-new/assets/index-*.js /mnt/h/档案/frontend/dist-new/assets/index-*.css 2>/dev/null

echo "== [2] 已部署目录 /opt/tams/dist"
echo -n "assets 数量: "; ls -1 /opt/tams/dist/assets 2>/dev/null | wc -l
sha256sum /opt/tams/dist/assets/index-*.js /opt/tams/dist/assets/index-*.css 2>/dev/null

echo "== [3] 8088 实际返回的 HTML 引用"
curl -s -m 5 http://127.0.0.1:8088/ | grep -oE 'assets/[A-Za-z0-9._-]+\.(js|css)'

echo "== [3b] 8088 实际返回的 JS 字节流 sha256"
for a in $(curl -s -m 5 http://127.0.0.1:8088/ | grep -oE 'assets/[A-Za-z0-9._-]+\.js'); do
  printf '%s ' "$a"; curl -s -m 60 "http://127.0.0.1:8088/$a" | sha256sum | cut -d' ' -f1
done

echo "== [4] 资源可达性 (HTTP码 字节数)"
for a in $(curl -s -m 5 http://127.0.0.1:8088/ | grep -oE 'assets/[A-Za-z0-9._-]+\.(js|css)'); do
  printf '%s ' "$a"; curl -s -o /dev/null -w '%{http_code} %{size_download}\n' -m 60 "http://127.0.0.1:8088/$a"
done

echo "== [5] dist-new 与 /opt/tams/dist 目录差异（只列差异行）"
diff -rq /mnt/h/档案/frontend/dist-new /opt/tams/dist 2>&1 | head -20

echo "== [6] Windows 侧 stale dist（frontend/Dockerfile 的 COPY 输入）"
ls -1 /mnt/h/档案/frontend/dist 2>/dev/null
echo -n "dist/assets 数量: "; ls -1 /mnt/h/档案/frontend/dist/assets 2>/dev/null | wc -l
echo -n "dist/index.html 引用的 assets: "; grep -oE 'assets/[A-Za-z0-9._-]+\.(js|css)' /mnt/h/档案/frontend/dist/index.html 2>/dev/null | tr '\n' ' '
echo
