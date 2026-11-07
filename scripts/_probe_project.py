import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
def q(title, sql, timeout=120):
    cmd = ("docker exec tams-prod-postgres-1 psql -U tams -d tams -A -F '|' -c \"" + sql + "\"")
    code, text = run(c, cmd, timeout=timeout)
    print(f"== {title} (exit={code}) ==\n{text}\n", flush=True)

q("task_batch.status 分布", "select status, count(*) from task_batch group by status order by 1;")
q("archive(project) 状态", "select status, count(*) from archive where archive_type='PROJECT' and deleted_at is null group by status order by 1;")
q("项目成员状态", "select m.status, count(*) from archive_member m join archive a on a.id=m.archive_id where a.archive_type='PROJECT' and a.deleted_at is null group by m.status order by 1;")
q("已归档项目成员状态", "select a.name, m.role, m.status from archive_member m join archive a on a.id=m.archive_id where a.archive_type='PROJECT' and a.status='archived' order by a.id desc limit 20;")
q("用户1", "select id, username, real_name from sys_user where id in (1,2,3) order by id;")
c.close()
