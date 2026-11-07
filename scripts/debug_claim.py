"""排查「不可申领」：打印文件行状态并复现 claim 的 UPDATE 条件。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import text  # noqa: E402

from app.core.database import get_session_factory, init_engine  # noqa: E402
from app.repositories import archive_file_repository  # noqa: E402
from app.services import conversion_service  # noqa: E402


async def main(file_id: int) -> None:
    init_engine()
    factory = get_session_factory()
    async with factory() as session:
        row = (
            await session.execute(
                text(
                    "select id, file_kind, file_type, conversion_status, deleted_at, "
                    "metadata_json from archive_file where id = :fid"
                ),
                {"fid": file_id},
            )
        ).mappings().first()
        print("row:", dict(row) if row else None)

        record = await archive_file_repository.get_file(session, file_id)
        print("orm record:", record, "status=", getattr(record, "conversion_status", None))
        print("claimable:", conversion_service.CLAIMABLE_STATUSES)

        claimed = await conversion_service.claim_file(session, file_id, worker="debug")
        print("claimed:", claimed)
        await session.rollback()


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1])))
