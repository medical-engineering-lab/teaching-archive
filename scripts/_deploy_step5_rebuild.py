"""部署执行步骤 5：终止慢速构建 → 上传换源后的 Dockerfile → 重启构建。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

DOCKERFILE = r"D:\work\jaioxuedangan\backend\Dockerfile"

c = connect()

# 1) 终止当前构建
code, text = run(c, "pkill -f 'docker compose' ; sleep 2 ; pgrep -f 'docker compose' > /dev/null && echo STILL_RUNNING || echo KILLED")
print(f"== 终止旧构建 (exit={code}) ==\n{text}\n")

# 2) 上传修正后的 Dockerfile
sftp = c.open_sftp()
sftp.put(DOCKERFILE, "/root/tams-prod/backend/Dockerfile")
sftp.close()
print("Dockerfile 已上传\n")

# 3) 确认换源内容就位
code, text = run(c, "grep -n 'aliyun' /root/tams-prod/backend/Dockerfile | head -4")
print(f"== 换源确认 (exit={code}) ==\n{text}\n")

# 4) 重启构建（nohup 后台）
code, text = run(
    c,
    "cd /root/tams-prod && nohup docker compose -f docker-compose.prod.yml up -d --build "
    "> /root/tams-build.log 2>&1 & echo RESTARTED",
)
print(f"== 重启构建 (exit={code}) ==\n{text}\n")

# 5) 30 秒后看一眼进度（确认到了 apt 阿里云源）
import time

time.sleep(30)
code, text = run(c, "tail -4 /root/tams-build.log")
print(f"== 30s 进度 (exit={code}) ==\n{text}")
c.close()
