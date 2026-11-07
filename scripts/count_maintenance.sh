#!/usr/bin/env bash
set -uo pipefail
STORE=/mnt/h/档案
source "$STORE/.wsl_env" 2>/dev/null || true
export PGPASSWORD="$TAMS_PG_PASSWORD"
psql -h 127.0.0.1 -U tams -d tams -c "select (select count(*) from archive_form) as forms, (select count(*) from form_entry) as entries, (select count(*) from maintenance_item) as items, (select count(*) from maintenance_assignment) as assignments, (select count(*) from archive where archive_type='MAINTENANCE' and deleted_at is null) as maint_archives;"
