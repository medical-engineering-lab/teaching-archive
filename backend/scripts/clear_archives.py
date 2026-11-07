"""档案域清理脚本（Phase 124 阶段 1）—— **只清档案域，不动组织 / 用户 / 栏目 / 表目录 / 权限 / 配置**。

用途
----
给「三年模拟档案」这类演示数据腾出干净的档案域：清空后 `archive` 归 0，再跑
`seed_three_year_demo_archives.py --apply` 得到**可预期**的规模（3 学年 × 50 份 = 150 档案）。

删除顺序的**依据（2026-10-16 线上实测 FK 图，不是估算）**
--------------------------------------------------------
`docker exec tams-prod-postgres-1 psql ... ` 查 `information_schema` 得到的两类硬约束：

* **环（必须显式断，共 2 个）** —— 都经由 `archive` 的两个可空指针：
    - `archive.current_version_id → archive_version`（SET NULL）× `archive_version.archive_id → archive`
    - `archive.maintenance_item_id  → maintenance_item`（SET NULL）× `maintenance_item.archive_id → archive`
  ⇒ 第 ① 步先把 `archive` 的这两个指针置 NULL 断环
  （严格说 SET NULL 会兜住，但显式断环让顺序不依赖「谁先谁后」）。
* **`archive_file` 被 2 条 RESTRICT 钉住（真正常见的坑）**：
    - `archive_version.file_id          → archive_file` **RESTRICT**
    - `archive_member_attachment.file_id → archive_file` **RESTRICT**
  ⇒ `archive_file` **必须晚于** `archive_version`（⑥）与 `archive_member_attachment`（②）。
  其余指向 `archive_file` 的两条（`archive_file.source_file_id`、`archive_version.pdf_file_id`）
  是 SET NULL，不构成阻塞。

> 任务书里那句「含 3 个环」与实测不符：**真实只有 2 个环**，
> 其余顺序要求是 **RESTRICT 边**驱动的，不是环。此处按实测写死。

规模口径（**一条实测 SQL 的结论，不是估算**）
--------------------------------------------
```sql
-- 一份档案 ──1:1── 一张表；──1:N── N 份材料（N = 该表负责人数）
select a.archive_type, count(distinct a.id) archives, count(m.id) materials,
       count(distinct m.form_id) forms
from archive a left join maintenance_item m on m.archive_id = a.id group by 1;
-- 2026-10-16 线上：MAINTENANCE 25 档 / 30 材料（21 档是 1 表×1 人）；PROJECT 25 档 / 71 材料（21 档是 1 表×3 人）
```
清空前基线 count（2026-10-16 实测，与开工单给的 8 项**逐项吻合**）：
`archive 50 / maintenance_item 101 / archive_form_instance 137 / archive_form_attachment 14 /
archive_file 128 / archive_version 118 / archive_revision 187 / archive_member 67`。

用法（**默认 dry-run**）
------------------------

    # 1) dry-run（默认）：逐表打印「将删 N 行」，不写库
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/clear_archives.py

    # 2) 先在**主机**上 pg_dump（唯一的后悔药）
    docker exec tams-prod-postgres-1 pg_dump -U tams -Fc tams > /root/tams-pre-seed-<ts>.dump

    # 3) ⚠️ 生产 backend 容器**没有主机 bind mount**（compose 里只有具名卷 storage-data），
    #    所以 /root 下那份 dump 容器内**看不见**。要让脚本自检通过，把 dump 放进
    #    backend 可见的卷，例如：
    docker exec tams-prod-postgres-1 pg_dump -U tams -Fc tams \\
      | docker exec -i tams-prod-backend-1 sh -c 'cat > /data/storage/tams-pre-seed-<ts>.dump'
    # 4) 正式清理（必须给 --dump-file，且文件必须存在且非空）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/clear_archives.py --apply --dump-file /data/storage/tams-pre-seed-<ts>.dump

安全约定
--------
- **默认 dry-run**，必须显式 `--apply` 才写库；`--apply` 必须先过 `--dump-file` 自检；
- **逐表显式 DELETE**（不用 CASCADE）—— 为的是**每表可报数、可验证**；
- **不做 `DROP TABLE` / 不重建库**，只删数据行；组织 / 用户 / 栏目 / 表目录 / 权限 / 系统配置全保留；
- **物理文件只登记不清**（清完成孤儿 → 交给既有的 `scripts/cleanup_orphans.py`，另批）；
- 退出码：dry-run 恒 `0`；`--apply` 有失败即 `1`；缺 dump / 参数不合法 → `2`。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402

#: 会话工厂类型（与 `seed_three_year_demo_archives.py` 同一写法）：
#: `factory()` 返回一个可 `async with` 的会话上下文；测试可注入假工厂。
Factory = async_sessionmaker[AsyncSession]

# --------------------------------------------------------------------------- 口径（写死）

#: 断环语句：`archive` 的两个可空指针 —— 它们与子表的 `archive_id` 互指，构成 2 个环。
BREAK_CYCLES_SQL = "UPDATE archive SET current_version_id = NULL, maintenance_item_id = NULL"
BREAK_CYCLES_TABLE = "archive"
BREAK_CYCLES_COND = "current_version_id IS NOT NULL OR maintenance_item_id IS NOT NULL"

#: 删除步骤：**顺序即外键安全顺序**（实测依据见文件头）。一条步骤可含多张表，
#: 但**每张表单独一条 DELETE**，保证每条都能独立报数。
DELETE_STEPS: list[tuple[str, list[str]]] = [
    ("② 附件成员关联", ["archive_member_attachment"]),
    ("③ 材料/实例附件", ["archive_form_attachment"]),
    ("④ 表单 PDF / 表单数据", ["archive_form_pdf", "archive_form_data"]),
    ("⑤ 修订记录", ["archive_revision"]),
    ("⑥ 版本（引用 archive_file，RESTRICT ⇒ 必须早于 ⑦）", ["archive_version"]),
    ("⑦ 文件（被 ② 与 ⑥ 以 RESTRICT 钉住）", ["archive_file"]),
    ("⑧ 维护项 / 材料", ["maintenance_item"]),
    ("⑨ 表单实例", ["archive_form_instance"]),
    ("⑩ 成员 / 查看授权 / 审核记录", ["archive_member", "archive_view_grant", "review_record"]),
    ("⑪ 档案", ["archive"]),
]

#: 只登记不动的表 —— 各有各的理由（禁止顺手扩大清理面）。
REGISTER_ONLY: list[tuple[str, str]] = [
    ("maintenance_assignment", "维护配置行：**无 archive_id 列**，无法按档案界定；且保留它反而让 seed 的\n"
                               "「复活既有配置」通道可用（create_assignments 会复用同 (user, form) 的旧配置行）"),
    ("task_batch", "项目批次：档案的**父级**（`archive.project_id → task_batch` 是 SET NULL），属「任务域」"),
    ("department_task", "学院下发任务：属「任务域」，且 `maintenance_assignment.department_task_id` 指向它"),
]

PRESERVED_TABLES = [
    "archive_category",
    "archive_form",
    "archive_form_version",
    "archive_annual_task",
    "archive_annual_task_item",
    "sys_user",
    "sys_role",
    "department",
    "academic_year",
]


# --------------------------------------------------------------------------- 计数


async def _count(session: AsyncSession, table: str, where: str | None = None) -> int:
    sql = f"SELECT count(*) FROM {table}"  # noqa: S608 - 表名来自本文件的字面量清单
    if where:
        sql = f"{sql} WHERE {where}"
    return int(await session.scalar(text(sql)) or 0)


async def _table_exists(session: AsyncSession, table: str) -> bool:
    found = await session.scalar(
        text("SELECT to_regclass(:name)"), {"name": f"public.{table}"}
    )
    return found is not None


async def collect_counts(session: AsyncSession) -> list[tuple[str, int]]:
    """dry-run 的逐表计数（只读）。"""
    rows: list[tuple[str, int]] = [
        (
            f"{BREAK_CYCLES_TABLE}（置 NULL：{BREAK_CYCLES_COND}）",
            await _count(session, BREAK_CYCLES_TABLE, BREAK_CYCLES_COND),
        )
    ]
    for _label, tables in DELETE_STEPS:
        for table in tables:
            rows.append((table, await _count(session, table)))
    return rows


# --------------------------------------------------------------------------- 执行


async def run_dry(session: AsyncSession) -> int:
    counts = await collect_counts(session)
    print("=" * 78)
    print("dry-run：**未写库**。以下为「按 FK 安全顺序」的逐表影响面")
    print("=" * 78)
    total = 0
    for name, n in counts:
        # ⚠️ 判据必须带「（」—— 否则 `archive_member_attachment` / `archive_file` 等
        #    以 `archive` 开头的表名都会被误标成「置 NULL」（它们其实是 DELETE）。
        flag = "→ 置 NULL" if name.startswith(f"{BREAK_CYCLES_TABLE}（") else "将删"
        print(f"  {flag:>8} {n:>6} 行  {name}")
        total += n
    print("-" * 78)
    print(f"  {'合计':>8} {total:>6} 行")
    print()
    await _print_registered(session)
    await _print_files_note(session)
    print()
    print("dry-run 结束（未写库）。确认无误后：先 pg_dump，再 --apply --dump-file <容器可见路径>。")
    return 0


async def _print_registered(session: AsyncSession) -> None:
    print("登记（**本轮不动**）：")
    for table, why in REGISTER_ONLY:
        exists = await _table_exists(session, table)
        n = await _count(session, table) if exists else -1
        mark = f"{n:>6} 行" if exists else "  表不存在"
        print(f"  {mark}  {table}")
        for line in why.splitlines():
            print(f"            · {line}")
    print()
    print("保留（不在档案域内）：")
    for table in PRESERVED_TABLES:
        exists = await _table_exists(session, table)
        n = await _count(session, table) if exists else -1
        mark = f"{n:>6} 行" if exists else "  表不存在"
        print(f"  {mark}  {table}")


async def _print_files_note(session: AsyncSession) -> None:
    files = await _count(session, "archive_file")
    roots: list[str] = []
    try:
        from app.core.config import get_settings

        roots.append(str(get_settings().STORAGE_ROOT))
    except Exception:  # noqa: BLE001 - 取不到配置只影响展示
        roots.append("(未取到 STORAGE_ROOT)")
    print()
    print("物理文件（**只登记不清**）：")
    print(f"  archive_file 行数 = {files} ⇒ 清完这些行在 storage 里成为孤儿对象")
    print(f"  storage 根目录 = {', '.join(roots)}")
    print("  清理孤儿走既有脚本（另批）：python scripts/cleanup_orphans.py --dry-run")


def _check_dump(dump_file: str | None) -> str | None:
    """`--apply` 的 dump 自检：返回错误说明；通过返回 None。

    ⚠️ 生产 backend 容器**没有主机 bind mount**，`/root/*.dump`（主机路径）在容器内看不见；
    请把 dump 落到容器可见的路径（推荐 `/data/storage/`，该具名卷已挂给 backend）。
    """
    if not dump_file:
        return (
            "缺少 --dump-file：--apply 前必须先 pg_dump。\n"
            "    主机侧（写 /root）:\n"
            "      docker exec tams-prod-postgres-1 pg_dump -U tams -Fc tams > /root/tams-pre-seed-<ts>.dump\n"
            "    容器可见（推荐，脚本才自检得到）:\n"
            "      docker exec tams-prod-postgres-1 pg_dump -U tams -Fc tams \\\n"
            "        | docker exec -i tams-prod-backend-1 sh -c 'cat > /data/storage/tams-pre-seed-<ts>.dump'"
        )
    path = Path(dump_file)
    if not path.exists():
        return (
            f"--dump-file 指向的文件不存在：{dump_file}\n"
            "    ⚠️ 容器内只能看到**容器可访问**的路径（无主机 bind mount）。"
            "若 dump 写的是主机 /root，请按上面第 2 条命令重做一份到 /data/storage/。"
        )
    if path.stat().st_size <= 0:
        return f"--dump-file 指向的文件为空：{dump_file}（dump 未成功，拒绝继续）"
    return None


async def run_apply(session: AsyncSession, dump_file: str) -> int:
    print("=" * 78)
    print("⚠️  apply：**写库**。按 FK 安全顺序逐表 DELETE（每表独立事务、逐表报数）")
    print(f"    dump 自检通过：{dump_file}")
    print("=" * 78)
    failures = 0
    done: list[tuple[str, int]] = []

    # ① 断环
    try:
        result = await session.execute(text(BREAK_CYCLES_SQL))
        await session.commit()
        n = int(result.rowcount or 0)
        done.append((f"{BREAK_CYCLES_TABLE}（置 NULL）", n))
        print(f"  ✓ ① {BREAK_CYCLES_TABLE}：置 NULL {n} 行")
    except Exception as exc:  # noqa: BLE001 - 脚本入口要给出可读失败原因
        await session.rollback()
        failures += 1
        print(f"  ✗ ① 断环失败：{type(exc).__name__}: {exc}")
        _print_partial(done)
        return 1

    # ②..⑪ 逐表 DELETE（每表一个事务）
    for label, tables in DELETE_STEPS:
        for table in tables:
            try:
                result = await session.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - 表名字面量
                await session.commit()
                n = int(result.rowcount or 0)
                done.append((table, n))
                print(f"  ✓ {label} → {table}：删 {n} 行")
            except Exception as exc:  # noqa: BLE001 - 单表失败即停
                await session.rollback()
                failures += 1
                print(f"  ✗ {label} → {table} 失败：{type(exc).__name__}: {exc}")
                print("    已停下（不再继续后续表）。")
                _print_partial(done)
                print(
                    "    ⚠️ 目录处于**部分清理**状态，请用阶段 0 的 dump 执行 pg_restore 回滚：\n"
                    f"      pg_restore -U tams -d tams --clean --if-exists {dump_file}"
                )
                return 1

    print("-" * 78)
    _print_partial(done)
    print("清理完成。请接着跑 seed_three_year_demo_archives.py --dry-run 核对规模。")
    return 0


def _print_partial(done: list[tuple[str, int]]) -> None:
    total = sum(n for _t, n in done)
    print(f"  已完成 {len(done)} 步 / 合计 {total} 行：")
    for name, n in done:
        print(f"    - {name}: {n}")


async def run(*, apply: bool, dump_file: str | None, factory: Factory | None = None) -> int:
    setup_logging("WARNING", False)
    if apply:
        problem = _check_dump(dump_file)
        if problem:
            print("=" * 78)
            print("拒绝 --apply：dump 自检未通过")
            print("=" * 78)
            print(f"  {problem}")
            return 2
    factory = factory or get_session_factory()
    async with factory() as session:
        if not apply:
            code = await run_dry(session)
            await session.rollback()
            return code
        return await run_apply(session, str(dump_file))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Phase 124 阶段 1：清理档案域（默认 dry-run；组织/用户/栏目/表目录/权限/配置保留）"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", dest="apply", action="store_false", help="只打印不写库（默认）")
    group.add_argument("--apply", dest="apply", action="store_true", help="写库；必须先 pg_dump")
    parser.set_defaults(apply=False)
    parser.add_argument(
        "--dump-file",
        default=None,
        help="pg_dump 产物路径（**容器可见**，推荐 /data/storage/*.dump）；--apply 必填且自检",
    )
    args = parser.parse_args()
    return asyncio.run(run(apply=bool(args.apply), dump_file=args.dump_file))


if __name__ == "__main__":
    raise SystemExit(main())
