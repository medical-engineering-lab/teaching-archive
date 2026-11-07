"""补跑所有待转换文件（docx/xlsx → PDF），逐个打印结果。

用法（WSL 内，需 DATABASE_URL / STORAGE_ROOT / JWT_SECRET 已导出）：
    /opt/tams/venv/bin/python /mnt/h/档案/scripts/convert_pending.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import select  # noqa: E402

from app.core.database import get_session_factory, init_engine  # noqa: E402
from app.models.archive import ArchiveFile  # noqa: E402
from app.services import conversion_service  # noqa: E402


async def main() -> int:
    init_engine()
    factory = get_session_factory()
    results = []
    async with factory() as session:
        pending = (
            await session.scalars(
                select(ArchiveFile).where(
                    ArchiveFile.conversion_status.in_(["pending", "failed"])
                )
            )
        ).all()
    print(f"待转换：{len(pending)} 个")
    for record in pending:
        result = await conversion_service.run_conversion(
            int(record.id), worker="manual-convert"
        )
        results.append(
            {
                "file_id": result.file_id,
                "status": result.status,
                "attempt": result.attempt,
                "pdf_file_id": result.pdf_file_id,
                "summary": result.summary,
            }
        )
        print(json.dumps(results[-1], ensure_ascii=False))
    print(json.dumps({"done": len(results)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
