# -*- coding: utf-8 -*-
"""Phase 165A：维护档案判重的**纯函数**矩阵。

这一批只钉判据，不接线（查询函数 / advisory lock / 两个入口接入属 165B–165D）。
把它单独测透的理由：判据一旦接进 `create_assignments` 与 `create_self_assignments`，
出错的代价是「该建的建不出来」或「重复建两份」—— 两种都难在页面上看出来。
"""

from __future__ import annotations

import datetime as dt
import inspect

import pytest

from app.services import maintenance_dedupe as md


def _reason(
    *,
    archive_id: int | None = 700,
    archive_status: str | None = "draft",
    item_status: str | None = "draft",
    archive_deleted: bool = False,
) -> str | None:
    return md.blocking_scope_reason(
        archive_id=archive_id,
        archive_status=archive_status,
        item_status=item_status,
        archive_deleted=archive_deleted,
    )


# =========================================================================== #
# §1 状态矩阵：档案还没结束 → 拦住
# =========================================================================== #
@pytest.mark.parametrize("status", ["draft", "submitted", "reviewing", "rejected"])
def test_open_archive_blocks(status: str) -> None:
    """`draft / submitted / reviewing / rejected` 都是「手上有一份」，不许再配。

    `rejected` 也算：被打回的材料人还在改，再配一份会让他同时看到两条同表待办。
    """
    assert _reason(archive_status=status) == md.REASON_OPEN_ARCHIVE


# =========================================================================== #
# §2 状态矩阵：档案已结束 → 放行（开新周期）
# =========================================================================== #
@pytest.mark.parametrize("status", ["archived", "void"])
@pytest.mark.parametrize("item_status", ["finalized", "archived", "completed", None])
def test_closed_archive_allows_new_cycle(status: str, item_status: str | None) -> None:
    """整档结束了（`archived` / `void`）→ 允许下一轮。

    这是本阶段的核心：**判据看档案状态，不看 `assignment` 是否 `cancelled`**。
    """
    assert _reason(archive_status=status, item_status=item_status) is None


@pytest.mark.parametrize("status", ["archived", "void"])
@pytest.mark.parametrize("item_status", ["draft", "pending", "rejected"])
def test_closed_archive_with_unfinished_item_blocks(
    status: str, item_status: str
) -> None:
    """档案已结束、材料却没做完 → 异常组合，拦住并要求先修复。

    放过去会造出「同一张表两条待办」，而且旧那条挂在已归档的档案上打不开 ——
    用户只会看到一条永远点不动的记录。
    """
    assert _reason(archive_status=status, item_status=item_status) == (
        md.REASON_CLOSED_BUT_UNFINISHED
    )


# =========================================================================== #
# §3 没有档案 / 档案已删
# =========================================================================== #
def test_no_archive_blocks() -> None:
    """有配置、材料也在，但还没建档案 → 手上有一份，拦住。"""
    assert _reason(archive_id=None, archive_status=None) == md.REASON_NO_ARCHIVE
    # 没档案时 `archive_status` 传什么都一样（判据先看 archive_id）
    assert _reason(archive_id=None, archive_status="archived") == md.REASON_NO_ARCHIVE


@pytest.mark.parametrize("status", ["draft", "submitted", "archived", None])
def test_deleted_archive_allows(status: str | None) -> None:
    """档案被软删 / 物理删 → 那份档案不算数，允许重配（否则删完就再也建不出来）。"""
    assert _reason(archive_status=status, archive_deleted=True) is None


# =========================================================================== #
# §4 未知状态：不敢判就拦住
# =========================================================================== #
@pytest.mark.parametrize("status", ["completed", "", "LOCKED", "unknown"])
def test_unknown_status_blocks(status: str) -> None:
    """`completed`（项目档案才用）/ 空串 / 后端加了新值 —— 一律拦住。

    宁可「建不出来但说得清」，不要「建出来了但两份并存」。文案里带原值，便于排障。
    """
    assert _reason(archive_status=status) == md.REASON_UNKNOWN_STATUS


# =========================================================================== #
# §5 仅附件档案的归一
# =========================================================================== #
def test_normalize_form_id_treats_null_as_zero() -> None:
    """`form_id=None`（仅附件）与 `form_id=0` 必须是同一个 scope。"""
    assert md.normalize_form_id(None) == md.NO_FORM_KEY == 0
    assert md.normalize_form_id(0) == 0
    assert md.normalize_form_id(7) == 7


# =========================================================================== #
# §6 hit 判定：`hit is not None` ≠ 「拦住了」
# =========================================================================== #
def test_is_blocking_follows_reason_not_existence() -> None:
    """命中一条**已归档**的档案是「放行」，不是「拦住」。

    这条守的是一个很容易写错的调用姿势：`if hit:` 会把「上一轮已归档」误判成
    「已有档案，不许再配」—— 那就把 Phase 162 的新周期能力整个抵消掉了。
    """
    archived = md.MaintenanceScopeHit(
        archive_id=700,
        archive_status="archived",
        archive_no="M-700",
        item_id=1,
        item_status="finalized",
        deadline=dt.date(2026, 12, 31),
    )
    assert archived is not None
    assert md.is_blocking(archived) is False

    draft = md.MaintenanceScopeHit(
        archive_id=701, archive_status="draft", archive_no="M-701", item_id=2, item_status="draft"
    )
    assert md.is_blocking(draft) is True

    assert md.is_blocking(None) is False


# =========================================================================== #
# §7 源码守卫：判据只有一份
# =========================================================================== #
def test_status_sets_are_the_single_source() -> None:
    """状态集合只在本模块定义；入口不许自己再写一份 `("finalized", "archived")`。"""
    assert md.OPEN_ARCHIVE_STATUSES == frozenset({"draft", "submitted", "reviewing", "rejected"})
    assert md.CLOSED_ARCHIVE_STATUSES == frozenset({"archived", "void"})
    assert md.UNFINISHED_ITEM_STATUSES == frozenset({"draft", "pending", "rejected"})
    # 判据里引用的必须就是这三个常量，不能是内联字面量
    source = inspect.getsource(md.blocking_scope_reason)
    assert "CLOSED_ARCHIVE_STATUSES" in source
    assert "OPEN_ARCHIVE_STATUSES" in source
    assert "UNFINISHED_ITEM_STATUSES" in source


def test_reason_wording_is_stable() -> None:
    """文案是前端直接透出的，改字等于改交互 —— 要改就连测试一起改。"""
    assert md.REASON_NO_ARCHIVE == "该教师该表已有未完成的维护配置（尚未建档）"
    assert md.REASON_OPEN_ARCHIVE == "该教师在当前学院/教研室下已有未完成的该表档案"
    assert md.REASON_CLOSED_BUT_UNFINISHED == "档案已归档但仍有未完成材料，请先修复"
    assert md.REASON_UNKNOWN_STATUS == "当前档案状态异常，不能重复配置"
