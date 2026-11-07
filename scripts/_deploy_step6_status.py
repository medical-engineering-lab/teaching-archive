"""部署执行步骤 6：确认构建进程与进度。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
code, text = run(
    c,
    "pgrep -af 'docker.*compose' | head -3; echo ---; "
    "ls -la /root/tams-build.log; echo ---; tail -6 /root/tams-build.log",
)
print(f"exit={code}\n{text}")
c.close()
