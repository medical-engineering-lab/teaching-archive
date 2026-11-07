import json
import urllib.request
import urllib.error

BASE = "http://127.0.0.1:8000/api/v1"


def call(method, path, token=None, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode() or "{}")


st, body = call("POST", "/auth/login", payload={"username": "GM", "password": "1234567890"})
token = body["data"]["access_token"]
print("login", st)

for path in ["/colleges?page=1&page_size=100", "/rooms?page=1&page_size=100"]:
    st, body = call("GET", path, token)
    print(path, st, json.dumps(body.get("data", {}).get("items", [])[:2], ensure_ascii=False))
    print("   total", body.get("data", {}).get("total"))

st, body = call("GET", "/users?page=1&page_size=2", token)
print("users", st, json.dumps(body.get("data", {}).get("items", [])[:1], ensure_ascii=False)[:600])

st, body = call("GET", "/roles?page=1&page_size=50", token)
print("roles", st, [(r["id"], r["code"]) for r in body.get("data", {}).get("items", [])])
