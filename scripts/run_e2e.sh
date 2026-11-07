#!/usr/bin/env bash
# 全链路自测 + 自测数据清理（一条命令跑完）
#   bash scripts/run_e2e.sh
set -uo pipefail
STORE=/mnt/h/档案
bash "$STORE/scripts/run_with_env.sh" python3 "$STORE/scripts/e2e_full.py"
code=$?
echo ""
bash "$STORE/scripts/run_with_env.sh" /opt/tams/venv/bin/python "$STORE/scripts/purge_e2e.py"
exit "$code"
