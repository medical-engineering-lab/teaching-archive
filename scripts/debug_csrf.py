import json
import urllib.request

req = urllib.request.Request(
    "http://127.0.0.1:8000/api/v1/auth/login",
    data=json.dumps({"username": "GM", "password": "1234567890"}).encode(),
    method="POST",
)
req.add_header("Content-Type", "application/json")
with urllib.request.urlopen(req) as resp:
    print("status", resp.status)
    for k, v in resp.headers.items():
        print(f"{k}: {v}")
    body = json.loads(resp.read().decode())
    print("data keys", list((body.get("data") or {}).keys()))
