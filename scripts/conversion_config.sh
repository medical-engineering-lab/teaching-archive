#!/usr/bin/env bash
# 查看 / 开启文档转换配置（conversion.*）
set -uo pipefail
STORE=/mnt/h/档案
source "$STORE/.wsl_env" 2>/dev/null || true
if [ "${#TAMS_PG_PASSWORD}" -eq 0 ]; then
  /opt/tams/venv/bin/python "$STORE/scripts/recover_env.py"
  source "$STORE/.wsl_env"
fi
export PGPASSWORD="$TAMS_PG_PASSWORD"
PSQL="psql -h 127.0.0.1 -U tams -d tams"

echo "--- 当前转换配置 ---"
$PSQL -c "select config_key, config_value from system_config where config_key like 'conversion%' order by config_key;"

if [ "${1:-}" = "enable" ]; then
  echo "--- 开启转换 ---"
  $PSQL -c "update system_config set config_value='true' where config_key='conversion.enabled';"
  $PSQL -c "select config_key, config_value from system_config where config_key like 'conversion%' order by config_key;"
fi
