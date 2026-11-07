from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
q = ("SELECT i.id AS item_id, i.title, i.status, i.task_id, t.year, t.term, t.topic_id, t.bind_mode, t.allow_extra, "
     "(SELECT count(*) FROM task_required_form rf WHERE rf.task_id=t.id) AS req_forms "
     "FROM archive_annual_task_item i JOIN archive_annual_task t ON t.id=i.task_id "
     "WHERE i.deleted_at IS NULL ORDER BY i.id")
code, text = run(c, f'docker exec tams-prod-postgres-1 psql -U tams -d tams -c "{q}"', timeout=120)
print(text[:2000])
q2 = "SELECT id, name, topic_id, (SELECT count(*) FROM archive_annual_task_preset_form f WHERE f.preset_id=p.id) AS forms FROM archive_annual_task_preset p ORDER BY id"
code, text = run(c, f'docker exec tams-prod-postgres-1 psql -U tams -d tams -c "{q2}"', timeout=120)
print(text[:800])
