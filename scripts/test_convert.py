"""手动触发一次文档转换，打印跳过/失败原因（排障用）。"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core.database import get_session_factory, init_engine  # noqa: E402
from app.services import conversion_service  # noqa: E402


async def main(file_id: int) -> None:
    init_engine()
    result = await conversion_service.run_conversion(file_id, worker="manual-test")
    print(json.dumps(result.__dict__, ensure_ascii=False, default=str, indent=2))
    factory = get_session_factory()
    async with factory() as session:
        config = await conversion_service.load_conversion_config(session)
        print("config:", config)


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1])))
