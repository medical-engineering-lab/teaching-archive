"""Inspect users for publish member picker."""

from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
q = (
    "SELECT d.id, d.name, d.type, COUNT(u.id) "
    "FROM department d LEFT JOIN sys_user u ON u.department_id=d.id AND u.deleted_at IS NULL AND u.status=1 "
    "WHERE d.name IN ('计算机应用教研室','计算机学院') GROUP BY d.id,d.name,d.type ORDER BY d.id"
)
code, out = run(c, 'docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc "' + q + '"', timeout=60)
print(out)
c.close()
