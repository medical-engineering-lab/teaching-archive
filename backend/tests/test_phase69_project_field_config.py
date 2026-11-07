"""Phase 69：项目档案「字段级配置」服务层守卫（**离线**，不需要 PostgreSQL）。

覆盖落档 §9 的后端清单（除「幂等生成」那条走 `configure_project` 的既有用例外）：

- 常量与来源读写：`CONFIG_TRACKED_FIELDS` / `CONFIG_LOCKING_SOURCES` / `CONFIG_STATUSES`；
  `_write_config_sources` 的「只写传入字段」「空值撤来源」「DEPARTMENT 盖不住 COLLEGE」；
- `capabilities` 8 位：来源闸门 + 流程闸门 + 特权放行；
- 锁定冲突 **403**（方案 §5.2）：`_assert_field_writable`；
- `config_status` 齐全度判定：`SYSTEM` 来源 deadline **不算已配置**；
- 端点注册：`GET` / `PATCH /maintenance/projects/{archive_id}/config`（旧 `POST` 仍在）；
- Schema 契约：`ProjectConfigRead` / `ProjectConfigPatch` / `ConfigSource` / `ProjectCapabilities`。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.models.enums import DataScope
from app.core.errors import BusinessError, ErrorCode
from app.models.base import Base
from app.schemas.maintenance import (
    ConfigSource,
    ProjectCapabilities,
    ProjectConfig,
    ProjectConfigPatch,
    ProjectConfigRead,
)
from app.services import maintenance_chain_service as svc

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

_ALL_CAPS = (
    "can_edit_mode",
    "can_edit_category",
    "can_edit_form_scope",
    "can_edit_form_assignment",
    "can_edit_owner",
    "can_edit_members",
    "can_edit_deadline",
    "can_edit_remark",
)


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
    *,
    sources: dict[str, Any] | None = None,
    status: str = "draft",
    mode: str = "FORM_ONLY",
    project_id: int | None = None,
) -> SimpleNamespace:
    """能力位与状态同步只读这几个属性，用命名空间替身即可（不落库）。"""
    return SimpleNamespace(
        id=1,
        project_id=project_id,
        status=status,
        archive_mode=mode,
        config_json={"values": {}, "sources": sources or {}},
        config_status="configuring",
    )


class _FakeSession:
    """按队列喂 `scalar` 结果 + 按模型喂 `get` 结果（够 `_sync_project_config_status` 用）。"""

    def __init__(self, scalars: list[Any], gets: dict[Any, Any] | None = None) -> None:
        self._scalars = list(scalars)
        self._gets = gets or {}

    async def scalar(self, _stmt: Any) -> Any:
        return self._scalars.pop(0) if self._scalars else None

    async def get(self, model: Any, _pk: Any) -> Any:
        return self._gets.get(model)

    async def flush(self) -> None:
        return None


# ------------------------------------------------------------------ 1. 常量


def test_tracked_fields_and_locking_sources() -> None:
    assert set(svc.CONFIG_TRACKED_FIELDS) == {
        "archive_mode",
        "category_id",
        "form_ids",
        "deadline",
        "owner_user_id",
        "remark",
    }
    # 逐表负责人 / 协作人是教研室专属，**永不锁**
    assert "form_items" not in svc.CONFIG_TRACKED_FIELDS
    assert "member_ids" not in svc.CONFIG_TRACKED_FIELDS
    assert svc.CONFIG_LOCKING_SOURCES == {"COLLEGE", "ADMIN", "OVERRIDE"}
    # SYSTEM（系统兜底）与 DEPARTMENT 都不锁
    assert "SYSTEM" not in svc.CONFIG_LOCKING_SOURCES
    assert "DEPARTMENT" not in svc.CONFIG_LOCKING_SOURCES
    assert set(svc.CONFIG_STATUSES) == {"pending_config", "configuring", "configured"}


def test_archive_model_declares_config_columns() -> None:
    table = Base.metadata.tables["archive"]
    assert "config_json" in table.columns
    assert "config_status" in table.columns
    checks = {c.name for c in table.constraints if c.name}
    assert "ck_archive_config_status" in checks


# --------------------------------------------------------------- 2. 来源读写


def test_write_sources_only_touches_given_fields() -> None:
    """只写**传入**的字段；未传入的字段来源原样保留（否则教研室保存一次就冲掉学院锁）。"""
    archive = _archive(sources={"owner_user_id": {"source": "COLLEGE", "by": 9, "at": None}})
    svc._write_config_sources(
        archive, updates={"archive_mode": "FORM_ONLY"}, source="DEPARTMENT", by=7
    )
    sources = archive.config_json["sources"]
    assert sources["archive_mode"]["source"] == "DEPARTMENT"
    assert sources["owner_user_id"]["source"] == "COLLEGE"  # 未被冲掉


def test_write_sources_drops_source_when_value_cleared() -> None:
    """显式清空 = 撤销配置，来源一并撤掉（免得空值还锁着）。"""
    archive = _archive(sources={"remark": {"source": "DEPARTMENT", "by": 7, "at": None}})
    svc._write_config_sources(archive, updates={"remark": None}, source="DEPARTMENT", by=7)
    assert "remark" not in archive.config_json["sources"]


def test_department_cannot_overwrite_locked_source() -> None:
    archive = _archive(sources={"archive_mode": {"source": "COLLEGE", "by": 9, "at": None}})
    svc._write_config_sources(
        archive, updates={"archive_mode": "ATTACHMENT_ONLY"}, source="DEPARTMENT", by=7
    )
    assert archive.config_json["sources"]["archive_mode"]["source"] == "COLLEGE"


def test_admin_can_overwrite_locked_source() -> None:
    archive = _archive(sources={"archive_mode": {"source": "COLLEGE", "by": 9, "at": None}})
    svc._write_config_sources(
        archive, updates={"archive_mode": "ATTACHMENT_ONLY"}, source="ADMIN", by=1
    )
    assert archive.config_json["sources"]["archive_mode"]["source"] == "ADMIN"


def test_config_field_source_reads_and_defaults() -> None:
    archive = _archive(sources={"deadline": {"source": "SYSTEM", "by": 0, "at": None}})
    assert svc.config_field_source(archive, "deadline") == "SYSTEM"
    assert svc.config_field_source(archive, "remark") is None
    assert svc.config_field_source(_archive(), "remark") is None  # 无 config_json


def test_source_for_principal() -> None:
    """Phase 90 §2.6.2：来源标签与 `_can_override_config` **同源**（超管 / 学院 → `ADMIN`）。"""
    assert svc.config_source_for_principal(_principal(permissions=set())) == "DEPARTMENT"
    assert (
        svc.config_source_for_principal(_principal(permissions={"maintenance:project:config"}))
        == "DEPARTMENT"
    )
    assert (
        svc.config_source_for_principal(_principal(permissions={"maintenance:project:dispatch"}))
        == "ADMIN"
    )
    # 教研也持 `maintenance:override` —— 它**不再**算「管理员来源」，
    # 否则教研自己写的字段会被记成锁定来源 → 首次保存即自锁（phase90 §2.6.2）。
    assert (
        svc.config_source_for_principal(_principal(permissions={"maintenance:override"}))
        == "DEPARTMENT"
    )
    assert svc.config_source_for_principal(_principal(permissions=set(), is_super=True)) == "ADMIN"


# ------------------------------------------------------------ 3. 锁定 → 403


def test_assert_field_writable_raises_403_for_locked() -> None:
    """已锁定字段被非特权角色修改 → **403**（不是 400）。"""
    dept = _principal(permissions={"maintenance:project:config"})
    for source in ("COLLEGE", "ADMIN", "OVERRIDE"):
        archive = _archive(sources={"archive_mode": {"source": source, "by": 9, "at": None}})
        with pytest.raises(BusinessError) as exc:
            svc._assert_field_writable(
                archive, dept, field="archive_mode", label="档案模式"
            )
        assert exc.value.code == ErrorCode.FORBIDDEN
        assert "档案模式已由学院设置" in str(exc.value)


def test_assert_field_writable_allows_unlocked() -> None:
    dept = _principal(permissions={"maintenance:project:config"})
    for source in ("DEPARTMENT", "SYSTEM", None):
        archive = _archive(
            sources={} if source is None else {"archive_mode": {"source": source, "by": 7}}
        )
        svc._assert_field_writable(archive, dept, field="archive_mode", label="档案模式")


def test_assert_field_writable_allows_privileged() -> None:
    archive = _archive(sources={"archive_mode": {"source": "COLLEGE", "by": 9}})
    svc._assert_field_writable(
        archive, _principal(permissions={"maintenance:project:dispatch"}),
        field="archive_mode", label="档案模式",
    )
    svc._assert_field_writable(
        archive, _principal(permissions=set(), is_super=True),
        field="archive_mode", label="档案模式",
    )


# ------------------------------------------------------------ 4. capabilities


@pytest.mark.asyncio
async def test_capabilities_department_on_fresh_project() -> None:
    """教研室打开一个「学院什么都没设」的项目 → 除主题外基本都能改。"""
    caps = await svc.project_config_capabilities(
        _FakeSession([]),
        principal=_principal(permissions={"maintenance:project:config"}),
        archive=_archive(),
    )
    assert set(caps) == set(_ALL_CAPS)
    assert all(caps[f] for f in _ALL_CAPS)


@pytest.mark.asyncio
async def test_capabilities_college_locked_fields() -> None:
    """学院设了模式 / 主题 / 表格 / 截止 / 负责人 / 说明 → 教研室这些位全 false，
    但**逐表分配与协作人仍可改**（表格范围被锁 ≠ 不能给人分表）。"""
    archive = _archive(
        sources={
            f: {"source": "COLLEGE", "by": 9}
            for f in ("archive_mode", "category_id", "form_ids", "deadline", "owner_user_id", "remark")
        }
    )
    caps = await svc.project_config_capabilities(
        _FakeSession([]),
        principal=_principal(permissions={"maintenance:project:config"}),
        archive=archive,
    )
    assert caps["can_edit_mode"] is False
    assert caps["can_edit_category"] is False
    assert caps["can_edit_form_scope"] is False
    assert caps["can_edit_owner"] is False
    assert caps["can_edit_deadline"] is False
    assert caps["can_edit_remark"] is False
    assert caps["can_edit_form_assignment"] is True
    assert caps["can_edit_members"] is True


@pytest.mark.asyncio
async def test_capabilities_system_deadline_is_fillable() -> None:
    """`SYSTEM` 来源的截止日期视为「未配置」→ 教研室**可以补**。"""
    archive = _archive(sources={"deadline": {"source": "SYSTEM", "by": 0}})
    caps = await svc.project_config_capabilities(
        _FakeSession([]),
        principal=_principal(permissions={"maintenance:project:config"}),
        archive=archive,
    )
    assert caps["can_edit_deadline"] is True


@pytest.mark.asyncio
async def test_capabilities_flow_gate() -> None:
    """已提交 / 审核中 / 已归档 → 普通角色**全部** false（方案 §9）。"""
    for status in ("submitted", "reviewing", "archived"):
        caps = await svc.project_config_capabilities(
            _FakeSession([]),
            principal=_principal(permissions={"maintenance:project:config"}),
            archive=_archive(status=status),
        )
        assert all(caps[f] is False for f in _ALL_CAPS), status


@pytest.mark.asyncio
async def test_capabilities_privileged_overrides_flow_gate() -> None:
    """学院（`project:dispatch`）/ 超管即使项目已提交也能重新配置（保留历史进度）。

    Phase 90 §2.6.1：`maintenance:override` 已从放行集合移除 → 它**不再**是特权身份。
    """
    for principal in (
        _principal(permissions={"maintenance:project:dispatch"}),
        _principal(permissions=set(), is_super=True),
    ):
        caps = await svc.project_config_capabilities(
            _FakeSession([]),
            principal=principal,
            archive=_archive(status="submitted"),
        )
        assert all(caps[f] for f in _ALL_CAPS)


@pytest.mark.asyncio
async def test_capabilities_department_is_not_privileged() -> None:
    """Phase 90 §2.6.1：教研（含 `maintenance:override`）改不动已锁定字段、也过不了流程闸门。"""
    caps = await svc.project_config_capabilities(
        _FakeSession([]),
        principal=_principal(
            permissions={"maintenance:override", "maintenance:project:config"}
        ),
        archive=_archive(status="submitted"),
    )
    assert all(caps[f] is False for f in _ALL_CAPS)


@pytest.mark.asyncio
async def test_capabilities_requires_write_permission() -> None:
    """没有写权限（也不是特权）→ 全 false。"""
    caps = await svc.project_config_capabilities(
        _FakeSession([]), principal=_principal(permissions=set()), archive=_archive()
    )
    assert all(caps[f] is False for f in _ALL_CAPS)


# ------------------------------------------------------- 5. config_status


@pytest.mark.asyncio
async def test_config_status_configured_when_complete() -> None:
    archive = _archive(project_id=11, sources={"deadline": {"source": "COLLEGE", "by": 9}})
    archive.config_status = "configuring"
    session = _FakeSession(
        scalars=[8, 2],  # OWNER 成员 / 非取消维护项数
        gets={svc.TaskBatch: SimpleNamespace(deadline="2026-12-31", form_ids=[1])},
    )
    status = await svc._sync_project_config_status(session, archive=archive)
    assert status == "configured"
    assert archive.config_status == "configured"


@pytest.mark.asyncio
async def test_config_status_system_deadline_is_not_complete() -> None:
    """系统兜底的 deadline **不算已配置**（同上，但 `SYSTEM` 只出现在非特权场景）。"""
    archive = _archive(project_id=11, sources={"deadline": {"source": "SYSTEM", "by": 0}})
    session = _FakeSession(
        scalars=[8, 2],
        gets={svc.TaskBatch: SimpleNamespace(deadline="2026-12-31", form_ids=[1])},
    )
    status = await svc._sync_project_config_status(session, archive=archive)
    assert status == "configuring"


@pytest.mark.asyncio
async def test_config_status_attachment_only_needs_no_form() -> None:
    """仅附件模式允许「一张表都不选」。"""
    archive = _archive(
        project_id=11, mode="ATTACHMENT_ONLY", sources={"deadline": {"source": "COLLEGE"}}
    )
    session = _FakeSession(
        scalars=[8, 0],
        gets={svc.TaskBatch: SimpleNamespace(deadline="2026-12-31", form_ids=[])},
    )
    assert await svc._sync_project_config_status(session, archive=archive) == "configured"


@pytest.mark.asyncio
async def test_config_status_not_complete_without_owner() -> None:
    archive = _archive(project_id=11, sources={"deadline": {"source": "COLLEGE"}})
    session = _FakeSession(
        scalars=[None, 2],
        gets={svc.TaskBatch: SimpleNamespace(deadline="2026-12-31", form_ids=[1])},
    )
    assert await svc._sync_project_config_status(session, archive=archive) == "configuring"


# ------------------------------------------------------------ 6. 端点注册


def test_config_endpoints_registered() -> None:
    from app.main import app

    seen: dict[str, set[str]] = {}
    for route in app.routes:
        path = getattr(route, "path", "")
        if path.endswith("/maintenance/projects/{archive_id}/config"):
            seen.setdefault(path, set()).update(
                m for m in getattr(route, "methods", set()) if m in {"GET", "POST", "PATCH"}
            )
    assert seen, "未找到项目配置端点"
    methods = next(iter(seen.values()))
    assert {"GET", "PATCH", "POST"} <= methods  # 旧 POST 必须还在（兼容）


# ------------------------------------------------------------ 7. Schema


def test_patch_payload_partial_by_default() -> None:
    """PATCH 载荷全部可选 —— `model_fields_set` 只含实际提交的字段。"""
    patch = ProjectConfigPatch(member_ids=[9, 10])
    assert patch.model_fields_set == {"member_ids"}
    assert patch.archive_mode is None
    assert ProjectConfigPatch().model_fields_set == set()


def test_config_read_contract() -> None:
    read = ProjectConfigRead(
        archive_id=1,
        archive_mode="FORM_ONLY",
        config_status="configured",
        form_items=[{"form_id": 1, "user_id": 8}],
        config_sources={"archive_mode": {"source": "COLLEGE", "by": 9}},
        capabilities={"can_edit_form_assignment": True},
    )
    assert read.config_status == "configured"
    assert read.form_items[0].form_id == 1
    assert read.config_sources["archive_mode"].source == "COLLEGE"
    assert read.capabilities.can_edit_form_assignment is True
    assert read.capabilities.can_edit_mode is False  # 缺省 false


def test_config_source_rejects_unknown_source() -> None:
    ConfigSource(source="COLLEGE")
    with pytest.raises(Exception):
        ConfigSource(source="UNKNOWN")


def test_capabilities_model_has_eight_flags() -> None:
    assert set(ProjectCapabilities.model_fields) == set(_ALL_CAPS)


def test_legacy_post_payload_unchanged() -> None:
    """旧 `POST` 载荷（`ProjectConfig`）字段一个都不能少。"""
    cfg = ProjectConfig(form_ids=[1, 2], user_ids=[3])
    assert cfg.form_items == []
    assert cfg.copies == 1
