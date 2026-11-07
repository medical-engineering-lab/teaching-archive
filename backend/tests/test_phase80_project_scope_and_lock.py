"""Phase 80 测试：项目表单单选 · 字段级锁定触发条件 · 填报页不再平铺。

对应 `docs/phase80-project-scope-lock-and-deadline.md` §4。

**锁定触发条件（三条，缺一不可）**
- ① 首次指定负责人（**无 OWNER 行**）+ `sources.owner_user_id` 已锁 → 403；
- ② `project_id` / `project_batch` 为空时改 `deadline` / `form_ids`，`sources` 已锁 → 403；
- ③ 学院**留空**的字段（`sources` 无它）→ 通过（**不锁过头**）。

本机无 PostgreSQL：全部走**纯函数 / 命名空间替身 / 源码审查**，不落库。
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError
from app.models.enums import DataScope
from app.services import form_service
from app.services import maintenance_chain_service as svc

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


def _principal(*, permissions: set[str], is_super: bool = False) -> Principal:
    return Principal(
        user_id=1,
        username="u",
        real_name="用户",
        college_id=10,
        department_id=20,
        roles=(),
        permissions=frozenset(permissions),
        data_scope=DataScope.ALL,
        password_version=0,
        is_super=is_super,
    )


def _archive(
    *, sources: dict[str, Any] | None = None, project_id: int | None = None
) -> SimpleNamespace:
    """锁定闸门只读 `config_json`，命名空间替身即可（不落库）。"""
    return SimpleNamespace(
        id=1,
        project_id=project_id,
        status="draft",
        archive_mode="FORM_ONLY",
        config_json={"values": {}, "sources": sources or {}},
    )


# ---------------------------------------------------------------------------
# 1. 触发条件（纯函数）—— 「该锁没锁」的真因
# ---------------------------------------------------------------------------


def test_owner_value_changed_counts_missing_owner_row_as_change() -> None:
    """① 首次指定负责人：**还没有 OWNER 成员行** → 视为「变化」，必须过闸门。

    旧口径 `current_owner_member is not None and ...` 在这里为假 → 闸门根本不进
    →「学院/管理员已锁 `owner_user_id`，教研室照样能首次指定」。
    """
    assert svc._owner_value_changed(current_owner_user_id=None, requested_owner_id=7) is True
    # 已有 OWNER 行且**值没变** → 不算变化（否则教研室保存别的字段也会被 403，属锁过头）
    assert svc._owner_value_changed(current_owner_user_id=7, requested_owner_id=7) is False
    assert svc._owner_value_changed(current_owner_user_id=7, requested_owner_id=8) is True


def test_deadline_value_changed_when_batch_missing() -> None:
    """② `project_batch` 缺失（`archive.project_id` 为空 / 批次不存在）→ 视为变化。"""
    assert (
        svc._deadline_value_changed(
            requested_deadline="2026-12-31", batch_exists=False, batch_deadline=None
        )
        is True
    )
    assert (
        svc._deadline_value_changed(
            requested_deadline="2026-12-31", batch_exists=True, batch_deadline="2026-12-31"
        )
        is False
    )
    assert (
        svc._deadline_value_changed(
            requested_deadline="2026-12-31", batch_exists=True, batch_deadline="2026-06-30"
        )
        is True
    )
    # 压根没带截止日期 → 不进闸门
    assert (
        svc._deadline_value_changed(
            requested_deadline=None, batch_exists=False, batch_deadline=None
        )
        is False
    )


def test_form_scope_needs_gate_without_locked_ids() -> None:
    """② 无学院固定表（batch 缺失 / `form_ids` 空）但**显式带了表格范围** → 仍须过闸门。

    旧口径只有 `if locked_form_ids:` 一个入口 → 这里完全不进闸门。
    """
    assert (
        svc._form_scope_needs_gate(locked_form_ids=[], requested_form_ids={5}, sent_form_ids=[5])
        is True
    )
    # 只改成员 / 逐表逐人分配（`form_items`）→ `sent_form_ids` 为空 → 不进闸门（不锁过头）
    assert (
        svc._form_scope_needs_gate(locked_form_ids=[], requested_form_ids={5}, sent_form_ids=[])
        is False
    )


def test_form_scope_needs_gate_with_locked_ids() -> None:
    """有学院固定表 → 只有**值不同**才过闸门（Phase 69 原口径保持不变）。"""
    assert (
        svc._form_scope_needs_gate(locked_form_ids=[5], requested_form_ids={5}, sent_form_ids=[5])
        is False
    )
    assert (
        svc._form_scope_needs_gate(locked_form_ids=[5], requested_form_ids={6}, sent_form_ids=[6])
        is True
    )
    assert (
        svc._form_scope_needs_gate(locked_form_ids=[5], requested_form_ids=set(), sent_form_ids=[])
        is False
    )


# ---------------------------------------------------------------------------
# 2. 闸门本体：按**字段来源**放行 / 403（③ 不锁过头）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("source", ["COLLEGE", "ADMIN", "OVERRIDE"])
def test_locked_source_blocks_non_privileged(source: str) -> None:
    archive = _archive(sources={"owner_user_id": {"source": source, "by": 9}})
    with pytest.raises(BusinessError) as err:
        svc._assert_field_writable(
            archive,
            _principal(permissions={"maintenance:project:config"}),
            field="owner_user_id",
            label="该项目负责人",
        )
    assert err.value.status_code == 403
    assert "该项目负责人已由学院设置" in err.value.message


@pytest.mark.parametrize("source", [None, "DEPARTMENT", "SYSTEM"])
def test_unlocked_source_passes(source: str | None) -> None:
    """③ 学院留空（无来源）/ 教研室自建（`DEPARTMENT`）/ 系统兜底（`SYSTEM`）→ 放行。"""
    sources: dict[str, Any] = {} if source is None else {"owner_user_id": {"source": source}}
    svc._assert_field_writable(
        _archive(sources=sources),
        _principal(permissions={"maintenance:project:config"}),
        field="owner_user_id",
        label="该项目负责人",
    )


def test_privileged_bypasses_gate() -> None:
    """特权 = 超管 / 学院（`maintenance:project:dispatch`）。

    Phase 90 §2.6：`maintenance:override` **已被移出**放行集合（它同时授予教研 → 学院锁形同虚设）。
    """
    archive = _archive(sources={"deadline": {"source": "COLLEGE"}})
    svc._assert_field_writable(
        archive,
        _principal(permissions={"maintenance:project:dispatch"}),
        field="deadline",
        label="截止日期",
    )
    svc._assert_field_writable(
        archive,
        _principal(permissions=set(), is_super=True),
        field="deadline",
        label="截止日期",
    )


def test_override_no_longer_bypasses_gate() -> None:
    """Phase 90 §2.6.1：教研（`maintenance:override`）**不再**能越过学院锁定的字段。"""
    archive = _archive(sources={"deadline": {"source": "COLLEGE"}})
    with pytest.raises(BusinessError) as err:
        svc._assert_field_writable(
            archive,
            _principal(permissions={"maintenance:override"}),
            field="deadline",
            label="截止日期",
        )
    assert err.value.status_code == 403
    assert "截止日期已由学院设置" in err.value.message


# ---------------------------------------------------------------------------
# 3. 装配回归：闸门真接在 `configure_project` 上（堵「写了纯函数没接上」）
# ---------------------------------------------------------------------------


def test_configure_project_wires_the_three_gates() -> None:
    src = inspect.getsource(svc.configure_project)
    assert "_owner_value_changed(" in src
    assert "_deadline_value_changed(" in src
    assert "_form_scope_needs_gate(" in src
    # 旧口径的**合取前置**必须不在了（它们才是「该锁没锁」的根因）
    assert "current_owner_member is not None and owner_id" not in src
    assert "and project_batch is not None\n        and requested_deadline" not in src
    # Phase 47 既有断言继续成立
    assert "locked_form_ids" in src
    assert '_assert_field_writable(archive, principal, field="form_ids"' in src


# ---------------------------------------------------------------------------
# 4. 表格单一口径：下发 / 新建链路收紧为「0 或 1 张」
# ---------------------------------------------------------------------------


def test_create_project_rejects_multi_or_empty_form_scope() -> None:
    src = inspect.getsource(svc.create_project)
    assert "len(form_ids) > 1" in src
    assert "一个项目档案只能配置一张表格" in src
    assert 'mode == "FORM_ONLY" and not form_ids' in src
    assert "在线填表模式必须选择一张表格" in src
    # 原有规则保留：仅附件模式不能带表
    assert "无表格（仅附件）模式不能再选表格" in src


def test_project_create_payload_signature() -> None:
    """前端单选 → 载荷仍是**长度 1 的数组**（`form_ids` 前后端契约不变）。"""
    from app.schemas.maintenance import ProjectCreate

    payload = ProjectCreate(
        title="t", year=2026, term=0, college_id=1, archive_mode="FORM_ONLY", form_ids=[7]
    )
    assert payload.form_ids == [7]
    assert ProjectCreate(title="t", year=2026, archive_mode="ATTACHMENT_ONLY").form_ids == []


# ---------------------------------------------------------------------------
# 5. 填报页 siblings：维护档案不再平铺同档案其他材料
# ---------------------------------------------------------------------------


def test_siblings_returns_empty_for_maintenance_archive() -> None:
    src = inspect.getsource(form_service.list_instance_siblings)
    assert "archive_entry_service.is_maintenance_archive(archive)" in src
    assert "return []" in src
    # 项目档案保持原口径（仍返回同档案本人的全部实例）
    assert "ArchiveFormInstance.archive_id == int(instance.archive_id)" in src
