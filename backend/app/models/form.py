"""在线表单模型（Phase 17）：表目录 / 模板版本 / 字段定义 / 填报实例 / 内容 / PDF 成果。

方案定稿见 `docs/archive-forms.md`。核心原则：

- **85 张原表 docx 永久保留**，是标准模板源；系统里只存目录 + 版本 + 字段配置。
- **模板版本化**：历史数据绑定 `archive_form_version`，模板改动 = 新版本，老数据永远按旧版本渲染。
- **审核单元仍是任务项**（Phase 16.4 闭环）：实例与数据**不设审核状态**，可编辑性由任务项状态派生
  （`pending/overdue/rejected` 可改；`submitted/reviewing/completed` 锁定，服务层强制）。
- **PDF 不可变**：审核通过即刻生成并登记（版本 + sha256 + 编号）；重生成产生新行，旧 PDF 永不覆盖。
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    text,
)
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin

_FORM_TYPES = (
    "'doc','repeating','rich','semester_table','matrix','composite'"
)
_FORM_FREQUENCIES = "'annual','semester','on_change','first','na'"
_FIELD_TYPES = (
    "'text','textarea','date','number','select','radio','checkbox','attachment','table','matrix'"
)


class ArchiveForm(Base, TimestampMixin):
    """表目录：85 张纵表各一行（表号/名称/结构类型/周期/绑定栏目）。"""

    __tablename__ = "archive_form"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    form_no: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    form_type: Mapped[str] = mapped_column(String(20), nullable=False, default="repeating")
    form_frequency: Mapped[str] = mapped_column(String(20), nullable=False, default="annual")
    category_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("archive_category.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Phase 37/48：表格编号按**主题**重编（迁移 0038 按一级主题名称回填）。
    # `theme_code` 同一主题共享一个 `S{n}`（S1=基本建设…），`theme_seq` 是主题内序号；
    # 展示编号 = f"{theme_code}-{theme_seq}"（如 S1-1）；无主题归属时为 NULL，
    # 展示回退 `form_no`，不伪造编号。`form_no` 原值不动（业务主键）。
    theme_code: Mapped[str | None] = mapped_column(String(8), nullable=True)
    theme_seq: Mapped[int | None] = mapped_column(Integer, nullable=True)

    @property
    def display_no(self) -> str:
        """表库/词条/项目配置统一展示用的表格编号（Phase 37）。"""
        if self.theme_code and self.theme_seq:
            return f"{self.theme_code}-{self.theme_seq}"
        return self.form_no

    __table_args__ = (
        CheckConstraint(f"form_type IN ({_FORM_TYPES})", name="ck_form_type"),
        CheckConstraint(f"form_frequency IN ({_FORM_FREQUENCIES})", name="ck_form_frequency"),
        CheckConstraint("status IN (0,1)", name="ck_form_status"),
        Index("uq_form_no", "form_no", unique=True),
        # Phase 48：主题内序号唯一（编号键 = 学院-教研-表格编号-学年-工号 依赖它唯一）。
        # 部分索引：无主题归属的行（theme_code IS NULL）不参与。
        Index(
            "uq_form_theme_seq",
            "theme_code",
            "theme_seq",
            unique=True,
            postgresql_where=text("theme_code IS NOT NULL"),
        ),
    )


class FormCatalogTopic(Base):
    """表 ↔ 主题 多对多（Phase 23 阶段六 6.1）。

    主题 = 栏目树顶层节点（`archive_category.level == 1`，S1–S9）；
    `archive_form.category_id` 单值列保留做兼容、逐步弃用，归属以本表为准。
    """

    __tablename__ = "form_catalog_topic"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    form_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_form.id", ondelete="CASCADE"), nullable=False
    )
    topic_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_category.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        Index("uq_form_topic", "form_id", "topic_id", unique=True),
        Index("ix_form_topic_topic", "topic_id"),
    )


class ArchiveFormVersion(Base, TimestampMixin):
    """模板版本：历史数据绑定于此；原始 DOCX 模板路径 Phase 20 起填充。"""

    __tablename__ = "archive_form_version"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    form_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_form.id", ondelete="CASCADE"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    template_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    effective_year: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    status: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Phase 173：版面配置（render_mode / meta 段落绑定 / footer 字段）。
    # **NULL = 全部走默认值**，历史版本零影响；约定见 `services/form_field_layout.py`。
    layout_options: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (
        CheckConstraint("version_no >= 1", name="ck_form_version_no"),
        CheckConstraint("status IN (0,1)", name="ck_form_version_status"),
        Index("uq_form_version", "form_id", "version_no", unique=True),
    )


class ArchiveFormField(Base, TimestampMixin):
    """字段定义（挂在版本下，v1/v2 字段集可不同）。

    `default_value` 严禁写入原表的历史示例数据（如表18-1 的 74（48/26））。
    """

    __tablename__ = "archive_form_field"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    version_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_form_version.id", ondelete="CASCADE"), nullable=False
    )
    key: Mapped[str] = mapped_column(String(50), nullable=False)
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    field_type: Mapped[str] = mapped_column(String(20), nullable=False, default="text")
    required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    options: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    default_value: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        CheckConstraint(f"field_type IN ({_FIELD_TYPES})", name="ck_form_field_type"),
        Index("uq_form_field_key", "version_id", "key", unique=True),
        Index("ix_form_field_version_sort", "version_id", "sort_order"),
    )


class ArchiveFormInstance(Base, TimestampMixin):
    """填报实例 = 表 × 版本 ×（任务项 | 档案）。

    手工通道（8.16 在线填表建档）没有任务项，实例直接挂 `archive_id`；
    任务通道仍走 `task_item_id`。二者必有其一（CHECK `ck_form_instance_linked`）。
    审核单元仍是任务项，本表不设状态列。
    """

    __tablename__ = "archive_form_instance"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    form_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_form.id"), nullable=False
    )
    version_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_form_version.id"), nullable=False
    )
    # 手工通道：无任务项的实例挂在本档案下（迁移 0027 起可空）
    archive_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("archive.id", ondelete="CASCADE"), nullable=True
    )
    task_item_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("archive_annual_task_item.id"), nullable=True
    )
    year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    term: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    college_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    department_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="SET NULL"), nullable=True
    )
    # 2026-10-05：档案通道的实例按成员隔离；NULL 表示历史共享实例/待人工确认。
    member_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="SET NULL"), nullable=True
    )
    # 8.12 实施增补：同表第几份（copies>1 严格校验；迁移 0016）
    seq: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))

    __table_args__ = (
        CheckConstraint("year BETWEEN 2000 AND 2100", name="ck_form_instance_year"),
        CheckConstraint("term BETWEEN 0 AND 2", name="ck_form_instance_term"),
        CheckConstraint("seq >= 1", name="ck_form_instance_seq"),
        # 实例必须挂在任务项或档案之一（手工通道没有任务项）
        CheckConstraint(
            "task_item_id IS NOT NULL OR archive_id IS NOT NULL",
            name="ck_form_instance_linked",
        ),
        Index("uq_form_instance", "task_item_id", "form_id", "seq", unique=True),
        Index(
            "uq_form_instance_archive",
            "archive_id",
            "form_id",
            "member_user_id",
            "seq",
            unique=True,
            postgresql_where=sa.text("archive_id IS NOT NULL"),
        ),
        Index("ix_form_instance_member", "member_user_id"),
        Index("ix_form_instance_form_year", "form_id", "year", "term"),
        Index("ix_form_instance_org_year", "department_id", "year"),
    )


class ArchiveFormData(Base, TimestampMixin):
    """填报内容（与实例 1:1）；可编辑性由任务项状态派生，服务层强制。"""

    __tablename__ = "archive_form_data"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    instance_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_form_instance.id", ondelete="CASCADE"), nullable=False
    )
    content: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    updated_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        Index("uq_form_data_instance", "instance_id", unique=True),
    )


class ArchiveFormAttachment(Base):
    """表单附件（Phase 22.6）：与实例 + attachment 字段关联；原表「附××」的承载。

    文件经 StorageDriver 存放（`form-attachments/…`）；下载复用任务数据范围。

    Phase 64：**软删除**——`deleted_at` / `deleted_by` / `revision_id`。
    维护档案下删除附件不物理删文件，只打标记并新增一条 `archive_revision`，
    否则历史回退恢复不了附件（替换 = 上传新附件 + 软删旧附件 + 新建 revision）。

    Phase 68：**维护档案年度附件放宽为不依赖表单实例**——新增可空
    `maintenance_item_id`，「仅附件型」年度（无在线表格实例）也能挂附件；
    `instance_id` 放宽为可空。三种行形态：
      · 项目 / 任务表单字段附件：`instance_id` 有值、`maintenance_item_id` 为空；
      · 维护档案年度附件（该年度有在线表）：两者都有值；
      · 维护档案年度附件（该年度只有附件）：`instance_id` 为空、`maintenance_item_id` 有值。
    约束 `ck_form_attachment_owner` 保证二者必居其一。
    """

    __tablename__ = "archive_form_attachment"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    # Phase 68：可空 —— 「仅附件」年度没有在线表格实例
    instance_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("archive_form_instance.id", ondelete="CASCADE"), nullable=True
    )
    # Phase 68：维护档案年度附件挂到具体年度记录
    maintenance_item_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("maintenance_item.id", ondelete="CASCADE"), nullable=True
    )
    field_key: Mapped[str] = mapped_column(String(50), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(500), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    uploaded_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="SET NULL"), nullable=True
    )
    uploaded_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    # Phase 64：软删除（不物理删文件）
    deleted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="SET NULL"), nullable=True
    )
    # Phase 64：该附件所属的内容版本（软删/新增时回填）
    revision_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("archive_revision.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        # Phase 68：附件必须归属某个实例或某个维护年度记录，二者必居其一
        CheckConstraint(
            "instance_id IS NOT NULL OR maintenance_item_id IS NOT NULL",
            name="ck_form_attachment_owner",
        ),
        Index("ix_form_attachment_instance_field", "instance_id", "field_key"),
        Index("ix_form_attachment_revision", "revision_id"),
        Index("ix_form_attachment_deleted", "instance_id", "deleted_at"),
        # Phase 68：按年度记录查附件（含软删过滤）
        Index("ix_form_attachment_entry", "maintenance_item_id", "deleted_at"),
    )


class ArchiveFormPdf(Base):
    """PDF 归档成果，不可变：审核通过即生成登记；重生成产生新行，旧 PDF 永不覆盖。"""

    __tablename__ = "archive_form_pdf"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    instance_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_form_instance.id", ondelete="CASCADE"), nullable=False
    )
    version_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_form_version.id"), nullable=False
    )
    pdf_no: Mapped[str] = mapped_column(String(40), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(500), nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    generated_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="SET NULL"), nullable=True
    )
    generated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        Index("uq_form_pdf_no", "pdf_no", unique=True),
        Index("ix_form_pdf_instance_time", "instance_id", "generated_at"),
    )
