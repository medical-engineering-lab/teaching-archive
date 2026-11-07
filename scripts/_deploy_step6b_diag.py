"""诊断：构建卡在何处。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
checks = [
    ("负载/内存", "uptime; free -h | head -2 | tail -1"),
    ("构建相关进程", "ps aux | grep -E 'docker-compose|buildkit|dpkg|apt' | grep -v grep | head -8"),
    ("日志尾部", "tail -8 /root/tams-build.log"),
    ("日志是否仍在写", "stat -c %Y /root/tams-build.log; date +%s"),
    ("磁盘 IO 中的大文件", "find /var/lib/docker -newer /root/tams-build.log -type f -size +10M 2>/dev/null | head -3"),
]
for title, cmd in checks:
    code, text = run(c, cmd, timeout=30)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()
