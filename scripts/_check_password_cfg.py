"""Verify runtime password min length reads system config."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
local = Path(__file__).with_name("_check_password_cfg_runtime.py")
local.write_text(
    "import asyncio\n"
    "from app.core.database import get_session_factory\n"
    "from app.services import system_config_service\n\n"
    "async def main():\n"
    "    factory = get_session_factory()\n"
    "    async with factory() as session:\n"
    "        print(await system_config_service.password_min_length(session))\n\n"
    "asyncio.run(main())\n",
    encoding="utf-8",
)
sftp = c.open_sftp()
sftp.put(str(local), "/root/check_runtime_pwd.py")
sftp.close()
code, text = run(
    c,
    "docker cp /root/check_runtime_pwd.py tams-prod-backend-1:/app/check_runtime_pwd.py && "
    "docker exec -e PYTHONPATH=/app tams-prod-backend-1 python /app/check_runtime_pwd.py",
    timeout=60,
)
print("runtime password_min_length:", code, text.strip())
c.close()
if text.strip() != "6":
    raise SystemExit(1)
