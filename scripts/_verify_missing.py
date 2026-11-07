"""Phase 57 续：缺失清单迁到 maintenance_item 后的线上复核。"""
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
    mi = get("/statistics/missing?year=2026&limit=200", token)["data"]
    print(f"\n=== {user} ===")
    print("overview pending/required/archived:", ov["pending_count"], ov["required_count"], ov["completed_count"])
    print("missing total:", mi["total"])
    for r in mi["rows"][:8]:
        print("   -", r["title"], "|", r["responsible_name"], "|", r["status"], "|", r["deadline"], "| 逾期", r["overdue_days"], "| 栏目", r["category_name"])

teacher = login("1")
wb = get("/dashboard/workbench", teacher)["data"]
print("\n=== 教师 1 workbench ===")
print("metrics pending/reviewing/archived:", wb["metrics"]["pending_count"], wb["metrics"]["reviewing_count"], wb["metrics"]["completed_count"])
print("due_soon_count:", wb["due_soon_count"])
print("my_items:", [(i["title"], i["status"], i["task_id"]) for i in wb["my_items"]])
c.close()
print("\nMISSING_VERIFY_DONE")
