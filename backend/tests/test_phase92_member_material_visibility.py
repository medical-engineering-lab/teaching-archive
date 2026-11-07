"""Phase 92 §I.3（候选 A）：**「我维护的档案」要含「我是成员的项目档案下的材料」**。

症状（`docs/phase92-backlog-fix.md` §I.3.1）：协作人 / 负责人用「+ 新增材料」直建的材料
**没有派发行**（`maintenance_item.assignment_id IS NULL`）；而「我维护的档案」面板
（`MyMaintenancePanel.vue`）消费的 `/maintenance/self/assignments`
（= `list_assignments(force_user_id=...)`）是**外连接 `maintenance_assignment`** 的
**派发行投影** → 这类材料**天然看不见**（教研是负责人也看不到）。

本批在该分支并入**合成行**，口径见 §I.3.2：

- 可见范围：我 **OWNER** → 该档案**全部**材料；我 **CONTRIBUTOR** → **只我自己那条**；
- 排除：材料 `cancelled`、项目档案已归档（`archive.status == 'archived'`）、档案已软删；
- 合成行 `assignment_id = None`（schema 已改可空）；前端据此隐藏「撤销 / 删除记录」；
- 同一 `item_id` 两路命中 → **只出现一次**，且保留**有派发行**的那条。

测试策略（本机无 PostgreSQL，见 `docs/`「门禁」）：纯函数 + **SQL 编译断言**（口径钉死）
+ 短路行为 + 源码装配回归。
"""

from __future__ import annotations

import asyncio
import inspect
import re
from typing import Any

from sqlalchemy.dialects import postgresql

from app.models.enums import ArchiveMemberRole, ArchiveStatus, ArchiveType
from app.schemas.maintenance import MaintenanceAssignmentRow
from app.services import maintenance_chain_service as mcs

USER_ID = 157


# --------------------------------------------------------------------------- #
# 桩：只捕获 `execute` 的语句，不连库
# --------------------------------------------------------------------------- #
class _Result:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return self._rows


class _CaptureSession:
    """记录 `execute` 收到的所有语句（供编译断言）；返回空结果。"""

    def __init__(self, rows: list[Any] | None = None) -> None:
        self.statements: list[Any] = []
        self._rows = rows or []

    async def execute(self, stmt: Any) -> _Result:
        self.statements.append(stmt)
        return _Result(self._rows)


def _sql(**kwargs: Any) -> tuple[str, int]:
    """跑一次 `list_member_project_materials`，返回（单行化 SQL，发起查询次数）。"""
    session = _CaptureSession()
    asyncio.run(mcs.list_member_project_materials(session, user_id=USER_ID, **kwargs))
    if not session.statements:
        return "", 0
    compiled = session.statements[0].compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    )
    return re.sub(r"\s+", " ", str(compiled)).strip(), len(session.statements)


# --------------------------------------------------------------------------- #
# ① 纯函数：合成行并入 + 去重
# --------------------------------------------------------------------------- #
def test_merge_keeps_assignment_row_when_same_item_hits_both_routes() -> None:
    """用例 7：同一 item 两路命中 → 只出现一次，且保留**有派发行**的那条。"""
    primary = [{"item_id": 250, "assignment_id": 9}]
    synthetic = [{"item_id": 250, "assignment_id": None}]
    merged = mcs.merge_rows_by_item(primary, synthetic)
    assert merged == primary
    assert merged[0]["assignment_id"] == 9


def test_merge_appends_synthetic_rows_after_primary() -> None:
    """用例 1：合成行并入（追加在派发行之后）。"""
    merged = mcs.merge_rows_by_item(
        [{"item_id": 250, "assignment_id": 9}],
        [{"item_id": 251, "assignment_id": None}],
    )
    assert [r["item_id"] for r in merged] == [250, 251]


def test_merge_returns_primary_untouched_when_no_synthetic() -> None:
    """用例 3（回归）：无合成行时，派发行结果集**原样**返回（配置页 / 教师端行为零变化）。"""
    primary = [{"item_id": 250, "assignment_id": 9}, {"item_id": 251, "assignment_id": 10}]
    assert mcs.merge_rows_by_item(primary, []) == primary


def test_merge_dedupes_within_synthetic() -> None:
    """同一 item 在合成侧出现两次 → 也只留一条。"""
    synthetic = [
        {"item_id": 251, "assignment_id": None},
        {"item_id": 251, "assignment_id": None},
    ]
    assert len(mcs.merge_rows_by_item([], synthetic)) == 1


def test_merge_keeps_rows_without_item_id() -> None:
    """`item_id` 为空的行（派发行没有关联材料）**不参与去重**，原样保留。"""
    merged = mcs.merge_rows_by_item(
        [{"item_id": None, "assignment_id": 9}],
        [{"item_id": None, "assignment_id": None}],
    )
    assert len(merged) == 2


# --------------------------------------------------------------------------- #
# ② SQL 口径：范围、排除、角色收敛（全部钉死）
# --------------------------------------------------------------------------- #
def test_sql_scope_join_is_member_of_same_archive_and_user_is_me() -> None:
    """我是该档案的成员（`archive_member` 按「同档案 + 我」内连接）。"""
    sql, calls = _sql()
    assert calls == 1
    assert (
        "JOIN archive_member ON archive_member.archive_id = maintenance_item.archive_id "
        f"AND archive_member.user_id = {USER_ID}" in sql
    )


def test_sql_requires_undispatched_and_not_cancelled_material() -> None:
    """材料**未派发** + **未作废**：`assignment_id IS NULL` 且 `status != 'cancelled'`。"""
    sql, _ = _sql()
    assert "maintenance_item.assignment_id IS NULL" in sql
    assert "maintenance_item.status != 'cancelled'" in sql


def test_sql_requires_project_archive_not_archived_not_deleted() -> None:
    """只收**项目档案**、**未归档**、**未软删**（用例 5）。"""
    sql, _ = _sql()
    assert f"archive.archive_type = '{ArchiveType.PROJECT}'" in sql
    assert f"archive.status != '{ArchiveStatus.ARCHIVED}'" in sql
    assert "archive.deleted_at IS NULL" in sql


def test_sql_role_convergence_owner_all_or_mine_only() -> None:
    """用例 1 + 2：`OWNER` 收全档案；`CONTRIBUTOR` 只收 `item.user_id == 我`。"""
    sql, _ = _sql()
    assert (
        f"(archive_member.role = '{ArchiveMemberRole.OWNER}' "
        f"OR maintenance_item.user_id = {USER_ID})" in sql
    )


def test_sql_orders_by_item_id_desc() -> None:
    """稳定排序：`maintenance_item.id DESC`（与派发行的 `assignment.id DESC` 同向）。"""
    sql, _ = _sql()
    assert sql.endswith("ORDER BY maintenance_item.id DESC")


# --------------------------------------------------------------------------- #
# ③ 状态过滤口径（§I.3.2「状态过滤口径」）
# --------------------------------------------------------------------------- #
def test_cancelled_tab_has_no_synthetic_rows_and_never_queries() -> None:
    """用例 4：请求 `cancelled` → 合成行恒为空，且**不发查询**。"""
    session = _CaptureSession()
    rows = asyncio.run(
        mcs.list_member_project_materials(session, user_id=USER_ID, status="cancelled")
    )
    assert rows == []
    assert session.statements == []


def test_active_tab_does_not_filter_item_status() -> None:
    """「维护中」页签：合成行收全部非作废材料（直建材料没有派发生命周期）。"""
    sql_active, _ = _sql(status="active")
    sql_all, _ = _sql()
    assert sql_active == sql_all
    assert "maintenance_item.status = 'active'" not in sql_active


def test_other_status_filters_item_status_exactly() -> None:
    """其它状态值 → 按材料状态精确匹配。"""
    sql, _ = _sql(status="finalized")
    assert "maintenance_item.status = 'finalized'" in sql


def test_year_and_term_are_pushed_into_sql() -> None:
    """学年 / 学期过滤下推到 SQL（与派发行的同名过滤同序）。"""
    sql, _ = _sql(year=2026, term=1)
    assert "maintenance_item.year = 2026" in sql
    assert "maintenance_item.term = 1" in sql


# --------------------------------------------------------------------------- #
# ④ 合成行组装（空集短路）与 schema 可空
# --------------------------------------------------------------------------- #
def test_member_material_rows_returns_empty_without_touching_session() -> None:
    """空集直接返回 `[]`，不发起任何查询。"""
    session = _CaptureSession()
    assert asyncio.run(mcs._member_material_rows(session, [])) == []
    assert session.statements == []


def test_assignment_row_allows_null_assignment_id() -> None:
    """schema：`assignment_id` 已改**可空**（合成行没有派发行）—— 省略即 `None`。"""
    row = MaintenanceAssignmentRow(
        item_id=251,
        user_id=USER_ID,
        year=2026,
        term=1,
        status="draft",
    )
    assert row.assignment_id is None
    assert MaintenanceAssignmentRow(
        assignment_id=None,
        item_id=251,
        user_id=USER_ID,
        year=2026,
        term=1,
        status="draft",
    ).assignment_id is None


# --------------------------------------------------------------------------- #
# ⑤ 装配回归：`list_assignments` 真的接上了（且只在 `force_user_id` 通道）
# --------------------------------------------------------------------------- #
def _list_assignments_src() -> str:
    return inspect.getsource(mcs.list_assignments)


def test_list_assignments_queries_synthetic_rows_only_on_force_user_id_path() -> None:
    """合成行只在 `force_user_id`（「我维护的档案」）通道查询 —— 配置页不受影响。"""
    src = _list_assignments_src()
    assert re.search(
        r"member_rows = \(\s*await list_member_project_materials\(.*?\)\s*"
        r"if force_user_id\s*else \[\]",
        src,
        re.S,
    ), "合成行查询必须挂在 `if force_user_id` 条件下"


def test_list_assignments_merges_and_paginates_in_python() -> None:
    """出现合成行时：合并去重 → Python 侧统一分页，`total` = 合并后条数。"""
    src = _list_assignments_src()
    assert "merged = merge_rows_by_item(" in src
    assert 'return {"items": merged[offset : offset + limit], "total": len(merged)}' in src


def test_list_assignments_keeps_original_path_when_no_synthetic() -> None:
    """无合成行 → 仍走原路径（SQL 分页 + 原 `total`），**原样返回**。"""
    src = _list_assignments_src()
    assert "if not member_rows:" in src
    assert 'return {"items": items_out, "total": total}' in src
    assert ".offset(offset).limit(limit)" in src
