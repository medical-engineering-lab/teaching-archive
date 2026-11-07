"""存储维护：临时残留与孤儿对象清理（Phase 9）。

两类扫描，均默认 **dry-run**（只报告不删除）：

1. `scan_temp`：`temp/` 下超过 `temp_age_minutes` 的残留 —— 进程中断、请求失败遗留的暂存文件。
2. `scan_orphan_objects`：`original/`、`pdf/` 下**没有任何 `archive_file` 记录引用**的对象。

保护集来自数据库（`archive_file.storage_path`，含已软删除记录），因此软删除档案仍在保留期的
对象不会被误删；删除是幂等的，不触碰任何数据库行。

排程归属：Phase 10 接入 Celery 后改为周期任务；当前由 `scripts/cleanup_orphans.py` 手动/定时调用。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.core.storage_drivers import get_storage_driver
from app.repositories import archive_file_repository
from app.services import file_service

logger = get_logger(__name__)

OBJECT_PREFIXES = ("original/", "pdf/")
DEFAULT_TEMP_AGE_MINUTES = 120
DEFAULT_SCAN_LIMIT = 5000


@dataclass
class CleanupReport:
    """清理报告。`deleted_*` 在 dry-run 下恒为 0。"""

    dry_run: bool = True
    scanned_objects: int = 0
    scanned_temp: int = 0
    orphan_keys: list[str] = field(default_factory=list)
    stale_temp_keys: list[str] = field(default_factory=list)
    deleted_objects: int = 0
    deleted_temp: int = 0
    protected_objects: int = 0

    @property
    def orphan_count(self) -> int:
        return len(self.orphan_keys)

    @property
    def stale_temp_count(self) -> int:
        return len(self.stale_temp_keys)

    def as_dict(self) -> dict[str, object]:
        return {
            "dry_run": self.dry_run,
            "scanned_objects": self.scanned_objects,
            "scanned_temp": self.scanned_temp,
            "protected_objects": self.protected_objects,
            "orphan_count": self.orphan_count,
            "stale_temp_count": self.stale_temp_count,
            "orphan_keys": self.orphan_keys,
            "stale_temp_keys": self.stale_temp_keys,
            "deleted_objects": self.deleted_objects,
            "deleted_temp": self.deleted_temp,
        }


def is_stale(
    modified_at: datetime | None, *, now: datetime, age_minutes: int
) -> bool:
    """临时残留是否超龄；时间不可知时不删（保守策略，宁可留证据）。"""
    if modified_at is None:
        return False
    moment = modified_at if modified_at.tzinfo else modified_at.replace(tzinfo=UTC)
    return moment <= now - timedelta(minutes=max(age_minutes, 0))


def split_orphans(object_keys: list[str], protected: set[str]) -> list[str]:
    """纯函数：从全部对象键中挑出未被任何文件记录引用的部分。"""
    return [key for key in object_keys if key not in protected]


async def scan_orphans(
    session: AsyncSession,
    *,
    execute: bool = False,
    temp_age_minutes: int = DEFAULT_TEMP_AGE_MINUTES,
    limit: int = DEFAULT_SCAN_LIMIT,
    now: datetime | None = None,
) -> CleanupReport:
    """扫描并（可选）清理孤儿对象与超龄临时残留。"""
    moment = now or datetime.now(tz=UTC)
    driver = get_storage_driver()
    report = CleanupReport(dry_run=not execute)

    object_keys: list[str] = []
    for prefix in OBJECT_PREFIXES:
        object_keys.extend(driver.list_keys(prefix))
    report.scanned_objects = len(object_keys)

    protected = await archive_file_repository.existing_storage_paths(session, object_keys)
    report.protected_objects = len(protected)
    orphans = split_orphans(object_keys, protected)[: max(limit, 0)]
    report.orphan_keys = orphans

    # 临时残留：对象前缀（对象存储后端）与本地暂存目录（所有后端都会产生）
    temp_keys = list(driver.list_keys("temp/"))
    local_temp = [path.as_posix() for path in file_service.list_temp_files()]
    report.scanned_temp = len(set(temp_keys) | set(local_temp))

    stale: list[str] = []
    for key in dict.fromkeys(temp_keys):
        if is_stale(driver.last_modified(key), now=moment, age_minutes=temp_age_minutes):
            stale.append(key)
    for path in file_service.list_temp_files():
        stamp = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
        if is_stale(stamp, now=moment, age_minutes=temp_age_minutes):
            stale.append(f"local-temp:{path.name}")
    report.stale_temp_keys = stale[: max(limit, 0)]

    if not execute:
        return report

    for key in report.orphan_keys:
        if driver.delete(key):
            report.deleted_objects += 1
    for key in report.stale_temp_keys:
        if key.startswith("local-temp:"):
            continue
        if driver.delete(key):
            report.deleted_temp += 1
    report.deleted_temp += file_service.delete_stale_temp_files(
        age_minutes=temp_age_minutes, now=moment
    )

    logger.info(
        "orphan_cleanup_finished",
        extra={
            "deleted_objects": report.deleted_objects,
            "deleted_temp": report.deleted_temp,
            "orphan_count": report.orphan_count,
        },
    )
    return report
