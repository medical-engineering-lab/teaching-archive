#!/bin/bash
PID=$(pgrep -f "uvicorn app.main" | head -1)
DBURL=$(tr '\0' '\n' < /proc/$PID/environ | grep "^DATABASE_URL=" | cut -d= -f2- | sed 's/postgresql+asyncpg/postgresql/')
q() { psql "$DBURL" -tAc "$1"; }
echo "== roster (sys_user) =="
q "SELECT u.username, u.real_name, d.name, string_agg(r.code, ',') FROM sys_user u LEFT JOIN department d ON u.department_id=d.id LEFT JOIN sys_user_role ur ON ur.user_id=u.id LEFT JOIN sys_role r ON r.id=ur.role_id GROUP BY u.id, u.username, u.real_name, d.name ORDER BY u.id;"
echo "== depts =="
q "SELECT id, name, code, leader_id FROM department ORDER BY id;"
echo "== archive total =="
q "SELECT count(*) FROM archive;"
