"""孤儿对象与临时残留清理脚本。

用法（在 backend 目录）：

    python scripts/cleanup_orphans.py --dry-run          # 默认：只报告
    python scripts/cleanup_orphans.py --execute          # 实际删除
    python scripts/cleanup_orphans.py --execute --temp-age-minutes 60 --limit 500

安全约定：
- 默认 dry-run，必须显式 `--execute` 才删除；
- 只从受控存储根目录（或配置的桶）枚举对象，不触碰数据库行；
- 保护集来自 `archive_file.storage_path`（含已软删除记录），软删除档案的对象不会被误删。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.core.database import get_session_factory  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402
from app.services import maintenance_service  # noqa: E402


async def run(*, execute: bool, temp_age_minutes: int, limit: int) -> int:
    settings = get_settings()
    setup_logging(settings.LOG_LEVEL, settings.LOG_JSON)
    factory = get_session_factory()
    try:
        async with factory() as session:
            report = await maintenance_service.scan_orphans(
                session,
                execute=execute,
                temp_age_minutes=temp_age_minutes,
                limit=limit,
            )
    except Exception as exc:  # noqa: BLE001 - 脚本入口需要给出可读失败原因
        print(
            json.dumps(
                {"ok": False, "error": type(exc).__name__, "message": str(exc)},
                ensure_ascii=False,
            )
        )
        return 2
    print(json.dumps({"ok": True, **report.as_dict()}, ensure_ascii=False))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="TAMS 孤儿对象与临时残留清理")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="实际执行删除；缺省为 dry-run（只报告）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="显式声明只报告不删除（与缺省行为一致，便于脚本自述）",
    )
    parser.add_argument(
        "--temp-age-minutes",
        type=int,
        default=maintenance_service.DEFAULT_TEMP_AGE_MINUTES,
        help="临时残留超龄阈值（分钟）",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=maintenance_service.DEFAULT_SCAN_LIMIT,
        help="单次处理的键数量上限",
    )
    args = parser.parse_args()
    return asyncio.run(
        run(
            execute=args.execute,
            temp_age_minutes=args.temp_age_minutes,
            limit=args.limit,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
