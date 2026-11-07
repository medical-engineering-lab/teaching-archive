"""验证多表任务项「只归档非空实例」，并确认档案 12 的原件预览已可用。"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()

probe = '''"""在容器内检查：多实例任务项的非空筛选。"""
from __future__ import annotations

from sqlalchemy import text

from app.core.async_utils import run_sync
from app.core.database import get_session_factory
from app.services import form_pdf_service


async def main() -> None:
    factory = get_session_factory()
    async with factory() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT task_item_id, count(*) AS n FROM archive_form_instance "
                    "GROUP BY task_item_id HAVING count(*) > 1 ORDER BY n DESC LIMIT 5"
                )
            )
        ).all()
        print("multi-instance items:", rows)
        for item_id, total in rows:
            all_rows = await form_pdf_service.instances_for_item(
                session, task_item_id=item_id, only_filled=False
            )
            filled = await form_pdf_service.instances_for_item(
                session, task_item_id=item_id, only_filled=True
            )
            print(
                f"item {item_id}: total={total} all={len(all_rows)} "
                f"filled={len(filled)} filled_ids={[i.id for i in filled]}"
            )


run_sync(main())
'''
probe_path = Path(os.environ['TEMP']) / 'probe_instances.py'
probe_path.write_text(probe, encoding='utf-8')
sftp = c.open_sftp()
sftp.put(str(probe_path), '/root/probe_instances.py')
sftp.close()
code, text = run(c, "docker cp /root/probe_instances.py tams-prod-backend-1:/tmp/probe_instances.py", timeout=120)
code, text = run(c, "docker exec -w /app -e PYTHONPATH=/app tams-prod-backend-1 python /tmp/probe_instances.py", timeout=300)
print("== non-empty filter ==", code)
print(text[:1800])

# 档案 12（id=28）的原件预览是否已可用
jar = "/tmp/tams-pf.cookies"
BASE = "http://127.0.0.1/api/v1"
cmd = (
    f"curl -s -c {jar} -X POST {BASE}/auth/login -H 'Origin: http://112.124.62.53' "
    "-H 'Content-Type: application/json' --data '{\"username\":\"研究室管理员\",\"password\":\"1234567890\"}'"
)
token = json.loads(run(c, cmd, timeout=60)[1])["data"]["access_token"]
csrf = run(c, f"awk '$6 == \"tams_csrf\" {{print $7}}' {jar} | tail -1", timeout=30)[1].strip()
code, body = run(
    c,
    f"curl -s -b {jar} -o /tmp/tkt.json -w '%{{http_code}}' -X POST '{BASE}/archives/28/review-preview-ticket' "
    f"-H 'Authorization: Bearer {token}' -H 'Origin: http://112.124.62.53' -H 'X-CSRF-Token: {csrf}'",
    timeout=120,
)
print("== archive 12 review-preview-ticket HTTP", code)
print(run(c, "cat /tmp/tkt.json", timeout=60)[1][:400])
