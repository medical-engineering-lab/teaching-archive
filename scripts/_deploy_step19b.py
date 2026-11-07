"""步骤 19b：修正 dist 目录层级 + 确认 frontend 重建。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
steps = [
    ("修正层级", "cd /root/tams-prod/frontend/dist && if [ -d dist ]; then mv dist/* . && rmdir dist; fi; ls index.html && echo FIXED"),
    ("frontend 构建进程", "pgrep -f 'compose.*up' >/dev/null && echo STILL_BUILDING || echo BUILD_DONE; tail -3 /root/tams-build-backend.log 2>/dev/null; docker ps --format '{{.Names}} {{.Status}}' | grep frontend"),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=60)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()
