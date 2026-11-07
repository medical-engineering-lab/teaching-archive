# -*- coding: utf-8 -*-
"""Phase 118 · 覆盖率补测：`maintenance_chain_service.create_project`（守卫链 + 直建主路）。

**只加测试，不改实现**（见 `docs/phase118-backend-coverage-closure.md` §4）。

`create_project`（`:4206-4610`，415 行）是「学院下发 / 教研室自建 / 勾选主任批量下发」的
统一入口。本文件按**三段**覆盖 —— 判据不是百分比，是「改这个函数时有网兜」：

1. **守卫链（零 DB）**：项目名 / 学院 / 学年 / 分栏解析 / 模式 × 表格 互斥 / 主任通道 /
   负责人必填与**组织范围**。这些是 400/404/403 的契约面，最怕回归。
2. **批量下发通道**：`use_director` 的「先选教研室」「主任缺失要列名」。
3. **直建主路（最小桩）**：把 `repo.batch_create` / `archive_service.create_archive` /
   `_ensure_project_member_visibility_item` 换掉，跑通一条 happy path（batch → archive → 成员计数）。
"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive
from app.models.department import Department
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.models.form import ArchiveForm
from app.models.user import User as SysUser
from app.services import maintenance_chain_service as mcs

COLLEGE = 1
DEPARTMENT = 3
OWNER_ID = 50
BATCH_ID = 5001
ARCHIVE_ID = 7001
DEADLINE = dt.date(2027, 1, 20)


# --------------------------------------------------------------------------- #
# 桩
# --------------------------------------------------------------------------- #
def _principal(
    *,
    user_id: int = OWNER_ID,
    college_id: int | None = COLLEGE,
    department_id: int | None = None,
    is_super: bool = False,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=college_id,
        department_id=department_id,
        permissions=frozenset(),
        data_scope=DataScope.COLLEGE,
        is_super=is_super,
    )


def _payload(**over: Any) -> SimpleNamespace:
    """`create_project` 只按 `getattr` 读字段 —— 用 SimpleNamespace 即可。

    缺省 `category_id=5` + `deadline` 已给：**绕开** `_fallback_category` / `_deadline_default`
    这两条会打库的兜底，让守卫用例真正零 DB。
    """
    base: dict[str, Any] = {
        "title": "项目A",
        "college_id": None,  # 由 principal 提供
        "year": 2026,
        "term": 0,
        "category_id": 5,
        "form_ids": [],
        "deadline": DEADLINE,
        "archive_mode": "FORM_AND_ATTACHMENT",
        "department_ids": [],
        "contributor_ids": [],
        "owner_user_id": None,
        "use_director": False,
        "archive_no": None,
        "description": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


class _Session:
    """最小桩：`get` 按 (模型, 主键) 取；`scalar` 按队列给（缺省 0）。"""

    def __init__(
        self,
        *,
        get_map: dict[tuple[Any, int], Any] | None = None,
        scalar_queue: list[Any] | None = None,
    ) -> None:
        self._get = dict(get_map or {})
        self._scalar = list(scalar_queue or [])
        self.added: list[Any] = []
        self.flushed = 0

    async def get(self, entity: Any, pk: Any, **_kw: Any) -> Any:
        return self._get.get((entity, int(pk)))

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._scalar.pop(0) if self._scalar else 0

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1


async def _call(session: _Session, *, payload: Any, principal: Principal | None = None) -> Any:
    return await mcs.create_project(
        session,  # type: ignore[arg-type]
        principal=principal or _principal(),
        payload=payload,
        meta={},
    )


# =========================================================================== #
# §1 守卫链（零 DB）
# =========================================================================== #
@pytest.mark.asyncio
async def test_project_title_required() -> None:
    with pytest.raises(BusinessError) as exc:
        await _call(_Session(), payload=_payload(title="   "))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "项目名称为必填" in exc.value.message


@pytest.mark.asyncio
async def test_project_college_required() -> None:
    """学院不手填也解析不出来 → 400（绝不落 0 让 DB 抛 IntegrityError）。"""
    with pytest.raises(BusinessError) as exc:
        await _call(
            _Session(),
            payload=_payload(college_id=None),
            principal=_principal(college_id=None, department_id=None),
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "项目必须归属一个学院" in exc.value.message


@pytest.mark.asyncio
async def test_project_year_out_of_range() -> None:
    with pytest.raises(BusinessError) as exc:
        await _call(_Session(), payload=_payload(year=1999))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "学年不合法" in exc.value.message


@pytest.mark.asyncio
async def test_category_from_missing_form_404() -> None:
    """`category_id=0` + 给了表号 → 先取表；表不存在 → **404**（不静默退兜底栏目）。"""
    session = _Session(get_map={(ArchiveForm, 999): None})
    with pytest.raises(BusinessError) as exc:
        await _call(session, payload=_payload(category_id=0, form_ids=[999]))
    assert exc.value.code == int(ErrorCode.NOT_FOUND)
    assert "表 999 不存在" in exc.value.message


@pytest.mark.asyncio
async def test_category_from_form_without_category_400() -> None:
    session = _Session(
        get_map={(ArchiveForm, 1): SimpleNamespace(id=1, name="表A", category_id=None)}
    )
    with pytest.raises(BusinessError) as exc:
        await _call(session, payload=_payload(category_id=0, form_ids=[1]))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "未绑定档案栏目" in exc.value.message


@pytest.mark.asyncio
async def test_attachment_only_cannot_carry_form() -> None:
    with pytest.raises(BusinessError) as exc:
        await _call(
            _Session(),
            payload=_payload(archive_mode="ATTACHMENT_ONLY", form_ids=[1]),
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "无表格（仅附件）模式不能再选表格" in exc.value.message


@pytest.mark.asyncio
async def test_at_most_one_form_phase80() -> None:
    """Phase 80：一个项目档案只能配置一张表格（前端已改单选，这里是后端兜底）。"""
    with pytest.raises(BusinessError) as exc:
        await _call(_Session(), payload=_payload(form_ids=[1, 2]))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "一个项目档案只能配置一张表格" in exc.value.message


@pytest.mark.asyncio
async def test_form_only_must_pick_a_form() -> None:
    """`FORM_ONLY`（在线填表）**必选一张** —— 与 `FORM_AND_ATTACHMENT` 的宽松口径区分开。"""
    with pytest.raises(BusinessError) as exc:
        await _call(_Session(), payload=_payload(archive_mode="FORM_ONLY", form_ids=[]))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "在线填表模式必须选择一张表格" in exc.value.message


# =========================================================================== #
# §2 `use_director` 批量下发通道
# =========================================================================== #
@pytest.mark.asyncio
async def test_use_director_requires_departments() -> None:
    with pytest.raises(BusinessError) as exc:
        await _call(
            _Session(),
            payload=_payload(use_director=True, department_ids=[]),
            principal=_principal(college_id=COLLEGE, department_id=None),
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "勾选「教研室主任为负责人」前请先选择下发教研室" in exc.value.message


@pytest.mark.asyncio
async def test_use_director_missing_director_lists_department(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """某个室没主任 → **明确列名**报错，绝不静默跳过（否则项目发下去没人负责）。"""

    async def no_director(_session: Any, _department_id: int) -> Any:
        return None

    monkeypatch.setattr(mcs, "_department_director", no_director)
    session = _Session(get_map={(Department, DEPARTMENT): SimpleNamespace(id=DEPARTMENT, name="软件教研室")})
    with pytest.raises(BusinessError) as exc:
        await _call(session, payload=_payload(use_director=True, department_ids=[DEPARTMENT]))
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "软件教研室" in exc.value.message
    assert "未设置主任" in exc.value.message


# =========================================================================== #
# §3 负责人 / 协作人的组织范围（方案 §6）
# =========================================================================== #
@pytest.mark.asyncio
async def test_owner_user_not_found_404() -> None:
    session = _Session(get_map={(SysUser, 999): None})
    with pytest.raises(BusinessError) as exc:
        await _call(session, payload=_payload(owner_user_id=999))
    assert exc.value.code == int(ErrorCode.NOT_FOUND)
    assert "教师 999 不存在" in exc.value.message


@pytest.mark.asyncio
async def test_owner_soft_deleted_is_404() -> None:
    """软删用户等同不存在（`deleted_at is not None`）。"""
    session = _Session(
        get_map={(SysUser, 77): SimpleNamespace(id=77, deleted_at=dt.datetime(2026, 1, 1))}
    )
    with pytest.raises(BusinessError) as exc:
        await _call(session, payload=_payload(owner_user_id=77))
    assert exc.value.code == int(ErrorCode.NOT_FOUND)


@pytest.mark.asyncio
async def test_member_out_of_department_scope_403() -> None:
    """教研室管理员 → scope=`department`；只能指定**本室**教师。"""
    session = _Session(
        get_map={
            (SysUser, 77): SimpleNamespace(
                id=77, deleted_at=None, college_id=COLLEGE, department_id=9
            )
        }
    )
    with pytest.raises(BusinessError) as exc:
        await _call(
            session,
            payload=_payload(owner_user_id=77),
            principal=_principal(college_id=COLLEGE, department_id=DEPARTMENT),
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
    assert "只能指定本教研室教师" in exc.value.message


@pytest.mark.asyncio
async def test_member_out_of_college_scope_403() -> None:
    """学院管理员 → scope=`college`；只能指定**本院**教师。"""
    session = _Session(
        get_map={
            (SysUser, 77): SimpleNamespace(
                id=77, deleted_at=None, college_id=9, department_id=9
            )
        }
    )
    with pytest.raises(BusinessError) as exc:
        await _call(session, payload=_payload(owner_user_id=77), principal=_principal(college_id=COLLEGE))
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
    assert "只能指定本院教师" in exc.value.message


# =========================================================================== #
# §4 直建主路（最小桩）
# =========================================================================== #
@pytest.mark.asyncio
async def test_direct_create_happy_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """跑通「无负责人 + 仅附件」的直建主路：batch → archive → 成员计数回填。"""
    from app.services import archive_service

    batch = SimpleNamespace(id=BATCH_ID)
    archive = SimpleNamespace(
        id=ARCHIVE_ID,
        category_id=5,
        archive_type=None,
        project_id=None,
        status=None,
        config_json=None,
    )

    async def fake_batch_create(_session: Any, **_kw: Any) -> Any:
        return batch

    async def fake_create_archive(_session: Any, **_kw: Any) -> Any:
        return SimpleNamespace(archive_id=ARCHIVE_ID)

    async def fake_visibility(_session: Any, **_kw: Any) -> Any:
        return None

    monkeypatch.setattr(mcs.repo, "batch_create", fake_batch_create)
    monkeypatch.setattr(archive_service, "create_archive", fake_create_archive)
    monkeypatch.setattr(mcs, "_ensure_project_member_visibility_item", fake_visibility)

    # scalar 队列依次回答：owner_count(=0, 双保险) → member_count(=1)
    session = _Session(get_map={(Archive, ARCHIVE_ID): archive}, scalar_queue=[0, 1])
    out = await _call(session, payload=_payload())

    assert out == {
        "batch_id": BATCH_ID,
        "archive_id": ARCHIVE_ID,
        "owner_user_id": None,
        "member_count": 1,
    }
    # 建档后把 batch / 类型 / 状态挂到档案上（Phase 34 §3.1 / Phase 47）
    assert archive.project_id == BATCH_ID
    assert archive.archive_type == ArchiveType.PROJECT
    assert archive.status == ArchiveStatus.DRAFT
    assert session.flushed >= 2

@pytest.mark.asyncio
async def test_direct_create_notifies_department_side(monkeypatch: pytest.MonkeyPatch) -> None:
    """学院下发项目（即使已指定教研室负责人）必须产生一次项目下发通知。"""
    from app.services import archive_service, notification_service

    batch = SimpleNamespace(id=BATCH_ID)
    archive = SimpleNamespace(
        id=ARCHIVE_ID,
        category_id=5,
        archive_type=None,
        project_id=None,
        status=None,
        config_json=None,
        config_status="pending_config",
    )
    captured: dict[str, Any] = {}

    async def fake_batch_create(_session: Any, **_kw: Any) -> Any:
        return batch

    async def fake_create_archive(_session: Any, **_kw: Any) -> Any:
        return SimpleNamespace(archive_id=ARCHIVE_ID)

    async def fake_visibility(_session: Any, **_kw: Any) -> Any:
        return None

    async def fake_notify(_session: Any, **kwargs: Any) -> int:
        captured.update(kwargs)
        return 1

    monkeypatch.setattr(mcs.repo, "batch_create", fake_batch_create)
    monkeypatch.setattr(archive_service, "create_archive", fake_create_archive)
    monkeypatch.setattr(mcs, "_ensure_project_member_visibility_item", fake_visibility)
    monkeypatch.setattr(notification_service, "notify_project_dispatched", fake_notify)

    # scalar 队列：department_task 已存在=0 → owner_count=0 → member_count=1
    session = _Session(get_map={(Archive, ARCHIVE_ID): archive}, scalar_queue=[0, 0, 1])
    await _call(session, payload=_payload(department_ids=[DEPARTMENT]))

    assert captured["department_ids"] == [DEPARTMENT]
    assert captured["owner_user_id"] is None
    assert captured["actor_id"] == OWNER_ID
    assert captured["archive"] is archive


@pytest.mark.asyncio
async def test_project_dispatch_notification_recipients_and_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """通知同时覆盖目标教研室管理员与已指定负责人，并排除操作者。"""
    from app.services import notification_service

    class _Scalars:
        def all(self) -> list[int]:
            return [6, 8]

    class _NotifySession:
        async def scalars(self, _stmt: Any) -> _Scalars:
            return _Scalars()

    async def fake_config(_session: Any) -> Any:
        return notification_service.NotifyConfig(
            enabled=True,
            due_days=(7, 3, 1),
            overdue_enabled=True,
            review_pending_enabled=True,
            retention_days=180,
        )

    captured: dict[str, Any] = {}

    async def fake_create_many(_session: Any, rows: list[dict[str, Any]]) -> int:
        captured["rows"] = rows
        return len(rows)

    monkeypatch.setattr(notification_service, "load_config", fake_config)
    monkeypatch.setattr(notification_service.notification_repository, "create_many", fake_create_many)
    archive = SimpleNamespace(id=11, name="项目A", year=2026)
    inserted = await notification_service.notify_project_dispatched(
        _NotifySession(),  # type: ignore[arg-type]
        archive=archive,
        department_ids=[DEPARTMENT],
        owner_user_id=8,
        actor_id=7,
        dispatched_at=dt.datetime(2026, 10, 22, 12, 0, tzinfo=dt.UTC),
    )

    assert inserted == 2
    assert {row["user_id"] for row in captured["rows"]} == {6, 8}
    assert {row["type"] for row in captured["rows"]} == {"project_dispatched"}
    assert len({row["dedup_key"] for row in captured["rows"]}) == 1
