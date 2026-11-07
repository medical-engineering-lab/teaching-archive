"""Check runtime config helpers inside backend container."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

runtime = Path(__file__).with_name("_check_runtime_configs_runtime.py")
runtime.write_text(
    "import asyncio\n"
    "from app.core.database import get_session_factory\n"
    "from app.repositories import system_config_repository\n"
    "from app.services import system_config_service\n\n"
    "async def main():\n"
    "    factory = get_session_factory()\n"
    "    async with factory() as session:\n"
    "        print('password_min_length', await system_config_service.password_min_length(session))\n"
    "        print('login_policy', await system_config_service.login_policy(session))\n"
    "        print('page_size_policy', await system_config_service.page_size_policy(session))\n"
    "        print('business_today', await system_config_service.business_today(session))\n"
    "        print('image_to_pdf', await system_config_repository.get_effective(session, 'conversion.image_to_pdf_enabled'))\n"
    "        print('max_filename_length', await system_config_repository.get_effective(session, 'upload.max_filename_length'))\n\n"
    "asyncio.run(main())\n",
    encoding="utf-8",
)

c = connect()
sftp = c.open_sftp()
sftp.put(str(runtime), "/root/check_runtime_configs.py")
sftp.close()
code, text = run(
    c,
    "docker cp /root/check_runtime_configs.py tams-prod-backend-1:/app/check_runtime_configs.py && "
    "docker exec -e PYTHONPATH=/app tams-prod-backend-1 python /app/check_runtime_configs.py",
    timeout=60,
)
print(text)
c.close()
required = ["password_min_length 6", "login_policy (5, 900)", "page_size_policy (20, 100)"]
if code != 0 or any(item not in text for item in required):
    raise SystemExit(1)
