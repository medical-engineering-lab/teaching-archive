"""验证：学院管理员撤掉 role:view 后，仍能分配角色但看不到角色权限矩阵。"""
import json, urllib.request, urllib.error

BASE = "http://127.0.0.1:8000/api/v1"

def login(u):
    r = urllib.request.Request(BASE + "/auth/login",
        data=json.dumps({"username": u, "password": "1234567890"}).encode(), method="POST")
    r.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(r, timeout=30) as resp:
        return json.loads(resp.read().decode())["data"]["access_token"]

def req(m, path, token):
    r = urllib.request.Request(BASE + path, method=m)
    r.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")

print("=== 学院管理员（院系管理员）===")
t = login("院系管理员")
s, _ = req("GET", "/roles", t)
print(f"  GET /roles       -> {s}  {'OK 能分配角色' if s == 200 else 'FAIL'}")
s, _ = req("GET", "/permissions", t)
print(f"  GET /permissions -> {s}  {'OK 看不到权限目录' if s == 403 else 'FAIL 不应看到'}")
s, _ = req("GET", "/roles/1", t)
print(f"  GET /roles/1     -> {s}  {'OK 看不到角色权限矩阵' if s == 403 else 'FAIL 不应看到'}")

print()
print("=== 超级管理员（GM）===")
t = login("GM")
s, _ = req("GET", "/roles", t)
print(f"  GET /roles       -> {s}  {'OK' if s == 200 else 'FAIL'}")
s, _ = req("GET", "/permissions", t)
print(f"  GET /permissions -> {s}  {'OK' if s == 200 else 'FAIL'}")
s, _ = req("GET", "/roles/1", t)
print(f"  GET /roles/1     -> {s}  {'OK' if s == 200 else 'FAIL'}")
