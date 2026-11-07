import json
import urllib.request

data = json.load(urllib.request.urlopen("http://127.0.0.1:8000/openapi.json"))
rows = []
for path, ops in data["paths"].items():
    for method, op in ops.items():
        if method in ("get", "post", "put", "patch", "delete"):
            rows.append((path, method.upper(), op.get("summary", "")))
rows.sort()
for p, m, s in rows:
    print(f"{m:6} {p:62} {s}")
print(f"\n总计 {len(rows)} 个接口")
