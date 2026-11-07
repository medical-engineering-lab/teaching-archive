#!/usr/bin/env bash
# 演示数据自检：登录演示教师 → 查我的任务 / 栏目树 / 档案
set -uo pipefail
BASE=http://127.0.0.1:8000/api/v1

login() {
  curl -s -X POST "$BASE/auth/login" -H 'Content-Type: application/json' \
    -d "{\"username\":\"$1\",\"password\":\"1234567890\"}" \
    | python3 -c 'import sys,json;print(json.load(sys.stdin)["data"]["access_token"])'
}

TOK=$(login demo-teacher-01)

echo "--- /archive-tasks/my ---"
curl -s "$BASE/archive-tasks/my" -H "Authorization: Bearer $TOK" \
  | python3 -c '
import sys,json
d=json.load(sys.stdin)["data"]
print("keys:",list(d.keys()))
for k,v in d.items():
    if isinstance(v,list):
        print(k,"->",len(v),"条；示例：",json.dumps(v[0],ensure_ascii=False)[:220] if v else "空")
    else:
        print(k,"->",v)
'

echo
echo "--- /categories/tree ---"
curl -s "$BASE/categories/tree" -H "Authorization: Bearer $TOK" \
  | python3 -c '
import sys,json
raw=json.load(sys.stdin)["data"]
nodes = raw if isinstance(raw,list) else (raw.get("items") or raw.get("tree") or [])
def walk(items,depth=0,acc=None):
    acc = acc if acc is not None else []
    for n in items:
        acc.append("  "*depth + str(n.get("code")) + " " + str(n.get("name")))
        walk(n.get("children") or [],depth+1,acc)
    return acc
lines=walk(nodes)
print("顶层节点:",len(nodes),"| 全树节点:",len(lines))
print("\n".join(lines[:8]))
'

echo
echo "--- /archives (本人可见) ---"
curl -s "$BASE/archives?page=1&page_size=3" -H "Authorization: Bearer $TOK" \
  | python3 -c '
import sys,json
d=json.load(sys.stdin)["data"]
print("total:",d.get("total"))
for it in d.get("items",[])[:3]:
    print(" -",it["archive_no"],it["name"],it["status"])
'
