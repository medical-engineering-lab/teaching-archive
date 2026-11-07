"""清理存量 `void` 维护档案（Phase 163 收尾）—— **默认 dry-run**。

背景
----
Phase 163 起，「撤销维护档案」= **整档物理删除**（配置 / 材料 / 文件 / 版本 / 审核记录 /
授权行 / 档案本体），不再产生 `archive.status='void'` 的维护档案。
`void` 只剩**项目档案**在用（项目档案的作废行为不变，本脚本**不碰**）。

历史数据里还留着一批 `archive_type='MAINTENANCE' AND status='void'` 的空壳档案 ——
它们既不在「我维护的档案」（状态过滤掉了），也不能再被撤销（撤销必须记 `void` 才叫撤销）。
本脚本把它们按**同一套**撤销核心清掉（`maintenance_chain_service.revoke_maintenance_archive_core`），
不另写级联。

安全约定（写死）
----------------
- **默认 dry-run**：只打印清单，不写库；
- `--apply` **必须**同时给 `--backup <路径>`：先落一份 JSON 清单（archive_no / materials /
  files / assignment_ids），再逐条删；
- 逐条独立事务：一条失败只回滚它自己，记失败数并以退出码 1 结束；
- 同一套撤销核心 → 同样写 `operation_log`（`detail.action='revoke_maintenance_archive'`、
  `detail.source='cleanup_void_script'`、`detail.backup=<路径>`）；
- 只处理 `MAINTENANCE + void + deleted_at IS NULL`，**不删**项目档案、不动用户 / 配置模板；
- 不做定时任务、不在部署时自动跑。

用法
----

    # 1) dry-run（默认）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/cleanup_void_maintenance_archives.py

    # 2) 先在主机 pg_dump（唯一的后悔药）
    docker exec tams-prod-postgres-1 pg_dump -U tams -Fc tams > /root/tams-pre-void-<ts>.dump

    # 3) 正式清理（清单同时写到备份路径）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/cleanup_void_maintenance_archives.py --apply \\
      --backup /data/storage/void-cleanup-<ts>.json

退出码：dry-run 恒 `0`；`--apply` 有失败行 → `1`；参数缺失 → `2`。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402

from app.core.auth import Principal  # noqa: E402
from app.core.database import get_session_factory  # noqa: E402
from app.models.archive import (  # noqa: E402
    Archive,
    ArchiveRevision,
    ArchiveVersion,
)
from app.models.enums import ArchiveStatus, ArchiveType, DataScope  # noqa: E402
from app.models.form import ArchiveFormAttachment  # noqa: E402
from app.models.maintenance import MaintenanceAssignment, MaintenanceItem  # noqa: E402
from app.models.user import Role, User, UserRole  # noqa: E402
from app.services import maintenance_chain_service as mcs  # noqa: E402

SOURCE = "cleanup_void_script"
REASON = "Phase 163：存量 void 维护档案按「撤销 = 全删」清理"


@dataclass
class VoidArchive:
    archive_id: int
    archive_no: str
    name: str
    materials: int
    files: int
    assignments: list[int]


async def resolve_operator(session: Any) -> Principal:  # noqa: ANN401
    """审计要有真实操作人（`operation_log.user_id` 有 FK）。

    优先取持 `SUPER_ADMIN` 的第一个账号；没有就取 id 最小的账号。
    审计里另有 `detail.source='cleanup_void_script'` + `backup` 路径，能区分出这不是人工操作。
    """
    stmt = (
        select(User.id, User.username, User.real_name)
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(Role.code == "SUPER_ADMIN")
        .order_by(User.id.asc())
        .limit(1)
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        row = (
            await session.execute(
                select(User.id, User.username, User.real_name).order_by(User.id.asc()).limit(1)
            )
        ).first()
    if row is None:
        raise SystemExit("✗ 库里没有可用的操作人账号，无法写审计；请先初始化用户")
    return Principal(
        user_id=int(row[0]),
        username=str(row[1]),
        real_name=str(row[2]),
        college_id=None,
        department_id=None,
        permissions=frozenset(),
        data_scope=DataScope.ALL,
        is_super=True,
    )


async def build_targets(session: Any) -> list[VoidArchive]:  # noqa: ANN401
    """列出 `MAINTENANCE + void` 的维护档案（含材料数 / 文件数 / 配置 id）。"""
    archives = list(
        (
            await session.scalars(
                select(Archive)
                .where(
                    Archive.archive_type == str(ArchiveType.MAINTENANCE),
                    Archive.status == str(ArchiveStatus.VOID),
                    Archive.deleted_at.is_(None),
                )
                .order_by(Archive.id.asc())
            )
        ).all()
    )
    out: list[VoidArchive] = []
    for archive in archives:
        archive_id = int(archive.id)
        materials = int(
            await session.scalar(
                select(func.count())
                .select_from(MaintenanceItem)
                .where(MaintenanceItem.archive_id == archive_id)
            )
            or 0
        )
        assignment_ids = [
            int(r)
            for r in (
                await session.scalars(
                    select(MaintenanceAssignment.id)
                    .join(MaintenanceItem, MaintenanceItem.assignment_id == MaintenanceAssignment.id)
                    .where(MaintenanceItem.archive_id == archive_id)
                    .distinct()
                )
            ).all()
            if r is not None
        ]
        version_file_ids = int(
            await session.scalar(
                select(func.count())
                .select_from(ArchiveVersion)
                .join(ArchiveRevision, ArchiveRevision.pdf_version_id == ArchiveVersion.id)
                .where(ArchiveRevision.archive_id == archive_id)
            )
            or 0
        )
        attachments = int(
            await session.scalar(
                select(func.count())
                .select_from(ArchiveFormAttachment)
                .join(
                    MaintenanceItem,
                    MaintenanceItem.id == ArchiveFormAttachment.maintenance_item_id,
                )
                .where(MaintenanceItem.archive_id == archive_id)
            )
            or 0
        )
        out.append(
            VoidArchive(
                archive_id=archive_id,
                archive_no=str(getattr(archive, "archive_no", "") or ""),
                name=str(getattr(archive, "name", "") or ""),
                materials=materials,
                files=version_file_ids + attachments,
                assignments=sorted(assignment_ids),
            )
        )
    return out


def write_manifest(targets: list[VoidArchive], path: str) -> str:
    payload = {
        "generated_at": dt.datetime.now(tz=dt.UTC).isoformat(),
        "source": SOURCE,
        "count": len(targets),
        "archives": [asdict(t) for t in targets],
    }
    Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


async def apply_one(factory: Any, target: VoidArchive, *, backup: str) -> tuple[bool, str]:  # noqa: ANN401
    """**单档独立事务**：复查状态后走统一撤销核心（与页面「撤销」同一个函数）。"""
    async with factory() as session:
        archive = await session.get(Archive, int(target.archive_id))
        if archive is None or getattr(archive, "deleted_at", None) is not None:
            return False, "档案已不存在（幂等跳过）"
        if str(getattr(archive, "archive_type", "") or "") != str(ArchiveType.MAINTENANCE):
            return False, "不是维护档案（跳过）"
        if str(getattr(archive, "status", "") or "") != str(ArchiveStatus.VOID):
            return False, f"状态已不是 void（{getattr(archive, 'status', None)}），跳过"
        principal = await resolve_operator(session)
        result = await mcs.revoke_maintenance_archive_core(
            session,
            principal=principal,
            archive=archive,
            reason=f"{REASON}；backup={backup}",
            meta={"request_ip": None, "user_agent": SOURCE},
            source=SOURCE,
        )
        await session.commit()
        return True, (
            f"已删：材料 {result['materials']} 份 / 配置 {result['assignments']} 条 / "
            f"物理文件 {result['files_removed']} 个"
        )


async def run(  # noqa: ANN401
    *,
    apply: bool,
    backup: str | None = None,
    factory: Any = None,
    manifest: str | None = None,
) -> int:
    if apply and not backup:
        print("✗ --apply 必须同时给 --backup <路径>（先落清单再删）")
        return 2

    factory = factory or get_session_factory()
    async with factory() as session:
        targets = await build_targets(session)
        await session.rollback()  # dry-run 绝不落库

    print(f"待清理的 void 维护档案：{len(targets)} 份")
    print(f"已导出清单：{write_manifest(targets, manifest or 'void_cleanup_manifest.json')}")
    if not targets:
        print("没有存量 void 维护档案 → 目标集已归零。")
        return 0

    total_materials = 0
    total_files = 0
    for t in targets:
        total_materials += t.materials
        total_files += t.files
        print(
            f"  archive={t.archive_id} no={t.archive_no} 《{t.name}》"
            f" materials={t.materials} files={t.files} assignments={t.assignments}"
        )
    print()
    print(f"合计：材料 {total_materials} 份 / 文件约 {total_files} 个")

    if not apply:
        print("dry-run 结束（未写库）。")
        print("核对清单无误后加 --apply --backup <路径> 执行（会**物理删除**，不可恢复）。")
        return 0

    removed = 0
    failed = 0
    for t in targets:
        try:
            ok, note = await apply_one(factory, t, backup=backup or "")
        except Exception as exc:  # noqa: BLE001 - 单档失败不影响其它档
            print(f"  ✗ archive={t.archive_id} 失败（该档已回滚）：{type(exc).__name__}: {exc}")
            failed += 1
            continue
        if ok:
            removed += 1
            print(f"  ✓ archive={t.archive_id} {note}")
        else:
            print(f"  - archive={t.archive_id} 跳过：{note}")

    async with factory() as session:
        left = len(await build_targets(session))
        await session.rollback()
    print()
    print(f"已清理：{removed} 份；跳过/失败：{failed} 份；复查剩余：{left} 份")
    return 1 if failed else 0


def main() -> int:  # noqa: ANN201
    parser = argparse.ArgumentParser(
        description="Phase 163：清理存量 void 维护档案（整档物理删除；默认 dry-run）"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", dest="apply", action="store_false", help="只打印不写库（默认）")
    group.add_argument("--apply", dest="apply", action="store_true", help="真删（必须带 --backup）")
    parser.set_defaults(apply=False)
    parser.add_argument("--backup", default=None, help="清单 / 备份落地路径（--apply 必填）")
    parser.add_argument("--manifest", default=None, help="dry-run 清单输出路径（默认当前目录）")
    args = parser.parse_args()
    return asyncio.run(
        run(apply=bool(args.apply), backup=args.backup, manifest=args.manifest)
    )


if __name__ == "__main__":
    raise SystemExit(main())
