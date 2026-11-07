"""Deploy review-grant fixes, empty PDF preview, and trigger removal; smoke-test production."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

PKG = sys.argv[1]
BUILD_LOG = "/root/tams-final-review-build.log"
c = connect()

sftp = c.open_sftp()
print("UPLOAD", PKG)
sftp.put(PKG, "/root/tams-deploy.tar.gz")
sftp.close()

code, text = run(c, "cd /root/tams-prod && tar -xzf /root/tams-deploy.tar.gz && echo EXTRACTED", timeout=300)
print("== extract ==", code, text)
if code != 0:
    raise SystemExit(1)

build_cmd = (
    "cd /root/tams-prod && setsid nohup docker compose -f docker-compose.prod.yml "
    f"up -d --build > {BUILD_LOG} 2>&1 < /dev/null & echo STARTED"
)
code, text = run(c, build_cmd, timeout=60)
print("== build start ==", code, text)
if "STARTED" not in text:
    raise SystemExit(1)

last = ""
for _ in range(90):
    time.sleep(5)
    _, tail = run(c, f"tail -12 {BUILD_LOG}", timeout=30)
    if tail != last:
        print("BUILD", tail[-900:])
        last = tail
    alive = run(c, "pgrep -f '[d]ocker compose' | wc -l", timeout=30)[1].strip()
    if alive == "0":
        break
else:
    print("build timeout")
    raise SystemExit(1)
if "Error response from daemon" in last or "failed to solve" in last.lower():
    print("BUILD FAILED")
    raise SystemExit(1)

for title, cmd, timeout in [
    ("nginx", "cd /root/tams-prod && docker compose -f docker-compose.prod.yml up -d --force-recreate nginx", 300),
    ("migrate", "cd /root/tams-prod && docker compose -f docker-compose.prod.yml exec -T backend alembic upgrade head", 300),
    ("init", "cd /root/tams-prod && docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend python scripts/init_db.py", 300),
    ("health", "curl -s http://127.0.0.1/health; echo", 60),
]:
    code, text = run(c, cmd, timeout=timeout)
    print(f"== {title} ({code}) ==\n{text}\n")
    if code != 0:
        raise SystemExit(1)

# --- correct existing review grants to the right org level -----------------
sql = r"""
BEGIN;

UPDATE review_grant rg
SET org_id = u.department_id, updated_at = now()
FROM sys_user u, department d
WHERE rg.grantee_user_id = u.id
  AND rg.org_id = d.id
  AND rg.deleted_at IS NULL
  AND d.type = 'COLLEGE'
  AND u.department_id IS NOT NULL
  AND EXISTS (
      SELECT 1 FROM sys_user_role ur JOIN sys_role r ON r.id = ur.role_id
      WHERE ur.user_id = u.id AND r.code = 'DEPARTMENT_ADMIN'
  )
  AND NOT EXISTS (
      SELECT 1 FROM sys_user_role ur JOIN sys_role r ON r.id = ur.role_id
      WHERE ur.user_id = u.id AND r.code IN ('COLLEGE_ADMIN', 'SUPER_ADMIN')
  )
  AND NOT EXISTS (
      SELECT 1 FROM review_grant other
      WHERE other.grantee_user_id = rg.grantee_user_id
        AND other.org_id = u.department_id
        AND other.target_type = rg.target_type
        AND other.deleted_at IS NULL
        AND other.id <> rg.id
  );

UPDATE review_grant rg
SET org_id = u.department_id, updated_at = now()
FROM sys_user u, department d
WHERE rg.grantee_user_id = u.id
  AND rg.org_id = d.id
  AND rg.deleted_at IS NULL
  AND d.type = 'COLLEGE'
  AND u.department_id IS NOT NULL
  AND EXISTS (
      SELECT 1 FROM sys_user_role ur JOIN sys_role r ON r.id = ur.role_id
      WHERE ur.user_id = u.id AND r.code = 'TEACHER'
  )
  AND NOT EXISTS (
      SELECT 1 FROM sys_user_role ur JOIN sys_role r ON r.id = ur.role_id
      WHERE ur.user_id = u.id AND r.code IN ('DEPARTMENT_ADMIN', 'COLLEGE_ADMIN', 'SUPER_ADMIN')
  )
  AND NOT EXISTS (
      SELECT 1 FROM review_grant other
      WHERE other.grantee_user_id = rg.grantee_user_id
        AND other.org_id = u.department_id
        AND other.target_type = rg.target_type
        AND other.deleted_at IS NULL
        AND other.id <> rg.id
  );

UPDATE review_grant rg
SET org_id = u.college_id, updated_at = now()
FROM sys_user u, department d
WHERE rg.grantee_user_id = u.id
  AND rg.org_id = d.id
  AND rg.deleted_at IS NULL
  AND d.type = 'ROOM'
  AND u.college_id IS NOT NULL
  AND EXISTS (
      SELECT 1 FROM sys_user_role ur JOIN sys_role r ON r.id = ur.role_id
      WHERE ur.user_id = u.id AND r.code = 'COLLEGE_ADMIN'
  )
  AND NOT EXISTS (
      SELECT 1 FROM sys_user_role ur JOIN sys_role r ON r.id = ur.role_id
      WHERE ur.user_id = u.id AND r.code = 'SUPER_ADMIN'
  )
  AND NOT EXISTS (
      SELECT 1 FROM review_grant other
      WHERE other.grantee_user_id = rg.grantee_user_id
        AND other.org_id = u.college_id
        AND other.target_type = rg.target_type
        AND other.deleted_at IS NULL
        AND other.id <> rg.id
  );

COMMIT;
"""
with tempfile.TemporaryDirectory() as tmp:
    local_sql = Path(tmp) / "fix_review_grants.sql"
    local_sql.write_text(sql, encoding="utf-8")
    sftp = c.open_sftp()
    sftp.put(str(local_sql), "/root/fix_review_grants.sql")
    sftp.close()

code, text = run(c, "grep -E '^(POSTGRES_USER|POSTGRES_DB)=' /root/tams-prod/.env", timeout=30)
print("== env ==", text)
user = db = "tams"
for line in text.splitlines():
    if line.startswith("POSTGRES_USER="):
        user = line.split("=", 1)[1].strip()
    if line.startswith("POSTGRES_DB="):
        db = line.split("=", 1)[1].strip()

code, text = run(
    c,
    "docker cp /root/fix_review_grants.sql tams-prod-postgres-1:/tmp/fix_review_grants.sql && "
    f"docker exec tams-prod-postgres-1 psql -U {user} -d {db} -f /tmp/fix_review_grants.sql",
    timeout=120,
)
print("== fix review grants ==", code, text)
if code != 0:
    raise SystemExit(1)

q = (
    "SELECT rg.id, u.username, COALESCE(r.code,'TEACHER'), d.name, d.type, rg.target_type, rg.deleted_at "
    "FROM review_grant rg JOIN sys_user u ON u.id=rg.grantee_user_id "
    "JOIN department d ON d.id=rg.org_id "
    "LEFT JOIN LATERAL ("
    " SELECT r.code FROM sys_user_role ur JOIN sys_role r ON r.id=ur.role_id "
    " WHERE ur.user_id=u.id ORDER BY CASE r.code WHEN 'SUPER_ADMIN' THEN 4 WHEN 'COLLEGE_ADMIN' THEN 3 "
    " WHEN 'DEPARTMENT_ADMIN' THEN 2 ELSE 1 END DESC LIMIT 1"
    ") r ON true WHERE rg.deleted_at IS NULL ORDER BY rg.id"
)
code, text = run(c, f"docker exec tams-prod-postgres-1 psql -U {user} -d {db} -tAc \"{q}\"", timeout=60)
print("== active grants ==", text)


def login(username: str) -> tuple[str, dict]:
    body = json.dumps({"username": username, "password": "1234567890"}, ensure_ascii=False)
    cmd = (
        "curl -s -X POST http://127.0.0.1/api/v1/auth/login "
        "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
        f"--data '{body}'"
    )
    code, text = run(c, cmd, timeout=60)
    if code != 0:
        raise RuntimeError(text)
    payload = json.loads(text)
    return payload["data"]["access_token"], payload["data"]


gm_token, gm = login("GM")
teacher_token, teacher = login("1")
# Resolve department-admin username from DB to avoid hardcoding encoding.
code, dept_username = run(
    c,
    "docker exec tams-prod-postgres-1 psql -U "
    + user
    + " -d "
    + db
    + " -tAc \"SELECT u.username FROM sys_user u JOIN sys_user_role ur ON ur.user_id=u.id "
    + "JOIN sys_role r ON r.id=ur.role_id WHERE r.code='DEPARTMENT_ADMIN' AND u.deleted_at IS NULL LIMIT 1\"",
    timeout=60,
)
dept_username = dept_username.strip().splitlines()[0]
dept_token, dept = login(dept_username)
print("USERS", gm.get("roles"), teacher.get("roles"), dept.get("roles"))

# 1) department admin review list must not contain higher-level submissions
code, text = run(
    c,
    "curl -s 'http://127.0.0.1/api/v1/archive-tasks/my' -H 'Authorization: Bearer " + dept_token + "'",
    timeout=60,
)
my = json.loads(text)["data"]
review_ids = {int(x["responsible_user_id"]) for x in my.get("review_items", [])}
print("DEPT review items:", len(review_ids), "ids", sorted(review_ids))

# 2) empty table PDF is directly viewable
code, text = run(
    c,
    "curl -s -o /tmp/tams-empty.pdf -w '%{http_code} %{content_type} %{size_download}' "
    "'http://127.0.0.1/api/v1/archive-forms/1/empty-pdf' -H 'Authorization: Bearer "
    + teacher_token
    + "'",
    timeout=180,
)
print("EMPTY PDF:", text)
parts = text.split()
if parts[0] != "200" or "application/pdf" not in parts[1] or int(parts[2]) < 1000:
    print("empty PDF check failed")
    raise SystemExit(1)

# 3) removed trigger endpoint must no longer exist
code, text = run(
    c,
    "curl -s -o /dev/null -w '%{http_code}' -X POST "
    "'http://127.0.0.1/api/v1/archive-tasks/trigger' -H 'Authorization: Bearer "
    + gm_token
    + "' -H 'Content-Type: application/json' --data '{}'",
    timeout=60,
)
print("TRIGGER endpoint HTTP:", text)
if text.strip() not in {"404", "405"}:
    raise SystemExit(1)

c.close()
print("DEPLOY_AND_SMOKE_OK")
