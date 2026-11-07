"""观察维护项 177 是否由 Beat 在 00:30 自动归档；验完清理探针。

只用短连接轮询，不维持长 SSH；不修改应用代码或业务数据。
"""
from __future__ import annotations

import json
import shlex
import sys
import time
from datetime import datetime, time as dt_time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

BASE = "http://127.0.0.1/api/v1"
ORIGIN = "http://112.124.62.53"
TZ = ZoneInfo("Asia/Shanghai")
ITEM_ID = 177
CD = "/tmp/watch177-da.cookies"
CG = "/tmp/watch177-gm.cookies"
LOGIN_JSON = "/tmp/watch177-login.json"


def remote(cmd: str, timeout: int = 90) -> str:
    last: Exception | None = None
    for _ in range(3):
        client = None
        try:
            client = connect()
            _, out = run(client, cmd, timeout=timeout)
            return out.strip()
        except Exception as exc:  # noqa: BLE001 - 网络抖动重试
            last = exc
            time.sleep(5)
        finally:
            if client is not None:
                client.close()
    raise RuntimeError(f"remote failed after retries: {cmd}\n{last}")


def psql(sql: str) -> str:
    return remote("docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc " + shlex.quote(sql), 90)


def login(username: str, jar: str) -> tuple[str, str]:
    data = json.dumps({"username": username, "password": "1234567890"}, ensure_ascii=False)
    remote(
        "rm -f " + shlex.quote(jar) + " " + shlex.quote(LOGIN_JSON) + "; "
        f"curl -s -c {shlex.quote(jar)} -X POST {shlex.quote(BASE + '/auth/login')} "
        f"-H {shlex.quote('Origin: ' + ORIGIN)} -H 'Content-Type: application/json' "
        f"--data {shlex.quote(data)} > {shlex.quote(LOGIN_JSON)}", 60
    )
    token = remote(
        "python3 -c " + shlex.quote(
            "import json;print(json.load(open('" + LOGIN_JSON + "'))['data']['access_token'])"
        ), 30
    )
    csrf = remote("awk '$6 == \"tams_csrf\" {print $7}' " + shlex.quote(jar) + " | tail -1", 30)
    if not token or not csrf:
        raise RuntimeError(f"login failed: {username}")
    return token, csrf


def state() -> tuple[str, str, str, str]:
    row = psql(
        f"select coalesce(archive_id::text,'NULL')||'|'||coalesce(assignment_id::text,'NULL')||'|'||status||'|'||deadline "
        f"from maintenance_item where id={ITEM_ID};"
    )
    parts = (row.split("|", 3) + ["", "", "", ""])[:4]
    return parts[0], parts[1], parts[2], parts[3]


def cleanup() -> None:
    row = psql(
        f"select coalesce(archive_id::text,'NULL')||'|'||coalesce(assignment_id::text,'NULL')||'|'||status "
        f"from maintenance_item where id={ITEM_ID};"
    )
    if not row:
        print("清理：探针已不存在")
        return
    archive_id, assignment_id, status = (row.split("|", 2) + ["", "", ""])[:3]
    print("清理前:", archive_id, assignment_id, status)
    if archive_id != "NULL":
        gm_token, gm_csrf = login("GM", CG)
        _, http = run(
            connect(),
            f"curl -s -b {shlex.quote(CG)} -X DELETE {shlex.quote(BASE + '/archives/' + archive_id + '/purge')} "
            f"-H {shlex.quote('Origin: ' + ORIGIN)} -H 'Content-Type: application/json' "
            f"-H 'X-CSRF-Token: {gm_csrf}' -H 'Authorization: Bearer {gm_token}' "
            f"--data '{{}}' -o /tmp/watch177-purge.out -w '%{{http_code}}'",
            180,
        )
        print("purge http:", http.strip(), "|", remote("cat /tmp/watch177-purge.out", 30)[:240])
    if assignment_id != "NULL":
        dept_token, dept_csrf = login("教研管理员", CD)
        _, http2 = run(
            connect(),
            f"curl -s -b {shlex.quote(CD)} -X DELETE {shlex.quote(BASE + '/maintenance/self/assignments/' + assignment_id)} "
            f"-H {shlex.quote('Origin: ' + ORIGIN)} -H 'X-CSRF-Token: {dept_csrf}' "
            f"-H 'Authorization: Bearer {dept_token}' -o /tmp/watch177-delete.out -w '%{{http_code}}'",
            120,
        )
        print("delete record http:", http2.strip(), "|", remote("cat /tmp/watch177-delete.out", 30)[:240])
    print("清理后残留 item/assignment:", psql(
        f"select (select count(*) from maintenance_item where id={ITEM_ID})||'/'||"
        f"(select count(*) from maintenance_assignment where id={assignment_id});"
    ))


now = datetime.now(TZ)
target = datetime.combine(now.date(), dt_time(0, 31), tzinfo=TZ)
if now >= target:
    target += timedelta(days=1)
hard_deadline = target + timedelta(minutes=15)
print("watch start:", now.isoformat(), "target:", target.isoformat())
last_state = None
logs_captured = False

while True:
    now = datetime.now(TZ)
    try:
        current = state()
    except Exception as exc:  # noqa: BLE001 - 断线不结束探针
        print("状态查询失败，稍后重试:", now.isoformat(), type(exc).__name__, str(exc)[:200])
        time.sleep(60)
        continue
    if current != last_state:
        print("状态变化:", now.isoformat(), current)
        last_state = current
    archive_id, assignment_id, status, deadline = current
    if logs_captured or now >= target + timedelta(minutes=2):
        since = int(time.mktime((target - timedelta(minutes=3)).timetuple()))
        print("=== beat 自动任务日志 ===")
        print(remote(
            f"docker logs --since {since} tams-prod-beat-1 2>&1 | "
            "grep -E 'auto-archive-due-maintenance|auto_archive_due_maintenance|Sending due task' | tail -60 || true", 90
        ))
        print("=== worker 自动任务日志 ===")
        print(remote(
            f"docker logs --since {since} tams-prod-worker-1 2>&1 | "
            "grep -E 'maintenance_auto_archive|auto_archive_due_maintenance' | tail -80 || true", 90
        ))
        logs_captured = True
    if status == "archived" and archive_id != "NULL":
        print("PASS: 到期待维护项已由 Beat 自动归档")
        break
    if now >= hard_deadline:
        print("FAIL: 自动执行窗口内未归档:", current)
        break
    time.sleep(60)

print("最终状态:", state())
cleanup()
print("watch finished:", datetime.now(TZ).isoformat())