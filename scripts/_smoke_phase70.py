"""Phase 70 smoke：教师端菜单精简 + 顶栏角色标签 + 协作档案可见性。

顶栏角色标签是纯前端渲染，这里核对产物；后端只验可见性口径。
"""
from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(r"D:\work\jaioxuedangan")))
from scripts._deploy_probe import connect, run

c = connect()

def login(username, password="1234567890"):
    cmd = ("curl -s -c /tmp/tams-p70.cookies -X POST http://127.0.0.1/api/v1/auth/login "
           "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
           "--data '{\"username\":\"" + username + "\",\"password\":\"" + password + "\"}'")
    _, text = run(c, cmd, timeout=60)
    return json.loads(text)["data"]["access_token"]

def api(token, path):
    code, text = run(c, "curl -s -o /tmp/tams-p70.json -w '%{http_code}' 'http://127.0.0.1/api/v1"
                        + path + "' -H 'Authorization: Bearer " + token + "'", timeout=120)
    _, body = run(c, "cat /tmp/tams-p70.json", timeout=60)
    try:
        return text.strip(), json.loads(body)
    except Exception:
        return text.strip(), body[:200]

fails = []

# 0) 前端产物：主包仍含角色标签映射（超管/学院/教研/教师），且不含 basic-info 路由
_, idx = run(c, "curl -s http://127.0.0.1/ | grep -oE 'index-[A-Za-z0-9_-]+\\.js' | head -1", timeout=60)
idx = idx.strip()
print("[frontend] bundle =", idx)
_, cnt = run(c, f"curl -s http://127.0.0.1/assets/{idx} | grep -c '超管' || true", timeout=60)
print("[frontend] 角色标签映射命中 =", cnt.strip())
if cnt.strip() == "0":
    fails.append("主包未含角色标签映射")
_, bi = run(c, f"curl -s http://127.0.0.1/assets/{idx} | grep -c 'basic-info' || true", timeout=60)
print("[frontend] basic-info 命中 =", bi.strip())
if bi.strip() != "0":
    fails.append("主包仍含 basic-info 路由")

# 1) 教师权限面未放宽
t = login("1")
st, me = api(t, "/auth/me")
d = me.get("data") or {}
uid = d.get("id")
perms = set(d.get("permissions") or [])
print(f"[teacher] id={uid} perms={len(perms)} user:view={'user:view' in perms} scope={d.get('data_scope')}")
if "user:view" in perms:
    fails.append("教师不应有 user:view")

st, _ = api(t, f"/users/{uid}/effective-permissions")
print(f"[teacher] effective-permissions（应需 user:view）HTTP {st}")
if st != "403":
    fails.append(f"无消费方时不应放宽 effective-permissions，实得 {st}")

st, _ = api(t, "/users?page=1&page_size=5")
print(f"[teacher] /users list HTTP {st}")
if st != "403":
    fails.append(f"教师 /users 列表应 403，实得 {st}")

# 2) 协作档案：本人是成员但既非负责人也非上传人
_, aid = run(c, "docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc "
               f"\"SELECT a.id FROM archive a JOIN archive_member m ON m.archive_id=a.id "
               f"WHERE m.user_id={uid} AND a.archive_type='PROJECT' "
               f"AND a.responsible_user_id<>{uid} AND a.uploader_id<>{uid} AND a.deleted_at IS NULL "
               f"ORDER BY a.id DESC LIMIT 1\"", timeout=60)
aid = aid.strip().splitlines()[0] if aid.strip() else ""
print(f"[teacher] collaborated project archive id = {aid or '(none)'}")
if aid:
    st, _ = api(t, f"/archives/{aid}")
    print(f"[teacher] 协作档案详情 HTTP {st}")
    if st != "200":
        fails.append(f"协作档案详情应 200，实得 {st}")
    st, _ = api(t, f"/archives/{aid}/download")
    print(f"[teacher] 协作档案下载 HTTP {st}")
    if st != "200":
        fails.append(f"协作档案下载应 200，实得 {st}")

st, body = api(t, "/archives?page=1&page_size=100")
items = (body.get("data") or {}).get("items") or []
proj = [r for r in items if r.get("archive_type") == "PROJECT"]
print(f"[teacher] 档案列表 HTTP {st} total={len(items)} project={len(proj)}")
if st != "200":
    fails.append(f"档案列表应 200，实得 {st}")

print()
if fails:
    print("FAILURES:")
    for f in fails:
        print(" -", f)
    raise SystemExit(1)
print("PHASE70_SMOKE_OK")
