"""Deploy source-split + table preview changes and smoke-test them."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

PKG = sys.argv[1]
BUILD_LOG = "/root/tams-source-preview-build.log"
c = connect()

sftp = c.open_sftp()
print("UPLOAD", PKG)
sftp.put(PKG, "/root/tams-deploy.tar.gz")
sftp.close()

steps = [
    ("extract", "cd /root/tams-prod && tar -xzf /root/tams-deploy.tar.gz && echo EXTRACTED"),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=300)
    print(f"== {title} ({code}) ==\n{text}\n")
    if code != 0:
        c.close()
        raise SystemExit(1)

build_cmd = (
    "cd /root/tams-prod && setsid nohup docker compose -f docker-compose.prod.yml "
    f"up -d --build > {BUILD_LOG} 2>&1 < /dev/null & echo STARTED"
)
code, text = run(c, build_cmd, timeout=60)
print("== build start ==", code, text)
if "STARTED" not in text:
    c.close()
    raise SystemExit(1)

finished = False
last = ""
for _ in range(90):
    time.sleep(5)
    _, tail = run(c, f"tail -12 {BUILD_LOG}", timeout=30)
    if tail != last:
        print("BUILD", tail[-800:])
        last = tail
    alive = run(c, "pgrep -f '[d]ocker compose' | wc -l", timeout=30)[1].strip()
    if alive == "0":
        finished = True
        break
if not finished:
    print("build did not finish in time")
    c.close()
    raise SystemExit(1)

if "Error response from daemon" in last or "failed to solve" in last.lower():
    print("BUILD FAILED")
    c.close()
    raise SystemExit(1)

for title, cmd, timeout in [
    ("force nginx", "cd /root/tams-prod && docker compose -f docker-compose.prod.yml up -d --force-recreate nginx", 300),
    ("migrate", "cd /root/tams-prod && docker compose -f docker-compose.prod.yml exec -T backend alembic upgrade head", 300),
    ("init db", "cd /root/tams-prod && docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend python scripts/init_db.py", 300),
    ("containers", "docker compose -f /root/tams-prod/docker-compose.prod.yml ps --format 'table {{.Name}}\t{{.Status}}'", 120),
    ("health", "curl -s http://127.0.0.1/health; echo", 60),
]:
    code, text = run(c, cmd, timeout=timeout)
    print(f"== {title} ({code}) ==\n{text}\n")
    if code != 0:
        c.close()
        raise SystemExit(1)


def login(username: str) -> tuple[str, dict]:
    body = json.dumps({"username": username, "password": "1234567890"}, ensure_ascii=False)
    cmd = (
        "curl -s -X POST http://127.0.0.1/api/v1/auth/login "
        "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
        f"--data '{body}'"
    )
    code, text = run(c, cmd, timeout=60)
    if code != 0:
        raise RuntimeError(f"login curl failed: {text}")
    payload = json.loads(text)
    if payload.get("code") not in (0, None) and "data" not in payload:
        raise RuntimeError(f"login failed: {text[:500]}")
    return payload["data"]["access_token"], payload["data"]


gm_token, gm = login("GM")
teacher_token, teacher = login("1")
print("GM roles/perms:", gm.get("roles"), len(gm.get("permissions", [])))
print("TEACHER roles/perms:", teacher.get("roles"), len(teacher.get("permissions", [])))
assert "form:view" in teacher.get("permissions", [])

for source in ("annual", "adhoc", "manual"):
    code, text = run(
        c,
        "curl -s 'http://127.0.0.1/api/v1/archives?source="
        + source
        + "&page=1&page_size=5' -H 'Authorization: Bearer "
        + gm_token
        + "'",
        timeout=60,
    )
    payload = json.loads(text)
    items = payload.get("data", {}).get("items", [])
    kinds = [x.get("task_kind") for x in items[:3]]
    print(f"SOURCE {source}: {len(items)} items, task_kind={kinds}")

code, text = run(
    c,
    "curl -s 'http://127.0.0.1/api/v1/archive-forms?page=1&page_size=5' -H 'Authorization: Bearer "
    + teacher_token
    + "'",
    timeout=60,
)
forms_payload = json.loads(text)
forms = forms_payload.get("data", [])
print("FORMS visible to teacher:", len(forms))
assert forms, forms_payload
first_id = forms[0]["id"]
code, text = run(
    c,
    f"curl -s -o /dev/null -w '%{{http_code}}' 'http://127.0.0.1/api/v1/archive-forms/{first_id}' "
    f"-H 'Authorization: Bearer {teacher_token}'",
    timeout=60,
)
print("FORM PREVIEW HTTP:", text, "form_id", first_id, "title", forms[0].get("form_no"))
assert text.strip() == "200"

code, text = run(c, "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/config-center?tab=forms; echo", timeout=60)
print("FRONTEND CONFIG ROUTE HTTP:", text)

c.close()
print("DEPLOY_SMOKE_OK")
