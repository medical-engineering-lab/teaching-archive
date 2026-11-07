from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

SQL = (
    "select 'ROOM '||r.id||' name='||r.name||' parent='||coalesce(r.parent_id::text,'-') "
    "from department r where r.type='ROOM' and r.deleted_at is null order by r.id;"
)
SQL2 = (
    "select u.id::text||' user='||u.username||' name='||coalesce(u.real_name,'-')"
    "||' college='||coalesce(u.college_id::text,'-')||' dept='||coalesce(u.department_id::text,'-')"
    "||' status='||u.status::text||' deleted='||coalesce(u.deleted_at::text,'no') from sys_user u order by u.id;"
)
c = connect()
for label, sql in (("ROOMS", SQL), ("USERS", SQL2)):
    _, out = run(c, "docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc \"" + sql + "\"", timeout=90)
    print(f"==== {label} ====")
    print(out)
c.close()
