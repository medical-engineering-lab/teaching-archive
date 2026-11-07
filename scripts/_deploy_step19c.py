"""步骤 19c：等待 frontend 重建完成并验证。"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

deadline = time.time() + 10 * 60
while time.time() < deadline:
    try:
        c = connect()
        code, text = run(
            c,
            "pgrep -f 'compose.*up' >/dev/null && echo BUILDING || echo DONE; docker ps --format '{{.Names}} {{.Status}}' | grep frontend; curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/; echo",
        )
        c.close()
        status = "DONE" if "DONE" in text else "BUILDING"
        print(f"[{time.strftime('%H:%M:%S')}]", text.replace(chr(10), ' | '), flush=True)
        if status == "DONE":
            break
    except Exception as exc:  # noqa: BLE001
        print(f"[{time.strftime('%H:%M:%S')}] SSH 重试: {exc}", flush=True)
    time.sleep(30)

c = connect()
code, text = run(
    c,
    "docker ps --format '{{.Names}} {{.Status}}' | grep frontend; "
    "curl -s http://127.0.0.1/ | grep -oE 'index-[A-Za-z0-9_-]+\\.js' | head -1; "
    "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/; echo",
)
print(text)
c.close()
