"""Phase 132：把三年模拟档案里的**维护档案**做成**已归档（可看）**。

为什么需要单独一支
------------------
Phase 124 的 seed 只建「**结构与分工**」（1 表 × N 人），**不填内容** —— 于是 150 份全是空草稿：
`archive_form_instance` 没有内容版本、预览与归档 PDF 都没东西看（用户 2026-10-16 实测反馈）。

本脚本补两件事，**都走既有服务层入口**（不直插表）：

  1. **填内容** —— 按每份材料那张表的**真实字段**生成占位内容，走 `form_service.save_draft`；
  2. **推进到已归档** —— 走 `maintenance_chain_service.auto_archive_due()`。

⚠️ 两条**必须知道的口径**（都写在这里，免得后人当成 bug 改掉）
----------------------------------------------------------------
1. **提交 ≠ 归档**。`maintenance_chain_service.submit_item`（`:3120`）注释写明：
   Phase 73 §5.1 起「提交**不再改档案状态**」，只有 **`auto_archive_due`** 会把维护档案置为
   `ARCHIVED` —— 这是**唯一**入口。（`api/v1/endpoints/maintenance.py:821` 的 summary 还写着
   「提交即归档」，那是 Phase 64-72 的**旧文案**，与实现不一致，别照它写代码。）
2. **`today` 传未来日期**。`auto_archive_due` 扫的是 `deadline < today`：
   2024 学年的截止日 2025-08-31、2025 学年 2026-08-31（都已过），
   而 **2026 学年是 2027-08-31（未来）** ⇒ 按真实今天跑，第三年**不会**被归档。
   本脚本用 `--today`（默认 2028-01-01）一次收口三年 —— **不改任何 `deadline` 数据**，
   语义只是「假装那天已经到了」。

不覆盖什么
----------
**项目档案**不在本脚本范围：`auto_archive_due` 对 `archive_type=PROJECT` 明确 `continue` 跳过，
项目档要归档必须走「协作人确认 → 负责人提交 → 审核人通过」。要那批请另开一支。

幂等
----
- 已有 ≥1 条内容版本的材料**不再重复填写**（避免每跑一次多一条 revision）；
- `auto_archive_due` 自带幂等（提交后 `finalized`，下轮不再命中）。

用法（**默认 dry-run**）
------------------------

    # 看会动哪些（不写库）
    python scripts/archive_demo_maintenance.py --years 2024,2025,2026
    # 落库
    python scripts/archive_demo_maintenance.py --years 2024,2025,2026 --apply
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.archive import Archive  # noqa: E402
from app.models.form import ArchiveForm, ArchiveFormField, ArchiveFormVersion  # noqa: E402
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.repositories import identity_repository  # noqa: E402

#: 占位内容：文本字段一律填这句（**不假装是真实数据**，一眼能看出是演示内容）。
PLACEHOLDER_TEXT = "示例内容"
#: 占位内容：数字字段。
PLACEHOLDER_NUMBER = 1

DEFAULT_TODAY = "2028-01-01"


def build_content(form_type: str, fields: list[Any]) -> dict[str, Any]:
    """按表类型与字段规格造**占位内容**（纯函数，便于离线复算）。

    - `matrix` → `{"cells": {"<行>__<列>": 值}}`（与 `form_service.validate_content` 同口径）；
      只填**叶子格**，`auto_compute` 的合计 / 百分比由服务端重算（`compute_matrix_cells`）。
    - `repeating` / `semester_table` → `{"rows": [ {…} ]}`（strict 要求 ≥1 行）。
    - 其余（`doc` 等）→ `{key: value}`。

    `attachment` 字段的值由附件表承载，**不进 content**（同 `validate_content` 的跳过规则）。
    """
    specs = [(str(f.key), str(f.field_type), f.options or {}) for f in fields]
    if form_type == "matrix":
        cells: dict[str, Any] = {}
        for key, field_type, options in specs:
            if field_type != "matrix":
                continue
            for row in options.get("rows") or []:
                for column in options.get("columns") or []:
                    cells[f"{row}__{column}"] = PLACEHOLDER_NUMBER
        return {"cells": cells}
    row: dict[str, Any] = {}
    for key, field_type, _options in specs:
        # Phase 154：attachment 字段已退役；历史 fixtures 仍按「不进 content」处理。
        if field_type == "attachment":
            continue
        row[key] = PLACEHOLDER_NUMBER if field_type == "number" else PLACEHOLDER_TEXT
    if form_type in ("repeating", "semester_table"):
        return {"rows": [row]}
    return row


async def _fields_for_form(session: AsyncSession, form_id: int) -> tuple[str, list[Any]]:
    """取该表**启用版本**的字段与表类型。"""
    form = await session.get(ArchiveForm, int(form_id))
    if form is None:
        raise RuntimeError(f"表 {form_id} 不存在")
    version = (
        await session.scalars(
            select(ArchiveFormVersion)
            .where(ArchiveFormVersion.form_id == int(form_id), ArchiveFormVersion.status == 1)
            .order_by(ArchiveFormVersion.version_no.desc())
            .limit(1)
        )
    ).first()
    if version is None:
        raise RuntimeError(f"表 {form_id}（{form.name}）没有启用版本")
    fields = list(
        (
            await session.scalars(
                select(ArchiveFormField)
                .where(ArchiveFormField.version_id == int(version.id))
                .order_by(ArchiveFormField.sort_order.asc(), ArchiveFormField.id.asc())
            )
        ).all()
    )
    return str(form.form_type), fields


async def _revision_count(session: AsyncSession, item_id: int) -> int:
    from app.models.archive import ArchiveRevision

    return int(
        await session.scalar(
            select(func.count()).select_from(ArchiveRevision).where(
                ArchiveRevision.maintenance_item_id == int(item_id)
            )
        )
        or 0
    )


async def fill_one(session: AsyncSession, item: MaintenanceItem) -> str:
    """给一份材料填占位内容；返回动作说明（`filled` / `skip:已有内容` / `skip:无表`）。"""
    from app.schemas.forms import DraftSaveRequest
    from app.services import form_service

    if item.form_id is None or item.form_instance_id is None:
        return "skip:无表或无实例"
    if await _revision_count(session, int(item.id)) > 0:
        return "skip:已有内容"
    user = await identity_repository.get_user_with_roles_permissions(session, int(item.user_id))
    if user is None:
        return "skip:归属人不存在"
    from app.core.auth import build_principal

    form_type, fields = await _fields_for_form(session, int(item.form_id))
    await form_service.save_draft(
        session,
        principal=build_principal(user),
        instance_id=int(item.form_instance_id),
        payload=DraftSaveRequest(content=build_content(form_type, fields)),
    )
    return "filled"


async def run(
    *, apply: bool, years: list[int], today: dt.date, factory: Any = None
) -> int:
    from app.services import maintenance_chain_service

    session_factory = factory or get_session_factory()
    filled = skipped = 0
    async with session_factory() as session:
        items = list(
            (
                await session.scalars(
                    select(MaintenanceItem)
                    .join(Archive, Archive.id == MaintenanceItem.archive_id)
                    .where(
                        Archive.deleted_at.is_(None),
                        Archive.archive_type == "MAINTENANCE",
                        Archive.year.in_(years),
                    )
                    .order_by(MaintenanceItem.id.asc())
                )
            ).all()
        )
        print(f"目标维护材料：{len(items)} 份（学年 {years}）")
        for item in items:
            note = await fill_one(session, item)
            if note == "filled":
                filled += 1
            else:
                skipped += 1
            print(f"  [{note}] item={item.id} archive={item.archive_id}")
        if not apply:
            await session.rollback()
            print(f"\ndry-run：未写库。（将填 {filled} / 跳过 {skipped}）")
            print(f"下一步 --apply 会再调 auto_archive_due(today={today.isoformat()}) 收口三年。")
            return 0
        await session.commit()

    async with session_factory() as session:
        result = await maintenance_chain_service.auto_archive_due(session, today=today)
        await session.commit()
    print(f"\nauto_archive_due(today={today.isoformat()}) → {result}")
    print(f"填写 {filled} 份 / 跳过 {skipped} 份 / 自动归档：{result.get('auto_submitted', 0)} 份")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Phase 132：把三年模拟档案的**维护档案**填内容并推进到已归档（默认 dry-run）"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", dest="apply", action="store_false", help="只打印不写库（默认）")
    group.add_argument("--apply", dest="apply", action="store_true", help="写库")
    parser.set_defaults(apply=False)
    parser.add_argument("--years", default="2024,2025,2026", help="逗号分隔学年")
    parser.add_argument(
        "--today",
        default=DEFAULT_TODAY,
        help=f"传给 auto_archive_due 的「今天」（默认 {DEFAULT_TODAY} —— 为了把 2026 学年也收口）",
    )
    args = parser.parse_args()
    years = [int(x) for x in args.years.replace("，", ",").split(",") if x.strip()]
    today = dt.date.fromisoformat(args.today)
    return asyncio.run(run(apply=bool(args.apply), years=years, today=today))


if __name__ == "__main__":
    raise SystemExit(main())
