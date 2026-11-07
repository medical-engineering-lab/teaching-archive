"""本轮修复的线上验收：①nginx 文件内容允许同源 iframe ②组织树 parent_id ③编辑表格可指定表 ④SSE 仍在 ⑤图片档案预览票据带 file_type=png"""
from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

BASE = "http://127.0.0.1/api/v1"
CK = "/tmp/tams-verify.cookies"
c = connect()

print("=== ① 文件内容响应头（应为 SAMEORIGIN，不能是 DENY）===")
print(run(c, "curl -s -I 'http://127.0.0.1/api/v1/files/125/content?ticket=x' | grep -i -E 'x-frame-options|content-type'", timeout=60)[1])

run(c, f"rm -f {CK}; curl -s -c {CK} -X POST " + BASE + "/auth/login -H 'Origin: http://112.124.62.53' "
    "-H 'Content-Type: application/json' --data '{\"username\":\"教研管理员\",\"password\":\"1234567890\"}' > /tmp/tams-v.json", timeout=60)
_, tok = run(c, "python3 -c \"import json;print(json.load(open('/tmp/tams-v.json'))['data']['access_token'])\"", timeout=30)
token = tok.strip()
_, csrf = run(c, f"awk '$6 == \"tams_csrf\" {{print $7}}' {CK} | tail -1", timeout=30)
csrf = csrf.strip()


def get(path: str):
    _, out = run(c, "curl -s -o /tmp/v.out -w '%{http_code}' '" + BASE + path + "' -H 'Authorization: Bearer " + token + "'", timeout=90)
    body = run(c, "cat /tmp/v.out", timeout=30)[1]
    return out.strip(), body


def post(path: str):
    _, out = run(c, "curl -s -b " + CK + " -X POST '" + BASE + path + "' -H 'Origin: http://112.124.62.53' "
                 "-H 'Content-Type: application/json' -H 'X-CSRF-Token: " + csrf + "' "
                 "-H 'Authorization: Bearer " + token + "' --data '{}' -o /tmp/p.out -w '%{http_code}'", timeout=90)
    body = run(c, "cat /tmp/p.out", timeout=30)[1]
    return out.strip(), body


print("=== ② 组织树子节点 parent_id ===")
code, body = get("/departments/tree")
data = json.loads(body).get("data") or []
flat = [(r.get("name"), r.get("parent_id")) for col in data for r in (col.get("children") or [])]
print("http", code, "| rooms:", flat[:5])

print("=== ③ 编辑表格：同一档案指定不同表实例 ===")
for q in ("?form_instance_id=143", "?form_instance_id=142", "", "?form_instance_id=999999"):
    code, body = get(f"/archives/201/form-instance{q}")
    inst = (json.loads(body).get("data") or {}) if body.startswith("{") else {}
    print(f"  /form-instance{q} -> http={code} instance_id={inst.get('id')}")

print("=== ⑤ 图片档案预览票据 file_type ===")
code, body = get("/archives?keyword=M-C-JX-R-JX-RJ-S1-202600-12314.I&page=1&page_size=3")
items = (json.loads(body).get("data") or {}).get("items") or []
if items:
    aid = items[0]["id"]
    code, body = post(f"/archives/{aid}/preview-ticket")
    d = json.loads(body).get("data") or {}
    print("  archive", aid, "-> file_type =", d.get("file_type"), "| pending =", d.get("pending"), "| http", code)
else:
    print("  未找到该档案")

print("=== ④ SSE 仍在（401=接口在需鉴权）===")
print(run(c, "curl -s -o /dev/null -w 'events_ticket=%{http_code}\\n' http://127.0.0.1/api/v1/events/ticket", timeout=60)[1])
c.close()
