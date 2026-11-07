"""步骤 17b：抓完整堆栈。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
code, text = run(
    c,
    "docker exec -e PYTHONPATH=/app tams-prod-backend-1 python scripts/smoke_test_pdf.py 2>&1 | grep -E 'smoke_test|File \"/app|sqlalchemy.exc|asyncpg.exceptions|IntegrityError|MissingGreenlet|NotGCC|PASS|FAIL|\\[' | head -30",
    timeout=600,
)
print(text)
c.close()
