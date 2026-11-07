"""部署执行步骤 3：核验 dist 完整性 → docker compose up -d --build（nohup 后台）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
checks = [
    ("dist 文件总数", "find /root/tams-prod/frontend/dist -type f | wc -l"),
    ("dist 子目录", "ls /root/tams-prod/frontend/dist/"),
    ("index.html 时间", "ls -l /root/tams-prod/frontend/dist/index.html | awk '{print $6, $7, $8}'"),
]
for title, cmd in checks:
    code, text = run(c, cmd)
    print(f"== {title} (exit={code}) ==\n{text}\n")

# 启动重建（nohup 后台，日志落文件；build 成功才替换容器，失败旧容器继续跑）
start_cmd = (
    "cd /root/tams-prod && nohup docker compose -f docker-compose.prod.yml up -d --build "
    "> /root/tams-build.log 2>&1 & echo BUILD_STARTED_PID=$!"
)
code, text = run(c, start_cmd)
print(f"== 启动重建 (exit={code}) ==\n{text}")
c.close()
