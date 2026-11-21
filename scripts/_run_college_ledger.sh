#!/usr/bin/env bash
# 院系级台账数据手术的统一入口（顺序敏感：先删池演示件，再补 81 项）。
# 变量展开全部在本文件内完成（Git Bash 行内 $VAR 会被中间层提前展开）。
# 用法：bash _run_college_ledger.sh dry     # 两个脚本都 dry-run
#       bash _run_college_ledger.sh apply /mnt/h/档案/backups/xxx.dump
set -uo pipefail
source /mnt/h/档案/.wsl_env
export DATABASE_URL="postgresql+asyncpg://tams:${TAMS_PG_PASSWORD}@127.0.0.1:${TAMS_PG_PORT}/${TAMS_PG_DB:-tams}"
# Settings 启动期强校验 JWT_SECRET（config.py:_validate_secrets），脚本路径没有 uvicorn 的 env
export JWT_SECRET="${TAMS_JWT_SECRET}"
export ENVIRONMENT=development
export PYTHONPATH=/mnt/h/档案/backend
PY=/opt/tams/venv/bin/python
cd /mnt/h/档案/backend || exit 1

MODE="${1:-dry}"
DUMP="${2:-}"

echo "==== ① 删除院系级待认领演示件 ===="
if [ "$MODE" = "apply" ]; then
  "$PY" scripts/remove_pool_demo_archives.py --apply --dump-file "$DUMP"
else
  "$PY" scripts/remove_pool_demo_archives.py
fi
RC1=$?

if [ "$MODE" = "apply" ]; then
  echo
  echo "==== ② 补齐院系级 81 项台账 ===="
  "$PY" scripts/fill_dept_category_coverage.py
  RC2=$?
else
  echo
  echo "==== ② 补齐院系级 81 项台账（dry-run）===="
  "$PY" scripts/fill_dept_category_coverage.py --dry-run
  RC2=$?
fi

echo
echo "退出码：删池 $RC1 / 补台账 $RC2"
