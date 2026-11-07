"""复核：缺失清单（维护项口径）+ 文件类型分布（笛卡尔积修复）+ 工作台。"""
from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

BASE = "http://127.0.0.1/api/v1"
c = connect()


def login(u):
    _, out = run(c, "curl -s -X POST " + BASE + "/auth/login -H 'Origin: http://112.124.62.53' "
                 "-H 'Content-Type: application/json' --data '{\"username\":\"" + u + "\",\"password\":\"1234567890\"}'", timeout=60)
    return json.loads(out)["data"]["access_token"]


def get(p, t):
    _, out = run(c, "curl -s '" + BASE + p + "' -H 'Authorization: Bearer " + t + "'", timeout=90)
    return json.loads(out)


gm = login("GM")
ov = get("/statistics/overview?year=2026", gm)["data"]
ft = get("/statistics/file-types?year=2026", gm)["data"]
mi = get("/statistics/missing?year=2026", gm)["data"]
print("GM overview:", {k: ov[k] for k in ["total_archives", "required_count", "completed_count", "pending_count", "reviewing_count", "completion_rate"]})
print("GM file-types:", ft["total"], ft["slices"])
print("GM missing:", mi["total"])

# 交叉核对：file-types 总数应等于「有当前有效版本的档案数」，不再放大
SQL = ("select count(*) from archive a join archive_version v on v.id=a.current_version_id "
       "join archive_file f on f.id=v.file_id where a.deleted_at is null and a.status<>'void' "
       "and v.deleted_at is null and f.deleted_at is null and a.year=2026;")
_, out = run(c, "docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc \"" + SQL + "\"", timeout=90)
print("DB expect(valid-version archives, 2026):", out.strip())

t1 = login("1")
wb = get("/dashboard/workbench", t1)["data"]
print("teacher workbench ok: my_items =", [(i["title"], i["status"]) for i in wb["my_items"]], "| due_soon", wb["due_soon_count"])
c.close()
print("RECHECK_DONE")
