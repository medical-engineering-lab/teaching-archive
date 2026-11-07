"""部署执行步骤 11：上传修正 → 重建 backend（worker target）→ 烟雾测试。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
sftp = c.open_sftp()
sftp.put(r"D:\work\jaioxuedangan\docker-compose.prod.yml", "/root/tams-prod/docker-compose.prod.yml")
sftp.put(r"D:\work\jaioxuedangan\backend\scripts\smoke_test_pdf.py", "/root/tams-prod/backend/scripts/smoke_test_pdf.py")
sftp.close()
print("修正文件已上传\n")

# 重建（worker target 层已缓存，仅重建 backend 服务；构建完成自动替换容器）
code, text = run(
    c,
    "cd /root/tams-prod && nohup docker compose -f docker-compose.prod.yml up -d --build backend "
    "> /root/tams-build-backend.log 2>&1 & echo STARTED",
    timeout=30,
)
print(f"== backend 重建启动 (exit={code}) ==\n{text}")
c.close()
