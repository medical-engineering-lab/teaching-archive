# -*- coding: utf-8 -*-
"""Phase 241：给若干张表加一列「佐证内容」（`field_type='attachment'`，只收 PDF）。

用户原话（截图是表81「发表科技论文、译文」的填报页，7 列全是文本）：

> 增加一列佐证内容为上传PDF文件

随后点名要提供佐证的表号（用户写作「档案」，实为**表号**）：

> 其中档案69,70,71,73,74,79-1,79-2,80,81,82,83,84,85-1,85-2都需要提供佐证

口径（用户已确认）：**每行 1 个 PDF / 非必填 / 归档 PDF 显示文件名**。

做的事很小 —— 往 `archive_form_field` 插一行（字段挂版本，不是改表结构，**不需要迁移**）。
默认 **dry-run**，`--apply` 才写；幂等：

- 该版本已有附件列 → 只把列名/提示对齐到目标值（表 81 早前叫「佐证」，本次统一「佐证内容」）；
- 已有同 key 的**非附件**字段 → 不会覆盖，改用自动 key（`col{N+1}`）。

用法：
    bash scripts/_run_with_env.sh backend/scripts/add_evidence_attachment_column.py
    bash scripts/_run_with_env.sh backend/scripts/add_evidence_attachment_column.py --apply
    # 只处理一张表：
    bash scripts/_run_with_env.sh backend/scripts/add_evidence_attachment_column.py --form-no 82 --apply
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys

from sqlalchemy import select, text

sys.path.insert(0, "/mnt/h/档案/backend")

from app.core.database import get_session_factory  # noqa: E402
from app.models.enums import FormFieldType  # noqa: E402
from app.models.form import ArchiveForm, ArchiveFormField, ArchiveFormVersion  # noqa: E402

DEFAULT_FORM_NOS = [
    "69", "70", "71", "73", "74", "79-1", "79-2",
    "80", "81", "82", "83", "85-1", "85-2",
]
DEFAULT_LABEL = "佐证内容"
DEFAULT_NOTE = "论文原文 / 检索证明等佐证，PDF 格式，每行一份"


def _next_key(fields: list[ArchiveFormField]) -> str:
    """自动 key：沿用表内 `col{N}` 命名，取最大 N + 1；没有 colN 形态则用 `evidence`。"""
    numbers = [int(m.group(1)) for f in fields if (m := re.fullmatch(r"col(\d+)", str(f.key)))]
    if numbers:
        return f"col{max(numbers) + 1}"
    if all(str(f.key) != "evidence" for f in fields):
        return "evidence"
    return f"col{len(fields) + 1}"


async def _target_version(session, form_no: str) -> tuple[ArchiveForm, ArchiveFormVersion]:
    form = (
        await session.execute(select(ArchiveForm).where(ArchiveForm.form_no == form_no))
    ).scalar_one_or_none()
    if form is None:
        raise SystemExit(f"找不到表号 {form_no}")
    version = (
        await session.execute(
            select(ArchiveFormVersion)
            .where(ArchiveFormVersion.form_id == int(form.id))
            .order_by(ArchiveFormVersion.version_no.desc())
        )
    ).scalars().first()
    if version is None:
        raise SystemExit(f"表 {form_no} 没有任何版本")
    return form, version


async def _apply_one(
    session,
    *,
    form_no: str,
    label: str,
    note: str,
    key: str | None,
    apply: bool,
) -> dict[str, str]:
    form, version = await _target_version(session, form_no)
    fields = (
        await session.execute(
            select(ArchiveFormField)
            .where(ArchiveFormField.version_id == int(version.id))
            .order_by(ArchiveFormField.sort_order.asc(), ArchiveFormField.id.asc())
        )
    ).scalars().all()
    print(f"\n=== 表 {form_no}「{form.name}」 v{version.version_no}（version_id={version.id}）")
    print("  现有字段：" + "、".join(f"{f.key}:{f.label}({f.field_type})" for f in fields))

    existing = next(
        (f for f in fields if str(f.field_type) == str(FormFieldType.ATTACHMENT)), None
    )
    if existing is not None:
        changed = False
        if str(existing.label) != label:
            print(f"  附件列已存在（key={existing.key}），列名 {existing.label} → {label}")
            existing.label = label
            changed = True
        options = dict(existing.options or {})
        if options.get("accept") != "application/pdf" or options.get("note") != note:
            options.update({"accept": "application/pdf", "max_mb": 20, "note": note})
            existing.options = options
            changed = True
        if not changed:
            print("  附件列已存在且口径一致，跳过（幂等）")
            return {"form_no": form_no, "result": "skipped"}
        if apply:
            session.add(existing)
        print("  已对齐附件列口径" if apply else "  [DRY-RUN] 将对齐附件列口径")
        return {"form_no": form_no, "result": "relabelled" if apply else "dry-relabel"}

    field_key = key or _next_key(fields)
    if any(str(f.key) == field_key for f in fields):
        field_key = _next_key(fields)
    max_sort = max((int(f.sort_order or 0) for f in fields), default=0)
    row = ArchiveFormField(
        version_id=int(version.id),
        key=field_key,
        label=label,
        field_type=str(FormFieldType.ATTACHMENT),
        required=False,
        sort_order=max_sort + 1,
        options={"accept": "application/pdf", "max_mb": 20, "note": note},
    )
    print(
        f"  将新增：key={field_key} label={label} type=attachment "
        f"required=false sort_order={row.sort_order}"
    )
    if not apply:
        return {"form_no": form_no, "result": "dry-add"}
    session.add(row)
    await session.flush()
    print(f"  已写入 archive_form_field id={row.id}")
    return {"form_no": form_no, "result": "added"}


async def main(
    *, form_nos: list[str], key: str | None, label: str, note: str, apply: bool
) -> int:
    factory = get_session_factory()
    results: list[dict[str, str]] = []
    async with factory() as session:
        for form_no in form_nos:
            results.append(
                await _apply_one(
                    session, form_no=form_no, label=label, note=note, key=key, apply=apply
                )
            )
        if apply:
            await session.commit()

        print("\n===== 汇总 =====")
        for item in results:
            print(f"  表 {item['form_no']}: {item['result']}")
        if not apply:
            print("\n[DRY-RUN] 未写入。确认无误后加 --apply。")
            return 0

        print("\n===== 回读（各表当前字段）=====")
        rows = (
            await session.execute(
                text(
                    "select f.form_no, af.key, af.label, af.field_type, af.required, af.sort_order "
                    "from archive_form f "
                    "join archive_form_version v on v.id = ("
                    "  select id from archive_form_version where form_id=f.id "
                    "  order by version_no desc limit 1) "
                    "join archive_form_field af on af.version_id = v.id "
                    "where f.form_no = any(:nos) "
                    "order by f.form_no, af.sort_order, af.id"
                ),
                {"nos": form_nos},
            )
        ).all()
        for r in rows:
            if str(r.field_type) == str(FormFieldType.ATTACHMENT):
                print(
                    f"  表 {r.form_no}: {r.key} {r.label} {r.field_type} "
                    f"req={r.required} sort={r.sort_order}"
                )
        return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--form-no",
        default=",".join(DEFAULT_FORM_NOS),
        help="表号，逗号分隔（默认用户点名的 13 张已存在的表）",
    )
    parser.add_argument("--key", default=None, help="字段 key（缺省自动取 col{N+1}）")
    parser.add_argument("--label", default=DEFAULT_LABEL, help=f"列名（默认 {DEFAULT_LABEL}）")
    parser.add_argument("--note", default=DEFAULT_NOTE, help="填写提示")
    parser.add_argument("--apply", action="store_true", help="真的写入（默认 dry-run）")
    args = parser.parse_args()
    form_nos = [x.strip() for x in args.form_no.split(",") if x.strip()]
    raise SystemExit(
        asyncio.run(
            main(
                form_nos=form_nos,
                key=args.key,
                label=args.label,
                note=args.note,
                apply=args.apply,
            )
        )
    )
