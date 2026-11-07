import json
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8000/api/v1"
CSRF: dict[str, str] = {}


def req(method, path, token=None, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    r.add_header("Content-Type", "application/json")
    if token:
        r.add_header("Authorization", f"Bearer {token}")
        if method != "GET" and token in CSRF:
            r.add_header("X-CSRF-Token", CSRF[token])
            r.add_header("Cookie", f"tams_csrf={CSRF[token]}")
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            body = json.loads(resp.read().decode() or "{}")
            if isinstance(body.get("data"), dict) and body["data"].get("access_token"):
                for c in resp.headers.get_all("Set-Cookie") or []:
                    head = c.split(";")[0]
                    if head.startswith("tams_csrf="):
                        CSRF[body["data"]["access_token"]] = head.split("=", 1)[1]
            return resp.status, body
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode() or "{}")


_, body = req("POST", "/auth/login", payload={"username": "教研管理员", "password": "1234567890"})
token = body["data"]["access_token"]
st, body = req("GET", "/maintenance/assignments?page=1&page_size=50", token)
print("assignments", st)
items = (body.get("data") or {}).get("items") or []
print("count", len(items))
for row in items[:5]:
    print({k: row.get(k) for k in ("id", "user_id", "status", "form_id", "year", "department_id")})

target = [r for r in items if r.get("user_id") in (86, 88, 92, 96)]
print("targets", [(r["id"], r["user_id"], r["status"]) for r in target])
if target:
    aid = target[0]["id"]
    st, body = req("POST", f"/maintenance/assignments/{aid}/cancel", token, {"reason": "自测清理"})
    print("cancel", st, json.dumps(body, ensure_ascii=False)[:300])
