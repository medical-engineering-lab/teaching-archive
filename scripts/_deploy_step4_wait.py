"""部署执行步骤 4：轮询 docker compose 构建直至完成。"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

DEADLINE = time.time() + 25 * 60  # 最多等 25 分钟
last_size = 0
while time.time() < DEADLINE:
    try:
        c = connect()
        code, text = run(
            c,
            "pgrep -f 'docker compose' > /dev/null && echo RUNNING || echo DONE; "
            "wc -c < /root/tams-build.log; "
            "tail -3 /root/tams-build.log",
        )
        c.close()
        lines = text.strip().splitlines()
        status = lines[0] if lines else "?"
        size = int(lines[1]) if len(lines) > 1 and lines[1].isdigit() else 0
        grew = size > last_size
        last_size = max(last_size, size)
        print(f"[{time.strftime('%H:%M:%S')}] {status} log={size}B {'(增长中)' if grew else ''}", flush=True)
        if status == "DONE":
            print("\n== 构建结束，日志尾部 ==")
            print("\n".join(lines[2:]))
            break
    except Exception as exc:  # noqa: BLE001
        print(f"[{time.strftime('%H:%M:%S')}] SSH 暂时失败: {exc}", flush=True)
    time.sleep(45)
else:
    print("超时：构建仍未结束，需人工检查 /root/tams-build.log")
