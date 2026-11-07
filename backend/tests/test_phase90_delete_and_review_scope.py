"""Phase 90：档案删除分级 · 审核范围收窄 · 学院锁修正 · 项目档案内容删除分级。

覆盖 `docs/phase90-archive-delete-list-parity-review-diff.md` §4：

1. **§2.1 档案删除分级**：`delete_or_request` —— 学院（`data_scope=COLLEGE` 同院）**直接删**、
   教研转删除审核、维护档案「超管 / 学院直删、教研 400」；
2. **§2.5.1 审核只对改过的表**：`_archive_review_scope_start` 三级回落 +
   `_instances_changed_since` + `list_archive_review_instances(only_changed=...)`；
3. **§2.6 学院锁修正**：`_can_override_config` 收窄 → 教研改学院已锁字段 403 / 能力位 false；
   `config_source_for_principal` 同源 → 教研写入记 `DEPARTMENT`、**不自锁**；
4. **§2.7 项目档案内容删除分级**（Phase 95 §3 / Phase 99 §5）：`can_delete_project_content_directly`
   仍在；`can_delete_project_version`（`version_delete_mode`，**版本独立口径**）收敛为
   「超管 / 学院（本院）直删、教研**仅已归档**走审核、草稿态与教师一律拒」；
   `_delete_capability`（**材料**口径）另按 `material_delete_mode`；
5. **§7-1 顺带修正**：`_settle_amend_products` 的字面量是 `"amend_draft"`（不是死查询 `amend_request`）。
"""

from __future__ import annotations

import datetime as dt
import inspect
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.services import (
    archive_entry_service,
    archive_service,
    form_pdf_service,
    form_service,
)
from app.services import maintenance_chain_service as mcs

ARCHIVE_ID = 218
OWNER_ID = 9
MEMBER_ID = 21
DEPT_ADMIN_ID = 50
COLLEGE_ADMIN_ID = 60
COLLEGE = 1
DEPARTMENT = 3

# 线上权限面（`bootstrap_data`）：两个管理员角色**都**持 `maintenance:override` —— §2.6 的根因
DEPT_ADMIN_PERMISSIONS = (
    "maintenance:configure",
    "maintenance:override",
    "maintenance:project:config",
)
COLLEGE_ADMIN_PERMISSIONS = ("maintenance:override", "maintenance:project:dispatch")


# --------------------------------------------------------------------------- #
# 桩
# --------------------------------------------------------------------------- #
def _principal(
    user_id: int = MEMBER_ID,
    *,
    permissions: tuple[str, ...] = (),
    is_super: bool = False,
    data_scope: DataScope = DataScope.SELF,
    college_id: int | None = COLLEGE,
    department_id: int | None = DEPARTMENT,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=college_id,
        department_id=department_id,
        permissions=frozenset(permissions),
        data_scope=data_scope,
        is_super=is_super,
    )


def _dept_admin(**over: Any) -> Principal:
    kwargs: dict[str, Any] = {
        "user_id": DEPT_ADMIN_ID,
        "permissions": DEPT_ADMIN_PERMISSIONS,
        "data_scope": DataScope.DEPARTMENT,
    }
    kwargs.update(over)
    return _principal(**kwargs)


def _college_admin(**over: Any) -> Principal:
    kwargs: dict[str, Any] = {
        "user_id": COLLEGE_ADMIN_ID,
        "permissions": COLLEGE_ADMIN_PERMISSIONS,
        "data_scope": DataScope.COLLEGE,
        "department_id": None,
    }
    kwargs.update(over)
    return _principal(**kwargs)


def _archive(
    *,
    status: str = str(ArchiveStatus.DRAFT),
    archive_type: str = str(ArchiveType.PROJECT),
    review_kind: str | None = None,
    review_submitter_id: int | None = None,
    archived_at: dt.datetime | None = None,
    series_key: str | None = None,
    maintenance_item_id: int | None = None,
    sources: dict[str, Any] | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=ARCHIVE_ID,
        archive_no="A-218",
        name="项目档案 218",
        archive_type=archive_type,
        status=status,
        review_kind=review_kind,
        review_submitter_id=review_submitter_id,
        archived_at=archived_at,
        series_key=series_key,
        maintenance_item_id=maintenance_item_id,
        task_item_id=None,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        prev_status=None,
        updated_at=None,
        config_json={"sources": sources} if sources is not None else None,
    )


def _locked_archive(field: str = "archive_mode", source: str = "COLLEGE") -> SimpleNamespace:
    return _archive(sources={field: {"source": source, "by": COLLEGE_ADMIN_ID, "at": None}})


def _item(*, user_id: int = OWNER_ID) -> SimpleNamespace:
    return SimpleNamespace(
        id=501,
        archive_id=ARCHIVE_ID,
        user_id=user_id,
        status="draft",
        year=2026,
        term=1,
    )


def _read_stub(label: str) -> Any:
    """`_instance_read` 的替身：2026-10-16 起调用方会**回填** `original_revision_id`
    （`read.model_copy(update=…)`）—— 故替身**必须带 `model_copy`**。直接返回裸字符串会让
    整条链 AttributeError（属**桩过时**，不是实现错）。"""
    return SimpleNamespace(model_copy=lambda **_kwargs: label)


def _rows(values: list[Any]) -> Any:
    """`session.scalars(...)` 的返回值：同时支持 `.first()` 与迭代。"""

    class _Rows:
        def __init__(self, items: list[Any]) -> None:
            self._items = list(items)

        def first(self) -> Any:
            return self._items[0] if self._items else None

        def all(self) -> list[Any]:
            """2026-10-16：`session.execute(...).all()` 也要能用（原件 revision 那条查询）。"""
            return list(self._items)

        def __iter__(self) -> Any:
            return iter(self._items)

    return _Rows(values)


class _ScalarsSession:
    """`session.scalars` 依次弹出预置结果；`get` 统一给一个非 None 的占位对象。"""

    def __init__(self, *results: Any) -> None:
        self._queue = list(results)

    async def scalars(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._queue.pop(0) if self._queue else _rows([])

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        """2026-10-16：`list_archive_review_instances` 新增一次 `select(...)`（原件 revision）——
        与 `scalars` **共用同一条预置队列**，缺省给空结果集。"""
        return _rows(self._queue.pop(0) if self._queue else [])

    async def get(self, model: Any, ident: Any) -> Any:  # noqa: ARG002
        return SimpleNamespace(id=ident, created_at=None)

    async def flush(self) -> None:
        return None


class _FakeSession:
    """`flush` / `get` 的最小实现（能力位用例只需要「不是真的打库」）。"""

    def __init__(self) -> None:
        self.flushed = 0

    async def flush(self) -> None:
        self.flushed += 1

    async def get(self, model: Any, ident: Any) -> Any:  # noqa: ARG002
        return SimpleNamespace(id=ident)


def _async_return(value: Any) -> Any:
    async def _inner(*args: Any, **kwargs: Any) -> Any:
        return value

    return _inner


def _access_ctx(archive: Any) -> SimpleNamespace:
    """`ArchiveAccessContext` 的桩（只填 `can_delete` / `can_request_delete` 用到的字段）。"""
    return SimpleNamespace(
        status=str(archive.status),
        uploader_id=None,
        responsible_user_id=None,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        grant_level=None,
        member_user_ids=frozenset(),
    )


def _strip_comments(src: str) -> str:
    """剥掉行内 / 整行 `#` 注释（源码审查用例必须做，注释里会写旧实现的名字）。"""
    return "\n".join(line.split("#", 1)[0] for line in src.splitlines())


# =========================================================================== #
# 1) §2.1 档案删除分级
# =========================================================================== #
@pytest.mark.asyncio
async def test_delete_or_request_rejects_unarchived(monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _archive(status=str(ArchiveStatus.DRAFT))
    ctx = archive_service.ArchiveAccessContext(
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        uploader_id=OWNER_ID,
        responsible_user_id=OWNER_ID,
        status=str(ArchiveStatus.DRAFT),
    )

    async def get_archive(*args: Any, **kwargs: Any) -> Any:
        return archive

    async def get_context(*args: Any, **kwargs: Any) -> Any:
        return ctx

    monkeypatch.setattr(archive_service, "_get_archive", get_archive)
    monkeypatch.setattr(archive_service, "_context_for", get_context)
    with pytest.raises(BusinessError) as exc:
        await archive_service.delete_or_request(
            _FakeSession(),  # type: ignore[arg-type]
            principal=_college_admin(),
            archive_id=ARCHIVE_ID,
            reason="重复建档",
            meta={},
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "仅已归档" in exc.value.message


# =========================================================================== #
# 2) §2.5.1 审核只对「改过的表」
# =========================================================================== #
@pytest.mark.asyncio
async def test_review_scope_start_prefers_amend_draft_record() -> None:
    """第 1 级：最近一条 `amend_draft` 记录优先；`amend_submit` 不能作为起点。"""
    stamp = dt.datetime(2026, 10, 5, 8, 0, tzinfo=dt.UTC)
    archive = _archive(archived_at=dt.datetime(2026, 9, 1, tzinfo=dt.UTC))
    session = _ScalarsSession(_rows([SimpleNamespace(created_at=stamp)]))

    start = await form_service._archive_review_scope_start(session, archive)  # type: ignore[arg-type]
    assert start == stamp


@pytest.mark.asyncio
async def test_review_scope_start_falls_back_to_archived_at() -> None:
    """第 2 级：没有修改记录 → `archived_at`。"""
    archived_at = dt.datetime(2026, 9, 1, tzinfo=dt.UTC)
    session = _ScalarsSession(_rows([]))

    start = await form_service._archive_review_scope_start(
        session,  # type: ignore[arg-type]
        _archive(archived_at=archived_at),
    )

    assert start == archived_at


@pytest.mark.asyncio
async def test_review_scope_start_falls_back_to_latest_version() -> None:
    """第 3 级：没有修改记录、也没有 `archived_at` → 最新 `archive_version.created_at`。"""
    stamp = dt.datetime(2026, 8, 20, tzinfo=dt.UTC)
    session = _ScalarsSession(_rows([]), _rows([SimpleNamespace(created_at=stamp)]))

    start = await form_service._archive_review_scope_start(session, _archive())  # type: ignore[arg-type]
    assert start == stamp


@pytest.mark.asyncio
async def test_review_scope_start_returns_none_when_unknown() -> None:
    """三级都取不到 → `None`（调用方**不过滤**：宁可多显示，也不误藏该看的表）。"""
    session = _ScalarsSession(_rows([]), _rows([]))

    start = await form_service._archive_review_scope_start(session, _archive())  # type: ignore[arg-type]
    assert start is None


@pytest.mark.asyncio
async def test_instances_changed_since_returns_instance_ids() -> None:
    session = _ScalarsSession(_rows([187, 188]))
    changed = await form_service._instances_changed_since(
        session,  # type: ignore[arg-type]
        archive_id=ARCHIVE_ID,
        start=dt.datetime(2026, 10, 1, tzinfo=dt.UTC),
    )
    assert changed == {187, 188}


def _review_instance(instance_id: int, form_id: int) -> SimpleNamespace:
    return SimpleNamespace(id=instance_id, form_id=form_id, version_id=700 + instance_id)


@pytest.mark.asyncio
async def test_review_instances_only_changed_default_filters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`only_changed=True`（默认）→ 只返回 `updated_at > 起始时间` 的实例。"""
    archive = _archive(archived_at=dt.datetime(2026, 10, 1, tzinfo=dt.UTC))
    monkeypatch.setattr(archive_service, "ensure_can_review_archive", _async_return(archive))
    monkeypatch.setattr(
        form_pdf_service,
        "instances_for_archive",
        _async_return([_review_instance(187, 7), _review_instance(188, 8)]),
    )
    monkeypatch.setattr(form_service, "_get_form_or_404", _async_return(SimpleNamespace()))
    monkeypatch.setattr(form_service, "_instance_read", _async_return(_read_stub("read")))

    # 查询顺序 = ① `_archive_review_scope_start`（ReviewRecord）② 原件 revision（`execute`，
    # 本用例给空 → 不触发材料查询）③ `_instances_changed_since`。
    session = _ScalarsSession(_rows([]), _rows([]), _rows([187]))
    kept = await form_service.list_archive_review_instances(
        session,  # type: ignore[arg-type]
        principal=_college_admin(),
        archive_id=ARCHIVE_ID,
    )

    assert kept == ["read"]


@pytest.mark.asyncio
async def test_review_instances_only_changed_false_returns_all(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`only_changed=False` → 全量（排查 / 兼容用）。"""
    archive = _archive(archived_at=dt.datetime(2026, 10, 1, tzinfo=dt.UTC))
    monkeypatch.setattr(archive_service, "ensure_can_review_archive", _async_return(archive))
    monkeypatch.setattr(
        form_pdf_service,
        "instances_for_archive",
        _async_return([_review_instance(187, 7), _review_instance(188, 8)]),
    )
    monkeypatch.setattr(form_service, "_get_form_or_404", _async_return(SimpleNamespace()))
    monkeypatch.setattr(form_service, "_instance_read", _async_return(_read_stub("read")))

    kept = await form_service.list_archive_review_instances(
        _ScalarsSession(),  # type: ignore[arg-type]
        principal=_college_admin(),
        archive_id=ARCHIVE_ID,
        only_changed=False,
    )

    assert kept == ["read", "read"]


@pytest.mark.asyncio
async def test_review_instances_falls_back_to_all_when_nothing_changed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """2026-10-17 线上修复：`only_changed` 筛完**为空** ⇒ 退回全量。

    场景：进入「修改中」与首次保存内容在**同一事务**完成（线上 archive 690），
    `review_record(amend_draft).created_at` == `archive_form_data.updated_at`，
    改动集为空 → 旧实现返回 `[]`，审核人**什么都看不到**。
    """
    archive = _archive(archived_at=dt.datetime(2026, 10, 1, tzinfo=dt.UTC))
    monkeypatch.setattr(archive_service, "ensure_can_review_archive", _async_return(archive))
    monkeypatch.setattr(
        form_pdf_service,
        "instances_for_archive",
        _async_return([_review_instance(187, 7), _review_instance(188, 8)]),
    )
    monkeypatch.setattr(form_service, "_get_form_or_404", _async_return(SimpleNamespace()))
    monkeypatch.setattr(form_service, "_instance_read", _async_return(_read_stub("read")))

    # 查询顺序：① scope_start（ReviewRecord）② 原件 revision（execute → 空）③ changed set（**空**）
    session = _ScalarsSession(_rows([]), _rows([]), _rows([]))
    kept = await form_service.list_archive_review_instances(
        session,  # type: ignore[arg-type]
        principal=_college_admin(),
        archive_id=ARCHIVE_ID,
    )

    assert kept == ["read", "read"]


def test_instances_changed_since_uses_inclusive_bound() -> None:
    """边界必须**包含**起点：起点与首次改动同微秒（同一事务）时不能被排除。"""
    import inspect

    src = inspect.getsource(form_service._instances_changed_since)
    assert "ArchiveFormData.updated_at >= start" in src
    assert "ArchiveFormData.updated_at > start" not in src


# =========================================================================== #
# 3) §2.6 学院锁修正
# =========================================================================== #
def test_can_override_config_excludes_maintenance_override() -> None:
    """放行集合只剩「超管 + 学院（`project:dispatch`）」—— `override` 不再特权。"""
    assert mcs._can_override_config(_principal(is_super=True)) is True
    assert mcs._can_override_config(_college_admin()) is True
    assert mcs._can_override_config(_dept_admin()) is False
    assert mcs._can_override_config(_principal(permissions=("maintenance:override",))) is False


def test_department_write_to_college_locked_field_is_forbidden() -> None:
    """教研改学院已锁字段 → **403**（COLLEGE / ADMIN / OVERRIDE 三种锁定来源都拦）。"""
    for source in ("COLLEGE", "ADMIN", "OVERRIDE"):
        archive = _locked_archive("archive_mode", source)
        with pytest.raises(BusinessError) as exc:
            mcs._assert_field_writable(
                archive, _dept_admin(), field="archive_mode", label="档案模式"
            )
        assert exc.value.code == int(ErrorCode.FORBIDDEN)
        assert "档案模式已由学院设置" in exc.value.message


def test_college_and_super_can_write_college_locked_field() -> None:
    """学院 / 超管改已锁字段 → 放行（放行集合未误伤）。"""
    for principal in (_college_admin(), _principal(is_super=True)):
        mcs._assert_field_writable(
            _locked_archive("archive_mode", "COLLEGE"),
            principal,
            field="archive_mode",
            label="档案模式",
        )


def test_department_can_fill_field_college_left_empty() -> None:
    """学院**留空**的字段（无来源 / `DEPARTMENT`）；教研可改。"""
    for archive in (_archive(), _locked_archive("archive_mode", "DEPARTMENT")):
        mcs._assert_field_writable(
            archive, _dept_admin(), field="archive_mode", label="档案模式"
        )


@pytest.mark.asyncio
async def test_capabilities_align_with_gate_for_department() -> None:
    """能力位与闸门**同源**：教研视角下学院锁住的字段一律 `False`。"""
    caps = await mcs.project_config_capabilities(
        _FakeSession(),  # type: ignore[arg-type]
        principal=_dept_admin(),
        archive=_locked_archive("archive_mode", "COLLEGE"),
    )
    assert caps["can_edit_mode"] is False
    # 未被锁的字段照常可编辑；逐表分配 / 协作人恒可编辑（教研室专属）
    assert caps["can_edit_deadline"] is True
    assert caps["can_edit_form_assignment"] is True
    assert caps["can_edit_members"] is True


@pytest.mark.asyncio
async def test_capabilities_privileged_still_overrides_flow_gate() -> None:
    """学院 / 超管即使项目已提交也保留配置能力（`privileged` 分支）。"""
    for principal in (_college_admin(), _principal(is_super=True)):
        caps = await mcs.project_config_capabilities(
            _FakeSession(),  # type: ignore[arg-type]
            principal=principal,
            archive=_archive(status="submitted"),
        )
        assert all(caps.values()), principal.user_id


def test_config_source_for_principal_shares_the_override_set() -> None:
    """来源标签与 `_can_override_config` **同源**（否则教研自锁）。"""
    assert mcs.config_source_for_principal(_principal(is_super=True)) == "ADMIN"
    assert mcs.config_source_for_principal(_college_admin()) == "ADMIN"
    assert mcs.config_source_for_principal(_dept_admin()) == "DEPARTMENT"
    assert mcs.config_source_for_principal(_principal(permissions=())) == "DEPARTMENT"


def test_department_write_does_not_self_lock() -> None:
    """教研写一个未锁字段 → 来源记 `DEPARTMENT`（**不锁**）→ 仍可再改（防自锁回归）。"""
    principal = _dept_admin()
    archive = _archive()
    mcs._write_config_sources(
        archive,
        updates={"deadline": "2027-08-31"},
        source=mcs.config_source_for_principal(principal),
        by=int(principal.user_id),
    )
    assert mcs.config_field_source(archive, "deadline") == "DEPARTMENT"
    # 第二次修改仍放行（若来源被记成 ADMIN 就会 403）
    mcs._assert_field_writable(archive, principal, field="deadline", label="截止日期")


# =========================================================================== #
# 4) §2.7 项目档案内容删除分级
# =========================================================================== #
def test_college_delete_tier_matrix() -> None:
    """学院档 = 超管 / `project:dispatch` / `data_scope=COLLEGE` 同院。"""
    archive = _archive()
    assert archive_entry_service.can_delete_project_content_directly(
        _principal(is_super=True), archive
    )
    assert archive_entry_service.can_delete_project_content_directly(_college_admin(), archive)
    assert archive_entry_service.can_delete_project_content_directly(
        _principal(permissions=(), data_scope=DataScope.COLLEGE, department_id=None), archive
    )
    # 教研 / 教师 / 异院学院 都不在学院档
    assert not archive_entry_service.can_delete_project_content_directly(_dept_admin(), archive)
    assert not archive_entry_service.can_delete_project_content_directly(_principal(), archive)
    outsider = _principal(
        permissions=(), data_scope=DataScope.COLLEGE, college_id=99, department_id=None
    )
    assert not archive_entry_service.can_delete_project_content_directly(outsider, archive)


def test_delete_version_draft_matrix() -> None:
    """Phase 99 §5（未归档 / 草稿）：超管 / 学院（本院）✓；**教研 ✗**；教师 / 跨组织 ✗。

    文件版本删除是**独立**口径：材料删除在草稿态给本人 / 本组织教研 `draft_direct`，
    版本删除在草稿态一律 `deny`（`version_delete_mode` 没有 `draft_direct` 档）。
    """
    archive = _archive()
    assert not archive_entry_service.can_delete_project_version(_principal(is_super=True), archive)
    assert not archive_entry_service.can_delete_project_version(
        _principal(user_id=OWNER_ID), archive, owner_user_id=OWNER_ID
    )
    # Phase 191：草稿态不允许任何角色从普通入口删版本
    assert not archive_entry_service.can_delete_project_version(_college_admin(), archive)
    # 教研档：草稿 → deny（不继承材料删除的 draft_direct）
    assert not archive_entry_service.can_delete_project_version(_dept_admin(), archive)
    assert (
        archive_entry_service.version_delete_mode(_dept_admin(), archive)
        == archive_entry_service.MATERIAL_DELETE_DENY
    )
    assert not archive_entry_service.can_delete_project_version(
        _principal(), archive, owner_user_id=OWNER_ID
    )
    outsider = _dept_admin(college_id=99, department_id=99)
    assert not archive_entry_service.can_delete_project_version(outsider, archive)


def test_delete_version_archived_matrix() -> None:
    """Phase 97 §3.6（已归档）：超管 / 学院（本院）→ ✓ 直删；教研（本院本室）→ ✓ 审核；教师 ✗。"""
    archived = _archive(status=str(ArchiveStatus.ARCHIVED))
    assert archive_entry_service.can_delete_project_version(
        _principal(is_super=True), archived
    )
    assert archive_entry_service.can_delete_project_version(_college_admin(), archived)
    assert archive_entry_service.can_delete_project_version(_dept_admin(), archived)
    assert not archive_entry_service.can_delete_project_version(
        _principal(user_id=OWNER_ID), archived, owner_user_id=OWNER_ID
    )
    # 跨院学院 / 跨室教研 → 拒
    assert not archive_entry_service.can_delete_project_version(
        _college_admin(college_id=99), archived
    )
    assert not archive_entry_service.can_delete_project_version(
        _dept_admin(department_id=99), archived
    )
    # 裁决三态（学院 direct / 教研 review）—— **版本**口径（Phase 99 §5）
    assert (
        archive_entry_service.version_delete_mode(_college_admin(), archived)
        == archive_entry_service.MATERIAL_DELETE_REVIEW
    )
    assert (
        archive_entry_service.version_delete_mode(_dept_admin(), archived)
        == archive_entry_service.MATERIAL_DELETE_REVIEW
    )


def test_delete_version_void_moved_out_of_review() -> None:
    """Phase 98 §7：**只有已归档**允许教研 `review`；`void` 移出 review 集合（教研 deny）。

    超管 / 学院本院仍走 `direct`（与归档口径无差别）；教研对 void 档案不再有删除审核权。
    """
    archive = _archive(status=str(ArchiveStatus.VOID))
    assert not archive_entry_service.can_delete_project_version(_principal(is_super=True), archive)
    assert not archive_entry_service.can_delete_project_version(_college_admin(), archive)
    assert not archive_entry_service.can_delete_project_version(_dept_admin(), archive)
    assert not archive_entry_service.can_delete_project_version(_principal(), archive)


def test_delete_capability_converges_for_archived_project() -> None:
    """能力位与裁决同源（Phase 97 §3.1）：超管 / 学院（本院）direct、教研（已归档）review。"""
    item = _item()
    archived = _archive(status=str(ArchiveStatus.ARCHIVED))

    assert (
        archive_entry_service._delete_capability(_principal(is_super=True), item, archived)
        is True
    )
    assert archive_entry_service._delete_capability(_college_admin(), item, archived) is True
    assert archive_entry_service._delete_capability(_dept_admin(), item, archived) is True
    assert archive_entry_service._delete_capability(_principal(), item, archived) is False
    # 跨院学院 / 跨院教研 → 拒（Phase 97 §3.7）
    assert (
        archive_entry_service._delete_capability(
            _college_admin(college_id=99), item, archived
        )
        is False
    )
    assert (
        archive_entry_service._delete_capability(
            _dept_admin(college_id=99, department_id=99), item, archived
        )
        is False
    )


def test_delete_capability_keeps_maintenance_behaviour() -> None:
    """维护档案与项目档案**同一裁决**（Phase 97 §3.1：`supports_material_chain` 两类都认）。"""
    item = _item()
    archived_maintenance = _archive(
        status=str(ArchiveStatus.ARCHIVED), archive_type=str(ArchiveType.MAINTENANCE)
    )
    assert (
        archive_entry_service._delete_capability(
            _principal(is_super=True), item, archived_maintenance
        )
        is True
    )
    assert (
        archive_entry_service._delete_capability(_college_admin(), item, archived_maintenance)
        is True
    )
    assert (
        archive_entry_service._delete_capability(_dept_admin(), item, archived_maintenance)
        is True
    )
    assert (
        archive_entry_service._delete_capability(_principal(), item, archived_maintenance)
        is False
    )

    # 未归档维护档案：Phase 99 §2 起本组织教研也可直删（`draft_direct`）；超管 / 学院仍可
    draft_maintenance = _archive(
        status=str(ArchiveStatus.DRAFT), archive_type=str(ArchiveType.MAINTENANCE)
    )
    assert (
        archive_entry_service._delete_capability(_dept_admin(), item, draft_maintenance) is False
    )
    assert (
        archive_entry_service._delete_capability(
            _principal(is_super=True), item, draft_maintenance
        )
        is False
    )





def test_delete_capability_is_assembled_in_entry_reads() -> None:
    """§2.7.3 装配回归：`_entry_reads` 的能力位真的走 `_delete_capability`（Phase 76 教训）。"""
    src = _strip_comments(inspect.getsource(archive_entry_service._entry_reads))
    # Phase 100 §3：`can_delete` 仍走 `_delete_capability`（单一真源不变），
    # 但协作人看**别人**材料时先短路成 False（`_other_member_material`），
    # 并把 `member_confirmed` 透传进去（确认后锁自己的删除入口）。
    assert '"can_delete": (' in src
    assert "_delete_capability(" in src
    assert "member_confirmed=_member_confirmed" in src


# =========================================================================== #
# 5) §7-1 顺带修正：`_settle_amend_products` 的字面量
# =========================================================================== #
def test_settle_amend_products_uses_amend_draft_literal() -> None:
    """死查询修正：查的是**实际写入值** `amend_draft`，不再是无人写入的 `amend_request`。"""
    src = _strip_comments(inspect.getsource(archive_service._settle_amend_products))
    assert '"amend_draft"' in src
    assert '"amend_request"' not in src
