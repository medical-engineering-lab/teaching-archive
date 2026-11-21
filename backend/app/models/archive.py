"""档案、文件与版本模型。"""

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
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, SoftDeleteMixin, TimestampMixin


class Archive(Base, TimestampMixin, SoftDeleteMixin):
    """档案主数据。一个档案最多关联一个任务项，一个任务项可关联多份档案。

    Phase 34（档案体系重构）：档案按 `archive_type` 收口为两类，**共用同一张表**——

    - `MAINTENANCE` 维护档案：单人维护、**不审核**，提交即归档；
    - `PROJECT` 项目档案：一名负责人 + 多名协作人（见 `ArchiveMember`），
      协作人各维护自己那部分（复用 `maintenance_item`），**只有负责人有最终提交权**，
      只审最终成果，审核通过即归档。

    来源判据（三条互斥）：`maintenance_item_id` → 维护档案；`project_id` → 项目档案；
    两者皆空 → 历史档案（旧年度任务链路，不重打类型）。
    """

    __tablename__ = "archive"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    archive_no: Mapped[str] = mapped_column(String(100), nullable=False)
    category_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_category.id", ondelete="RESTRICT"), nullable=False
    )
    college_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="RESTRICT"), nullable=False
    )
    department_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="RESTRICT"), nullable=False
    )
    year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    responsible_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False
    )
    uploader_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False
    )
    task_item_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("archive_annual_task_item.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Phase 24 维护通道（D2）：教师维护项建档时回填；与 task_item_id 并列构成「档案来源判据」
    maintenance_item_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("maintenance_item.id", ondelete="SET NULL"),
        nullable=True,
    )
    current_version_id: Mapped[int | None] = mapped_column(
        BigInteger,
        # 与 archive_version 构成循环外键，迁移中后置创建
        ForeignKey(
            "archive_version.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_archive_current_version",
        ),
        nullable=True,
    )
    # Phase 34：档案类型。MAINTENANCE（单人维护、免审直通） / PROJECT（一人负责多人协作、只审最终成果）
    archive_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="MAINTENANCE", server_default="MAINTENANCE"
    )
    # Phase 34：项目档案归属的项目（task_batch）。旧年度任务链路为 NULL
    project_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("task_batch.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Phase 34：归档时刻（维护档案直通归档 / 项目档案审核通过时写入）
    archived_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    # 2026-11-17：分配状态 —— 与「归哪个组织」解耦的独立字段（migration 0066）。
    #   unassigned = 院系级公共池（院系保存、尚未下发给任何教研室），教研室主任可见并可认领；
    #   assigned   = 已归属某个教研室（历史数据默认值）。
    assign_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="assigned", server_default=text("'assigned'")
    )
    # ARCHIVE_SUBMIT=initial archive submission; ARCHIVE_EDIT=resubmit after edit.
    review_kind: Mapped[str | None] = mapped_column(String(30), nullable=True)
    # Phase 47：项目档案模式（三态）。维护档案该列无业务意义，取默认值。
    #   FORM_ONLY            只能在线填表
    #   ATTACHMENT_ONLY      只能上传附件
    #   FORM_AND_ATTACHMENT  两者都允许
    # 存量行落 `FORM_AND_ATTACHMENT`（老行为零变化）；新建项目由 create_project 写 `FORM_ONLY`。
    # 刻意不用 `need_forms` + `allow_attachment` 两个布尔——两个真源会互相打架（方案 §3.1 R6）。
    archive_mode: Mapped[str] = mapped_column(
        String(20), nullable=False, default="FORM_AND_ATTACHMENT", server_default="FORM_AND_ATTACHMENT"
    )
    # 2026-10-01：删除申请前的状态；删除审核被退回时还原
    prev_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # 2026-10-01：在线表格内容是否改过（仅 True 时才重新生成归档 PDF，避免同名重复版本）
    edit_pdf_dirty: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, server_default=text("false")
    )
    # Actual review submitter; used to resolve the correct review chain.
    review_submitter_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="SET NULL"), nullable=True
    )
    # Phase 64：维护档案的稳定分组键。同一负责人 + 同一栏目 + 同一张表共用同一个 archive
    # （2026 / 2027 / 2028 年度记录都挂在这一条 archive 下）。
    # 口径见 docs/phase64-maintenance-archive-rework.md §2.1：
    #   MAINT:college={college}:department={dept}:owner={user}:category={cat}:form={form_id or 0}
    # 项目档案不使用本列（保持 NULL）。
    series_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Phase 64：维护档案的长期生命周期（与 status 解耦）。
    #   active  档案长期维护中
    #   closed  档案已结束维护
    # 维护档案的 status 恒为 archived（建档即登记）；项目档案不使用本列（取默认值）。
    lifecycle_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="active", server_default="active"
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # ---- Phase 69：项目档案「字段级配置」真源（仅 PROJECT 使用，维护档案恒为默认值）----
    # 结构：`{"values": {字段: 值}, "sources": {字段: {source, by, at}}}`
    # 只记**有锁定语义**的 6 个字段：archive_mode / category_id / form_ids /
    # deadline / owner_user_id / remark。
    # 逐表负责人（form_items）与协作人（member_ids）真源在 maintenance_item /
    # archive_member，**刻意不落 JSON**——存一份会漂移（维护项可被改派 / 作废）。
    config_json: Mapped[dict | None] = mapped_column(
        JSONB, nullable=True, default=dict, server_default=text("'{}'::jsonb")
    )
    # 配置维度状态（与流程维度 `project_status` 并列，**不参与** `_project_status()` 计算）：
    #   pending_config  学院已下发、教研室一次都没保存过配置
    #   configuring    保存过但「模式 + 负责人 + 表格范围 + 截止日期」未齐全
    #   configured     四项齐全
    config_status: Mapped[str | None] = mapped_column(
        String(20), nullable=True, default="pending_config", server_default="pending_config"
    )

    __table_args__ = (
        CheckConstraint("year BETWEEN 2000 AND 2100", name="ck_archive_year"),
        CheckConstraint(
            "archive_type IN ('MAINTENANCE','PROJECT')", name="ck_archive_type"
        ),
        CheckConstraint(
            # Phase 64：维护档案生命周期（active/closed）
            "lifecycle_status IN ('active','closed')",
            name="ck_archive_lifecycle_status",
        ),
        CheckConstraint(
            # Phase 31：档案状态收口为 草稿/审核中/已退回/已归档/已作废；
            # 「未归档」是派生口径（draft+submitted+rejected），不是状态
            "status IN ('draft','submitted','rejected','archived','void')",
            name="ck_archive_status"
        ),
        CheckConstraint(
            # 2026-11-17：分配状态（migration 0066）—— unassigned = 院系级公共池待认领
            "assign_status IN ('unassigned','assigned')",
            name="ck_archive_assign_status",
        ),
        CheckConstraint(
            # 项目档案必须挂项目（否则无协作人可审）；维护档案/历史档案允许无项目。
            # Phase 39：**手工上传**的项目档案（无任务项、无维护项）允许不挂项目，
            # 否则教师在档案中心无法直接把一份材料建为「项目档案」。
            "archive_type <> 'PROJECT' OR project_id IS NOT NULL "
            "OR (task_item_id IS NULL AND maintenance_item_id IS NULL)",
            name="ck_archive_project_required",
        ),
        CheckConstraint(
            # Phase 37：ARCHIVE_AMEND = 对已归档档案发起的「修改申请」（已提交审核）
            # Phase 45：ARCHIVE_AMEND_DRAFT = 「修改中」——申请后先改，点提交才转 ARCHIVE_AMEND
            "review_kind IS NULL OR review_kind IN "
            "('ARCHIVE_SUBMIT','ARCHIVE_EDIT','ARCHIVE_DELETE',"
            "'ARCHIVE_AMEND','ARCHIVE_AMEND_DRAFT')",
            name="ck_archive_review_kind",
        ),
        CheckConstraint(
            # Phase 47：项目档案模式三态（方案 docs/phase47-project-config-mode.md）
            "archive_mode IN ('FORM_ONLY','ATTACHMENT_ONLY','FORM_AND_ATTACHMENT')",
            name="ck_archive_mode",
        ),
        CheckConstraint(
            # Phase 69：项目档案配置维度状态（配置页读它；列表/看板仍读派生的 project_status）
            "config_status IS NULL OR config_status IN "
            "('pending_config','configuring','configured')",
            name="ck_archive_config_status",
        ),
        Index("uq_archive_no", "archive_no", unique=True, postgresql_where="deleted_at IS NULL"),
        Index("ix_archive_year_org", "year", "college_id", "department_id", "category_id"),
        Index("ix_archive_category", "category_id"),
        Index("ix_archive_college", "college_id"),
        Index("ix_archive_department", "department_id"),
        Index("ix_archive_responsible", "responsible_user_id"),
        Index("ix_archive_uploader", "uploader_id"),
        Index("ix_archive_task_item", "task_item_id"),
        Index("ix_archive_maintenance_item", "maintenance_item_id"),
        Index("ix_archive_created_status", "created_at", "status"),
        Index("ix_archive_type", "archive_type"),
        Index("ix_archive_project", "project_id"),
        Index("ix_archive_mode", "archive_type", "archive_mode"),
        # Phase 64：维护档案稳定分组键（同键共用同一个 archive）
        Index(
            "uq_archive_series_key",
            "series_key",
            unique=True,
            postgresql_where="series_key IS NOT NULL AND deleted_at IS NULL",
        ),
        Index("ix_archive_lifecycle", "lifecycle_status", "archive_type"),
    )


class ArchiveMember(Base, TimestampMixin):
    """档案成员（Phase 34，**仅项目档案使用**）。

    维护档案不建本表，负责人直接用 `archive` 的负责人字段；
    项目档案必须有且只有一名 `OWNER`，其余为 `CONTRIBUTOR`。

    - 协作人只能编辑自己 `assigned_scope`（JSONB，form_id 列表）覆盖的内容并标记完成；
    - `status` 流转：`pending` → `draft`（开始填）→ `ready`（自己那份标记完成，等负责人最终提交）
      → 负责人提交后随之锁定 → 审核退回时负责人可重新开放（→ `returned`）。
    """

    __tablename__ = "archive_member"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    archive_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    # 该成员负责的表格范围（[{"form_id": 1, "entry_code": "..."}] 形式，前端按此分派）
    assigned_scope: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    joined_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        CheckConstraint("role IN ('OWNER','CONTRIBUTOR')", name="ck_archive_member_role"),
        CheckConstraint(
            "status IN ('pending','draft','ready','returned')",
            name="ck_archive_member_status",
        ),
        Index("uq_archive_member", "archive_id", "user_id", unique=True),
        Index("ix_archive_member_user", "user_id"),
        Index("ix_archive_member_archive", "archive_id", "role", "status"),
    )


class ArchiveMemberAttachment(Base, TimestampMixin):
    """项目档案的**成员维度附件**（Phase 47）。

    需求：协作人只能上传/查看自己的附件，负责人可查看所有协作人的附件。
    因此附件挂 `archive_member` 而不是档案版本（`archive_version` 是整档一份）。

    - 上传者必须是该 `member_id` 本人，或当前 principal 是该档案的 `OWNER`；
    - 档案 `submitted` / `archived` 后禁止新增（提交后全档只读）；
    - 删除走软删（`deleted_at`），物理文件保留在 `archive_file`。
    """

    __tablename__ = "archive_member_attachment"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    archive_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive.id", ondelete="CASCADE"), nullable=False
    )
    member_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_member.id", ondelete="CASCADE"), nullable=False
    )
    file_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_file.id", ondelete="RESTRICT"), nullable=False
    )
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    file_type: Mapped[str] = mapped_column(String(20), nullable=False)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    uploaded_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="SET NULL"), nullable=True
    )
    deleted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("member_id", "file_id", name="uq_member_attachment"),
        CheckConstraint(
            "file_type IN ('original','pdf','image_pdf')",
            name="ck_member_attachment_file_type",
        ),
        Index("ix_member_attachment_member", "member_id"),
        Index("ix_member_attachment_archive", "archive_id", "member_id"),
    )


class ArchiveFile(Base):
    """一份物理文件一条记录。原文件、PDF 与图片转换结果共用此表。"""

    __tablename__ = "archive_file"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_name: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(500), nullable=False)
    storage_backend: Mapped[str] = mapped_column(String(20), nullable=False, default="local")
    file_kind: Mapped[str] = mapped_column(String(20), nullable=False, default="original")
    source_file_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("archive_file.id", ondelete="SET NULL"), nullable=True
    )
    file_type: Mapped[str] = mapped_column(String(20), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(150), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    md5: Mapped[str] = mapped_column(String(32), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    conversion_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="not_required"
    )
    conversion_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    uploader_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    deleted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("storage_backend IN ('local','minio')", name="ck_file_backend"),
        CheckConstraint(
            "file_kind IN ('original','pdf','image_pdf')", name="ck_file_kind"
        ),
        CheckConstraint(
            "conversion_status IN "
            "('not_required','pending','processing','success','failed')",
            name="ck_file_conversion_status",
        ),
        Index("ix_file_md5", "md5"),
        Index("ix_file_sha256", "sha256"),
        Index("ix_file_source", "source_file_id"),
        Index("ix_file_conversion", "conversion_status", "created_at"),
        Index("ix_file_storage_name", "storage_name"),
    )


class ArchiveVersion(Base):
    """档案版本：新版本不覆盖旧文件，历史版本可查看、下载与预览。"""

    __tablename__ = "archive_version"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    archive_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive.id", ondelete="CASCADE"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    file_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_file.id", ondelete="RESTRICT"), nullable=False
    )
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    file_type: Mapped[str] = mapped_column(String(20), nullable=False)
    md5: Mapped[str] = mapped_column(String(32), nullable=False)
    pdf_file_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("archive_file.id", ondelete="SET NULL"), nullable=True
    )
    uploader_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False
    )
    # Phase 34：版本快照引用（form_instance_id / 协作人完成快照 / 更正说明），新版本不覆盖旧行
    source_ref: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    deleted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("uq_version_no", "archive_id", "version_no", unique=True),
        Index("ix_version_archive_no", "archive_id", text("version_no DESC")),
        Index("ix_version_pdf", "pdf_file_id"),
    )


class ArchiveViewGrant(Base, TimestampMixin, SoftDeleteMixin):
    """档案级授权：在不改变组织范围的前提下授予单个用户访问能力。"""

    __tablename__ = "archive_view_grant"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    archive_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="CASCADE"), nullable=False
    )
    access_level: Mapped[str] = mapped_column(String(20), nullable=False, default="VIEW")
    granted_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False
    )
    expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("access_level IN ('VIEW','EDIT','DOWNLOAD')", name="ck_grant_level"),
        Index(
            "uq_grant_archive_user",
            "archive_id",
            "user_id",
            unique=True,
            postgresql_where="deleted_at IS NULL",
        ),
        Index("ix_grant_user_exp", "user_id", "expires_at"),
    )


class ArchiveRevision(Base):
    """档案内容版本快照（Phase 64，**维护档案专用**）。

    一条长期档案（`archive`）包含多份材料（`maintenance_item`，Phase 72 术语，旧称年度记录），
    每份材料积累多条内容版本；每次修改（保存 / 提交 / 回退 / 附件变动）**新增**一条，
    **不覆盖、不删除**历史。

    设计见 `docs/phase64-maintenance-archive-rework.md` §2.3、`docs/phase72-maintenance-material-model.md` §5.2。

    - `change_type`：`save`（保存，**不出 PDF**）/ `submit`（提交，生成归档 PDF，可多次）/
      `restore`（回退，内容等于被恢复的旧版本）/ `attachment`（附件变动）；
    - `content_json`：**完整内容快照**（不是差异），PDF 从它渲染；
    - `attachment_manifest_json`：附件清单快照（含 `deleted` 标记）；
    - `pdf_version_id`：该版本生成的归档 PDF（`archive_version.id`）；**只有 `submit` 类型才非空**；
    - `title` / `entry_no`：提交（`submit`）时的材料名 / 编号快照；
    - 回退语义：`v1 → v2 → v3`，恢复 `v1` → 新增 `v4`（内容等于 v1），历史仍是 `v1/v2/v3/v4`。
    """

    __tablename__ = "archive_revision"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    archive_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive.id", ondelete="CASCADE"), nullable=False
    )
    # 可空：允许档案级 revision（不属于某份材料）；维护档案的材料版本都带 item。
    maintenance_item_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("maintenance_item.id", ondelete="CASCADE"),
        nullable=True,
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    change_type: Mapped[str] = mapped_column(String(20), nullable=False, default="save")
    # Phase 72：提交时的材料名 / 编号快照（save/restore/attachment 为 NULL）
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    entry_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    content_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    attachment_manifest_json: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    pdf_version_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("archive_version.id", ondelete="SET NULL"), nullable=True
    )
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "change_type IN ('save','submit','restore','attachment')",
            name="ck_archive_revision_change_type",
        ),
        CheckConstraint("revision_no >= 1", name="ck_archive_revision_no"),
        # 同一年度记录内版本号唯一（维护档案）
        Index(
            "uq_revision_item_no",
            "maintenance_item_id",
            "revision_no",
            unique=True,
            postgresql_where="maintenance_item_id IS NOT NULL",
        ),
        Index("ix_revision_archive", "archive_id", "created_at"),
        Index("ix_revision_item", "maintenance_item_id", text("revision_no DESC")),
        Index("ix_revision_pdf", "pdf_version_id"),
    )
