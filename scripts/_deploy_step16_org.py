"""部署执行步骤 16：种组织树 → 重跑烟雾测试。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
sftp = c.open_sftp()
sftp.put(r"D:\work\jaioxuedangan\backend\scripts\_seed_org_prod.py", "/root/tams-prod/backend/scripts/_seed_org_prod.py")
sftp.close()

steps = [
    ("脚本拷入容器", "docker cp /root/tams-prod/backend/scripts/_seed_org_prod.py tams-prod-backend-1:/app/scripts/ && echo COPIED"),
    ("执行组织种子", "docker exec -e PYTHONPATH=/app tams-prod-backend-1 python scripts/_seed_org_prod.py 2>&1 | tail -2"),
    ("组织验证", "docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc \"select type, count(*) from department where deleted_at is null group by type\""),
    ("烟雾测试（22.0 验收门）", "docker exec -e PYTHONPATH=/app tams-prod-backend-1 python scripts/smoke_test_pdf.py 2>&1 | tail -14"),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=600)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()
