#!/usr/bin/env bash
set -uo pipefail
STORE=/mnt/h/档案
source "$STORE/.wsl_env" 2>/dev/null || true
if [ "${#TAMS_PG_PASSWORD}" -eq 0 ]; then
  /opt/tams/venv/bin/python "$STORE/scripts/recover_env.py"
  source "$STORE/.wsl_env"
fi
export PGPASSWORD="$TAMS_PG_PASSWORD"
psql -h 127.0.0.1 -U tams -d tams -c "select tablename from pg_tables where schemaname='public' order by tablename;" | head -80
