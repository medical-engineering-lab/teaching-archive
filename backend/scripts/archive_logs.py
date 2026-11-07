"""日志归档脚本（Phase 15，deployment.md §12A / roadmap Q22/Q24）。

按 `created_at` 将超过保留期的 `operation_log` 与 `sys_login_log` 导出为
JSONL（每行一条 JSON）到 `storage/archive/logs/<table>-<year>.jsonl`，
随后（仅 `--execute`）删除库中原行。

- 归档文件字段即 Q22 确认的稳定归档字段集（created_at/operation_type/
  user_id/target_*/result/request_id），冷热划分与保留期清理无需改模型。
- 默认 dry-run：只报告将归档与将删除的行数，不写文件不删数据。
- JSONL 落在 storage 归档目录内，随 storage 备份一并归档。
- detail 字段沿用读侧兜底脱敏（log_service.sanitize_detail）。

用法（在 backend 目录）：
    python scripts/archive_logs.py                          # dry-run
    python scripts/archive_logs.py --retention-days 365 --execute
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.database import get_session_factory, init_engine  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.models.log import OperationLog  # noqa: E402
from app.models.user import LoginLog  # noqa: E402
from app.services.log_service import sanitize_detail  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402


@dataclass(frozen=True)
class ArchiveStats:
    """单表归档统计（dry-run 与执行共用）。"""

    table: str
    exported_rows: int
    files: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {"table": self.table, "exported_rows": self.exported_rows, "files": self.files}


def cutoff_for(retention_days: int, *, now: datetime | None = None) -> datetime:
    """保留期截止时间（纯函数）：created_at < cutoff 的行进入归档。"""
    moment = now or datetime.now(tz=UTC)
    return moment - timedelta(days=retention_days)


def archive_file_name(table: str, created_at: datetime) -> str:
    """归档文件按表名 + 年份划分（纯函数）。"""
    return f"{table}-{created_at.year}.jsonl"


async def archive_table(
    session,
    *,
    model: Any,
    table: str,
    cutoff: datetime,
    output_dir: Path,
    execute: bool,
) -> ArchiveStats:
    """导出并可选删除单张日志表的超期行。"""
    stmt = select(model).where(model.created_at < cutoff).order_by(model.id)
    rows = list((await session.scalars(stmt)).all())

    files: list[str] = []
    handles: dict[str, Any] = {}

    def _row_payload(row: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "user_id": row.user_id,
            "username": row.username,
            "result": row.result,
            "request_ip": row.request_ip,
            "request_id": row.request_id,
            "created_at": row.created_at.isoformat(),
        }
        if isinstance(row, OperationLog):
            payload.update(
                {
                    "module": row.module,
                    "operation_type": row.operation_type,
                    "target_type": row.target_type,
                    "target_id": row.target_id,
                    "target_name": row.target_name,
                    "user_agent": row.user_agent,
                    "duration_ms": row.duration_ms,
                    # 与查询/导出共用同一 sanitize_detail（Q22）
                    "detail": sanitize_detail(row.detail),
                }
            )
        else:  # LoginLog
            payload.update(
                {
                    "event_type": row.event_type,
                    "failure_reason": row.failure_reason,
                    "user_agent": row.user_agent,
                }
            )
        return payload

    try:
        if execute:
            output_dir.mkdir(parents=True, exist_ok=True)
            for row in rows:
                name = archive_file_name(table, row.created_at)
                if name not in handles:
                    handle = (output_dir / name).open("a", encoding="utf-8")
                    handles[name] = handle
                    files.append(name)
                handle = handles[name]
                handle.write(json.dumps(_row_payload(row), ensure_ascii=False) + "\n")
    finally:
        for handle in handles.values():
            handle.close()

    if execute and rows:
        await session.execute(delete(model).where(model.created_at < cutoff))

    return ArchiveStats(table=table, exported_rows=len(rows), files=sorted(files))


async def run(retention_days: int, *, execute: bool) -> dict[str, Any]:
    from app.core.storage import storage_root

    output_dir = Path(storage_root()) / "archive" / "logs"
    cutoff = cutoff_for(retention_days)
    factory = get_session_factory()
    stats: list[ArchiveStats] = []
    async with factory() as session:
        stats.append(
            await archive_table(
                session,
                model=OperationLog,
                table="operation_log",
                cutoff=cutoff,
                output_dir=output_dir,
                execute=execute,
            )
        )
        stats.append(
            await archive_table(
                session,
                model=LoginLog,
                table="sys_login_log",
                cutoff=cutoff,
                output_dir=output_dir,
                execute=execute,
            )
        )
        if execute:
            await session.commit()
    return {
        "dry_run": not execute,
        "cutoff": cutoff.isoformat(),
        "retention_days": retention_days,
        "tables": [item.as_dict() for item in stats],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="TAMS 日志归档（JSONL 导出 + 超期清理）")
    parser.add_argument(
        "--retention-days",
        type=int,
        default=730,
        help="日志保留天数（默认 730 天，即两年）",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="实际执行归档写入与删除；缺省为 dry-run（只报告）",
    )
    args = parser.parse_args()

    settings = get_settings()
    setup_logging(settings.LOG_LEVEL, settings.LOG_JSON)
    init_engine()
    result = asyncio.run(run(args.retention_days, execute=args.execute))
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
