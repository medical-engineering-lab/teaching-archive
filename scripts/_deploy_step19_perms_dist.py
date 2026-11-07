"""步骤 19：权限同步 + 前端 dist 更新部署。"""

import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

# 1) 本地打包新 dist
DIST = Path(r"D:\work\jaioxuedangan\frontend\dist")
PKG = Path(r"D:\work\jaioxuedangan\_dist_update.tar.gz")
with tarfile.open(PKG, "w:gz") as tar:
    for item in DIST.rglob("*"):
        tar.add(item, arcname=str(item.relative_to(DIST.parent)))
print("dist 打包:", PKG.stat().st_size // 1024, "KB")

c = connect()
sftp = c.open_sftp()
sftp.put(r"D:\work\jaioxuedangan\backend\scripts\_sync_perms_prod.py", "/root/tams-prod/backend/scripts/_sync_perms_prod.py")
sftp.put(str(PKG), "/root/_dist_update.tar.gz")
sftp.close()
print("上传完成\n")

steps = [
    ("拷入权限脚本", "docker cp /root/tams-prod/backend/scripts/_sync_perms_prod.py tams-prod-backend-1:/app/scripts/ && echo COPIED"),
    ("执行权限同步", "docker exec -e PYTHONPATH=/app tams-prod-backend-1 python scripts/_sync_perms_prod.py 2>&1 | tail -3"),
    ("权限码总数核对", "docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc \"select count(*) from sys_permission\""),
    ("解压新 dist", "cd /root/tams-prod/frontend && rm -rf dist && mkdir dist && tar -xzf /root/_dist_update.tar.gz -C dist && ls dist/index.html && echo DIST_OK"),
    ("重建 frontend 容器", "cd /root/tams-prod && docker compose -f docker-compose.prod.yml up -d --build frontend 2>&1 | tail -2"),
    ("首页验证", "sleep 6; curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/; echo"),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=300)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()
PKG.unlink(missing_ok=True)
