"""#5 效果验收：协作人（教师 user=3，SELF 范围）必须能收到点名给他的 archives 事件。"""
from __future__ import annotations
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

BASE = "http://127.0.0.1/api/v1"
c = connect()
_, out = run(c, "curl -s -X POST " + BASE + "/auth/login -H 'Origin: http://112.124.62.53' "
             "-H 'Content-Type: application/json' --data '{\"username\":\"1\",\"password\":\"1234567890\"}'", timeout=60)
tok = json.loads(out)["data"]["access_token"]
_, out = run(c, "curl -s '" + BASE + "/events/ticket' -H 'Authorization: Bearer " + tok + "'", timeout=60)
ticket = json.loads(out)["data"]["ticket"]
print("teacher(1) ticket ok:", bool(ticket))

run(c, "rm -f /tmp/sse_t.log; nohup curl -sN -m 10 'http://127.0.0.1/api/v1/events/stream?ticket=" + ticket + "' > /tmp/sse_t.log 2>&1 & echo STARTED", timeout=30)
time.sleep(1.5)

cases = [
    # _emit_archives 给项目档案发的就是这种：负责人+协作人 user_ids + 组织
    ("T1-contributor-named", {"user_ids": [3, 19], "college_id": 1, "department_id": 3}, True),
    ("T2-other-user",        {"user_ids": [7]},                                    False),
]
for action, extra, _ in cases:
    body = json.dumps({"topic": "archives", "action": action, **extra})
    run(c, "docker exec tams-prod-redis-1 redis-cli PUBLISH tams:events '" + body + "'", timeout=60)
    time.sleep(0.3)
time.sleep(2.5)
log = run(c, "cat /tmp/sse_t.log", timeout=60)[1]
print("---- 判定（教师 user=3）----")
ok = True
for action, extra, expect in cases:
    got = action in log
    if got != expect:
        ok = False
    print(f"  [{'OK ' if got == expect else 'FAIL'}] {action:22s} 期望={expect} 实际={got}")
print("ALL PASS" if ok else "HAS FAILURE")
c.close()
