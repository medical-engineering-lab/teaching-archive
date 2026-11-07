"""部署执行步骤 10：22.0 烟雾测试 + 模板抽取落库。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
steps = [
    ("docx 拷入容器", "docker cp '/root/tams-prod/backend/教学档案纵表格式(85).docx' tams-prod-backend-1:/tmp/form85.docx && echo COPIED"),
    ("soffice 可用性", "docker exec tams-prod-backend-1 soffice --version 2>&1 | head -1"),
    ("烟雾测试（22.0 验收门）", "docker exec -e PYTHONPATH=/app tams-prod-backend-1 python scripts/smoke_test_pdf.py 2>&1 | tail -15"),
    ("模板抽取 dry-run", "docker exec -e PYTHONPATH=/app tams-prod-backend-1 python scripts/build_form_templates.py --source /tmp/form85.docx 2>&1 | head -4"),
    ("模板写入 + 注册", "docker exec -e PYTHONPATH=/app tams-prod-backend-1 python scripts/build_form_templates.py --write --register --source /tmp/form85.docx 2>&1 | tail -4"),
    ("模板注册数", "docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc \"select count(*) from archive_form_version where template_path is not null\""),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=600)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()
