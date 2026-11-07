"""核实 85 表相关数据在服务器上的完整状态。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
queries = [
    ("栏目（大类）", "select count(*) from archive_category where parent_id is null and deleted_at is null"),
    ("栏目（叶子=85表目录项）", "select count(*) from archive_category where parent_id is not null and deleted_at is null"),
    ("表单定义", "select count(*) from archive_form"),
    ("已挂接栏目", "select count(*) from archive_form where category_id is not null"),
    ("模板注册", "select count(*) from archive_form_version where template_path is not null"),
    ("学年记录", "select count(*) from academic_year"),
    ("任务", "select count(*) from archive_annual_task"),
    ("任务项", "select count(*) from archive_annual_task_item"),
    ("用户数", "select count(*) from sys_user where deleted_at is null"),
    ("大类样例", "select code, name from archive_category where parent_id is null order by code limit 10"),
]
for title, q in queries:
    code, text = run(c, f"docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc \"{q}\"", timeout=60)
    print(f"== {title} ==\n{text}\n")
c.close()
