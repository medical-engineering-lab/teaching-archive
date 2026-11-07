"""部署执行步骤 9：种栏目树 + 回填表单挂接 + 验证。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
sftp = c.open_sftp()
sftp.put(r"D:\work\jaioxuedangan\backend\scripts\_seed_catalog_prod.py", "/root/tams-prod/backend/scripts/_seed_catalog_prod.py")
sftp.close()
print("脚本已上传\n")

steps = [
    ("执行栏目+表单种子", "docker exec -e PYTHONPATH=/app tams-prod-backend-1 python scripts/_seed_catalog_prod.py 2>&1 | tail -3"),
    ("栏目/挂接验证", "docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc \"select (select count(*) from archive_category) cats, (select count(*) from archive_category where code like 'T%') leaf, (select count(*) from archive_form where category_id is not null) bound, (select count(*) from archive_form) total\""),
    ("首页", "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/; echo"),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=180)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()
