"""确认服务器补种的缺失权限码。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
code, text = run(c, "docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc \"select code from sys_permission order by code\"")
db_codes = {line.strip() for line in text.strip().splitlines() if line.strip()}
c.close()

sys.path.insert(0, str(Path(r"D:\work\jaioxuedangan\backend")))
from app.core.bootstrap_data import ALL_PERMISSION_CODES  # noqa: E402

missing = sorted(set(ALL_PERMISSION_CODES) - db_codes)
extra = sorted(db_codes - set(ALL_PERMISSION_CODES))
print("DB 权限码:", len(db_codes), "| 代码全集:", len(ALL_PERMISSION_CODES))
print("曾缺失(已补):", missing or "无")
print("多余:", extra or "无")
