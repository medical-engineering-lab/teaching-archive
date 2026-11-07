"""Inspect recent publish audit rows."""
from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
q = (
    "SELECT id, username, operation_type, target_name, detail, created_at "
    "FROM operation_log WHERE module='archive_task' "
    "ORDER BY id DESC LIMIT 8"
)
code, out = run(c, 'docker exec tams-prod-postgres-1 psql -U tams -d tams -x -c "' + q + '"', timeout=60)
print(out)
c.close()
