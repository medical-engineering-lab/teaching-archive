"""线上验收：SSE 端到端（含「别人学院的事件不能收到」的越权检查）。"""
from __future__ import annotations
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

BASE = "http://127.0.0.1/api/v1"
c = connect()

# 1) 以「教研管理员」（college=1, dept=3, DEPARTMENT 范围）登录并取票
_, out = run(c, "curl -s -X POST " + BASE + "/auth/login -H 'Origin: http://112.124.62.53' "
             "-H 'Content-Type: application/json' --data '{\"username\":\"教研管理员\",\"password\":\"1234567890\"}'", timeout=60)
token = json.loads(out)["data"]["access_token"]
_, out = run(c, "curl -s '" + BASE + "/events/ticket' -H 'Authorization: Bearer " + token + "'", timeout=60)
ticket = json.loads(out)["data"]["ticket"]
print("ticket ok:", bool(ticket))

# 2) 后台挂上 SSE 长连接
run(c, "rm -f /tmp/sse.log; nohup curl -sN -m 9 'http://127.0.0.1/api/v1/events/stream?ticket=" + ticket + "' > /tmp/sse.log 2>&1 & echo STARTED", timeout=30)
time.sleep(1.5)

# 3) 造两条事件：本室应收到 / 别的学院不应收到
own = json.dumps({"topic": "task-center", "action": "probe-own", "department_id": 3, "college_id": 1})
other = json.dumps({"topic": "task-center", "action": "probe-other", "college_id": 999})
for body in (own, other):
    run(c, "docker exec tams-prod-redis-1 redis-cli PUBLISH tams:events '" + body + "'", timeout=60)
    time.sleep(0.3)

time.sleep(3)
_, log = run(c, "cat /tmp/sse.log", timeout=60)
print("---- SSE 收到的内容 ----")
print(log)
print("---- 判定 ----")
print("ready 帧:", "__ready__" in log)
print("本室事件收到:", "probe-own" in log)
print("别院事件收到:", "probe-other" in log, "(应为 False)")
c.close()
