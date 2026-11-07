"""枚举常量。

数据库层使用字符串字段 + CHECK 约束，代码层使用 StrEnum，避免迁移受枚举类型变更影响。
"""

from __future__ import annotations

from enum import StrEnum


class DepartmentType(StrEnum):
    COLLEGE = "COLLEGE"
    ROOM = "ROOM"


class OrgPosition(StrEnum):
    """组织节点岗位（Phase 23 阶段四 4.2b，`department_position.position`）。

    声明性元数据；**审核人实际来源仍是 `review_grant`**，二者解耦。
    """

    FILLER = "FILLER"  # 填报人
    REVIEWER1 = "REVIEWER1"  # 初审人
    REVIEWER2 = "REVIEWER2"  # 复审人


class Gender(StrEnum):
    MALE = "MALE"
    FEMALE = "FEMALE"
    UNKNOWN = "UNKNOWN"


class DataScope(StrEnum):
    ALL = "ALL"
    COLLEGE = "COLLEGE"
    DEPARTMENT = "DEPARTMENT"
    SELF = "SELF"


class RequirementScopeType(StrEnum):
    GLOBAL = "GLOBAL"
    COLLEGE = "COLLEGE"
    DEPARTMENT = "DEPARTMENT"


class RequiredCountMode(StrEnum):
    FIXED = "FIXED"
    PER_RESPONSIBLE = "PER_RESPONSIBLE"
    MANUAL = "MANUAL"


class TaskStatus(StrEnum):
    PENDING = "pending"
    PARTIAL = "partial"
    COMPLETED = "completed"
    OVERDUE = "overdue"
    CANCELLED = "cancelled"


class TaskItemStatus(StrEnum):
    """任务项状态（Phase 16.4 审核闭环）。

    流转：`pending` →（提交）`submitted` →（受理）`reviewing` →（通过）`completed`
    /（退回）`rejected` →（重提）`submitted`。`overdue` 为未提交项逾期标记。
    **提交 ≠ 完成**：只有 `completed`（审核通过）计入完成率。
    """

    PENDING = "pending"
    SUBMITTED = "submitted"
    REVIEWING = "reviewing"
    REJECTED = "rejected"
    COMPLETED = "completed"
    OVERDUE = "overdue"
    WAIVED = "waived"
    CANCELLED = "cancelled"


class ArchiveStatus(StrEnum):
    """档案状态（Phase 31 收口）。

    「未归档」**不是**状态——它是 `draft/submitted/rejected` 的派生查询口径。
    状态只有五个：草稿 / 审核中 / 已退回 / 已归档 / 已删除作废。
    审核通过即归档完成，中间不存在「待归档」人工确认位。
    """

    DRAFT = "draft"
    SUBMITTED = "submitted"
    REJECTED = "rejected"
    ARCHIVED = "archived"
    VOID = "void"


class ArchiveType(StrEnum):
    """档案类型（Phase 34，方案见 docs/phase34-archive-system-rework.md §3.1）。

    两类档案**共用 archive 表**，差别只在类型与成员表：

    - `MAINTENANCE` 维护档案：单人维护、**不审核**，提交直接归档；
    - `PROJECT` 项目档案：一名负责人 + 多名协作人，只审最终成果，审核通过即归档。
    """

    MAINTENANCE = "MAINTENANCE"
    PROJECT = "PROJECT"


class ArchiveMode(StrEnum):
    """项目档案模式（Phase 47，方案 docs/phase47-project-config-mode.md / Phase 36 §3.2 R6）。

    单一真源：只能在线填表 / 只能传附件 / 两者都允许。
    刻意不用 `need_forms` + `allow_attachment` 两个布尔——两个真源会互相打架；
    需要布尔时统一走 `mode_flags()` 派生。

    存量行落 `FORM_AND_ATTACHMENT`（老项目行为零变化）；新建项目由 `create_project` 写 `FORM_ONLY`。
    """

    FORM_ONLY = "FORM_ONLY"
    ATTACHMENT_ONLY = "ATTACHMENT_ONLY"
    FORM_AND_ATTACHMENT = "FORM_AND_ATTACHMENT"


class ArchiveMemberRole(StrEnum):
    """档案成员角色（仅项目档案使用）。

    负责人提交权来自此角色，**不绑定固定角色**——任何角色的人被指定为 OWNER 都是负责人。
    """

    OWNER = "OWNER"
    CONTRIBUTOR = "CONTRIBUTOR"


class ArchiveMemberStatus(StrEnum):
    """协作人在项目档案里的维护状态。

    `ready` = 自己那部分填完并标记完成，等负责人最终提交；
    负责人提交后随档案锁定；审核退回时负责人重新开放则回到 `returned`。
    """

    PENDING = "pending"
    DRAFT = "draft"
    READY = "ready"
    RETURNED = "returned"


class ReviewRecordAction(StrEnum):
    """审核业务流水动作（Phase 34）。

    `reopen` = 审核退回后负责人重新开放协作人；`owner_transfer` = 负责人转移。
    """

    APPROVE = "approve"
    REJECT = "reject"
    REOPEN = "reopen"
    OWNER_TRANSFER = "owner_transfer"


class ConversionStatus(StrEnum):
    NOT_REQUIRED = "not_required"
    PENDING = "pending"
    PROCESSING = "processing"
    SUCCESS = "success"
    FAILED = "failed"


class FileKind(StrEnum):
    ORIGINAL = "original"
    PDF = "pdf"
    IMAGE_PDF = "image_pdf"


class StorageBackend(StrEnum):
    LOCAL = "local"
    MINIO = "minio"


class AccessLevel(StrEnum):
    VIEW = "VIEW"
    EDIT = "EDIT"
    DOWNLOAD = "DOWNLOAD"


class LoginEventType(StrEnum):
    LOGIN = "LOGIN"
    LOGOUT = "LOGOUT"
    REFRESH = "REFRESH"


class OperationType(StrEnum):
    CREATE = "CREATE"
    UPDATE = "UPDATE"
    DELETE = "DELETE"
    UPLOAD = "UPLOAD"
    DOWNLOAD = "DOWNLOAD"
    PREVIEW = "PREVIEW"
    PRINT = "PRINT"
    LOGIN = "LOGIN"
    LOGOUT = "LOGOUT"
    PASSWORD_CHANGE = "PASSWORD_CHANGE"
    PERMISSION_CHANGE = "PERMISSION_CHANGE"
    ROLE_CHANGE = "ROLE_CHANGE"
    ASSIGN = "ASSIGN"
    SUBMIT = "SUBMIT"
    REVIEW = "REVIEW"
    REMIND = "REMIND"
    RESTORE = "RESTORE"
    PURGE = "PURGE"
    CONVERSION_RETRY = "CONVERSION_RETRY"
    CONVERSION_SUCCESS = "CONVERSION_SUCCESS"
    EXPORT = "EXPORT"
    CONFIG_CHANGE = "CONFIG_CHANGE"


class NotificationType(StrEnum):
    """站内通知类型（Phase 16.6 提醒/催办）。

    `item_due`/`item_overdue` 由每日扫描产生；`item_rejected`/`review_pending` 由审核流转事件产生；
    `manual_remind` 由管理员手动催办产生。**通知不新增权限码**（个人资源，服务层强制本人）。
    """

    ITEM_DUE = "item_due"
    ITEM_OVERDUE = "item_overdue"
    ITEM_REJECTED = "item_rejected"
    REVIEW_PENDING = "review_pending"
    MANUAL_REMIND = "manual_remind"
    # Phase 23 阶段二：审核链缺审核人告警（发给超管，绝不静默丢件）
    REVIEW_CHAIN_MISSING = "review_chain_missing"
    # 2026-09-30：任务项被改派给本人（管理员改派时通知新负责人）
    TASK_ASSIGNED = "task_assigned"
    # Phase 24：教师被分配新的档案维护项（本轮唯一新增通知类型；
    # 提交/审核/归档一律不通知，只在工作台列表体现）
    MAINTENANCE_ASSIGNED = "maintenance_assigned"
    # Phase 72：到期自动提交（每日扫描，通知本人「已到截止时间，系统已自动提交」）
    MAINTENANCE_AUTO_SUBMITTED = "maintenance_auto_submitted"
    # 学院向教研室下发项目档案（通知目标教研室管理员 / 项目负责人）
    PROJECT_DISPATCHED = "project_dispatched"


class NotificationLevel(StrEnum):
    """通知严重级别，仅用于前端展示样式。"""

    INFO = "INFO"
    WARNING = "WARNING"
    DANGER = "DANGER"


class FormType(StrEnum):
    """在线表单的六类结构（Phase 17，方案见 docs/archive-forms.md §2）。

    85 张纵表按**结构**归类而非逐表开发：新增一张表 = 配目录行 + 字段，不写死页面。
    """

    DOC = "doc"                          # A 文字/制度类
    REPEATING = "repeating"              # B 普通重复表（动态行）
    RICH = "rich"                        # C 固定信息 + 富文本记录
    SEMESTER_TABLE = "semester_table"    # D 学期业务表（与学年/学期/任务项直连）
    MATRIX = "matrix"                    # E 统计/矩阵类
    COMPOSITE = "composite"              # F 综合型（多子表/附件）


class FormFieldType(StrEnum):
    """表单字段类型（动态表单引擎按此渲染组件）。"""

    TEXT = "text"
    TEXTAREA = "textarea"
    DATE = "date"
    NUMBER = "number"
    SELECT = "select"
    RADIO = "radio"
    CHECKBOX = "checkbox"
    ATTACHMENT = "attachment"
    TABLE = "table"
    MATRIX = "matrix"


class ReviewTargetType(StrEnum):
    """审核授权对象（Phase 23 阶段二，`review_grant.target_type`）。"""

    TASK_ITEM = "TASK_ITEM"
    ARCHIVE = "ARCHIVE"
    BOTH = "BOTH"


class ReviewerLevel(StrEnum):
    """提交人层级 → 审核方组织（决策 4）。层级由**提交人的最高角色**推导。"""

    TEACHER = "TEACHER"                    # 1 → 教研室
    DEPARTMENT_ADMIN = "DEPARTMENT_ADMIN"  # 2 → 学院
    COLLEGE_ADMIN = "COLLEGE_ADMIN"        # 3 → 超管池
    SUPER_ADMIN = "SUPER_ADMIN"            # 4 → 免审


class ResultType(StrEnum):
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"


class ConfigValueType(StrEnum):
    STRING = "string"
    INT = "int"
    BOOL = "bool"
    JSON = "json"
    ARRAY = "array"


class ConfigGroup(StrEnum):
    UPLOAD = "upload"
    CONVERSION = "conversion"
    ARCHIVE = "archive"
    SECURITY = "security"
    SYSTEM = "system"
    NOTIFY = "notify"
