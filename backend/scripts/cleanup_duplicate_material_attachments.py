"""清理「一份文件材料挂多个 active 附件」的存量脏数据（Phase 154 A 配套）。

目标（默认 item 1116）：文件材料 `form_id IS NULL`，但 `archive_form_attachment` 有
多条 `deleted_at IS NULL` 的行；新模型要求**恰好一条 active**。

策略（写死）：

- 默认 **dry-run**；`--apply` 必须给 `--backup <路径>`，否则退出码 2；
- 保留优先级：`.docx` > `.doc` > 其他扩展名；同优先级取 `uploaded_at` 最新（再按 id 最大）；
- 其余行**软删**（`deleted_at`，不物理删文件），逐行写 `operation_log`；
- 只处理指定 item（默认 1116），且必须 `form_id IS NULL`；在线表格材料直接拒绝；
- 不改材料、不改 revision、不改历史 `attachment_manifest_json`。

用法：

    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \
      python scripts/cleanup_duplicate_material_attachments.py

    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \
      python scripts/cleanup_duplicate_material_attachments.py --apply \
      --backup /root/tams-pre-item1116-20261018.dump

验收 SQL（对 item 1116 必须 = 1）：

    SELECT count(*) FROM archive_form_attachment
    WHERE maintenance_item_id = 1116 AND deleted_at IS NULL;

退出码：dry-run 恒 0；`--apply` 有失败行 → 1；缺 `--backup` → 2。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.form import ArchiveFormAttachment  # noqa: E402
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.repositories import audit_repository  # noqa: E402

DEFAULT_ITEM_ID = 1116
KEEP_EXTENSIONS = (".docx", ".doc")
# operation_log.operation_type 是 varchar(30)，这里必须 ≤30
OPERATION = "dup_material_attach_deleted"
SYSTEM_USERNAME = "system:cleanup-duplicate-material-attachments"
LOG_MODULE = "archive"
TARGET_TYPE = "archive_form_attachment"
MANIFEST_DEFAULT_NAME = "cleanup_duplicate_material_attachments_manifest.json"


@dataclass
class AttachmentRow:
    attachment_id: int
    file_name: str
    file_size: int
    uploaded_at: str | None
    storage_path: str


def _ext(name: str) -> str:
    return Path(name or "").suffix.lower()


def choose_keeper(rows: list[AttachmentRow]) -> AttachmentRow | None:
    """Word 优先；同优先级按 uploaded_at 最新（字符串 ISO 可比较），再按 id 最大。"""
    if not rows:
        return None
    word_rows = [r for r in rows if _ext(r.file_name) in KEEP_EXTENSIONS]
    pool = word_rows or rows
    return max(pool, key=lambda r: (str(r.uploaded_at or ""), int(r.attachment_id)))


def manifest_payload(
    *, item_id: int, archive_id: int, keeper: AttachmentRow | None, rows: list[AttachmentRow]
) -> dict[str, Any]:
    delete_ids = [r.attachment_id for r in rows if keeper is None or r.attachment_id != keeper.attachment_id]
    return {
        "item_id": item_id,
        "archive_id": archive_id,
        "active_count_before": len(rows),
        "keeper": None
        if keeper is None
        else {
            "attachment_id": keeper.attachment_id,
            "file_name": keeper.file_name,
            "file_size": keeper.file_size,
            "storage_path": keeper.storage_path,
        },
        "soft_delete_attachment_ids": delete_ids,
        "rows": [
            {
                "attachment_id": r.attachment_id,
                "file_name": r.file_name,
                "file_size": r.file_size,
                "uploaded_at": r.uploaded_at,
                "storage_path": r.storage_path,
            }
            for r in rows
        ],
    }


def write_manifest(payload: dict[str, Any], path: str | Path) -> str:
    target = Path(path)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return str(target)


async def build_plan(
    session: Any, *, item_id: int  # noqa: ANN401
) -> tuple[MaintenanceItem, list[AttachmentRow], AttachmentRow | None]:
    item = await session.get(MaintenanceItem, int(item_id))
    if item is None:
        raise SystemExit(f"item {item_id} 不存在")
    if item.form_id is not None:
        raise SystemExit(f"item {item_id} 是在线表格材料（form_id={item.form_id}），本脚本只处理文件材料")
    rows = list(
        (
            await session.scalars(
                select(ArchiveFormAttachment)
                .where(
                    ArchiveFormAttachment.maintenance_item_id == int(item_id),
                    ArchiveFormAttachment.deleted_at.is_(None),
                )
                .order_by(ArchiveFormAttachment.id)
            )
        ).all()
    )
    mapped = [
        AttachmentRow(
            attachment_id=int(r.id),
            file_name=str(r.file_name),
            file_size=int(r.file_size or 0),
            uploaded_at=str(r.uploaded_at) if r.uploaded_at else None,
            storage_path=str(r.storage_path),
        )
        for r in rows
    ]
    return item, mapped, choose_keeper(mapped)


async def residual_active_count(session: Any, *, item_id: int) -> int:  # noqa: ANN401
    return int(
        await session.scalar(
            select(func.count())
            .select_from(ArchiveFormAttachment)
            .where(
                ArchiveFormAttachment.maintenance_item_id == int(item_id),
                ArchiveFormAttachment.deleted_at.is_(None),
            )
        )
        or 0
    )


async def apply_row(
    factory: Any, *, attachment_id: int, backup: str  # noqa: ANN401
) -> tuple[bool, str]:
    async with factory() as session:
        row = await session.get(ArchiveFormAttachment, int(attachment_id))
        if row is None:
            return False, "附件行已不存在（幂等跳过）"
        if row.deleted_at is not None:
            return False, "附件已软删（幂等跳过）"
        row.deleted_at = dt.datetime.now(tz=dt.UTC)
        row.deleted_by = None
        await audit_repository.create_operation_log(
            session,
            user_id=None,
            username=SYSTEM_USERNAME,
            module=LOG_MODULE,
            operation_type=OPERATION,
            target_type=TARGET_TYPE,
            target_id=int(row.id),
            target_name=str(row.file_name),
            detail={
                "maintenance_item_id": int(row.maintenance_item_id or 0),
                "file_name": str(row.file_name),
                "file_size": int(row.file_size or 0),
                "storage_path": str(row.storage_path),
                "backup": backup,
                "note": "只软删数据库行；物理文件保留",
            },
        )
        await session.commit()
        return True, "soft-deleted"


async def run(
    *,
    item_id: int = DEFAULT_ITEM_ID,
    apply: bool,
    backup: str | None = None,
    manifest: str | None = None,
    factory: Any = None,  # noqa: ANN401
) -> int:
    if apply and not backup:
        print("拒绝执行：--apply 必须同时给 --backup <数据库备份路径>。")
        return 2
    if apply:
        print("=" * 72)
        print("⚠️  --apply 会软删多余附件行（物理文件不动）。")
        print(f"    本次登记的备份路径：{backup}")
        print("=" * 72)

    factory = factory or get_session_factory()
    async with factory() as session:
        item, rows, keeper = await build_plan(session, item_id=item_id)
        before = await residual_active_count(session, item_id=item_id)
        archive_id = int(getattr(item, "archive_id", 0) or 0)
        await session.rollback()

    payload = manifest_payload(
        item_id=int(item_id), archive_id=archive_id, keeper=keeper, rows=rows
    )
    path = write_manifest(payload, manifest or MANIFEST_DEFAULT_NAME)
    print(f"item {item_id}: active 附件 {len(rows)} 条；验收计数 {before}")
    print(f"保留：{keeper.file_name if keeper else '（无）'}")
    for row in rows:
        mark = "KEEP" if keeper and row.attachment_id == keeper.attachment_id else "SOFT-DELETE"
        print(f"  [{mark}] attachment={row.attachment_id} {row.file_name} {row.file_size} bytes")
    print(f"已导出清单：{path}")

    if not apply:
        print("（dry-run：未写库）")
        return 0

    failed = 0
    for row in rows:
        if keeper and row.attachment_id == keeper.attachment_id:
            continue
        try:
            ok, note = await apply_row(factory, attachment_id=row.attachment_id, backup=backup or "")
        except Exception as exc:  # noqa: BLE001 - 单行失败不影响其它行
            failed += 1
            print(f"  [FAIL] attachment={row.attachment_id}: {exc}")
        else:
            print(f"  [{'OK' if ok else 'SKIP'}] attachment={row.attachment_id}: {note}")

    async with factory() as session:
        after = await residual_active_count(session, item_id=item_id)
        await session.rollback()
    print(f"验收计数（结束后）：{after}（必须为 1）")
    return 1 if failed or after != 1 else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="清理文件材料的多 active 附件（默认 item 1116）")
    parser.add_argument("--item-id", type=int, default=DEFAULT_ITEM_ID)
    parser.add_argument("--apply", action="store_true", help="真正写库；默认 dry-run")
    parser.add_argument("--backup", help="--apply 时必须提供：数据库备份文件路径")
    parser.add_argument("--manifest", help="清单输出路径")
    args = parser.parse_args()
    return asyncio.run(
        run(
            item_id=args.item_id,
            apply=args.apply,
            backup=args.backup,
            manifest=args.manifest,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())