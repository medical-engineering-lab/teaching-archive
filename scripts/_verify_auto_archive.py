"""到期自动归档 端到端验证（真实 API 造数 → 真实 celery 任务 → 校验 → 清理）。"""
from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

BASE = "http://127.0.0.1/api/v1"
CD, CG = "/tmp/p60-da.cookies", "/tmp/p60-gm.cookies"
c = connect()


def psql(sql: str) -> str:
    return run(c, "docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc \"" + sql + "\"", timeout=90)[1].strip()


def login(user: str, jar: str) -> str:
    run(c, f"rm -f {jar}; curl -s -c {jar} -X POST " + BASE + "/auth/login -H 'Origin: http://112.124.62.53' "
        "-H 'Content-Type: application/json' --data '{\"username\":\"" + user + "\",\"password\":\"1234567890\"}' > /tmp/da-login.json", timeout=60)
    tok = run(c, "python3 -c \"import json;print(json.load(open('/tmp/da-login.json'))['data']['access_token'])\"", timeout=30)[1].strip()
    csrf = run(c, f"awk '$6 == \"tams_csrf\" {{print $7}}' {jar} | tail -1", timeout=30)[1].strip()
    return tok + "|" + csrf


dept_tok, dept_csrf = login("教研管理员", CD).split("|")
gm_tok, gm_csrf = login("GM", CG).split("|")

print("=== 1. 造数：仅附件 + 截止 2026-10-04（昨天）===")
body = json.dumps({"year": 2026, "term": 0, "form_ids": [], "deadline": "2026-10-04",
                   "required": True, "remark": "AUTO-ARCHIVE-PROBE"}, ensure_ascii=False)
_, out = run(c, "curl -s -b " + CD + " -X POST '" + BASE + "/maintenance/self/assignments' "
             "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
             "-H 'X-CSRF-Token: " + dept_csrf + "' -H 'Authorization: Bearer " + dept_tok + "' "
             "--data '" + body + "'", timeout=120)
created = json.loads(out)
item_ids = (created.get("data") or {}).get("items") or []
print("created:", json.dumps(created, ensure_ascii=False)[:200])
item_id = item_ids[0] if item_ids else None
row = psql(f"select id||'|'||coalesce(archive_id::text,'NULL')||'|'||status||'|'||deadline||'|'||coalesce(assignment_id::text,'-') from maintenance_item where id={item_id};")
print("item 行 (id|archive_id|status|deadline|assignment_id):", row)
assignment_id = row.split("|")[-1] if row else "?"

print("=== 2. 跑真实 celery 任务（与 beat 00:30 调的是同一个）===")
print(run(c, "docker exec -e PYTHONPATH=/app tams-prod-worker-1 python -c \"from app.workers.tasks import auto_archive_due_maintenance as t; print(t())\"", timeout=300)[1].strip())

print("=== 3. 校验 ===")
after = psql(f"select id||'|'||coalesce(archive_id::text,'NULL')||'|'||status from maintenance_item where id={item_id};")
print("item 行 (id|archive_id|status):", after)
aid = after.split("|")[1] if after else "NULL"
print("archive 行 (id|status|type|archived_at|deleted):", psql(
    f"select id||'|'||status||'|'||archive_type||'|'||coalesce(archived_at::text,'NULL')||'|'||case when deleted_at is null then 'alive' else 'deleted' end from archive where id={aid};") if aid != "NULL" else "(item 未建档案)")
print("仍到期未终态的数量（应不含本项）:", psql(
    f"select count(*) from maintenance_item where id={item_id} and status in ('pending','draft','submitted','reviewing','rejected','ready');"))

print("=== 4. 清理（GM 永久删除档案 → 本人删除记录）===")
if aid != "NULL":
    _, http = run(c, "curl -s -b " + CG + " -X POST '" + BASE + f"/archives/{aid}/purge' "
                 "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
                 "-H 'X-CSRF-Token: " + gm_csrf + "' -H 'Authorization: Bearer " + gm_tok + "' --data '{}' -o /tmp/purge.out -w '%{http_code}'", timeout=180)
    print("purge http:", http.strip(), "|", run(c, "cat /tmp/purge.out", timeout=30)[1][:160])
_, http2 = run(c, "curl -s -b " + CD + " -X DELETE '" + BASE + f"/maintenance/self/assignments/{assignment_id}' "
              "-H 'Origin: http://112.124.62.53' -H 'X-CSRF-Token: " + dept_csrf + "' -H 'Authorization: Bearer " + dept_tok + "' -o /tmp/del.out -w '%{http_code}'", timeout=120)
print("delete record http:", http2.strip(), "|", run(c, "cat /tmp/del.out", timeout=30)[1][:160])
print("清理后残留 item:", psql(f"select count(*) from maintenance_item where id={item_id};"),
      "| assignment:", psql(f"select count(*) from maintenance_assignment where id={assignment_id};"),
      "| archive:", psql(f"select count(*) from archive where id={aid};") if aid != "NULL" else "-")
c.close()
