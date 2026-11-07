from __future__ import annotations
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

ROOT = Path(__file__).resolve().parents[1]
files = [
    "backend/app/services/archive_service.py",
    "backend/app/services/task_service.py",
    "backend/app/services/review_grant_service.py",
    "backend/app/services/form_service.py",
    "backend/app/api/v1/endpoints/archives.py",
    "backend/app/api/v1/endpoints/tasks.py",
    "backend/app/models/archive.py",
    "backend/app/models/review.py",
    "backend/migrations/versions/0024_archive_edit_pdf_dirty.py",
]
print("=== 本地 vs 线上容器（后端源码 sha256 前 12 位） ===")
c = connect()
ok_all = True
for rel in files:
    local = hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()[:12]
    remote_path = "/app/" + rel.replace("backend/", "", 1)
    code, out = run(c, f"docker exec tams-prod-backend-1 sha256sum {remote_path}", timeout=60)
    remote = out.strip().split()[0][:12] if out.strip() else "缺失"
    same = local == remote
    ok_all = ok_all and same
    print(f"{'OK  ' if same else 'DIFF'} {rel}  local={local} remote={remote}")

# 前端：本地 dist 的入口 js 名 vs 线上首页引用的 js 名
import re
local_index = (ROOT / "frontend/dist/index.html").read_text(encoding="utf-8")
local_js = re.search(r"assets/(index-[A-Za-z0-9_-]+\.js)", local_index)
code, online = run(c, "curl -s http://127.0.0.1/", timeout=60)
online_js = re.search(r"assets/(index-[A-Za-z0-9_-]+\.js)", online)
print("\n=== 前端构建产物 ===")
print("本地 dist 入口:", local_js.group(1) if local_js else "?")
print("线上首页入口  :", online_js.group(1) if online_js else "?")
print("一致" if local_js and online_js and local_js.group(1) == online_js.group(1) else "不一致")
