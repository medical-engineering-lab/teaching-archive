"""模型元数据测试：表、字段、索引与软删除约定。"""

from __future__ import annotations

from app.models import Base

EXPECTED_TABLES = {
    "academic_year",
    "archive",
    # Phase 34：档案体系重构新增（维护档案 / 项目档案共用 archive，成员表与审核流水表）
    "archive_member",
    # Phase 47：项目档案「成员维度附件」（协作人只能碰自己的附件）
    "archive_member_attachment",
    # Phase 64：维护档案内容版本快照（每次保存新增一条，永不覆盖）
    "archive_revision",
    "review_record",
    "archive_annual_task",
    "archive_annual_task_item",
    "archive_category",
    "archive_category_annual_requirement",
    "archive_file",
    "archive_responsible",
    "archive_version",
    "archive_view_grant",
    "annual_task_preset",
    "annual_task_preset_form",
    "review_grant",
    "department",
    "department_position",
    "operation_log",
    "sys_login_log",
    "sys_notification",
    "archive_form",
    "archive_form_version",
    "archive_form_field",
    "archive_form_instance",
    "archive_form_data",
    "archive_form_pdf",
    "archive_form_attachment",
    "form_entry",
    "task_batch",
    "department_task",
    "maintenance_assignment",
    "maintenance_item",
    "form_catalog_topic",
    "task_required_form",
    "sys_permission",
    "sys_refresh_token",
    "sys_role",
    "sys_role_permission",
    "sys_user",
    "sys_user_role",
    "user_scope",
    "system_config",
}

SOFT_DELETE_TABLES = {
    "academic_year",
    "archive",
    "archive_annual_task",
    "archive_annual_task_item",
    "archive_category",
    "archive_category_annual_requirement",
    "archive_responsible",
    "archive_view_grant",
    # 纯关联表，按事务硬删除，不走软删除
    "annual_task_preset",
    "department",
    "department_position",
    "sys_role",
    "sys_user",
}


def test_table_count_and_names() -> None:
    # 阶段二 review_grant（29）→ 4.2b department_position（30）→ 4.4 user_scope（31）
    # → 阶段六 6.1 form_catalog_topic（32）→ 6.6 task_required_form（33）
    # → Phase 24：form_entry / task_batch / department_task / maintenance_assignment / maintenance_item（40）
    # → Phase 34：archive_member / review_record（42）
    # → Phase 47：archive_member_attachment（43）
    # → Phase 64：archive_revision（44，维护档案内容版本快照）
    assert len(Base.metadata.tables) == 44
    assert set(Base.metadata.tables) == EXPECTED_TABLES


def test_notification_columns_and_dedup_index() -> None:
    """站内通知：个人资源（CASCADE 接收人）+ (user_id, dedup_key) 部分唯一索引保证幂等。"""
    table = Base.metadata.tables["sys_notification"]
    for field in (
        "user_id",
        "type",
        "level",
        "title",
        "message",
        "ref_type",
        "ref_id",
        "dedup_key",
        "is_read",
        "read_at",
        "created_at",
    ):
        assert field in table.columns, f"sys_notification 缺少字段 {field}"
    dedup = next(i for i in table.indexes if i.name == "uq_notification_dedup")
    assert dedup.unique is True
    assert [c.name for c in dedup.columns] == ["user_id", "dedup_key"]


def test_soft_delete_columns() -> None:
    for name in SOFT_DELETE_TABLES:
        assert "deleted_at" in Base.metadata.tables[name].columns, f"{name} 缺少软删除字段"


def test_archive_fields() -> None:
    columns = Base.metadata.tables["archive"].columns
    for field in (
        "archive_no",
        "category_id",
        "college_id",
        "department_id",
        "year",
        "responsible_user_id",
        "uploader_id",
        "task_item_id",
        "current_version_id",
        "status",
    ):
        assert field in columns, f"archive 缺少字段 {field}"


def test_task_item_uses_assignment_fields_and_has_no_archive_id() -> None:
    columns = Base.metadata.tables["archive_annual_task_item"].columns
    assert "assigned_by" in columns
    assert "assigned_at" in columns
    assert "archive_count" in columns
    # 关联方向固定为档案指向任务项，避免双向外键不一致
    assert "archive_id" not in columns


def test_composite_index_for_statistics() -> None:
    index_columns = {
        tuple(col.name for col in index.columns)
        for index in Base.metadata.tables["archive"].indexes
    }
    assert ("year", "college_id", "department_id", "category_id") in index_columns


def test_partial_unique_indexes_exist() -> None:
    partial = [
        index
        for table in Base.metadata.tables.values()
        for index in table.indexes
        if index.unique and "postgresql_where" in index.dialect_kwargs
    ]
    names = {index.name for index in partial}
    assert "uq_user_username" in names
    assert "uq_archive_no" in names
    assert "uq_academic_year_current" in names
    assert "uq_task_scope" in names


def test_check_constraints_present() -> None:
    names = {
        constraint.name
        for table in Base.metadata.tables.values()
        for constraint in table.constraints
        if constraint.__class__.__name__ == "CheckConstraint"
    }
    assert "ck_academic_year_span" in names
    assert "ck_department_parent" in names
    assert "ck_archive_status" in names
