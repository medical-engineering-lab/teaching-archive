# -*- coding: utf-8 -*-
"""Phase 118 · 覆盖率补测：`maintenance_chain_service.update_project`（守卫链 + 三条变更支路）。

**只加测试，不改实现**（见 `docs/phase118-backend-coverage-closure.md` §4）。

`update_project`（`:4744-4992`，约 98 条语句）是「项目档案编辑 / 变更人员」的唯一入口
（方案 §5）。它一次能改**四样东西**，每条都是独立分支，也正是最容易回归的地方：

1. **守卫链**：管理端组织范围（`_load_project_for_admin`）+ 已提交 / 已归档 / 已撤销
   不可编辑（400）。
2. **负责人变更**：404 不存在 / 403 越范围；`keep_progress=True` 只换人，
   `False` 时原负责人 **pending** 维护项作废并按原表单给新负责人重建（前端二次确认后才许传 False）。
3. **协作人全量替换**：新名单建行；被移除者**名下有维护记录则保留行**（审计留痕）。
4. **截止日期 / 说明**：截止日期挂在 `task_batch` 上并同步未提交维护项。

桩法同 `test_phase118_create_project.py`：`_Session` 用「`get` 按 (模型, 主键) 查 +
`scalars`/`scalar` 按队列吐」，把 `audit_repository` / `notification_repository` / `repo`
三个写库出口换成记账桩，于是每个用例都零 DB。
"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive, ArchiveMember
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.models.maintenance import TaskBatch
from app.models.user import User as SysUser
from app.services import maintenance_chain_service as mcs

COLLEGE = 1
DEPARTMENT = 3
ARCHIVE_ID = 7001
BATCH_ID = 5001
OLD_OWNER = 50
NEW_OWNER = 60
DEADLINE = dt.date(2027, 1, 20)
NEW_DEADLINE = dt.date(2027, 3, 1)

ADMIN_PERM = "maintenance:project:config"


# --------------------------------------------------------------------------- #
# 桩
# --------------------------------------------------------------------------- #
def _principal(
    *,
    user_id: int = 1,
    college_id: int | None = COLLEGE,
    department_id: int | None = None,
    is_super: bool = True,
    permissions: frozenset[str] = frozenset(),
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=college_id,
        department_id=department_id,
        permissions=permissions,
        data_scope=DataScope.ALL if is_super else DataScope.COLLEGE,
        is_super=is_super,
    )


def _archive(**over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "deleted_at": None,
        "archive_type": ArchiveType.PROJECT,
        "project_id": BATCH_ID,
        "status": ArchiveStatus.DRAFT,
        "college_id": COLLEGE,
        "department_id": DEPARTMENT,
        "name": "项目A",
        "description": None,
        "responsible_user_id": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _batch(**over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "id": BATCH_ID,
        "deadline": DEADLINE,
        "term": 2026,
        "created_by": 1,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _member(user_id: int, role: str) -> SimpleNamespace:
    return SimpleNamespace(
        archive_id=ARCHIVE_ID,
        user_id=user_id,
        role=role,
        status="pending",
        assigned_scope=[],
    )


def _item(status: str = "pending", **over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "form_id": 11,
        "entry_id": None,
        "year": 2026,
        "term": 0,
        "deadline": DEADLINE,
        "college_id": COLLEGE,
        "department_id": DEPARTMENT,
        "status": status,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _payload(**over: Any) -> SimpleNamespace:
    """`update_project` 全按 `getattr` 读字段 —— `SimpleNamespace` 足够。

    缺省是「什么都不改」：三个变更开关都给 `None` / `False`，于是 `changes == {}`，
    正好用来看住「无变更则不发审计、不发通知」这条。
    """
    base: dict[str, Any] = {
        "owner_user_id": None,
        "keep_progress": True,
        "contributor_ids": None,
        "clear_deadline": False,
        "deadline": None,
        "description": None,
        "reason": "常规调整",
    }
    base.update(over)
    return SimpleNamespace(**base)


class _Scalars:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = list(rows)

    def all(self) -> list[Any]:
        return list(self._rows)


class _Session:
    """最小桩：`get` 按 (模型, 主键) 取；`scalars` 按队列吐 `all()` 结果；`scalar` 同理。

    `scalar` 缺省回 `None` —— 在「协作人有没有维护记录」那处恰好等于「没有记录 → 可删」。
    """

    def __init__(
        self,
        *,
        get_map: dict[tuple[Any, int], Any] | None = None,
        scalars_queue: list[list[Any]] | None = None,
        scalar_queue: list[Any] | None = None,
    ) -> None:
        self._get = dict(get_map or {})
        self._scalars = list(scalars_queue or [])
        self._scalar = list(scalar_queue or [])
        self.added: list[Any] = []
        self.deleted: list[Any] = []
        self.flushed = 0

    async def get(self, entity: Any, pk: Any, **_kw: Any) -> Any:
        return self._get.get((entity, int(pk)))

    async def scalars(self, stmt: Any) -> _Scalars:  # noqa: ARG002
        return _Scalars(self._scalars.pop(0) if self._scalars else [])

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._scalar.pop(0) if self._scalar else None

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)

    async def flush(self) -> None:
        self.flushed += 1


def _session(
    *,
    archive: Any | None = None,
    batch: Any | None = None,
    get_map: dict[tuple[Any, int], Any] | None = None,
    scalars_queue: list[list[Any]] | None = None,
    scalar_queue: list[Any] | None = None,
) -> _Session:
    base: dict[tuple[Any, int], Any] = {
        (Archive, ARCHIVE_ID): archive if archive is not None else _archive(),
        (TaskBatch, BATCH_ID): batch if batch is not None else _batch(),
    }
    base.update(get_map or {})
    return _Session(
        get_map=base,
        scalars_queue=scalars_queue,
        scalar_queue=scalar_queue,
    )


def _patch_io(monkeypatch: pytest.MonkeyPatch) -> tuple[list[Any], list[Any]]:
    """把两个写库出口换成记账桩：审计流水 + 站内通知。"""
    audits: list[Any] = []
    notices: list[Any] = []

    async def fake_audit(*_a: Any, **_kw: Any) -> None:
        audits.append(_kw)

    async def fake_notify(_session: Any, rows: list[Any]) -> int:
        notices.append(rows)
        return len(rows)

    monkeypatch.setattr(mcs.audit_repository, "create_operation_log", fake_audit)
    monkeypatch.setattr(mcs.notification_repository, "create_many", fake_notify)
    return audits, notices


async def _call(
    session: _Session, *, payload: Any, principal: Principal | None = None
) -> Any:
    return await mcs.update_project(
        session,  # type: ignore[arg-type]
        principal=principal or _principal(),
        archive_id=ARCHIVE_ID,
        payload=payload,
        meta={},
    )


# =========================================================================== #
# §1 守卫链（零 DB）
# =========================================================================== #
@pytest.mark.parametrize(
    "status",
    [
        ArchiveStatus.SUBMITTED,
        ArchiveStatus.ARCHIVED,
        ArchiveStatus.VOID,
    ],
)
@pytest.mark.asyncio
async def test_edit_blocked_status_400(status: ArchiveStatus) -> None:
    """已提交 / 已归档 / 已撤销 → 400（审核中的走审核退回流程，不许改人员）。"""
    with pytest.raises(BusinessError) as exc:
        await _call(_session(archive=_archive(status=status)), payload=_payload())
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "不能再编辑或变更人员" in exc.value.message


@pytest.mark.asyncio
async def test_archive_not_found_404() -> None:
    with pytest.raises(BusinessError) as exc:
        await _call(
            _Session(get_map={(Archive, ARCHIVE_ID): None}),
            payload=_payload(),
        )
    assert exc.value.code == int(ErrorCode.NOT_FOUND)
    assert "项目档案不存在" in exc.value.message


@pytest.mark.asyncio
async def test_not_a_project_archive_400() -> None:
    with pytest.raises(BusinessError) as exc:
        await _call(
            _session(archive=_archive(archive_type=ArchiveType.MAINTENANCE)),
            payload=_payload(),
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "不是项目档案" in exc.value.message


@pytest.mark.asyncio
async def test_no_admin_permission_403() -> None:
    """教师即使带组织维度也进不了管理端 —— 先卡权限码门槛。"""
    with pytest.raises(BusinessError) as exc:
        await _call(
            _session(archive=_archive()),
            payload=_payload(),
            principal=_principal(is_super=False, permissions=frozenset()),
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
    assert "没有项目档案的管理权限" in exc.value.message


@pytest.mark.asyncio
async def test_admin_out_of_scope_403() -> None:
    """学院管理员只能管本院项目（`archive.college_id` 不匹配 → 403）。"""
    with pytest.raises(BusinessError) as exc:
        await _call(
            _session(archive=_archive(college_id=9)),
            payload=_payload(),
            principal=_principal(
                is_super=False, permissions=frozenset({ADMIN_PERM})
            ),
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
    assert "组织范围不足" in exc.value.message


# =========================================================================== #
# §2 负责人变更
# =========================================================================== #
@pytest.mark.asyncio
async def test_owner_not_found_404() -> None:
    session = _session(
        get_map={(SysUser, 999): None},
        scalars_queue=[[]],  # 第一次取成员 → 空
    )
    with pytest.raises(BusinessError) as exc:
        await _call(session, payload=_payload(owner_user_id=999))
    assert exc.value.code == int(ErrorCode.NOT_FOUND)
    assert "教师 999 不存在" in exc.value.message


@pytest.mark.asyncio
async def test_owner_out_of_department_scope_403() -> None:
    """教研室管理员 → 只能把负责人换成本室教师。"""
    session = _session(
        archive=_archive(college_id=COLLEGE, department_id=DEPARTMENT),
        get_map={
            (SysUser, 77): SimpleNamespace(
                id=77, deleted_at=None, college_id=COLLEGE, department_id=9
            )
        },
        scalars_queue=[[]],
    )
    with pytest.raises(BusinessError) as exc:
        await _call(
            session,
            payload=_payload(owner_user_id=77),
            principal=_principal(
                is_super=False,
                college_id=COLLEGE,
                department_id=DEPARTMENT,
                permissions=frozenset({ADMIN_PERM}),
            ),
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
    assert "只能指定本教研室教师" in exc.value.message


@pytest.mark.asyncio
async def test_owner_change_keep_progress_true(monkeypatch: pytest.MonkeyPatch) -> None:
    """`keep_progress=True`（缺省）：只换人 —— 原 OWNER 降 CONTRIBUTOR，**不动维护项**。"""
    audits, notices = _patch_io(monkeypatch)
    old_owner = _member(OLD_OWNER, "OWNER")
    archive = _archive(responsible_user_id=OLD_OWNER)
    session = _session(
        archive=archive,
        get_map={
            (SysUser, NEW_OWNER): SimpleNamespace(
                id=NEW_OWNER, deleted_at=None, college_id=COLLEGE, department_id=DEPARTMENT
            )
        },
        scalars_queue=[
            [old_owner, _member(NEW_OWNER, "CONTRIBUTOR")],  # ① 先取成员（新负责人已是协作人）
            [_member(OLD_OWNER, "CONTRIBUTOR"), _member(NEW_OWNER, "OWNER")],  # ② 变更后重取
            [_member(NEW_OWNER, "OWNER")],  # ③ has_owner_now
        ],
    )
    out = await _call(session, payload=_payload(owner_user_id=NEW_OWNER))

    assert old_owner.role == "CONTRIBUTOR"
    assert out["changes"]["owner"] == {"from": OLD_OWNER, "to": NEW_OWNER}
    assert "rebuilt_items" not in out["changes"]
    assert archive.responsible_user_id == NEW_OWNER
    # 新负责人已在成员表里 → 升级 OWNER，不新建行
    assert session.added == []
    assert len(audits) == 1 and len(notices) == 1
    # 原 / 新负责人各收一条通知
    assert {r["user_id"] for r in notices[0]} == {OLD_OWNER, NEW_OWNER}


@pytest.mark.asyncio
async def test_owner_change_collapses_stray_second_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """脏数据兜底：成员表里出现两个 OWNER 时，变更负责人要把另一个**一并降级**（全局单 OWNER）。"""
    _patch_io(monkeypatch)
    first = _member(OLD_OWNER, "OWNER")
    stray = _member(51, "OWNER")
    new_member = _member(NEW_OWNER, "CONTRIBUTOR")
    session = _session(
        get_map={
            (SysUser, NEW_OWNER): SimpleNamespace(
                id=NEW_OWNER, deleted_at=None, college_id=COLLEGE, department_id=DEPARTMENT
            )
        },
        scalars_queue=[
            [first, stray, new_member],  # ① 成员（含一条脏的双 OWNER）
            [  # ② 变更后重取
                _member(OLD_OWNER, "CONTRIBUTOR"),
                _member(51, "CONTRIBUTOR"),
                _member(NEW_OWNER, "OWNER"),
            ],
            [_member(NEW_OWNER, "OWNER")],  # ③ has_owner_now
        ],
    )
    out = await _call(session, payload=_payload(owner_user_id=NEW_OWNER))

    assert first.role == "CONTRIBUTOR"
    assert stray.role == "CONTRIBUTOR"  # 双保险生效
    assert new_member.role == "OWNER"
    assert out["changes"]["owner"] == {"from": OLD_OWNER, "to": NEW_OWNER}


@pytest.mark.asyncio
async def test_owner_assigned_when_none_before(monkeypatch: pytest.MonkeyPatch) -> None:
    """原先没有负责人 → `from: None`，并**新建** OWNER 成员行。"""
    _patch_io(monkeypatch)
    archive = _archive(responsible_user_id=None)
    session = _session(
        archive=archive,
        get_map={
            (SysUser, NEW_OWNER): SimpleNamespace(
                id=NEW_OWNER, deleted_at=None, college_id=COLLEGE, department_id=DEPARTMENT
            )
        },
        scalars_queue=[[], [_member(NEW_OWNER, "OWNER")], [_member(NEW_OWNER, "OWNER")]],
    )
    out = await _call(session, payload=_payload(owner_user_id=NEW_OWNER))

    assert out["changes"]["owner"] == {"from": None, "to": NEW_OWNER}
    assert len(session.added) == 1
    assert isinstance(session.added[0], ArchiveMember)
    assert session.added[0].role == "OWNER"
    # responsible_user_id 原为空 → 不写（只在原非空时同步）
    assert archive.responsible_user_id is None


@pytest.mark.asyncio
async def test_owner_change_keep_progress_false_rebuilds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`keep_progress=False`：原负责人 pending 维护项作废，并按原表单给新负责人重建。"""
    _patch_io(monkeypatch)
    created: list[dict[str, Any]] = []

    async def fake_assignment_create(_session: Any, **kw: Any) -> Any:
        created.append(kw)
        return SimpleNamespace(id=900 + len(created))

    async def fake_item_create(_session: Any, **kw: Any) -> Any:
        created.append(kw)
        return SimpleNamespace(id=800)

    monkeypatch.setattr(mcs.repo, "assignment_create", fake_assignment_create)
    monkeypatch.setattr(mcs.repo, "item_create", fake_item_create)

    items = [_item(form_id=11), _item(form_id=12)]
    session = _session(
        get_map={
            (SysUser, NEW_OWNER): SimpleNamespace(
                id=NEW_OWNER, deleted_at=None, college_id=COLLEGE, department_id=DEPARTMENT
            )
        },
        scalars_queue=[
            [_member(OLD_OWNER, "OWNER")],  # ① 成员
            items,  # ② 原负责人 pending 维护项
            [_member(NEW_OWNER, "OWNER")],  # ③ 重取成员
            [_member(NEW_OWNER, "OWNER")],  # ④ has_owner_now
        ],
    )
    out = await _call(
        session, payload=_payload(owner_user_id=NEW_OWNER, keep_progress=False)
    )

    assert out["changes"]["rebuilt_items"] == 2
    # 原项作废 + 按原表单重建（assignment 2 次 + item 2 次 = 4 次写）
    assert [i.status for i in items] == ["cancelled", "cancelled"]
    assert len(created) == 4
    assert {c["form_id"] for c in created} == {11, 12}
    assert all(c["user_id"] == NEW_OWNER for c in created if "user_id" in c)


# =========================================================================== #
# §3 协作人全量替换
# =========================================================================== #
@pytest.mark.asyncio
async def test_contributors_add_remove_keep(monkeypatch: pytest.MonkeyPatch) -> None:
    """三分类一次跑全：新增 / 无记录被移除 / **有维护记录保留成员行**（审计留痕）。"""
    audits, notices = _patch_io(monkeypatch)
    owner = _member(OLD_OWNER, "OWNER")
    with_records = _member(61, "CONTRIBUTOR")
    no_records = _member(62, "CONTRIBUTOR")
    already_in_list = _member(64, "CONTRIBUTOR")  # 新名单里已有 → 不重复建行
    session = _session(
        get_map={
            (SysUser, 63): SimpleNamespace(
                id=63, deleted_at=None, college_id=COLLEGE, department_id=DEPARTMENT
            )
        },
        scalars_queue=[
            [owner, with_records, no_records, already_in_list],  # ① 成员
            [owner],  # ② has_owner_now
        ],
        scalar_queue=[7, None],  # 61 有记录 → 保留；62 无记录 → 移除
    )
    out = await _call(session, payload=_payload(contributor_ids=[63, 64]))

    assert out["changes"]["contributors"] == {
        "added": [63],
        "removed": [62],
        "kept": [61],
    }
    assert session.deleted == [no_records]
    assert len(session.added) == 1 and session.added[0].role == "CONTRIBUTOR"
    assert len(audits) == 1
    # 通知对象 = 新增 + 被移除（保留者不动）
    assert {r["user_id"] for r in notices[0]} == {62, 63}


@pytest.mark.asyncio
async def test_contributor_cannot_be_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    """协作人名单里塞了负责人本人 → `discard(new_owner_id)` 静默丢掉，不重复建行。"""
    _patch_io(monkeypatch)
    owner = _member(OLD_OWNER, "OWNER")
    session = _session(
        scalars_queue=[[owner], [owner]],
    )
    out = await _call(session, payload=_payload(contributor_ids=[OLD_OWNER]))

    # 全部被丢弃 → 三个列表都空 → 不写 changes["contributors"]
    assert "contributors" not in out["changes"]
    assert session.added == []


@pytest.mark.asyncio
async def test_contributor_not_found_404(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_io(monkeypatch)
    session = _session(
        get_map={(SysUser, 88): None},
        scalars_queue=[[_member(OLD_OWNER, "OWNER")]],
    )
    with pytest.raises(BusinessError) as exc:
        await _call(session, payload=_payload(contributor_ids=[88]))
    assert exc.value.code == int(ErrorCode.NOT_FOUND)
    assert "教师 88 不存在" in exc.value.message


# =========================================================================== #
# §4 截止日期 / 说明
# =========================================================================== #
@pytest.mark.asyncio
async def test_deadline_change_syncs_pending_items(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """改截止日期 → 挂到 task_batch，并**同步未提交（pending）维护项** + 通知全体成员。"""
    _patch_io(monkeypatch)
    batch = _batch(deadline=DEADLINE)
    pending = _item(status="pending")
    # 桩不解析 SQL：这里**只**吐 pending 项 —— `status == "pending"` 的过滤由语句本身保证
    session = _session(
        batch=batch,
        scalars_queue=[
            [_member(OLD_OWNER, "OWNER")],  # ① 成员
            [pending],  # ② 未提交维护项
            [_member(OLD_OWNER, "OWNER")],  # ③ has_owner_now
        ],
    )
    out = await _call(session, payload=_payload(deadline=NEW_DEADLINE))

    assert batch.deadline == NEW_DEADLINE
    assert out["changes"]["deadline"] == str(NEW_DEADLINE)
    assert pending.deadline == NEW_DEADLINE


@pytest.mark.asyncio
async def test_deadline_cleared_to_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """`clear_deadline=True` → 批次截止清空；清空时**不**去同步维护项。"""
    _patch_io(monkeypatch)
    batch = _batch(deadline=DEADLINE)
    session = _session(
        batch=batch,
        scalars_queue=[[_member(OLD_OWNER, "OWNER")], [_member(OLD_OWNER, "OWNER")]],
    )
    out = await _call(session, payload=_payload(clear_deadline=True))

    assert batch.deadline is None
    assert out["changes"]["deadline"] is None


@pytest.mark.asyncio
async def test_deadline_unchanged_no_change(monkeypatch: pytest.MonkeyPatch) -> None:
    """传了同样的日期 → 不算变更（避免刷审计）。"""
    _patch_io(monkeypatch)
    session = _session(
        batch=_batch(deadline=DEADLINE),
        scalars_queue=[[_member(OLD_OWNER, "OWNER")], [_member(OLD_OWNER, "OWNER")]],
    )
    out = await _call(session, payload=_payload(deadline=DEADLINE))

    assert "deadline" not in out["changes"]


@pytest.mark.asyncio
async def test_description_updated(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_io(monkeypatch)
    archive = _archive(description="旧说明")
    session = _session(
        archive=archive,
        scalars_queue=[[_member(OLD_OWNER, "OWNER")], [_member(OLD_OWNER, "OWNER")]],
    )
    out = await _call(session, payload=_payload(description="新说明"))

    assert archive.description == "新说明"
    assert out["changes"]["description"] is True


# =========================================================================== #
# §5 派生结果 / 幂等
# =========================================================================== #
@pytest.mark.asyncio
async def test_no_changes_skips_audit_and_notice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """什么都没改 → `changes == {}` → **不写审计、不发通知**（只回派生状态）。"""
    audits, notices = _patch_io(monkeypatch)
    session = _session(
        scalars_queue=[[_member(OLD_OWNER, "OWNER")], [_member(OLD_OWNER, "OWNER")]],
    )
    out = await _call(session, payload=_payload())

    assert out["changes"] == {}
    assert out["project_status"] == "in_progress"
    assert audits == [] and notices == []


@pytest.mark.asyncio
async def test_project_status_pending_config_when_no_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """草稿且无负责人 → 派生状态 `pending_config`（下发了但没人负责）。"""
    _patch_io(monkeypatch)
    session = _session(scalars_queue=[[], []])
    out = await _call(session, payload=_payload())

    assert out["project_status"] == "pending_config"
    assert out["archive_id"] == ARCHIVE_ID
