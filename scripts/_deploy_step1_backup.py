"""部署执行步骤 1：服务器上备份数据库 + 确认目录结构。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
code, text = run(c, "date +%Y%m%d_%H%M%S")
stamp = text.strip().splitlines()[-1]
print("时间戳:", stamp)

# 1) pg_dump 备份（容器内执行，输出落到宿主机 /root）
code, text = run(
    c,
    f"docker exec tams-prod-postgres-1 pg_dump -U tams -Fc tams > /root/tams-pre-upgrade-{stamp}.dump "
    f"&& ls -lh /root/tams-pre-upgrade-{stamp}.dump",
    timeout=180,
)
print(f"== 数据库备份 (exit={code}) ==\n{text}")

# 2) 部署目录现状与 .env 保护确认
code, text = run(c, "ls /root/tams-prod | head -20; echo ---; ls /root/tams-prod/.env && echo ENV_EXISTS")
print(f"== 部署目录 (exit={code}) ==\n{text}")

# 3) tar 顶层结构（确认解压方式）
code, text = run(c, "echo wait-upload")
print(f"== (exit={code}) ==\n{text}")
c.close()
print(f"\nBACKUP_FILE=/root/tams-pre-upgrade-{stamp}.dump")
