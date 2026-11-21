#!/bin/bash
PID=$(pgrep -f "uvicorn app.main" | head -1)
DBURL=$(tr '\0' '\n' < /proc/$PID/environ | grep "^DATABASE_URL=" | cut -d= -f2- | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$DBURL" -tAc "$1"; }
echo "== archive_file =="
q "SELECT status, count(*) FROM archive_file GROUP BY status ORDER BY status;"
echo "== archive =="
q "SELECT status, count(*) FROM archive GROUP BY status ORDER BY status;"
echo "== counts =="
q "SELECT 'users', count(*) FROM \"user\";"
q "SELECT 'departments', count(*) FROM department;"
q "SELECT 'maintenance_item', count(*) FROM maintenance_item;"
q "SELECT 'annual_task', count(*) FROM archive_annual_task;"
q "SELECT 'annual_task_item', count(*) FROM archive_annual_task_item;"
q "SELECT 'review_grant', count(*) FROM review_grant;"
q "SELECT 'archive_form', count(*) FROM archive_form;"
echo "== roster =="
q "SELECT u.username, u.real_name, d.name FROM \"user\" u LEFT JOIN department d ON u.department_id=d.id ORDER BY u.id;"
