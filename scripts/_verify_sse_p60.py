"""Phase 60 线上验收：SSE 新语义 + 越权边界（教研管理员：college=1 dept=3 user=6）。"""
from __future__ import annotations
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

BASE = "http://127.0.0.1/api/v1"
c = connect()

_, out = run(c, "curl -s -X POST " + BASE + "/auth/login -H 'Origin: http://112.124.62.53' "
             "-H 'Content-Type: application/json' --data '{\"username\":\"教研管理员\",\"password\":\"1234567890\"}'", timeout=60)
tok = json.loads(out)["data"]["access_token"]
_, out = run(c, "curl -s '" + BASE + "/events/ticket' -H 'Authorization: Bearer " + tok + "'", timeout=60)
ticket = json.loads(out)["data"]["ticket"]
print("ticket ok:", bool(ticket))

run(c, "rm -f /tmp/sse60.log; nohup curl -sN -m 14 'http://127.0.0.1/api/v1/events/stream?ticket=" + ticket + "' > /tmp/sse60.log 2>&1 & echo STARTED", timeout=30)
time.sleep(1.5)

cases = [
    ("A-org-hit",                 {"college_id": 1, "department_id": 3}, True),
    ("B-other-org",               {"college_id": 999},                   False),
    ("C-named-only-miss",         {"user_ids": [3]},                     False),
    ("D-named-hit",               {"user_ids": [6]},                     True),
    ("E-named-miss-org-hit",      {"user_ids": [3], "college_id": 1, "department_id": 3}, True),
]
for action, extra, _ in cases:
    body = json.dumps({"topic": "archives", "action": action, **extra})
    run(c, "docker exec tams-prod-redis-1 redis-cli PUBLISH tams:events '" + body + "'", timeout=60)
    time.sleep(0.3)

time.sleep(3)
log = run(c, "cat /tmp/sse60.log", timeout=60)[1]
print("---- 通道内容 ----")
print(log[:900])
print("---- 判定 ----")
print("ready 帧:", "__ready__" in log)
ok_all = True
for action, extra, expect in cases:
    got = action in log
    flag = "OK " if got == expect else "FAIL"
    if got != expect:
        ok_all = False
    print(f"  [{flag}] {action:24s} 期望收到={expect} 实际收到={got}")
print("ALL PASS" if ok_all else "HAS FAILURE")
c.close()
