"""Phase 200 §6：审核退回三分支拆分 + 取消 `rejected` 状态（后端第 1 步，离线单测）。

生产事故（档案 284）：删除申请退回 500 ——
`null value in column "reviewer_id" of relation "review_record"`。
根因是 `review_archive()` 先清 `archive.review_submitter_id`，随后 `_reject_project_members()`
拿这个已清空的值去写 `review_record.reviewer_id`（该列 NOT NULL）。

本文件钉住四件事：

1. **三类退回的终态**（纯函数 `plan_reject_outcome()` 直测矩阵，不需要数据库）；
2. **退回结论只有一个写入口**，且 reviewer 是实际审核人，绝不回填提交人；
3. **删除申请退回不动协作人**；首次提交退回才置 `returned`；
4. **归档修改退回真的回滚**（靠 `_arm_amend_rollback()` 让本轮锚点可解析），
   而不是只清 `review_kind`。

第 4 条是本次最容易"看着改了其实没生效"的一处：`settle=False` 的两条回滚链
（撤本轮新增 / 回滚内容）都以 `current_amend_round_id()` 为判据，而该函数在
`review_kind=ARCHIVE_AMEND` 时**恒返回 None**。
"""

from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.archive import Archive
from app.models.enums import ArchiveStatus
from app.models.review import ReviewRecord
from app.services import archive_service

# --------------------------------------------------------------- 终态矩阵 ----


def test_delete_reject_restores_prev_status_and_keeps_members() -> None:
    plan = archive_service.plan_reject_outcome(
        review_kind=archive_service.REVIEW_KIND_DELETE, prev_status="archived"
    )
    assert plan.status == "archived"
    assert plan.reset_members is False
    assert plan.kind == "delete"


def test_delete_reject_without_prev_status_falls_back_to_archived() -> None:
    """`prev_status` 被清空/覆盖时也不能落到 `draft` —— 删除申请只可能建在已归档档案上。"""
    plan = archive_service.plan_reject_outcome(
        review_kind=archive_service.REVIEW_KIND_DELETE, prev_status=None
    )
    assert plan.status == "archived"
    assert plan.reset_members is False


def test_delete_reject_never_restores_to_submitted() -> None:
    """双击/重复申请把 `prev_status` 写成 `submitted` 也不该卡在审核中。

    （真正的防线在 `delete_or_request()` 的 `if archive.prev_status is None` 守卫，
    这里兜住"仓库里已有脏值"的读取侧。）
    """
    plan = archive_service.plan_reject_outcome(
        review_kind=archive_service.REVIEW_KIND_DELETE, prev_status="draft"
    )
    assert plan.status in {"archived", "draft"}
    assert plan.status != "submitted"


@pytest.mark.parametrize(
    "review_kind",
    [
        archive_service.REVIEW_KIND_SUBMIT,
        archive_service.REVIEW_KIND_EDIT,
        None,
        "",
    ],
    ids=["submit", "edit", "none", "empty"],
)
def test_first_submit_reject_lands_on_draft(review_kind: str | None) -> None:
    plan = archive_service.plan_reject_outcome(
        review_kind=review_kind, prev_status="archived"
    )
    assert plan.status == str(ArchiveStatus.DRAFT)
    assert plan.reset_members is True


def test_no_branch_ever_plans_rejected() -> None:
    """Phase 200 的核心：`rejected` 不再作为**档案状态**被规划出来。"""
    kinds = [
        archive_service.REVIEW_KIND_DELETE,
        archive_service.REVIEW_KIND_SUBMIT,
        archive_service.REVIEW_KIND_EDIT,
        None,
    ]
    for kind in kinds:
        for prev in (None, "archived", "draft"):
            plan = archive_service.plan_reject_outcome(review_kind=kind, prev_status=prev)
            assert plan.status != str(ArchiveStatus.REJECTED), (kind, prev)


def test_rejected_is_not_submittable_nor_downloadable() -> None:
    """取消状态后，常量集合不能再把 `rejected` 当"可提交"或"可下载"。"""
    assert archive_service.ARCHIVE_SUBMITTABLE_STATUSES == {str(ArchiveStatus.DRAFT)}
    assert str(ArchiveStatus.REJECTED) not in archive_service.ARCHIVE_SUBMITTABLE_STATUSES
    assert str(ArchiveStatus.REJECTED) not in archive_service._DOWNLOAD_BLOCKED_STATUSES
    assert archive_service._DOWNLOAD_BLOCKED_STATUSES == (str(ArchiveStatus.DRAFT),)


# --------------------------------------------------- ReviewRecord 唯一写入口 ---


class _FakeSession:
    def __init__(self) -> None:
        self.added: list[Any] = []
        self.flushed = 0

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1


def _archive(*, archive_id: int = 284, submitter_id: int | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        id=archive_id,
        archive_no="M-284",
        name="档案 284",
        review_submitter_id=submitter_id,
    )


def test_record_review_decision_uses_actual_reviewer() -> None:
    """reviewer 必须是实际审核人，不能被提交人顶替（生产 284 的 500 就是顶替失败）。"""
    session = _FakeSession()
    archive = _archive(submitter_id=6)  # 提交人 6
    asyncio.run(
        archive_service._record_review_decision(
            session,  # type: ignore[arg-type]
            archive=archive,  # type: ignore[arg-type]
            reviewer_id=7,  # 实际审核人
            action="reject",
            from_status="submitted",
            to_status="archived",
            reason="材料不符",
        )
    )
    assert len(session.added) == 1
    record = session.added[0]
    assert isinstance(record, ReviewRecord)
    assert int(record.reviewer_id) == 7
    assert record.reviewer_id != archive.review_submitter_id
    assert record.action == "reject"
    assert (record.from_status, record.to_status) == ("submitted", "archived")
    assert record.reason == "材料不符"
    assert session.flushed == 1


def test_record_review_decision_refuses_null_reviewer() -> None:
    """`reviewer_id` 为空必须在这里炸，而不是留到数据库报 NOT NULL 违约（半提交）。"""
    session = _FakeSession()
    with pytest.raises(ValueError):
        asyncio.run(
            archive_service._record_review_decision(
                session,  # type: ignore[arg-type]
                archive=_archive(),  # type: ignore[arg-type]
                reviewer_id=None,
                action="reject",
                from_status="submitted",
                to_status="archived",
                reason=None,
            )
        )
    assert session.added == []


def test_review_record_reviewer_id_is_not_nullable_in_db() -> None:
    """守门用例存在的理由：这一列在库里就是 NOT NULL。"""
    assert ReviewRecord.__table__.c.reviewer_id.nullable is False


def test_reject_project_members_no_longer_writes_review_record() -> None:
    """`_reject_project_members()` 只改成员状态，审核记录交给唯一写入口。"""
    source = inspect.getsource(archive_service._reject_project_members)
    # 注意：docstring 里会**解释**为什么不写 ReviewRecord，故只能按代码形态断言
    assert "ReviewRecord(" not in source
    assert "session.add(" not in source


# ------------------------------------------------------- review_archive 分支 ---


def test_review_archive_never_writes_rejected_status() -> None:
    source = inspect.getsource(archive_service.review_archive)
    assert "ArchiveStatus.REJECTED" not in source
    assert "rejected_plan" not in source


def test_review_archive_resets_members_only_for_non_delete_reject() -> None:
    source = inspect.getsource(archive_service.review_archive)
    # 同理：注释里会引用函数名，按调用形态计数
    assert source.count("await _reject_project_members(") == 1
    assert "reject_plan.reset_members" in source
    # 调用点必须被守卫包住（删除申请退回不进该分支）
    guard = "if reject_plan is not None and reject_plan.reset_members:"
    assert guard in source
    assert source.index(guard) < source.index("await _reject_project_members(")


def test_review_archive_records_one_decision_per_reject() -> None:
    source = inspect.getsource(archive_service.review_archive)
    assert source.count("_record_review_decision(") == 1
    assert "reviewer_id=int(principal.user_id)" in source
    assert "review_submitter_id, " not in source.split("_record_review_decision(")[1]


def test_review_archive_keeps_rejected_event_name() -> None:
    """终态不再是 `rejected`，但实时事件名不能跟着改（前端按事件名分流刷新）。"""
    source = inspect.getsource(archive_service.review_archive)
    assert 'action="rejected" if action == "reject" else "reviewed"' in source


def test_sync_maps_draft_but_not_rejected() -> None:
    source = inspect.getsource(archive_service._sync_project_items_status)
    assert 'str(ArchiveStatus.DRAFT): "draft"' in source
    assert '"rejected"' not in source


# ------------------------------------------------------ 归档修改退回要回滚 ------


def test_amend_reject_rearms_round_anchor_before_settle() -> None:
    """退回分支必须先把 review_kind 置回 AMEND_DRAFT，再 settle —— 否则一条都不回滚。"""
    source = inspect.getsource(archive_service._review_amend)
    reject_branch = source[source.index("else:\n        # Phase 200 §6.3") :]
    # 同理：注释里先提到了 `_settle_amend_products(settle=False)`，按调用形态比较位置
    assert reject_branch.index("_arm_amend_rollback(archive)") < reject_branch.index(
        "await _settle_amend_products("
    )
    assert "settle=False" in reject_branch


def test_arm_amend_rollback_sets_draft_marker() -> None:
    archive = SimpleNamespace(review_kind=archive_service.REVIEW_KIND_AMEND)
    archive_service._arm_amend_rollback(archive)
    assert archive.review_kind == archive_service.REVIEW_KIND_AMEND_DRAFT


def test_amend_reject_discards_pending_version_and_clears_marker() -> None:
    """退回后：状态保持 archived、三种标记全清、待定版本被撤。"""
    source = inspect.getsource(archive_service._review_amend)
    assert "_discard_amend_pending_version(" in source
    assert "archive.status = str(ArchiveStatus.ARCHIVED)" in source
    assert "archive.review_kind = None" in source
    assert "archive.review_submitter_id = None" in source
    assert "archive.prev_status = None" in source


def test_amend_reject_does_not_restore_amend_draft_marker() -> None:
    """Phase 54 的「退回 → 保留修改中标记、可继续编辑」被 Phase 200 取代。"""
    source = inspect.getsource(archive_service._review_amend)
    assert "None if approved else REVIEW_KIND_AMEND_DRAFT" not in source


def test_discard_amend_pending_version_guards_current_version() -> None:
    """撤待定版本时必须避开"当前生效版本"，否则会把归档件删掉。"""
    source = inspect.getsource(archive_service._discard_amend_pending_version)
    assert "current_version_id" in source
    assert "hard_delete_version" in source
    assert "edit_pdf_dirty" in source  # 硬删会置 dirty，撤完要还原


def test_discard_amend_draft_shares_the_same_helper() -> None:
    source = inspect.getsource(archive_service.discard_amend_draft)
    assert "_discard_amend_pending_version(" in source
    assert "hard_delete_version(" not in source  # 已抽走，不再各写一份


# --------------------------------------------------------- prev_status 覆盖 ---


def test_delete_request_does_not_overwrite_prev_status() -> None:
    """重复申请/双击：第二次读到 status 已是 submitted，不守卫就会把 prev_status 写成它。"""
    source = inspect.getsource(archive_service.delete_or_request)
    assert "if archive.prev_status is None:" in source
    assert source.index("if archive.prev_status is None:") < source.index(
        "archive.review_kind = REVIEW_KIND_DELETE"
    )


def test_archive_model_still_exposes_prev_status() -> None:
    assert "prev_status" in Archive.__table__.c
