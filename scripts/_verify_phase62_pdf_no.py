"""Phase 62 真机验收：档案 210 / 表单实例 151 提交，验证 PDF 编号与错误脱敏。"""
from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

BASE = "http://127.0.0.1/api/v1"
ORIGIN = "http://112.124.62.53"
CD = "/tmp/p62-da.cookies"
LOGIN_JSON = "/tmp/p62-login.json"

c = connect()


def sh(cmd: str, timeout: int = 120) -> str:
    code, out = run(c, cmd, timeout=timeout)
    if code != 0:
        raise RuntimeError(f"remote failed ({code}): {cmd}\n{out}")
    return out.strip()


def psql(sql: str) -> str:
    return sh("docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc " + shlex.quote(sql), 90)


def login() -> tuple[str, str]:
    data = json.dumps({"username": "教研管理员", "password": "1234567890"}, ensure_ascii=False)
    sh(
        "rm -f " + shlex.quote(CD) + " " + shlex.quote(LOGIN_JSON) + "; "
        f"curl -s -c {shlex.quote(CD)} -X POST {shlex.quote(BASE + '/auth/login')} "
        f"-H {shlex.quote('Origin: ' + ORIGIN)} -H 'Content-Type: application/json' "
        f"--data {shlex.quote(data)} > {shlex.quote(LOGIN_JSON)}",
        60,
    )
    token = sh("python3 -c " + shlex.quote(
        "import json;print(json.load(open('" + LOGIN_JSON + "'))['data']['access_token'])"
    ), 30)
    csrf = sh("awk '$6 == \"tams_csrf\" {print $7}' " + shlex.quote(CD) + " | tail -1", 30)
    if not token or not csrf:
        raise RuntimeError("login failed")
    return token, csrf


token, csrf = login()
print("=== 1. 提交前 ===")
print("archive 210:", psql("select id||'|'||archive_no||'|'||status||'|'||coalesce(review_kind,'NULL') from archive where id=210;"))
print("instance 151 pdf count:", psql("select count(*) from archive_form_pdf where instance_id=151;"))
print("PDF-2026-1 编号:", psql("select string_agg(pdf_no, ',' order by pdf_no) from archive_form_pdf where left(pdf_no, length('PDF-2026-1-'))='PDF-2026-1-';"))
print("同前缀 max/next:", psql(
    "select coalesce(max(cast(substr(pdf_no, length('PDF-2026-1-')+1) as int)),0)||'/'||"
    "(coalesce(max(cast(substr(pdf_no, length('PDF-2026-1-')+1) as int)),0)+1) "
    "from archive_form_pdf where left(pdf_no, length('PDF-2026-1-'))='PDF-2026-1-';"
))

print("=== 2. 提交 POST /archives/210/submit ===")
_, http = run(
    c,
    f"curl -s -b {shlex.quote(CD)} -X POST {shlex.quote(BASE + '/archives/210/submit')} "
    f"-H {shlex.quote('Origin: ' + ORIGIN)} -H 'Content-Type: application/json' "
    f"-H 'X-CSRF-Token: {csrf}' -H 'Authorization: Bearer {token}' --data '{{}}' "
    f"-o /tmp/p62-submit.out -w '%{{http_code}}'",
    300,
)
body = sh("cat /tmp/p62-submit.out", 60)
print("http:", http.strip())
print("body:", body[:1000])
raw_tokens = ["sqlalchemy", "asyncpg", "duplicate key", "PendingRollbackError", "INSERT INTO", "SELECT"]
hit = [x for x in raw_tokens if x.lower() in body.lower()]
print("raw token hits:", hit)

print("=== 3. 提交后 ===")
print("archive 210:", psql("select id||'|'||archive_no||'|'||status||'|'||coalesce(review_kind,'NULL') from archive where id=210;"))
print("instance 151 PDFs:", psql("select id||'|'||pdf_no||'|'||instance_id||'|'||generated_at from archive_form_pdf where instance_id=151 order by id;"))
print("同前缀编号:", psql("select string_agg(pdf_no, ',' order by pdf_no) from archive_form_pdf where left(pdf_no, length('PDF-2026-1-'))='PDF-2026-1-';"))
print("重复编号:", psql("select coalesce(string_agg(pdf_no, ','), '(none)') from (select pdf_no from archive_form_pdf group by pdf_no having count(*)>1) x;") or "(none)")
print("最近错误日志:", sh(
    "docker logs --since 10m tams-prod-backend-1 2>&1 | "
    "grep -E 'duplicate key|PendingRollbackError|integrity_error|unhandled_error|status.: 500' | tail -30 || true",
    90,
) or "(none)")

c.close()