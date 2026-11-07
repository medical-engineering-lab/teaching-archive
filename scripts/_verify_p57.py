"""Phase 57 线上复核：三端统计口径包含关系 + 教研室维护范围锁本室。"""
from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

BASE = "http://127.0.0.1/api/v1"
c = connect()


def login(username: str) -> str:
    cmd = (
        "curl -s -X POST " + BASE + "/auth/login -H 'Origin: http://112.124.62.53' "
        "-H 'Content-Type: application/json' --data '{\"username\":\"" + username +
        "\",\"password\":\"1234567890\"}'"
    )
    _, out = run(c, cmd, timeout=60)
    return json.loads(out)["data"]["access_token"]


def get(path: str, token: str):
    _, out = run(c, "curl -s '" + BASE + path + "' -H 'Authorization: Bearer " + token + "'", timeout=90)
    return json.loads(out)


for user in ["GM", "院系管理员", "教研管理员"]:
    token = login(user)
    ov = get("/statistics/overview?year=2026", token)["data"]
    print(f"\n=== {user} ===")
    print("overview:", {k: ov[k] for k in ["year", "total_archives", "year_archives", "required_count", "completed_count", "reviewing_count", "rejected_count", "pending_count", "overdue_count", "completion_rate"]})
    col = get("/statistics/colleges?year=2026", token)["data"]["rows"]
    print("colleges:", [(r["name"], r["archive_count"], r["required_count"], r["completed_count"]) for r in col])
    dep = get("/statistics/departments?year=2026", token)["data"]["rows"]
    print("departments:", [(r["name"], r["archive_count"], r["required_count"], r["completed_count"]) for r in dep])
    mo = get("/statistics/maintenance/overview", token)["data"]
    print("maint.college_id:", mo["college_id"], "items:", mo["items"], "sources:", mo["sources"], "depts:", len(mo["departments"]))
    tr = get("/statistics/maintenance/teachers?year=2026&page_size=5", token)["data"]
    print("teachers.total:", tr["total"], "first:", [(r["user_name"], r["department_name"], r["items_total"], r["archived"]) for r in tr["items"][:5]])

c.close()
print("\nPHASE57_VERIFY_DONE")
