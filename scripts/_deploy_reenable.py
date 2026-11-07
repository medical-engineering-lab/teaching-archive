"""恢复 smoke_responsible（用户已改名张三在用）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
code, text = run(
    c,
    "docker exec tams-prod-postgres-1 psql -U tams -d tams -c \"update sys_user set status=1 where username='smoke_responsible'; select id, username, real_name, status from sys_user order by id\"",
)
print(text)
c.close()
