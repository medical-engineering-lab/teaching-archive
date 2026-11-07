"""采样期间发布一条 archives 事件（供并发验证「实时刷新不闪遮罩」）。"""
from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

body = json.dumps({"topic": "archives", "action": "probe-mask", "college_id": 1, "department_id": 3})
c = connect()
_, out = run(c, "docker exec tams-prod-redis-1 redis-cli PUBLISH tams:events '" + body + "'", timeout=60)
print("published receivers:", out.strip())
c.close()
