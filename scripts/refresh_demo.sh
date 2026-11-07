#!/usr/bin/env bash
# 一次调用完成：启动服务 → 重建演示数据 → 输出校验摘要
# （WSL 空闲会回收进程，必须把启动与灌数串在同一次调用里）
set -uo pipefail
STORE=/mnt/h/档案

echo "########## 1/6 启动服务 ##########"
bash "$STORE/scripts/start_services.sh" 2>&1 | tail -8

echo
echo "########## 2/6 灌入演示数据（栏目树/组织/账号/任务/档案） ##########"
bash "$STORE/scripts/run_seed_demo.sh" --with-archives --reset-archives

echo
echo "########## 3/6 每院一套完整台账（81 个叶子栏目 × 2 院） ##########"
bash "$STORE/scripts/run_with_env.sh" /opt/tams/venv/bin/python "$STORE/backend/scripts/seed_full_coverage.py" --reset

echo
echo "########## 4/6 教师端维护档案数据 ##########"
bash "$STORE/scripts/run_seed_maintenance.sh"

echo
echo "########## 5/6 审核授权（让提交审核 / 退回可用） ##########"
bash "$STORE/scripts/run_with_env.sh" /opt/tams/venv/bin/python "$STORE/backend/scripts/seed_review_grants.py"

echo
echo "########## 6/6 自检 ##########"
source "$STORE/.wsl_env" 2>/dev/null || true
export PYTHONPATH="$STORE/backend"
export DATABASE_URL="postgresql+asyncpg://tams:${TAMS_PG_PASSWORD}@127.0.0.1:5432/tams"
export JWT_SECRET="${TAMS_JWT_SECRET:-local-seed-temp-0123456789abcdef0123456789abcdef}"
export STORAGE_ROOT=/opt/tams/storage
export ENVIRONMENT=development
/opt/tams/venv/bin/python "$STORE/scripts/verify_demo.py" || true
bash "$STORE/scripts/demo_stats.sh" || true
