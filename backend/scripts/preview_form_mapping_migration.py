"""Phase 208 只读预览：`0064_form_pdf_mapping_consistency` 会改哪些东西。

**这是 dry-run，只 SELECT，不写库。** 生产执行顺序（`docs/phase208-form-pdf-mapping-consistency.md` §六）：

```text
1. python scripts/preview_form_mapping_migration.py   ← 本脚本
2. 备份数据库
3. 部署后端
4. alembic upgrade head                               ← 真正执行 0064
5. 部署前端 / 抽查填值 PDF
```

用法（backend 目录下）::

    python scripts/preview_form_mapping_migration.py            # 打印清单
    python scripts/preview_form_mapping_migration.py --json     # 机器可读
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from app.services.form_field_layout import field_bindings  # noqa: E402

_FORM_21_2_LABELS = {
    "project": "科研项目名称",
    "leader": "指导教师",
    "members": "学生名单",
    "period": "起止时间",
}
_FORM_21_2_REMOVED = ("level", "remark")
_FORM_77_REMOVED = ("plan",)
_FORM_55_KEYS = ("c1",)


async def _collect() -> dict[str, Any]:
    from app.core.database import get_session_factory

    factory = get_session_factory()
    report: dict[str, Any] = {"form_77": {}, "form_21_2": {}, "form_55": {}}

    async with factory() as session:
        # ---- 表 77 -------------------------------------------------------- #
        rows = (
            await session.execute(
                text(
                    """
                    SELECT v.version_no, f.key
                    FROM archive_form_field f
                    JOIN archive_form_version v ON v.id = f.version_id
                    JOIN archive_form a ON a.id = v.form_id
                    WHERE a.form_no = '77' AND f.key = ANY(:keys)
                    ORDER BY v.version_no, f.key
                    """
                ),
                {"keys": [*field_bindings("77"), *_FORM_77_REMOVED]},
            )
        ).all()
        plan_rows = [row for row in rows if row[1] in _FORM_77_REMOVED]
        with_plan = (
            await session.execute(
                text(
                    """
                    SELECT count(*) FROM archive_form_data d
                    JOIN archive_form_instance i ON i.id = d.instance_id
                    JOIN archive_form f ON f.id = i.form_id
                    WHERE f.form_no = '77' AND d.content ? 'plan'
                    """
                )
            )
        ).scalar_one()
        report["form_77"] = {
            "write_bindings": {key: value for key, value in field_bindings("77").items()},
            "delete_field_rows": len(plan_rows),
            "delete_field_versions": sorted({int(row[0]) for row in plan_rows}),
            "instances_with_content_plan": int(with_plan),
        }

        # ---- 表 21-2 ------------------------------------------------------ #
        rows = (
            await session.execute(
                text(
                    """
                    SELECT v.version_no, f.key, f.label
                    FROM archive_form_field f
                    JOIN archive_form_version v ON v.id = f.version_id
                    JOIN archive_form a ON a.id = v.form_id
                    WHERE a.form_no = '21-2' AND f.key = ANY(:keys)
                    ORDER BY v.version_no, f.key
                    """
                ),
                {"keys": [*_FORM_21_2_LABELS, *_FORM_21_2_REMOVED]},
            )
        ).all()
        relabel = [
            {"version_no": int(row[0]), "key": row[1], "from": row[2], "to": _FORM_21_2_LABELS[row[1]]}
            for row in rows
            if row[1] in _FORM_21_2_LABELS
        ]
        removed = [row for row in rows if row[1] in _FORM_21_2_REMOVED]
        report["form_21_2"] = {
            "relabel": relabel,
            "delete_field_rows": len(removed),
            "delete_field_versions": sorted({int(row[0]) for row in removed}),
        }

        # ---- 表 55 -------------------------------------------------------- #
        from app.services.form_pdf_service import (
            LEGACY_ROWS_KEY,
            normalize_legacy_doc_content,
        )

        form_type = (
            await session.execute(text("SELECT form_type FROM archive_form WHERE form_no = '55'"))
        ).scalar_one_or_none()
        data_rows = (
            await session.execute(
                text(
                    """
                    SELECT d.id, d.instance_id, d.content
                    FROM archive_form_data d
                    JOIN archive_form_instance i ON i.id = d.instance_id
                    JOIN archive_form f ON f.id = i.form_id
                    WHERE f.form_no = '55'
                    ORDER BY d.id
                    """
                )
            )
        ).all()
        merges: list[dict[str, Any]] = []
        for row in data_rows:
            content = row[2] if isinstance(row[2], dict) else {}
            patched = normalize_legacy_doc_content(content, keys=list(_FORM_55_KEYS))
            if patched is content:
                continue
            original_rows = content.get("rows") or []
            values = [
                str(item.get("c1") or "").strip()
                for item in original_rows
                if isinstance(item, dict)
            ]
            merges.append(
                {
                    "data_id": int(row[0]),
                    "instance_id": int(row[1]),
                    "rows": len(original_rows),
                    "distinct": len([value for value in dict.fromkeys(values) if value]),
                    "c1_chars": len(str(patched.get("c1") or "")),
                    "legacy_rows_key": LEGACY_ROWS_KEY in patched,
                }
            )
        report["form_55"] = {
            "current_form_type": form_type,
            "target_form_type": "doc",
            "instances_total": len(data_rows),
            "instances_to_normalize": len(merges),
            "merges": merges,
        }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Phase 208 迁移只读预览（不写库）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()

    report = asyncio.run(_collect())
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return

    print("== 0064_form_pdf_mapping_consistency 只读预览 ==")
    form77 = report["form_77"]
    print("\n[表 77]")
    for key, binding in form77["write_bindings"].items():
        print(f"  写入绑定 {key} → table[{binding['table_index']}] ({binding['row']},{binding['column']})")
    print(f"  删除字段定义行：{form77['delete_field_rows']} 行（版本 {form77['delete_field_versions']}）")
    print(f"  content 里仍有 plan 的实例：{form77['instances_with_content_plan']} 条（不删，仅停止展示/打印）")

    form212 = report["form_21_2"]
    print("\n[表 21-2]")
    for item in form212["relabel"]:
        print(f"  v{item['version_no']} {item['key']}: 「{item['from']}」 → 「{item['to']}」")
    print(f"  删除字段定义行：{form212['delete_field_rows']} 行（版本 {form212['delete_field_versions']}）")

    form55 = report["form_55"]
    print("\n[表 55]")
    print(f"  form_type：{form55['current_form_type']} → {form55['target_form_type']}")
    print(f"  实例总数 {form55['instances_total']}，需要归一化 {form55['instances_to_normalize']} 条")
    for merge in form55["merges"]:
        print(
            f"    instance {merge['instance_id']}: rows={merge['rows']} "
            f"→ 合并后 {merge['distinct']} 段 / c1 {merge['c1_chars']} 字"
            f"{'（保留 _legacy_rows）' if merge['legacy_rows_key'] else ''}"
        )
    print("\n（只读预览结束，未写入任何数据）")


if __name__ == "__main__":
    main()
