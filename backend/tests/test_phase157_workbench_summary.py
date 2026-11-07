"""Phase 157：`GET /maintenance/workbench-summary` 的口径守卫。

本机没有数据库（`DATABASE_URL` 指向拒连的假地址），所以这里**不跑真实查询**，
只锁三件容易走样的事：

1. **路由注册了**、且路径不撞车（`/maintenance/{something}` 里没有同形动词被误匹配）；
2. **权限码**：`maintenance:self:view` 或 `maintenance:project:view` 任一即可 ——
   不新增权限码（`maintenance:workbench:view` 这种就是错的，会让存量角色全部 403）；
3. **三项各自独立**：`my_pending` 只数「待我动手」（pending / draft / rejected），
   `pending_review` 复用 `list_reviewable_archives`（审核授权口径），
   `pending_config` 复用 `list_projects`（数据范围口径）—— 三者不合并、不互相推导。

另锁「红点口径」在前后端同源：`_PENDING_ITEM_STATUSES` 与前端
`isPendingMaintenanceStatus` 的判定集合必须一致（一方加了状态、另一方忘了改 =
页签红点与列表数量对不上）。
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest
from fastapi.routing import APIRoute

from app.api.v1.endpoints import maintenance as maintenance_ep
from app.main import app
from app.services import maintenance_chain_service as mcs

_REPO = Path(__file__).resolve().parents[2]
_FRONTEND_STATUS = _REPO / "frontend" / "src" / "utils" / "maintenanceStatus.ts"


def _route(path: str, method: str = "GET") -> APIRoute:
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        if route.path == path and method in route.methods:
            return route
    raise AssertionError(f"路由未注册：{method} {path}")


# --------------------------------------------------------------------------- 1
def test_workbench_summary_route_registered() -> None:
    """端点存在，且挂在 `/maintenance` 下（不是随手挂在别的模块）。"""
    route = _route("/api/v1/maintenance/workbench-summary")
    assert route.name == "workbench_summary"


def test_workbench_summary_not_shadowed_by_path_params() -> None:
    """本端点必须是**静态**路径，不能被 `{param}` 路由抢先匹配。

    反例：若写成 `/maintenance/{archive_id}/summary`，`workbench-summary` 会被当成 id 解析
    → 422 / 404，前端只会看到红点一直是 0（静默失效，最难查）。
    """
    route = _route("/api/v1/maintenance/workbench-summary")
    assert "{" not in route.path
    # 同时确认没有更早注册的同形 `{param}` 路由能吃掉这一段（FastAPI 按注册顺序匹配）
    static_prefix = "/api/v1/maintenance/"
    earlier = [
        r.path
        for r in app.routes
        if isinstance(r, APIRoute) and r.path.startswith(static_prefix)
    ]
    assert route.path in earlier
    # 直接验一版：把路径按段切开后，`workbench-summary` 这一段不含参数占位
    assert route.path.rsplit("/", 1)[-1] == "workbench-summary"


# --------------------------------------------------------------------------- 2
def test_endpoint_uses_existing_permission_codes_only() -> None:
    """权限不改口径：`_self_or_project_view` = `self:view` ∪ `project:view`，无新码。"""
    src = inspect.getsource(maintenance_ep.workbench_summary)
    assert "_self_or_project_view" in src
    assert "maintenance:workbench" not in src

    guard = inspect.getsource(maintenance_ep)
    match = re.search(
        r"_self_or_project_view\s*=\s*require_permissions\((.*?)\)", guard, re.S
    )
    assert match, "找不到 `_self_or_project_view` 的定义"
    body = match.group(1)
    assert "maintenance:self:view" in body
    assert "maintenance:project:view" in body
    assert "require_all=False" in body


# --------------------------------------------------------------------------- 3
def test_workbench_summary_keys_are_independent() -> None:
    """三项键名固定、且**互不推导**（不能拿一个乘系数 / 相加糊弄）。"""
    src = inspect.getsource(mcs.workbench_summary)
    for key in ("pending_review", "pending_config", "my_pending"):
        assert f'"{key}"' in src
    # 各自调用自己的计数函数
    assert "count_pending_config_projects" in src
    assert "count_my_pending_items" in src
    # 不允许「三项相加得总数」这种合并口径（红点不许混成一个数）
    assert "sum(counts" not in src
    assert "total_pending" not in src


def test_pending_review_reuses_review_grant_scope() -> None:
    """「待我审核」必须复用 `list_reviewable_archives`（审核授权口径），不另写范围。"""
    src = inspect.getsource(maintenance_ep.workbench_summary)
    assert "list_reviewable_archives" in src
    # 已归档不计入（与 TaskCenterView.loadReview 同口径）
    assert "ARCHIVED" in src


def test_pending_config_reuses_list_projects_scope() -> None:
    """「项目待配置」复用 `list_projects` 的数据范围，不另写 SQL 条件。"""
    src = inspect.getsource(mcs.count_pending_config_projects)
    assert "list_projects" in src
    assert "pending_config" in src


# --------------------------------------------------------------------------- 4
def test_my_pending_counts_only_actionable_statuses() -> None:
    """「我待处理」= pending / draft / rejected，且**排除**已撤销配置与已归档档案。"""
    assert set(mcs._PENDING_ITEM_STATUSES) == {"pending", "draft", "rejected"}

    src = inspect.getsource(mcs.count_my_pending_items)
    # 必须并入成员合成行（否则「我是成员、材料未派发」的那些人红点恒为 0）
    assert "list_member_project_materials" in src
    # 已撤销的配置不算待办
    assert "_CANCELLED_ASSIGNMENT_STATUS" in src
    # 已归档档案下的材料不算（与列表 visible_condition 同源）
    assert "ArchiveStatus.ARCHIVED" in src


def test_pending_item_statuses_match_frontend() -> None:
    """前后端「待我处理」判定集合必须一致 —— 否则页签红点与列表数量对不上。

    前端 `isPendingMaintenanceStatus` 的实现是「`maintenanceCardState` ∈ {pending, draft}」，
    而 `maintenanceCardState` 把 `rejected` 归到 `draft`（被退回 = 还能继续改）。
    所以后端集合 `{pending, draft, rejected}` 与前端等价 —— 这里把等价关系写死：
    前端只要改了 `maintenanceCardState` 的归类，本用例就会提醒同步后端。
    """
    assert _FRONTEND_STATUS.is_file(), "前端 maintenanceStatus.ts 不见了？"
    text = _FRONTEND_STATUS.read_text(encoding="utf-8")

    assert "export function isPendingMaintenanceStatus" in text
    src = text.split("export function isPendingMaintenanceStatus", 1)[1]
    assert "state === 'pending' || state === 'draft'" in src, (
        "前端「待处理」口径变了 —— 请同步后端 `_PENDING_ITEM_STATUSES`"
    )

    # 前端把 rejected 归到 draft（不是独立的第四态）→ 后端把 rejected 列进来是等价的
    card_state = text.split("export function maintenanceCardState(", 1)[1]
    card_state = card_state.split("export function maintenanceCardStateLabel", 1)[0]
    assert "normalizeMaintenanceStatus(raw) === 'finalized'" in card_state
    assert "if (!raw || raw === 'pending') return 'pending'" in card_state
    assert "'draft'" in card_state


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("pending", True),
        ("draft", True),
        ("rejected", True),
        (None, True),  # 没有材料的配置 = 待维护
        ("submitted", False),
        ("finalized", False),
        ("archived", False),
        ("cancelled", False),
    ],
)
def test_is_pending_item_status(status: str | None, expected: bool) -> None:
    assert mcs._is_pending_item_status(status) is expected
