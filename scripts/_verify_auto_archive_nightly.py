"""真机验证：到期维护项由 Celery Beat 在 00:30 自动归档。

流程：
1. 检查线上是否已有到期未终态的维护项；没有则用真实 API 造一条“仅附件”探针（截止昨天）。
2. 等待业务时区次日 00:30，不做人工调用/触发。
3. 核对 beat 派发日志、worker 执行日志、maintenance_item 与 archive 状态。
4. 验完只清理本次探针，保留其他生产数据。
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
CD = "/tmp/auto-archive-da.cookies"
CG = "/tmp/auto-archive-gm.cookies"
LOGIN_JSON = "/tmp/auto-archive-login.json"
REMARK_PREFIX = "AUTO-ARCHIVE-NIGHTLY-PROBE"
REMARK = REMARK_PREFIX + "-" + datetime.now(TZ).strftime("%Y%m%d%H%M%S")

client = connect()
transport = client.get_transport()
if transport is not None:
    transport.set_keepalive(30)


def sh(cmd: str, timeout: int = 120) -> str:
    code, out = run(client, cmd, timeout=timeout)
    if code != 0:
        raise RuntimeError(f"remote command failed ({code}): {cmd}\n{out}")
    return out.strip()


def psql(sql: str) -> str:
    return sh("docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc " + shlex.quote(sql), 90)


def login(username: str, jar: str) -> tuple[str, str]:
    data = json.dumps({"username": username, "password": "1234567890"}, ensure_ascii=False)
    sh(
        "rm -f " + shlex.quote(jar) + " " + shlex.quote(LOGIN_JSON) + "; "
        f"curl -s -c {shlex.quote(jar)} -X POST {shlex.quote(BASE + '/auth/login')} "
        f"-H {shlex.quote('Origin: ' + ORIGIN)} -H 'Content-Type: application/json' "
        f"--data {shlex.quote(data)} > {shlex.quote(LOGIN_JSON)}",
        60,
    )
    token = sh(
        "python3 -c " + shlex.quote(
            "import json;print(json.load(open('" + LOGIN_JSON + "'))['data']['access_token'])"
        ),
        30,
    )
    csrf = sh("awk '$6 == \"tams_csrf\" {print $7}' " + shlex.quote(jar) + " | tail -1", 30)
    if not token or not csrf:
        raise RuntimeError(f"login failed for {username}")
    return token, csrf


def create_probe() -> tuple[int, int]:
    dept_token, dept_csrf = login("教研管理员", CD)
    today = datetime.now(TZ).date()
    yesterday = today - timedelta(days=1)
    payload = {
        "year": today.year,
        "term": 0,
        "form_ids": [],
        "deadline": yesterday.isoformat(),
        "required": True,
        "remark": REMARK,
    }
    body = json.dumps(payload, ensure_ascii=False)
    sh(
        f"curl -s -b {shlex.quote(CD)} -X POST {shlex.quote(BASE + '/maintenance/self/assignments')} "
        f"-H {shlex.quote('Origin: ' + ORIGIN)} -H 'Content-Type: application/json' "
        f"-H 'X-CSRF-Token: {dept_csrf}' -H 'Authorization: Bearer {dept_token}' "
        f"--data {shlex.quote(body)} > /tmp/auto-archive-create.json",
        120,
    )
    raw = sh("cat /tmp/auto-archive-create.json", 30)
    created = json.loads(raw)
    if not created.get("success") and created.get("code") not in (0, None):
        raise RuntimeError("create probe failed: " + raw[:500])
    items = (created.get("data") or {}).get("items") or []
    if not items:
        raise RuntimeError("create probe returned no items: " + raw[:500])
    first_item = items[0]
    item_id = int(first_item["id"]) if isinstance(first_item, dict) else int(first_item)
    row = psql(f"select coalesce(assignment_id::text,'') from maintenance_item where id={item_id};")
    if not row:
        raise RuntimeError("probe item not found after create")
    return item_id, int(row.splitlines()[0])


def item_state(item_id: int) -> tuple[str, str, str, str]:
    row = psql(
        f"select coalesce(archive_id::text,'NULL')||'|'||status||'|'||deadline||'|'||coalesce(remark,'') "
        f"from maintenance_item where id={item_id};"
    )
    parts = (row.split("|", 3) + ["", "", "", ""])[:4]
    return parts[0], parts[1], parts[2], parts[3]


def next_target(now: datetime) -> datetime:
    target = datetime.combine(now.date(), dt_time(0, 31), tzinfo=TZ)
    if now >= target:
        target += timedelta(days=1)
    return target


print("=== 0. 环境与当前到期项 ===")
print("业务时间:", datetime.now(TZ).isoformat())
print("容器:", sh("docker ps --format '{{.Names}}\t{{.Status}}' | grep tams-prod | sort", 30))
print("beat 当前时间:", sh("docker exec tams-prod-beat-1 date '+%F %T %Z'", 30))
print("worker 已注册自动归档任务:", sh(
    "docker exec tams-prod-worker-1 sh -lc \"celery -A app.core.celery_app inspect registered 2>/dev/null | grep auto_archive_due_maintenance || true\"",
    90,
))
print("到期未终态数量:", psql(
    "select count(*) from maintenance_item "
    "where status not in ('archived','cancelled') and deadline < current_date;"
))
print("到期未终态明细:", psql(
    "select id||'|'||status||'|'||deadline||'|'||coalesce(archive_id::text,'NULL') "
    "from maintenance_item where status not in ('archived','cancelled') and deadline < current_date "
    "order by id limit 20;"
) or "(none)")

existing_due = int(psql(
    "select count(*) from maintenance_item "
    "where status not in ('archived','cancelled') and deadline < current_date;"
) or "0")
created_probe = False
item_id: int
assignment_id: int
probe_row = psql(
    "select id||'|'||coalesce(assignment_id::text,'') from maintenance_item "
    "where remark like 'AUTO-ARCHIVE-NIGHTLY-PROBE-%' "
    "and status not in ('archived','cancelled') order by id desc limit 1;"
)
if probe_row:
    item_id, assignment_id = (int(x) for x in probe_row.split("|", 1))
    created_probe = True
    print("复用已创建的探针:", item_id)
    print("probe 初始状态:", item_state(item_id))
elif existing_due:
    row = psql(
        "select id||'|'||coalesce(assignment_id::text,'') from maintenance_item "
        "where status not in ('archived','cancelled') and deadline < current_date order by id limit 1;"
    )
    item_id, assignment_id = (int(x) for x in row.split("|", 1))
    print("使用已有到期项作为观察对象:", item_id)
else:
    print("=== 1. 造探针：仅附件 + 截止昨天 ===")
    item_id, assignment_id = create_probe()
    created_probe = True
    print("probe item_id:", item_id, "assignment_id:", assignment_id)
    print("probe 初始状态:", item_state(item_id))

target = next_target(datetime.now(TZ))
print("等待 Beat 自动执行，目标时间:", target.isoformat(), "wait_seconds:", int((target - datetime.now(TZ)).total_seconds()))

last_state = None
while True:
    now = datetime.now(TZ)
    state = item_state(item_id)
    if state != last_state:
        print("状态变化:", now.isoformat(), state)
        last_state = state
    archive_id, status, _deadline, _remark = state
    if status == "archived" and archive_id != "NULL":
        print("已观察到自动归档完成")
        break
    hard_deadline = target + timedelta(minutes=15)
    if now >= hard_deadline:
        print("FAIL: 超过自动执行窗口仍未归档，最后状态:", state)
        break
    sleep_for = min(60.0, max(1.0, (hard_deadline - now).total_seconds()))
    time.sleep(sleep_for)

print("=== 2. 自动执行证据 ===")
since = int(time.mktime((target - timedelta(minutes=3)).timetuple()))
print("beat 自动任务日志:")
print(sh(
    f"docker logs --since {since} tams-prod-beat-1 2>&1 | "
    "grep -E 'auto-archive-due-maintenance-daily|auto_archive_due_maintenance|Sending due task' | tail -40 || true",
    90,
))
print("worker 自动任务日志:")
print(sh(
    f"docker logs --since {since} tams-prod-worker-1 2>&1 | "
    "grep -E 'auto_archive_due_maintenance|maintenance_auto_archive|auto archive' | tail -80 || true",
    90,
))

archive_id, status, deadline, remark = item_state(item_id)
print("=== 3. 最终数据核对 ===")
print("item (archive_id|status|deadline|remark):", item_state(item_id))
if archive_id != "NULL":
    print("archive (id|status|type|archived_at|deleted):", psql(
        f"select id||'|'||status||'|'||archive_type||'|'||coalesce(archived_at::text,'NULL')||'|'||"
        f"case when deleted_at is null then 'alive' else 'deleted' end from archive where id={archive_id};"
    ))
else:
    print("archive: (未生成)")
print("任务执行次数(最近日志窗口):", sh(
    f"docker logs --since {since} tams-prod-worker-1 2>&1 | grep -c 'auto_archive_due_maintenance' || true", 60
))

if created_probe:
    print("=== 4. 清理本次探针 ===")
    if archive_id != "NULL":
        gm_token, gm_csrf = login("GM", CG)
        _, http = run(client,
            f"curl -s -b {shlex.quote(CG)} -X DELETE {shlex.quote(BASE + '/archives/' + archive_id + '/purge')} "
            f"-H {shlex.quote('Origin: ' + ORIGIN)} -H 'Content-Type: application/json' "
            f"-H 'X-CSRF-Token: {gm_csrf}' -H 'Authorization: Bearer {gm_token}' "
            f"--data '{{}}' -o /tmp/auto-archive-purge.out -w '%{{http_code}}'", 180)
        print("purge http:", http.strip(), "body:", sh("cat /tmp/auto-archive-purge.out", 30)[:200])
    dept_token, dept_csrf = login("教研管理员", CD)
    _, http2 = run(client,
        f"curl -s -b {shlex.quote(CD)} -X DELETE {shlex.quote(BASE + '/maintenance/self/assignments/' + str(assignment_id))} "
        f"-H {shlex.quote('Origin: ' + ORIGIN)} -H 'X-CSRF-Token: {dept_csrf}' "
        f"-H 'Authorization: Bearer {dept_token}' -o /tmp/auto-archive-delete.out -w '%{{http_code}}'", 120)
    print("delete record http:", http2.strip(), "body:", sh("cat /tmp/auto-archive-delete.out", 30)[:200])
    print("清理后 item/assignment/archive:", psql(
        f"select (select count(*) from maintenance_item where id={item_id})||'/'||"
        f"(select count(*) from maintenance_assignment where id={assignment_id})||'/'||"
        f"(select count(*) from archive where id={archive_id});"
    ))
else:
    print("未创建探针，不做清理")

client.close()