"""Phase 229 验收：走 HTTP 渲染归档件预览，再抽 PDF 文本看「填表人」是否落名。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request

sys.path.insert(0, "/mnt/h/档案/scripts")
from _e2e_batch_assign import login  # noqa: E402

BASE = "http://127.0.0.1:8000/api/v1"
INSTANCE_ID = int(os.environ.get("INSTANCE_ID", "146"))

token = login(os.environ.get("USER_NAME", "030740"))  # 默认：信息系统教研室主任
url = f"{BASE}/archive-forms/instances/{INSTANCE_ID}/pdf/render"
req = urllib.request.Request(url, method="GET")
req.add_header("Authorization", f"Bearer {token}")
with urllib.request.urlopen(req, timeout=300) as resp:
    payload = resp.read()
    ctype = resp.headers.get("Content-Type", "")
print("HTTP", resp.status, ctype, "bytes", len(payload))
if not payload.startswith(b"%PDF"):
    print(payload[:400])
    raise SystemExit("不是 PDF，先看上面报错")

path = "/tmp/phase229_preview.pdf"
with open(path, "wb") as fh:
    fh.write(payload)
text = subprocess.run(
    ["pdftotext", "-layout", path, "-"], capture_output=True, text=True
).stdout
for line in text.splitlines():
    if "填表人" in line or "学年" in line:
        print("PDF>", line.strip())
