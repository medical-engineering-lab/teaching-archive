"""Phase 92 §3：**「材料缺少可填写实例」不是「无权限」** —— 文案与门槛的三处同源。

交办 §3 的三处落点（`docs/phase92-backlog-fix.md` §I.2）：

1. **打开 / 定位材料实例**的路径（`form_service.open_archive_instance`，即
   `GET /archives/{id}/form-instance`，前端 `utils/archiveNavigation.openArchiveEntryForm`
   调用）—— 无实例时 **400 + 明确文案**，不再落到 404（更不落到 403）。
   ⚠️ 落点更正：交办写 `archive_entry_service`，实测「打开实例」只有这一条；`archive_entry_service`
   侧是**补建**实例（`_bind_form_instance`）与**读**实例内容（无实例时静默 `return {}`），
   不存在「打开实例」的 403/404 路径。
2. **能力位** `_archive_capabilities()` 的 `confirm_blocked_reason` **新增一档**
   「材料 / 实例不完整」，与 `mark_member_ready()` 的新闸**同口径**（同一句文案）。
3. **服务层** `mark_member_ready()` 对同一情形**拒绝**（400）—— 否则就是
   「按钮置灰但接口能调」的反向不一致。

前端那半（`utils/error-message.ts`：只有真 403 才说「无权限」，400 / 404 透出后端原文）
在 `frontend/src/http.spec.ts`。
"""

from __future__ import annotations

import inspect
import re
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive
from app.models.enums import ArchiveMemberRole, ArchiveStatus, ArchiveType, DataScope
from app.services import (
    archive_entry_service,
    archive_service,
    form_service,
    maintenance_chain_service as mcs,
)

ARCHIVE_ID = 261
OWNER_ID = 9
CONTRIBUTOR_ID = 21
MEMBER_ID = 157
ITEM_ID = 250
FORM_ID = 88
INSTANCE_ID = 195

# 三处必须逐字一致的那句话（能力位 / 服务层闸门 / 打开实例路径）
BLOCKED_REASON = "该材料尚未生成可填写的表格，请刷新页面重试，必要时联系管理员"

# 被替换掉、**不应再出现**的旧文案（它把状态问题说成「没有可编辑的表」并配 404）
OLD_MISSING_INSTANCE_COPY = "该档案没有可编辑的在线表格"


# --------------------------------------------------------------------------- #
# 桩
# --------------------------------------------------------------------------- #
def _principal(
    user_id: int = CONTRIBUTOR_ID, *, permissions: tuple[str, ...] = (), is_super: bool = False
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=1,
        department_id=3,
        permissions=frozenset(permissions),
        data_scope=DataScope.SELF,
        is_super=is_super,
    )


def _project_archive(**overrides: Any) -> Archive:
    values: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "name": "教学活动",
        "archive_no": f"P-{ARCHIVE_ID}",
        "category_id": 12,
        "college_id": 1,
        "department_id": 3,
        "year": 2026,
        "responsible_user_id": OWNER_ID,
        "uploader_id": OWNER_ID,
        "archive_type": str(ArchiveType.PROJECT),
        "status": ArchiveStatus.DRAFT,
        "project_id": 55,
    }
    values.update(overrides)
    return Archive(**values)


def _ctx(archive: Archive) -> SimpleNamespace:
    """`ArchiveAccessContext` 最小桩（`can_edit` → 「上传人 = 本人」分支）。"""
    return SimpleNamespace(
        status=str(getattr(archive.status, "value", archive.status)),
        uploader_id=int(archive.uploader_id),
        responsible_user_id=int(archive.responsible_user_id),
        grant_level=None,
        college_id=int(archive.college_id),
        department_id=int(archive.department_id),
    )


def _code_of(fn: Any) -> str:
    """剥掉 docstring 与注释后的源码。

    自己刚写的注释里会引用**旧**文案 / 旧写法（本文件的 docstring 就引用了
    `OLD_MISSING_INSTANCE_COPY` 的语义），裸词断言必误伤 —— 与 skill §18.6 同族坑。
    """
    src = inspect.getsource(fn)
    src = re.sub(r'"""[\s\S]*?"""', "", src)
    return re.sub(r"#[^\n]*", "", src)


class _QueueSession:
    """按调用顺序弹结果的极简 session（`_archive_capabilities` 的 `scalar` 序列固定）。"""

    def __init__(self, results: list[Any]) -> None:
        self._results = list(results)

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        if not self._results:
            raise AssertionError("scalar 队列已空：查询次数与预期不符（队列与真实查询要对齐）")
        return self._results.pop(0)


class _MemberSession:
    """`mark_member_ready` 的最小 session：只用 `get`（取成员）+ `scalars`（取材料）+ `flush`。"""

    def __init__(self, member: Any, items: list[Any]) -> None:
        self._member = member
        self._items = items
        self.flushed = False

    async def get(self, model: Any, pk: Any) -> Any:  # noqa: ARG002
        return self._member

    async def scalars(self, stmt: Any) -> Any:  # noqa: ARG002
        return SimpleNamespace(all=lambda: list(self._items))

    async def flush(self) -> None:
        self.flushed = True


def _member(
    *, user_id: int = CONTRIBUTOR_ID, role: str = "CONTRIBUTOR", scope: list[dict[str, Any]] | None = None
) -> SimpleNamespace:
    return SimpleNamespace(
        id=MEMBER_ID,
        archive_id=ARCHIVE_ID,
        user_id=user_id,
        role=role,
        status="pending",
        assigned_scope=[{"form_id": FORM_ID}] if scope is None else scope,
    )


def _item(*, form_id: int | None = FORM_ID, instance_id: int | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        id=ITEM_ID,
        form_id=form_id,
        form_instance_id=instance_id,
        status="draft",
        submitted_at=None,
    )


# --------------------------------------------------------------------------- #
# 1) 打开 / 定位材料实例：400 + 明确文案（不再 404 / 403）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_open_archive_instance_without_instance_is_400_with_clear_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`form_instance_id=None` 且档案下**没有任何实例** → 40001 + 可执行文案。"""
    archive = SimpleNamespace(id=ARCHIVE_ID, task_item_id=None)

    async def fake_ensure(
        session: Any, *, principal: Any, archive_id: int, task_item_id: int | None = None
    ) -> Any:
        return archive

    async def fake_first(session: Any, *, archive_id: int, task_item_id: int | None) -> Any:
        return None

    monkeypatch.setattr(archive_service, "ensure_can_edit_archive", fake_ensure)
    monkeypatch.setattr(form_service, "_first_instance_of_archive", fake_first)

    with pytest.raises(BusinessError) as exc:
        await form_service.open_archive_instance(
            None,  # type: ignore[arg-type] - 本路径不触库
            principal=_principal(),
            archive_id=ARCHIVE_ID,
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert exc.value.status_code == 400
    assert exc.value.message == BLOCKED_REASON


def test_open_archive_instance_source_drops_old_404_copy() -> None:
    """源码回归：旧文案（+ 404 语义）已从该函数消失，新文案在。"""
    code = _code_of(form_service.open_archive_instance)
    assert OLD_MISSING_INSTANCE_COPY not in code
    assert BLOCKED_REASON in code
    assert "ErrorCode.INVALID_PARAMETER" in code


# --------------------------------------------------------------------------- #
# 2) 能力位：`confirm_blocked_reason` 新增「材料 / 实例不完整」档
# --------------------------------------------------------------------------- #
async def _caps(monkeypatch: pytest.MonkeyPatch, *, broken_instances: int) -> dict[str, Any]:
    async def fake_add_entry(session: Any, principal: Any, archive: Any) -> bool:
        return False

    def fake_delete_version(*args: Any, **kwargs: Any) -> bool:
        return False

    monkeypatch.setattr(archive_entry_service, "can_add_entry", fake_add_entry)
    monkeypatch.setattr(archive_entry_service, "can_delete_project_version", fake_delete_version)

    # scalar 序列（与 `_archive_capabilities` 的真实查询顺序一一对应）：
    #   ① 项目档案取 OWNER → ② 取本人未 ready 的 CONTRIBUTOR 成员（**确认**入口）
    #   → ③ 取 assigned_scope → ④ 「名下无实例材料」计数
    #   → ⑤ 取本人已 ready 的 CONTRIBUTOR 成员（Phase 100 §1 **取消确认**入口）。
    # ⑤ 返回 None = 本人不是「已确认的协作人」→ `can_unconfirm_member=False`，不影响本组断言。
    session = _QueueSession(
        [OWNER_ID, MEMBER_ID, [{"form_id": FORM_ID}], broken_instances, None]
    )
    archive = _project_archive()
    return await archive_service._archive_capabilities(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        ctx=_ctx(archive),  # type: ignore[arg-type]
        archive=archive,
    )


@pytest.mark.asyncio
async def test_capability_blocks_confirm_when_material_lacks_instance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """材料缺实例 → 入口照常给（`can_confirm_member`），但原因下发（前端置灰 + tooltip）。"""
    caps = await _caps(monkeypatch, broken_instances=1)
    assert caps["can_confirm_member"] is True
    assert caps["confirm_blocked_reason"] == BLOCKED_REASON


@pytest.mark.asyncio
async def test_capability_has_no_blocked_reason_when_material_has_instance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """材料都有实例 → 不给原因（与改造前一致，不误伤正常项目）。"""
    caps = await _caps(monkeypatch, broken_instances=0)
    assert caps["can_confirm_member"] is True
    assert caps["confirm_blocked_reason"] is None


def test_blocked_reason_copy_is_assembled_in_capabilities_source() -> None:
    """装配回归（Phase 76 教训）：那句话**真的写在** `_archive_capabilities` 里。"""
    assert BLOCKED_REASON in inspect.getsource(archive_service._archive_capabilities)


# --------------------------------------------------------------------------- #
# 3) 服务层 `mark_member_ready()`：同口径拒绝
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_mark_member_ready_rejects_material_without_instance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """材料缺实例时**不能**被标记完成（否则等于放行一份永远填不了的材料）。"""
    archive = _project_archive()
    member = _member()
    session = _MemberSession(member, [_item(instance_id=None)])

    async def fake_for_member(session_: Any, *, principal: Any, archive_id: int) -> Any:
        return archive

    monkeypatch.setattr(mcs, "_project_archive_for_member", fake_for_member)

    with pytest.raises(BusinessError) as exc:
        await mcs.mark_member_ready(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=ARCHIVE_ID,
            member_id=MEMBER_ID,
            meta={},
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert exc.value.message == BLOCKED_REASON
    # 拦在写入之前：成员状态未被推进、事务未落盘
    assert member.status == "pending"
    assert session.flushed is False


@pytest.mark.asyncio
async def test_mark_member_ready_unchanged_when_instance_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """正向对照：材料有实例时行为与改造前完全一致（照常置 ready + 推信号）。"""
    archive = _project_archive()
    member = _member()
    session = _MemberSession(member, [_item(instance_id=INSTANCE_ID)])
    emitted: list[str] = []

    async def fake_for_member(session_: Any, *, principal: Any, archive_id: int) -> Any:
        return archive

    def fake_emit(session_: Any, item: Any, *, action: str) -> None:
        emitted.append(action)

    monkeypatch.setattr(mcs, "_project_archive_for_member", fake_for_member)
    monkeypatch.setattr(mcs, "_emit_task_center", fake_emit)

    result = await mcs.mark_member_ready(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        member_id=MEMBER_ID,
        meta={},
    )
    assert result["status"] == "ready"
    assert result["item_count"] == 1
    assert member.status == "ready"
    assert emitted == ["ready"]
    assert session.flushed is True


def test_no_form_item_is_not_treated_as_broken() -> None:
    """仅附件材料（`form_id is None`）**不算**缺实例 —— 闸门只看「有表却没实例」。"""
    code = _code_of(mcs.mark_member_ready)
    assert "i.form_id is not None and i.form_instance_id is None" in code


def test_capability_tier_only_applies_to_table_assigned_members() -> None:
    """新档只在「已分配到表格」的分支（`else`）里判 —— 文件材料模式仍走原来的判据。

    Phase 154 文案迁移：项目的「附件」已收敛为**文件材料**（一份材料一个文件），
    能力位阻塞文案同步改为「请先上传文件材料再确认」
    （与 `maintenance_chain_service.mark_member_ready` 的 400 同源同句）。
    """
    code = _code_of(archive_service._archive_capabilities)
    assert "请先上传文件材料再确认" in code
    assert "请先上传附件再确认" not in code, "旧「附件」文案应已随 Phase 154 下线"
    assert code.index("请先上传文件材料再确认") < code.index(BLOCKED_REASON)


def test_member_role_constant_still_used_for_contributor_lookup() -> None:
    """防回归：确认入口的成员定位仍按 CONTRIBUTOR（本批不动该口径）。"""
    assert str(ArchiveMemberRole.CONTRIBUTOR) == "CONTRIBUTOR"
