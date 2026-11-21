"""给**存量**表单字段补上取值约束（Phase 230，2026-11-20 用户口径）。

用户原话（贴的是表 7 硕士生导师填写区）：

> 系统中这些内容都需要做限定不然容易填错

截图里 `出生年月` 一行 `1990-1-1`、一行 `1900000000`；`性别 / 职称 / 最后学历 / 起止时间`
全是自由文本。约束定义在 `app/core/form_field_constraints.py`（与 `seed_forms.py` 共用一份）。

本脚本做两件事，都可分别开关：

1. **改字段定义**（默认 dry-run）：把活跃版本（`status=1`）里命中约束表的字段
   改成 `select`（带 `choices`）/ `date` / `text`（带 `pattern` + `placeholder`）。
   只动 `field_type` 与合并后的 `options`；`key / label / required / sort_order` 一概不碰。
2. **清理存量内容**（`--normalize`）：`出生年月` 改成 date 后，旧值 `1990-1-1` 不是 ISO
   会被校验挡住 —— 补零成 `1990-01-01`；`1900000000` 这种改不成日期的**清空**（让老师重填）。
   计数类（`毕业生数` 等）改成 number 后，字符串 `"2"` 转成 `2`，`"十余人"` 同样清空。
   逐条打印被改的实例。清理**按库里现状扫**，可单独重跑，不依赖字段定义这次有没有变。

用法（backend 目录 / WSL）：
    python scripts/constrain_form_fields.py                  # 只看会改哪些字段
    python scripts/constrain_form_fields.py --apply           # 真改字段定义
    python scripts/constrain_form_fields.py --apply --normalize  # 顺手清理旧值
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm.attributes import flag_modified  # noqa: E402

from app.core.database import get_session_factory, init_engine  # noqa: E402
from app.core.form_field_constraints import (  # noqa: E402
    constraint_for,
    normalize_date_text,
    normalize_number_text,
)
from app.core.logging import setup_logging  # noqa: E402
from app.models.form import (  # noqa: E402
    ArchiveForm,
    ArchiveFormData,
    ArchiveFormField,
    ArchiveFormInstance,
    ArchiveFormVersion,
)


def _merged_options(field: ArchiveFormField, rule: dict) -> dict | None:
    """按约束合并 options（保留 `source_column` / `editor` / `pdf_binding` 等既有配置）。"""
    options = dict(field.options or {})
    if rule.get("choices"):
        options["choices"] = list(rule["choices"])
    if rule.get("pattern"):
        options["pattern"] = rule["pattern"]
    if rule.get("placeholder"):
        options["placeholder"] = rule["placeholder"]
    return options or None


def _needs_update(field: ArchiveFormField, rule: dict, options: dict | None) -> bool:
    target_type = rule.get("field_type") or str(field.field_type)
    return str(field.field_type) != target_type or (field.options or {}) != (options or {})


async def _apply_field_definitions(session, *, dry_run: bool) -> list[dict]:
    """改字段定义，返回改动清单（供打印 / 归一化使用）。"""
    rows = (
        await session.execute(
            select(ArchiveFormField, ArchiveFormVersion, ArchiveForm)
            .join(ArchiveFormVersion, ArchiveFormVersion.id == ArchiveFormField.version_id)
            .join(ArchiveForm, ArchiveForm.id == ArchiveFormVersion.form_id)
            .where(ArchiveFormVersion.status == 1)
            .order_by(ArchiveForm.form_no, ArchiveFormField.sort_order)
        )
    ).all()

    changed: list[dict] = []
    for field, version, form in rows:
        rule = constraint_for(field.label)
        if rule is None:
            continue
        options = _merged_options(field, rule)
        if not _needs_update(field, rule, options):
            continue
        target_type = rule.get("field_type") or str(field.field_type)
        changed.append(
            {
                "form_no": form.form_no,
                "form_name": form.name,
                "version_id": int(version.id),
                "key": field.key,
                "label": field.label,
                "from_type": str(field.field_type),
                "to_type": target_type,
                "options": options,
            }
        )
        if dry_run:
            continue
        field.field_type = target_type
        field.options = options

    if not dry_run and changed:
        await session.commit()
    return changed


async def _target_fields(session, *, target_type: str) -> list[dict]:
    """按**当前库里的状态**找出需要清理旧值的字段（不看本次是否改过定义）。

    第一版只扫「本次 changed」的字段，于是 `--apply` 之后再单独跑 `--normalize`
    什么都清不掉（定义已符合约束 → changed 为空）。清理必须能独立重跑。
    """
    rows = (
        await session.execute(
            select(ArchiveFormField, ArchiveFormVersion, ArchiveForm)
            .join(ArchiveFormVersion, ArchiveFormVersion.id == ArchiveFormField.version_id)
            .join(ArchiveForm, ArchiveForm.id == ArchiveFormVersion.form_id)
            .where(ArchiveFormVersion.status == 1)
            .order_by(ArchiveForm.form_no, ArchiveFormField.sort_order)
        )
    ).all()

    found: list[dict] = []
    for field, _version, form in rows:
        rule = constraint_for(field.label)
        if rule is None or str(field.field_type) != target_type:
            continue
        found.append(
            {
                "form_no": form.form_no,
                "version_id": int(field.version_id),
                "key": field.key,
                "label": field.label,
            }
        )
    return found


async def _normalize_values(
    session,
    *,
    fields: list[dict],
    converter,
    label: str,
    dry_run: bool,
) -> int:
    """把指定字段的旧值按 `converter` 逐个过一遍；返回改动条数。"""
    if not fields:
        print(f"\n[归一化] 没有 {label} 类型的字段，跳过")
        return 0

    total = 0
    for item in fields:
        instances = (
            await session.execute(
                select(ArchiveFormInstance.id).where(
                    ArchiveFormInstance.version_id == item["version_id"]
                )
            )
        ).scalars().all()
        if not instances:
            continue
        records = (
            await session.execute(
                select(ArchiveFormData).where(ArchiveFormData.instance_id.in_(instances))
            )
        ).scalars().all()

        for record in records:
            content = record.content or {}
            touched = False

            def fix(raw):
                """返回 (新值, 是否改动)。"""
                if raw in (None, ""):
                    return raw, False
                fixed = converter(raw)
                return fixed, fixed != raw

            if isinstance(content.get("rows"), list):
                for row in content["rows"]:
                    if not isinstance(row, dict) or item["key"] not in row:
                        continue
                    new, changed = fix(row.get(item["key"]))
                    if not changed:
                        continue
                    print(
                        f"  表{item['form_no']} 实例#{record.instance_id} 行内 "
                        f"{item['key']}（{item['label']}）: "
                        f"{row[item['key']]!r} → {(new if new is not None else '（清空，需重填）')!r}"
                    )
                    row[item["key"]] = new
                    touched, total = True, total + 1
            elif item["key"] in content:
                new, changed = fix(content.get(item["key"]))
                if changed:
                    print(
                        f"  表{item['form_no']} 实例#{record.instance_id} "
                        f"{item['key']}（{item['label']}）: "
                        f"{content[item['key']]!r} → {(new if new is not None else '（清空，需重填）')!r}"
                    )
                    content[item["key"]] = new
                    touched, total = True, total + 1

            if touched and not dry_run:
                record.content = content
                # 原地改了 dict、再赋回同一对象 —— ORM 未必认得出变更，显式打脏。
                flag_modified(record, "content")

    if not dry_run and total:
        await session.commit()
    return total


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="真正写库（默认只预览）")
    parser.add_argument("--normalize", action="store_true", help="同时清理出生年月的旧值")
    args = parser.parse_args()

    setup_logging()
    init_engine()
    factory = get_session_factory()
    dry_run = not args.apply

    async with factory() as session:
        changed = await _apply_field_definitions(session, dry_run=dry_run)
        if not changed:
            print("字段定义已符合约束，无需改动")
        else:
            print(f"{'[预览] 将改' if dry_run else '[已改]'} {len(changed)} 个字段：")
            for item in changed:
                extra = ""
                if item["options"] and item["options"].get("choices"):
                    extra = " 选项=" + "/".join(item["options"]["choices"])
                elif item["options"] and item["options"].get("pattern"):
                    extra = " 写法=" + str(item["options"].get("placeholder") or item["options"]["pattern"])
                print(
                    f"  表{item['form_no']:>5} {item['label']:<6} {item['key']:<8} "
                    f"{item['from_type']} → {item['to_type']}{extra}"
                )

        if args.normalize:
            date_fields = await _target_fields(session, target_type="date")
            number_fields = await _target_fields(session, target_type="number")
            print("\n[归一化] 出生年月旧值（补零 / 清空）：")
            date_hits = await _normalize_values(
                session,
                fields=date_fields,
                converter=lambda v: normalize_date_text(str(v)),
                label="日期",
                dry_run=dry_run,
            )
            print("\n[归一化] 计数类旧值（转数字 / 清空）：")
            number_hits = await _normalize_values(
                session,
                fields=number_fields,
                converter=normalize_number_text,
                label="数字",
                dry_run=dry_run,
            )
            print(f"\n[归一化] 共 {date_hits + number_hits} 处旧值{'将改' if dry_run else '已改'}")
        elif dry_run:
            print("\n（加 --normalize 可一并预览旧值的清理）")

    if dry_run:
        print("\n这是预览。确认无误后加 --apply（清理旧值再叠 --normalize）。")


if __name__ == "__main__":
    asyncio.run(main())
