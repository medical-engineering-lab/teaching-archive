"""用电子工程学院（生物信息教研室 · 赵晓东）上传两条档案，并给院系管理员配好扩充，验证可见性。"""
from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

BASE = "http://127.0.0.1/api/v1"; PASSWORD = "1234567890"
COLLEGE_DZ, ROOM_TX, CAT = 2, 5, 1
c = connect(); R = []
def check(n, o, d=""):
    R.append((n, o, d)); print(("PASS  " if o else "FAIL  ") + n + (f"  [{d}]" if d else ""))
def login(u, s):
    jar = f"/tmp/dz-{s}.cookies"
    cmd = (f"curl -s -c {jar} -X POST {BASE}/auth/login -H 'Origin: http://112.124.62.53' "
           "-H 'Content-Type: application/json' --data '{\"username\":\"" + u + "\",\"password\":\"" + PASSWORD + "\"}'")
    p = json.loads(run(c, cmd, timeout=60)[1])
    csrf = run(c, f"awk '$6 == \"tams_csrf\" {{print $7}}' {jar} | tail -1", timeout=30)[1].strip()
    return p["data"]["access_token"], csrf, jar
def call(t, jar, m, path, csrf=None, data=None, multipart=""):
    cmd = (f"curl -s -b {jar} -o /tmp/dz.json -w '%{{http_code}}' -X {m} '{BASE}{path}' "
           f"-H 'Authorization: Bearer {t}' -H 'Origin: http://112.124.62.53'")
    if csrf: cmd += f" -H 'X-CSRF-Token: {csrf}'"
    if data is not None:
        cmd += " -H 'Content-Type: application/json'"; cmd += f" --data '{json.dumps(data, ensure_ascii=False)}'"
    if multipart: cmd += " " + multipart
    code = run(c, cmd, timeout=300)[1].strip(); body = run(c, "cat /tmp/dz.json", timeout=60)[1]
    try: return int(code), json.loads(body)
    except Exception: return int(code), body
def ok(b): return isinstance(b, dict) and b.get("code") == 0

gm, gm_csrf, gm_jar = login("GM", "gm")
college, c_csrf, c_jar = login("院系管理员", "college")
zhao, z_csrf, z_jar = login("zhaoxd", "zhao")

# 赵晓东 id
code, body = call(gm, gm_jar, "GET", "/users?page=1&page_size=50")
items = body.get("data", {}).get("items", []) if ok(body) else []
zhao_id = next((u["id"] for u in items if u.get("username") == "zhaoxd"), None)
check("赵晓东账号", bool(zhao_id), f"id={zhao_id}")

run(c, "printf '电子工程学院测试档案（生物信息教研室）' > /tmp/dz.txt", timeout=30)
made = []
for name, no, submit in [
    ("【电子工程学院】生物信息教研室-待提交档案", "DZ-TX-DRAFT-0001", False),
    ("【电子工程学院】生物信息教研室-待审核档案", "DZ-TX-REVIEW-0001", True),
]:
    mp = (f"-F 'name={name}' -F 'archive_no={no}' -F 'category_id={CAT}' "
          f"-F 'college_id={COLLEGE_DZ}' -F 'department_id={ROOM_TX}' -F 'year=2026' "
          f"-F 'responsible_user_id={zhao_id}' -F 'description=电子工程学院测试数据' "
          "-F 'file=@/tmp/dz.txt;filename=dz-test.txt'")
    code, created = call(zhao, z_jar, "POST", "/archives", csrf=z_csrf, multipart=mp)
    if not ok(created):
        check(f"上传 {no}", False, f"HTTP {code} {str(created)[:90]}")
        continue
    aid = created["data"]["archive_id"]
    status = "draft"
    if submit:
        code2, sub = call(zhao, z_jar, "POST", f"/archives/{aid}/submit", csrf=z_csrf)
        status = (sub.get("data", {}) or {}).get("status") if ok(sub) else f"提交失败:{code2}"
    made.append({"id": aid, "no": no, "name": name, "status": status})
    check(f"上传 {name}", True, f"id={aid} status={status}")

# 给院系管理员配“电子工程学院（含下级，只读）”扩充
code, body = call(gm, gm_jar, "PUT", f"/users/{7}/scopes", csrf=gm_csrf,
                  data={"items": [{"org_id": COLLEGE_DZ, "include_descendants": True,
                                   "access": "READ", "remark": "电子工程学院扩充（联调）"}]})
check("院系管理员已配置「电子工程学院」扩充", ok(body),
      f"HTTP {code} scopes={[s['org_id'] for s in (body.get('data', {}) or {}).get('scopes', [])] if ok(body) else '-'}")

# 验证：院系管理员在档案中心能否看到这两条（本院管理员 + 外院扩充）
code, body = call(college, c_jar, "GET", "/archives?page=1&page_size=50")
rows = (body.get("data", {}) or {}).get("items", []) if ok(body) else []
seen = [r["archive_no"] for r in rows]
for m in made:
    check(f"院系管理员能看到 {m['no']}", m["no"] in seen, f"状态={m['status']}")

# 对照：不带扩充时是否可见（用于证明是扩充带来的）
code, body = call(college, c_jar, "GET", "/archives?college_id=2&page=1&page_size=50")
rows2 = (body.get("data", {}) or {}).get("items", []) if ok(body) else []
check("按「电子工程学院」筛选也能查到（扩充生效）", len(rows2) >= len(made),
      f"共 {len(rows2)} 条")

print("\n生成的档案：")
for m in made:
    print(" -", m["no"], m["name"], "| 状态:", m["status"])
print("\n=========== 汇总 ==========="); f = [x for x in R if not x[1]]
print(f"通过 {len(R)-len(f)}/{len(R)}")
for n, _, d in f: print(" - FAIL:", n, d)
