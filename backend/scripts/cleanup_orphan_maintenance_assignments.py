"""清「孤儿维护配置」—— `maintenance_assignment` 在、`maintenance_item` 不在（Phase 153 B2）。

定义（写死）：

    孤儿 = maintenance_assignment 存在 **且** 该 `assignment_id` 名下**没有任何** maintenance_item

这类配置在界面上没有任何材料可承载，只会让「维护档案配置」列表里出现永远停在
「待维护」的死行（教师点进去也无处可填）。

写入口径（写死）：

- **默认 dry-run**；输出 `assignment_id / user / form_id / year / status / created_at`；
- `--apply` **必须**显式给 `--ids 1,2,3` 或 `--all-orphans`（禁止隐式全表删除）；
- `--apply` **必须**同时给 `--backup <路径>`（备份落地路径，写进 operation_log）；
- 逐行独立事务：一行失败只回滚该行；每行写 `operation_log`（`orphan_assignment_removed`）；
- 删除前**复查**该配置名下仍无材料（幂等：重复执行第二次直接跳过）；
- **不删** archive、不删文件、不删用户、不动物理磁盘。

用法：

    # dry-run（默认，只读 + 导出清单）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/cleanup_orphan_maintenance_assignments.py
    # 备份后按清单删除
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/cleanup_orphan_maintenance_assignments.py --apply --all-orphans \\
      --backup /root/tams-pre-cleanup-20261018.dump

退出码：dry-run 恒 `0`；`--apply` 存在失败行 → `1`；参数缺失 → `2`。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.maintenance import MaintenanceAssignment, MaintenanceItem  # noqa: E402
from app.repositories import audit_repository  # noqa: E402

CLEANUP_OPERATION = "orphan_assignment_removed"
CLEANUP_USERNAME = "system:cleanup-orphan-assignment"
LOG_MODULE = "maintenance"
LOG_TARGET_TYPE = "maintenance_assignment"

MANIFEST_DEFAULT_NAME = "cleanup_orphan_maintenance_assignments_manifest.json"


# --------------------------------------------------------------------------- 计划


@dataclass
class Orphan:
    assignment_id: int
    user_id: int
    form_id: int | None
    year: int
    term: int
    status: str
    created_at: str | None
    source_type: str | None


def manifest_rows(orphans: list[Orphan]) -> list[dict[str, Any]]:
    return [
        {
            "assignment_id": o.assignment_id,
            "user_id": o.user_id,
            "form_id": o.form_id,
            "year": o.year,
            "term": o.term,
            "status": o.status,
            "created_at": o.created_at,
            "source_type": o.source_type,
        }
        for o in orphans
    ]


def write_manifest(orphans: list[Orphan], path: str | Path) -> str:
    target = Path(path)
    payload = {
        "count": len(orphans),
        "rows": manifest_rows(orphans),
    }
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return str(target)


def parse_ids(raw: str) -> list[int]:
    """`--ids 1,2, 3` → `[1, 2, 3]`（去空、去重、保序）。"""
    out: list[int] = []
    for chunk in raw.replace("，", ",").split(","):
        text = chunk.strip()
        if not text:
            continue
        value = int(text)
        if value not in out:
            out.append(value)
    return out


# --------------------------------------------------------------------------- IO


def _orphan_select() -> Any:  # noqa: ANN401
    linked = select(MaintenanceItem.assignment_id).where(
        MaintenanceItem.assignment_id.is_not(None)
    )
    return (
        select(MaintenanceAssignment)
        .where(MaintenanceAssignment.id.not_in(linked))
        .order_by(MaintenanceAssignment.id)
    )


async def build_orphans(session: Any) -> list[Orphan]:  # noqa: ANN401
    """只读盘点：没有被任何 item 引用的配置。"""
    rows = list((await session.execute(_orphan_select())).scalars().all())
    orphans: list[Orphan] = []
    for row in rows:
        created = getattr(row, "created_at", None)
        orphans.append(
            Orphan(
                assignment_id=int(row.id),
                user_id=int(row.user_id),
                form_id=int(row.form_id) if row.form_id else None,
                year=int(row.year),
                term=int(row.term),
                status=str(row.status),
                created_at=str(created) if created is not None else None,
                source_type=getattr(row, "source_type", None),
            )
        )
    return orphans


async def apply_one(
    factory: Any,  # noqa: ANN401
    orphan: Orphan,
    *,
    backup: str,
) -> tuple[bool, str]:
    """**单行独立事务**：复查无材料后删除该配置并写审计。"""
    async with factory() as session:
        assignment = await session.get(MaintenanceAssignment, int(orphan.assignment_id))
        if assignment is None:
            return False, "配置行已不存在（幂等跳过）"
        attached = int(
            await session.scalar(
                select(func.count())
                .select_from(MaintenanceItem)
                .where(MaintenanceItem.assignment_id == int(orphan.assignment_id))
            )
            or 0
        )
        if attached:
            return False, f"复查发现 {attached} 条材料（跳过，已不再是孤儿）"
        await audit_repository.create_operation_log(
            session,
            user_id=None,
            username=CLEANUP_USERNAME,
            module=LOG_MODULE,
            operation_type=CLEANUP_OPERATION,
            target_type=LOG_TARGET_TYPE,
            target_id=int(orphan.assignment_id),
            target_name=f"assignment#{int(orphan.assignment_id)}",
            detail={
                "user_id": orphan.user_id,
                "form_id": orphan.form_id,
                "year": orphan.year,
                "term": orphan.term,
                "status": orphan.status,
                "created_at": orphan.created_at,
                "source_type": orphan.source_type,
                "backup": backup,
                "reason": "maintenance_assignment 存在但 maintenance_item 不存在",
            },
        )
        await session.delete(assignment)
        await session.commit()
        return True, "已删除该孤儿配置（archive / 文件 / 用户均未动）"


async def run(  # noqa: ANN401
    *,
    apply: bool,
    ids: list[int] | None = None,
    all_orphans: bool = False,
    backup: str | None = None,
    factory: Any = None,
    manifest: str | None = None,
) -> int:
    if apply:
        print("=" * 72)
        print("⚠️  --apply 会**删除**生产库里的 maintenance_assignment 行。请确认已备份：")
        print("    docker compose -f docker-compose.prod.yml exec -T db \\")
        print("      pg_dump -U tams -d tams > tams-pre-cleanup-$(date +%Y%m%d%H%M%S).dump")
        print(f"    本次登记的备份路径：{backup}")
        print("=" * 72)

    factory = factory or get_session_factory()
    async with factory() as session:
        orphans = await build_orphans(session)
        await session.rollback()  # dry-run 绝不落库

    print(f"孤儿维护配置（有配置无材料）：{len(orphans)} 条")
    print(
        f"已导出清单：{write_manifest(orphans, manifest or MANIFEST_DEFAULT_NAME)}"
        f"（{len(orphans)} 行）"
    )
    if not orphans:
        print("无孤儿配置 → 目标集已归零。")
        return 0

    by_status: dict[str, int] = {}
    for orphan in orphans:
        by_status[orphan.status] = by_status.get(orphan.status, 0) + 1
        print(
            f"  assignment={orphan.assignment_id} user={orphan.user_id}"
            f" form={orphan.form_id} {orphan.year}/{orphan.term}"
            f" status={orphan.status} created_at={orphan.created_at}"
            f" source={orphan.source_type}"
        )
    print()
    print("按状态汇总：" + "；".join(f"{k} {v} 条" for k, v in sorted(by_status.items())))

    if not apply:
        print("dry-run 结束（未写库）。")
        print("核对清单无误后加 --apply（--ids 1,2,3 或 --all-orphans）+ --backup <路径> 执行。")
        return 0

    targets = orphans if all_orphans else [o for o in orphans if o.assignment_id in (ids or [])]
    if ids:
        missing = sorted(set(ids) - {o.assignment_id for o in orphans})
        if missing:
            print(f"⚠️ 以下 id 不在本次孤儿清单中（跳过）：{missing}")
    if not targets:
        print("✗ 没有匹配的待删行（检查 --ids 是否在清单里）")
        return 1

    removed = 0
    failed = 0
    for orphan in targets:
        try:
            ok, note = await apply_one(factory, orphan, backup=backup or "")
        except Exception as exc:  # noqa: BLE001 - 单行失败不影响其它行
            print(f"  ✗ assignment={orphan.assignment_id} 删除失败（该行已回滚）："
                  f"{type(exc).__name__}: {exc}")
            failed += 1
            continue
        if ok:
            removed += 1
            print(f"  ✓ assignment={orphan.assignment_id} {note}")
        else:
            failed += 1
            print(f"  - assignment={orphan.assignment_id} 跳过：{note}")

    async with factory() as session:
        left = len(await build_orphans(session))
        await session.rollback()
    print()
    print(f"已删除：{removed} 条；跳过/失败：{failed} 条；复查剩余孤儿：{left} 条")
    return 1 if failed else 0


def main() -> int:  # noqa: ANN201
    parser = argparse.ArgumentParser(
        description="Phase 153 B2：清理「有配置无材料」的孤儿维护配置（默认 dry-run）"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", dest="apply", action="store_false", help="只打印不写库（默认）")
    group.add_argument("--apply", dest="apply", action="store_true", help="删除（必须先备份）")
    parser.set_defaults(apply=False)
    parser.add_argument("--ids", default=None, help="按清单删除：逗号分隔的 assignment_id")
    parser.add_argument(
        "--all-orphans",
        dest="all_orphans",
        action="store_true",
        help="删除本次盘点出的**全部**孤儿配置（与 --ids 二选一，必须显式给）",
    )
    parser.add_argument(
        "--backup",
        default=None,
        help="--apply 时必填：本次备份文件的落地路径（写进 operation_log 便于追溯）",
    )
    parser.add_argument(
        "--manifest",
        default=MANIFEST_DEFAULT_NAME,
        help=f"清单导出路径（默认 {MANIFEST_DEFAULT_NAME}）",
    )
    args = parser.parse_args()

    if args.apply:
        if not args.backup:
            print("✗ --apply 必须同时给 --backup <备份路径>（先 pg_dump）", file=sys.stderr)
            return 2
        if bool(args.ids) == bool(args.all_orphans):
            print("✗ --apply 必须**且只能**给 --ids 或 --all-orphans 之一", file=sys.stderr)
            return 2

    ids = parse_ids(args.ids) if args.ids else None
    return asyncio.run(
        run(
            apply=args.apply,
            ids=ids,
            all_orphans=args.all_orphans,
            backup=args.backup,
            manifest=args.manifest,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
