"""Phase 47：项目档案模式（三态）+ 逐表逐人分配 —— 离线单测。

覆盖（不需要数据库）：

- `mode_flags` 三态派生与未知值兜底；
- `ArchiveMode` 枚举与 `ck_archive_mode` CHECK 字符串一致；
- `archive` 表新增 `archive_mode` 列 / 约束 / 索引；
- `ProjectConfig` / `ProjectConfigFormItem` 载荷校验（新口径 + 旧口径兼容）；
- `_normalize_form_items`：新口径原样、旧口径笛卡尔并并入负责人、空载荷返回空；
- `create_archive` 接受 `archive_mode`；`ARCHIVE_MODES` / `mode_flags` 在 `__all__`。

需真实库验证的场景（本机无 PG，写不进）：幂等判重、逐表逐人生成、OWNER 提升/降级。
"""

from __future__ import annotations

import inspect

import pytest
from pydantic import ValidationError

from app.models.archive import Archive
from app.models.enums import ArchiveMode
from app.schemas.maintenance import ProjectConfig, ProjectConfigFormItem
from app.services import archive_service, maintenance_chain_service as svc


# --------------------------------------------------------------------------
# 模式 → 布尔派生（唯一口径）
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("FORM_ONLY", (True, False)),
        ("ATTACHMENT_ONLY", (False, True)),
        ("FORM_AND_ATTACHMENT", (True, True)),
        # 未知 / 空值兜底为"两者都允许"（等价 FORM_AND_ATTACHMENT，与存量默认一致）
        (None, (True, True)),
        ("", (True, True)),
        ("WHATEVER", (True, True)),
    ],
)
def test_mode_flags(mode: str | None, expected: tuple[bool, bool]) -> None:
    assert svc.mode_flags(mode) == expected


def test_archive_modes_constant() -> None:
    assert svc.ARCHIVE_MODES == ("FORM_ONLY", "ATTACHMENT_ONLY", "FORM_AND_ATTACHMENT")
    assert "mode_flags" in svc.__all__
    assert "ARCHIVE_MODES" in svc.__all__


def test_archive_mode_enum_matches_check() -> None:
    """枚举取值必须与 CHECK 约束字符串一致（防两边跑偏）。"""
    assert {m.value for m in ArchiveMode} == {"FORM_ONLY", "ATTACHMENT_ONLY", "FORM_AND_ATTACHMENT"}
    checks = [
        str(c.sqltext)
        for c in Archive.__table__.constraints
        if getattr(c, "name", None) == "ck_archive_mode"
    ]
    assert checks, "ck_archive_mode 约束应存在"
    for mode in ArchiveMode:
        assert mode.value in checks[0]


def test_archive_table_has_mode_column_and_index() -> None:
    assert "archive_mode" in [c.name for c in Archive.__table__.columns]
    col = Archive.__table__.columns["archive_mode"]
    assert col.nullable is False
    assert "FORM_AND_ATTACHMENT" in str(col.server_default.arg)
    index_names = {ix.name for ix in Archive.__table__.indexes}
    assert "ix_archive_mode" in index_names


# --------------------------------------------------------------------------
# 载荷校验
# --------------------------------------------------------------------------


def test_project_config_form_items_parsed() -> None:
    cfg = ProjectConfig(
        archive_mode="FORM_ONLY",
        owner_user_id=7,
        member_ids=[8, 9],
        form_items=[
            {"form_id": 1, "user_id": 7},
            {"form_id": 2, "user_id": 8, "required": True, "copies": 3},
        ],
    )
    assert cfg.archive_mode == "FORM_ONLY"
    assert cfg.owner_user_id == 7
    assert cfg.member_ids == [8, 9]
    assert [i.form_id for i in cfg.form_items] == [1, 2]
    assert cfg.form_items[1].required is True and cfg.form_items[1].copies == 3
    assert cfg.form_items[0].required is None  # 缺省 → 沿用整单默认


def test_project_config_locks_preexisting_forms_and_allows_member_access() -> None:
    """Phase 69：表格范围锁从「学院创建」改为**字段级来源**，冲突 400 → **403**。

    旧断言盯的是字面量「学院/立项时已固定主题与表格」；现在改由
    `_assert_field_writable(..., field="form_ids")` 统一判定（见
    docs/phase69-project-dispatch-field-config.md §6 / §10 第 4 条）。
    """
    config_source = inspect.getsource(svc.configure_project)
    member_source = inspect.getsource(svc.list_project_members)
    assert "locked_form_ids" in config_source
    assert '_assert_field_writable(archive, principal, field="form_ids"' in config_source
    assert "_project_archive_for_member" in member_source


def test_project_config_carries_remark() -> None:
    cfg = ProjectConfig(remark="请按模板填写")
    assert "remark" in ProjectConfig.model_fields
    assert cfg.remark == "请按模板填写"


def test_project_config_syncs_owner_and_member_visibility() -> None:
    """项目配置必须同步实际负责人，并给未分表成员补教师端可见维护项。"""
    config_source = inspect.getsource(svc.configure_project)
    create_source = inspect.getsource(svc.create_project)
    assert "archive.responsible_user_id = int(owner_id)" in config_source
    assert "_ensure_project_member_visibility_item" in config_source
    assert "_ensure_project_member_visibility_item" in create_source
    assert "remark=config_remark" in config_source


def test_project_config_legacy_payload_still_valid() -> None:
    """旧口径（form_ids + user_ids）必须继续可用（向后兼容）。"""
    cfg = ProjectConfig(form_ids=[1, 2], user_ids=[3])
    assert cfg.form_items == []
    assert cfg.form_ids == [1, 2] and cfg.user_ids == [3]
    assert cfg.archive_mode is None and cfg.owner_user_id is None


def test_project_config_rejects_bad_mode() -> None:
    with pytest.raises(ValidationError):
        ProjectConfig(archive_mode="NEED_FORMS_BOOL")


def test_project_config_form_item_requires_ids() -> None:
    with pytest.raises(ValidationError):
        ProjectConfigFormItem(form_id=0, user_id=1)
    with pytest.raises(ValidationError):
        ProjectConfigFormItem(form_id=1, user_id=0)


# --------------------------------------------------------------------------
# 逐表逐人载荷归一化
# --------------------------------------------------------------------------


def test_normalize_form_items_passthrough() -> None:
    cfg = ProjectConfig(form_items=[{"form_id": 5, "user_id": 6}])
    out = svc._normalize_form_items(cfg, owner_id=9)
    assert out == [{"form_id": 5, "user_id": 6, "entry_id": None, "required": None, "copies": None}]


def test_normalize_form_items_legacy_cartesian_includes_owner() -> None:
    """旧口径展开为笛卡尔，并**并入负责人**（旧行为：负责人天然在本项目里）。"""
    cfg = ProjectConfig(form_ids=[1, 2], user_ids=[3], entry_id=88)
    out = svc._normalize_form_items(cfg, owner_id=9)
    pairs = {(i["form_id"], i["user_id"]) for i in out}
    assert pairs == {(1, 3), (1, 9), (2, 3), (2, 9)}
    assert all(i["entry_id"] == 88 for i in out)


def test_normalize_form_items_empty() -> None:
    assert svc._normalize_form_items(ProjectConfig(), owner_id=9) == []


# --------------------------------------------------------------------------
# 建档接口接线
# --------------------------------------------------------------------------


def test_create_archive_accepts_archive_mode() -> None:
    params = inspect.signature(archive_service.create_archive).parameters
    assert "archive_mode" in params
    assert params["archive_mode"].default is None


# --------------------------------------------------------------------------
# Phase 47 ②：成员维度附件
# --------------------------------------------------------------------------


def test_member_attachment_table_shape() -> None:
    from app.models.archive import ArchiveMemberAttachment

    table = ArchiveMemberAttachment.__table__
    assert table.name == "archive_member_attachment"
    cols = {c.name for c in table.columns}
    for name in (
        "id",
        "archive_id",
        "member_id",
        "file_id",
        "original_name",
        "file_size",
        "file_type",
        "remark",
        "uploaded_by",
        "deleted_at",
        "created_at",
        "updated_at",
    ):
        assert name in cols, name
    assert {ix.name for ix in table.indexes} >= {
        "ix_member_attachment_member",
        "ix_member_attachment_archive",
    }
    assert {c.name for c in table.constraints if getattr(c, "name", None)} >= {
        "uq_member_attachment",
        "ck_member_attachment_file_type",
    }


def test_attachment_service_and_routes_registered() -> None:
    """Phase 47 的成员附件通道已在 **Phase 154 下线** —— 断言反转成「不许回来」。

    Phase 47 当时注册了 3 条成员附件路由（列表 / 上传 / 删除）+ 3 个服务函数；
    Phase 154 把「成员交件」收敛为**文件材料**（一份材料一个文件），
    这三条路由与函数整体删除。旧断言会随着实现一起变绿，所以反转为守卫：
    旧路由 / 旧函数必须不存在，而**替代**它们的材料级路由必须存在。
    """
    import app.api.v1.endpoints.maintenance as ep

    for fn in (
        "list_member_attachments",
        "upload_member_attachment",
        "delete_member_attachment",
    ):
        assert not hasattr(svc, fn), f"{fn} 应已随 Phase 154 下线"
        assert fn not in svc.__all__
    paths = {getattr(r, "path", "") for r in ep.router.routes}
    for legacy in (
        "/maintenance/projects/{archive_id}/attachments",
        "/maintenance/projects/{archive_id}/members/{member_id}/attachments",
        "/maintenance/projects/attachments/{attachment_id}",
    ):
        assert legacy not in paths, f"{legacy} 应已下线"
    # 替代入口：上传即建材料 / 替换文件材料正文 / 预览下载
    from app.api.v1.endpoints import archive_entries as entry_ep

    entry_paths = {getattr(r, "path", "") for r in entry_ep.router.routes}
    assert "/archives/{archive_id}/entries/upload" in entry_paths
    assert "/archive-entries/{entry_id}/file" in entry_paths
    assert "/archive-entries/{entry_id}/material-file" in entry_paths


def test_item_read_exposes_project_display_fields() -> None:
    """教师端列表要显示「项目名称 / 负责人 / 我的角色」，三个字段必须在 schema 上。"""
    from app.schemas.maintenance import MaintenanceItemRead

    fields = MaintenanceItemRead.model_fields
    for name in ("project_name", "member_role", "owner_name"):
        assert name in fields, name
        assert fields[name].default is None


def test_item_read_populates_project_fields() -> None:
    """`_item_read` 应把传入的 project_name / member_role / owner_name 透出。"""
    from app.models.maintenance import MaintenanceItem

    row = MaintenanceItem(
        id=1,
        form_id=2,
        user_id=3,
        year=2026,
        term=0,
        status="pending",
        archive_id=9,
    )
    read = svc._item_read(
        row,
        {},
        {9: "PROJECT"},
        {9: 77},
        {9: "示范项目"},
        {9: {"member_role": "CONTRIBUTOR", "owner_name": "张老师"}},
    )
    assert read.archive_type == "PROJECT"
    assert read.project_name == "示范项目"
    assert read.member_role == "CONTRIBUTOR"
    assert read.owner_name == "张老师"


def test_project_member_read_has_attachment_count() -> None:
    from app.schemas.maintenance import ProjectAttachmentRead, ProjectMemberRead

    assert "attachment_count" in ProjectMemberRead.model_fields
    item = ProjectAttachmentRead(
        attachment_id=1,
        member_id=2,
        user_id=3,
        original_name="a.pdf",
        file_type="original",
        file_size=10,
        file_id=4,
    )
    assert item.remark is None and item.name is None
