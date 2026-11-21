#!/usr/bin/env bash
# 体检用：运行态日志 / 队列积压 / 磁盘（只读）
set -u
echo "== 日志体积与错误计数"
for f in /opt/tams/backend.log /opt/tams/worker.log /opt/tams/beat.log /opt/tams/nginx-error.log; do
  printf '%-28s size=%-10s ERROR=%-6s WARNING=%s\n' "$f" \
    "$(stat -c%s "$f" 2>/dev/null || echo NA)" \
    "$(grep -c ERROR "$f" 2>/dev/null || echo 0)" \
    "$(grep -c WARNING "$f" 2>/dev/null || echo 0)"
done

echo "== backend 最近 10 条 ERROR"
grep -h "ERROR" /opt/tams/backend.log 2>/dev/null | tail -10

echo "== celery 队列积压"
for q in document.default document.office document.image document.cleanup; do
  printf '%-20s %s\n' "$q" "$(redis-cli -n 0 llen "$q" 2>/dev/null)"
done

echo "== 磁盘与存储"
df -h /opt/tams 2>/dev/null | tail -1
du -sh /opt/tams/storage 2>/dev/null
du -sh /mnt/h/档案/frontend/node_modules /mnt/h/档案/backend/fonts 2>/dev/null

echo "== 解释器版本"
/opt/tams/venv/bin/python -V 2>&1
echo -n "生产 venv 包数: "; /opt/tams/venv/bin/pip list 2>/dev/null | tail -n +3 | wc -l

echo "== /opt/tams 权限"
stat -c "%U:%G %a %n" /opt/tams /opt/tams/dist /opt/tams/storage 2>/dev/null
