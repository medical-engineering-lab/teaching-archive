"""并行补跑待转换文件（docx/xlsx → PDF）。

单个文件走 LibreOffice 大约 40–60 秒，串行补 30 份要半小时；
`conversion_engine` 每次调用都用独立的 `UserInstallation` 临时 profile，
因此可以安全并发（默认 4 路），时间压到 1/4。

用法（WSL 内，环境变量由 run_with_env.sh 提供）：
    bash scripts/run_with_env.sh /opt/tams/venv/bin/python scripts/convert_pending_parallel.py [并发数]
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import select  # noqa: E402

from app.core.database import get_session_factory, init_engine  # noqa: E402
from app.models.archive import ArchiveFile  # noqa: E402
from app.services import conversion_service  # noqa: E402

CONCURRENCY = int(sys.argv[1]) if len(sys.argv) > 1 else 4


async def convert_one(sem: asyncio.Semaphore, file_id: int, idx: int, total: int) -> tuple[int, str]:
    async with sem:
        started = time.monotonic()
        try:
            result = await conversion_service.run_conversion(file_id, worker="parallel-convert")
            status = getattr(result, "status", None) or (result.get("status") if isinstance(result, dict) else "?")
        except Exception as exc:  # noqa: BLE001
            status = f"error:{type(exc).__name__}"
        cost = time.monotonic() - started
        print(f"[{idx}/{total}] file#{file_id} → {status} ({cost:.0f}s)", flush=True)
        return file_id, str(status)


async def main() -> int:
    init_engine()
    factory = get_session_factory()
    async with factory() as session:
        pending = (
            await session.scalars(
                select(ArchiveFile.id)
                .where(ArchiveFile.conversion_status.in_(["pending", "failed"]))
                .order_by(ArchiveFile.id)
            )
        ).all()
    ids = [int(x) for x in pending]
    if not ids:
        print("没有待转换文件")
        return 0

    total = len(ids)
    print(f"待转换：{total} 个，并发 {CONCURRENCY}", flush=True)
    sem = asyncio.Semaphore(CONCURRENCY)
    started = time.monotonic()
    results = await asyncio.gather(
        *(convert_one(sem, file_id, i + 1, total) for i, file_id in enumerate(ids))
    )
    ok = sum(1 for _, status in results if status == "success")
    bad = [(fid, st) for fid, st in results if st != "success"]
    print(f"\n完成 {ok}/{total}，耗时 {time.monotonic() - started:.0f}s", flush=True)
    for fid, st in bad:
        print(f"  未成功: file#{fid} → {st}", flush=True)
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
