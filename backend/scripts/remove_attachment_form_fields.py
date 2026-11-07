"""退役表单附件字段（Phase 154 A）—— 从**所有表单版本**删除 `field_type='attachment'`。

背景：Phase 154 把材料模型收敛为「在线表格材料 / 文件材料（一份材料一个文件）」，
表单字段类型 `attachment` 已停用；填报页不再渲染、PDF 不再打印「见附件清单」。
本脚本负责把存量 `archive_form_field` 行删干净（新 seed 已不再生成）。

写入口径（写死）：

- **默认 dry-run**：只读 + 导出清单，不写库；
- `--apply` 必须同时给 `--backup <路径>`，否则退出码 2；
- **逐行独立事务**：一行失败只回滚该行；
- 每行写 `operation_log`（`attachment_form_field_removed`）；
- **不删除物理文件**；`archive_form_attachment` 的存量行默认只报告，
  加 `--purge-form-attachments` 才软删「只挂表单实例」的行（`deleted_at`，不物理删）；
- 不动 `maintenance_item_id` 非空的行（文件材料的正文文件）。

用法（生产容器内）：

    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \
      python scripts/remove_attachment_form_fields.py

    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \
      python scripts/remove_attachment_form_fields.py --apply \
      --backup /root/tams-pre-attachment-fields-20261018.dump

验收 SQL（必须为 0）：

    SELECT count(*) FROM archive_form_field WHERE field_type = 'attachment';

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
from app.models.form import (  # noqa: E402
    ArchiveForm,
    ArchiveFormAttachment,
    ArchiveFormField,
    ArchiveFormVersion,
)
from app.repositories import audit_repository  # noqa: E402

RETIRED_FIELD_TYPE = "attachment"
REMOVE_FIELD_OPERATION = "attachment_form_field_removed"
RETIRE_ATTACHMENT_OPERATION = "attachment_form_attachment_retired"
SYSTEM_USERNAME = "system:retire-attachment-fields"
LOG_MODULE = "form"
FIELD_TARGET_TYPE = "archive_form_field"
ATTACHMENT_TARGET_TYPE = "archive_form_attachment"
MANIFEST_DEFAULT_NAME = "remove_attachment_form_fields_manifest.json"


@dataclass
class FieldPlan:
    field_id: int
    form_no: str
    form_name: str
    version_no: int
    key: str
    label: str
    sort_order: int


@dataclass
class AttachmentPlan:
    attachment_id: int
    instance_id: int
    file_name: str
    file_size: int
    storage_path: str


def manifest_payload(
    fields: list[FieldPlan],
    attachments: list[AttachmentPlan],
    *,
    purge_form_attachments: bool,
) -> dict[str, Any]:
    return {
        "retired_field_type": RETIRED_FIELD_TYPE,
        "field_count": len(fields),
        "form_attachment_count": len(attachments),
        "purge_form_attachments": purge_form_attachments,
        "fields": [
            {
                "field_id": p.field_id,
                "form_no": p.form_no,
                "form_name": p.form_name,
                "version_no": p.version_no,
                "key": p.key,
                "label": p.label,
                "sort_order": p.sort_order,
            }
            for p in fields
        ],
        "form_attachments": [
            {
                "attachment_id": p.attachment_id,
                "instance_id": p.instance_id,
                "file_name": p.file_name,
                "file_size": p.file_size,
                "storage_path": p.storage_path,
            }
            for p in attachments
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


async def build_plans(
    session: Any,  # noqa: ANN401
) -> tuple[list[FieldPlan], list[AttachmentPlan]]:
    """只读盘点：所有版本里的 attachment 字段 + 只挂表单实例的附件行。"""
    rows = list(
        (
            await session.execute(
                select(ArchiveFormField, ArchiveFormVersion, ArchiveForm)
                .join(ArchiveFormVersion, ArchiveFormVersion.id == ArchiveFormField.version_id)
                .join(ArchiveForm, ArchiveForm.id == ArchiveFormVersion.form_id)
                .where(ArchiveFormField.field_type == RETIRED_FIELD_TYPE)
                .order_by(
                    ArchiveForm.form_no,
                    ArchiveFormVersion.version_no,
                    ArchiveFormField.sort_order,
                    ArchiveFormField.id,
                )
            )
        ).all()
    )
    fields = [
        FieldPlan(
            field_id=int(field.id),
            form_no=str(form.form_no),
            form_name=str(form.name),
            version_no=int(version.version_no),
            key=str(field.key),
            label=str(field.label),
            sort_order=int(field.sort_order),
        )
        for field, version, form in rows
    ]

    attachment_rows = list(
        (
            await session.scalars(
                select(ArchiveFormAttachment)
                .where(
                    ArchiveFormAttachment.instance_id.is_not(None),
                    ArchiveFormAttachment.maintenance_item_id.is_(None),
                    ArchiveFormAttachment.deleted_at.is_(None),
                )
                .order_by(ArchiveFormAttachment.id)
            )
        ).all()
    )
    attachments = [
        AttachmentPlan(
            attachment_id=int(row.id),
            instance_id=int(row.instance_id or 0),
            file_name=str(row.file_name),
            file_size=int(row.file_size or 0),
            storage_path=str(row.storage_path),
        )
        for row in attachment_rows
    ]
    return fields, attachments


async def residual_field_count(session: Any) -> int:  # noqa: ANN401
    return int(
        await session.scalar(
            select(func.count())
            .select_from(ArchiveFormField)
            .where(ArchiveFormField.field_type == RETIRED_FIELD_TYPE)
        )
        or 0
    )


async def apply_field(factory: Any, plan: FieldPlan, *, backup: str) -> tuple[bool, str]:  # noqa: ANN401
    async with factory() as session:
        field = await session.get(ArchiveFormField, plan.field_id)
        if field is None:
            return False, "字段已不存在（幂等跳过）"
        if str(field.field_type) != RETIRED_FIELD_TYPE:
            return False, f"字段类型已变为 {field.field_type}（跳过）"
        await audit_repository.create_operation_log(
            session,
            user_id=None,
            username=SYSTEM_USERNAME,
            module=LOG_MODULE,
            operation_type=REMOVE_FIELD_OPERATION,
            target_type=FIELD_TARGET_TYPE,
            target_id=int(field.id),
            target_name=f"{plan.form_no} v{plan.version_no} {plan.key}",
            detail={
                "form_no": plan.form_no,
                "form_name": plan.form_name,
                "version_no": plan.version_no,
                "key": plan.key,
                "label": plan.label,
                "sort_order": plan.sort_order,
                "backup": backup,
            },
        )
        await session.delete(field)
        await session.commit()
        return True, "deleted"


async def apply_attachment(
    factory: Any, plan: AttachmentPlan, *, backup: str  # noqa: ANN401
) -> tuple[bool, str]:
    async with factory() as session:
        row = await session.get(ArchiveFormAttachment, plan.attachment_id)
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
            operation_type=RETIRE_ATTACHMENT_OPERATION,
            target_type=ATTACHMENT_TARGET_TYPE,
            target_id=int(row.id),
            target_name=plan.file_name,
            detail={
                "instance_id": plan.instance_id,
                "file_name": plan.file_name,
                "file_size": plan.file_size,
                "storage_path": plan.storage_path,
                "backup": backup,
                "note": "只软删数据库行；物理文件保留，不在此脚本删除",
            },
        )
        await session.commit()
        return True, "soft-deleted"


async def run(
    *,
    apply: bool,
    backup: str | None = None,
    purge_form_attachments: bool = False,
    manifest: str | None = None,
    factory: Any = None,  # noqa: ANN401
) -> int:
    if apply and not backup:
        print("拒绝执行：--apply 必须同时给 --backup <数据库备份路径>。")
        return 2
    if apply:
        print("=" * 72)
        print("⚠️  --apply 会直接写生产库（删字段行 / 可选软删附件行）。")
        print(f"    本次登记的备份路径：{backup}")
        print("=" * 72)

    factory = factory or get_session_factory()
    async with factory() as session:
        fields, attachments = await build_plans(session)
        before = await residual_field_count(session)
        await session.rollback()  # 只读盘点，绝不落库

    payload = manifest_payload(fields, attachments, purge_form_attachments=purge_form_attachments)
    path = write_manifest(payload, manifest or MANIFEST_DEFAULT_NAME)
    print(f"attachment 字段（所有版本）：{len(fields)} 条；验收计数：{before}")
    print(f"只挂表单实例的 active 附件行：{len(attachments)} 条")
    print(f"已导出清单：{path}")
    for plan in fields[:20]:
        print(
            f"  field={plan.field_id} form={plan.form_no} v{plan.version_no}"
            f" key={plan.key} label={plan.label}"
        )
    if len(fields) > 20:
        print(f"  ... 其余 {len(fields) - 20} 条见清单")
    if attachments:
        print("  ⚠️ 附件行默认只报告；加 --purge-form-attachments 才软删（物理文件不动）")

    if not apply:
        print("（dry-run：未写库）")
        return 0

    failed = 0
    for plan in fields:
        try:
            ok, note = await apply_field(factory, plan, backup=backup or "")
        except Exception as exc:  # noqa: BLE001 - 单行失败不阻断其它行
            failed += 1
            print(f"  [FAIL] field={plan.field_id}: {exc}")
        else:
            print(f"  [{'OK' if ok else 'SKIP'}] field={plan.field_id}: {note}")

    if purge_form_attachments:
        for plan in attachments:
            try:
                ok, note = await apply_attachment(factory, plan, backup=backup or "")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"  [FAIL] attachment={plan.attachment_id}: {exc}")
            else:
                print(f"  [{'OK' if ok else 'SKIP'}] attachment={plan.attachment_id}: {note}")

    async with factory() as session:
        after = await residual_field_count(session)
        await session.rollback()
    print(f"验收计数（结束后）：{after}（必须为 0）")
    return 1 if failed or after else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="退役表单附件字段（Phase 154 A）")
    parser.add_argument("--apply", action="store_true", help="真正写库；默认 dry-run")
    parser.add_argument("--backup", help="--apply 时必须提供：数据库备份文件路径")
    parser.add_argument(
        "--purge-form-attachments",
        action="store_true",
        help="同时软删只挂表单实例的附件行（deleted_at；物理文件不动）",
    )
    parser.add_argument("--manifest", help="清单输出路径")
    args = parser.parse_args()
    return asyncio.run(
        run(
            apply=args.apply,
            backup=args.backup,
            purge_form_attachments=args.purge_form_attachments,
            manifest=args.manifest,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())