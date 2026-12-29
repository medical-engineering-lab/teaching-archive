"""维护档案「年度记录 + 内容版本」服务（Phase 64）。

模型（见 `docs/phase64-maintenance-archive-rework.md`）：

```
一个逻辑档案 archive（series_key 稳定，长期维护）
  └── 多个年度记录 maintenance_item（year + term）
         └── 多个内容版本 archive_revision（内容 + 附件快照）
```

口径铁律：

- **维护档案不再走审核**：有编辑权限 → 直接改 → 写审计日志 → 自动生成版本；
- 每次保存/回退/附件变动都**新增**一条 revision，**不覆盖、不删除**历史；
- 回退 = 读旧 revision 再创建新 revision（`v1 → v2 → v3`，恢复 v1 → 新增 v4）；
- 附件删除是**软删除**（`deleted_at`），不物理删文件；
- PDF **从 revision 的 `content_json` 生成**，不读最新 `archive_form_data`；
- 新增年度**不会创建新 archive**；
- 项目档案（`archive_type=PROJECT`）自 Phase 92 §7 起走本模块的「+ 新增材料」入口
  （建一条绑该档案**配置表**的 `maintenance_item`，归属 = 操作人）；仅附件型项目档案
  仍走 `POST /archives/{id}/entries/upload`（`upload_archive_entry_with_file`）。
"""

from __future__ import annotations

import copy
import datetime as dt
import logging
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.errors import (
    BusinessError,
    ErrorCode,
    bad_request,
    forbidden,
    not_found,
    safe_failure_text,
)
from app.core.storage_drivers import get_storage_driver
from app.models.archive import (
    Archive,
    ArchiveFile,
    ArchiveMember,
    ArchiveRevision,
    ArchiveVersion,
)
from app.models.enums import ArchiveStatus, ArchiveType, DataScope, OperationType, ResultType
from app.models.form import ArchiveForm, ArchiveFormAttachment, ArchiveFormData, ArchiveFormInstance, ArchiveFormPdf
from app.models.maintenance import MaintenanceAssignment, MaintenanceItem, TaskBatch
from app.models.review import ReviewRecord
from app.models.user import User
from app.repositories import audit_repository, user_repository

if TYPE_CHECKING:
    from app.schemas.archives import ArchiveDetail

logger = logging.getLogger(__name__)

_MODULE = "archive_entry"
_TARGET_ENTRY = "maintenance_item"
_TARGET_REVISION = "archive_revision"
_TARGET_ATTACHMENT = "archive_form_attachment"
_TARGET_VERSION = "archive_version"
VERSION_PENDING_DELETE_KEY = "pending_delete"

SERIES_PREFIX = "MAINT"

# 维护档案年度记录状态（Phase 68：只有三态，**没有 locked**）
STATUS_DRAFT = "draft"
STATUS_FINALIZED = "finalized"
STATUS_CANCELLED = "cancelled"
# Phase 105 §六：`rejected` **不是**维护档案的三态之一（项目档案材料的审核退回态），
# 但它会经 `archive_service._sync_project_items_status` 落到 `maintenance_item.status` 上；
# 保存 / 回退**必须保留**它（只有重新提交才转 `finalized`）。
STATUS_REJECTED = "rejected"

# 历史/项目口径 → 维护档案新口径（读时归一，不改库）
_STATUS_ALIASES = {
    "pending": STATUS_DRAFT,
    "rejected": STATUS_DRAFT,
    "submitted": STATUS_FINALIZED,
    "reviewing": STATUS_FINALIZED,
    "ready": STATUS_FINALIZED,
    "completed": STATUS_FINALIZED,
    "archived": STATUS_FINALIZED,
    # Phase 68：`locked` 已废（维护档案没有锁定）。迁移 0052 已把存量归一，
    # 这里再兜一层「读时归一」，万一漏网也不炸。
    "locked": STATUS_FINALIZED,
}
# Phase 68：`finalized` 仍可编辑（确认只是状态标记），保存 / 回退会自动回落到 draft
_EDITABLE = (STATUS_DRAFT, STATUS_FINALIZED)

CHANGE_SAVE = "save"
CHANGE_SUBMIT = "submit"  # Phase 72：提交（生成归档 PDF，可多次）
CHANGE_RESTORE = "restore"
CHANGE_ATTACHMENT = "attachment"

# --------------------------------------------------------------------------- #
# 表29「佐证材料（压缩包）」—— 2026-12-23 用户口径
# --------------------------------------------------------------------------- #
#: 表29「教案书写制度及教案」是 UPLOAD 栏目，正文是教案制度（.doc/.docx）。
#: 用户要求「需要上传一个佐证，格式为压缩包」→ 每份表29 档案除正文材料外，
#: 自动多一行**佐证材料**（同样是文件材料：`form_id IS NULL` / `form_instance_id IS NULL`），
#: 这一行只收压缩包（zip / rar / 7z），正文那行仍只收 word。
EVIDENCE_TITLE = "佐证材料"
EVIDENCE_CATEGORY_CODE = "T29"
EVIDENCE_EXTENSIONS: frozenset[str] = frozenset({".zip", ".rar", ".7z"})
#: 前台/接口上的标识（`_entry_reads` 下发 → 前端按它换上传策略、允许下载）。
ENTRY_PURPOSE_EVIDENCE = "evidence"


def is_evidence_extension(name: str) -> bool:
    """文件名是否压缩包（佐证行专用白名单）。"""
    return Path(str(name or "")).suffix.lower() in EVIDENCE_EXTENSIONS


def validate_evidence_filename(name: str) -> str | None:
    """佐证材料上传前置校验：扩展名 / 体积（与材料链同一 50MB 上限）。"""
    ext = Path(str(name or "")).suffix.lower()
    if ext not in EVIDENCE_EXTENSIONS:
        return (
            f"佐证材料只接受压缩包（{'/'.join(sorted(EVIDENCE_EXTENSIONS))}）；"
            f"当前为「{ext or '无后缀'}」"
        )
    return None


# --------------------------------------------------------------------------- #
# 纯函数 / 口径
# --------------------------------------------------------------------------- #
def build_series_key(
    *,
    college_id: int,
    department_id: int,
    owner_user_id: int,
    category_id: int,
    form_id: int | None,
    year: int,
) -> str:
    """维护档案的稳定分组键（Phase 72：**带 year —— 不同年 = 不同档案**）。

    同一负责人 + 同一栏目 + 同一张表 + **同一年** 共用同一个 archive；
    跨年派发各自建新档案（§5.3 拍板 3）。
    """
    return (
        f"{SERIES_PREFIX}:college={int(college_id)}"
        f":department={int(department_id)}"
        f":owner={int(owner_user_id)}"
        f":category={int(category_id)}"
        f":form={int(form_id) if form_id else 0}"
        f":year={int(year)}"
    )


def is_maintenance_archive(archive: Any) -> bool:
    return str(getattr(archive, "archive_type", "")) in (str(ArchiveType.MAINTENANCE), "MAINTENANCE")


def is_project_archive(archive: Any) -> bool:
    return str(getattr(archive, "archive_type", "")) in (str(ArchiveType.PROJECT), "PROJECT")


def supports_material_chain(archive: Any) -> bool:
    """**材料链路**（材料 + 附件）适用的档案类型：维护档案 ∪ 项目档案（Phase 88 §2.3）。

    项目档案的材料由 `maintenance_chain_service.configure_project` 生成
    （逐表逐人 + `_ensure_project_member_visibility_item` 的「无表」可见性材料），
    因此「仅附件型项目档案」的详情页也要有「材料清单」页签（只读 + 上传文件）。

    ⚠️ 本函数**只**放宽「材料链路」的闸门；维护档案的编辑/提交语义与
    `is_maintenance_archive` 保持一致（`can_submit_maintenance` 等仍只认维护档案）。
    """
    return is_maintenance_archive(archive) or is_project_archive(archive)


async def is_archive_member(
    session: AsyncSession, principal: Principal, archive: Any
) -> bool:
    """项目档案成员判定（`archive_member` 有行）—— 读/上传的「本人维度」补充。

    维护档案不建 `archive_member`，故仅对项目档案有意义（超管恒 True）。
    用作 `can_read_entry` 的**并集**：项目成员应当能读到本项目档案的全部材料，
    而 `can_read_entry` 只放行「材料归属人 / 档案负责人 / 上传人 / 管理范围」。
    """
    if principal.is_super or archive is None:
        return bool(principal.is_super)
    found = await session.scalar(
        select(ArchiveMember.id)
        .where(
            ArchiveMember.archive_id == int(archive.id),
            ArchiveMember.user_id == int(principal.user_id),
        )
        .limit(1)
    )
    return found is not None


# --------------------------------------------------------------------------- #
# Phase 100 §2/§3：协作人「已确认」与「看别人材料」的共享判据
# --------------------------------------------------------------------------- #
# 协作人**已确认**（`ArchiveMember.status == ready`）后，自己材料的只读原因码。
# 前端按 `readonly_reason` 唯一映射文案（`formReadonlyReason.ts`）。
READONLY_MEMBER_CONFIRMED = "member_confirmed"

# Phase 154 §1.1：档案**审核中**（`submitted` / `reviewing`）→ 材料一律只读。
# 前端按 `readonly_reason` 唯一映射文案（`formReadonlyReason.ts`）：
# 「档案正在审核中，当前不可修改；请等待审核结果，退回后再修改。」
READONLY_ARCHIVE_REVIEWING = "archive_reviewing"

# 审核中状态集合。库里当前只有 `submitted`（`ArchiveStatus` 五态：
# draft / submitted / rejected / archived / void）；`reviewing` 作为同义值一并防御，
# 避免将来引入「审核中」细分状态时这里成为漏口。
IN_REVIEW_STATUSES: tuple[str, ...] = (str(ArchiveStatus.SUBMITTED), "reviewing")


def archive_in_review(archive: Any) -> bool:
    """`archive.status` 是否「审核中」（`submitted` / `reviewing`）。

    兼容 Enum / 字符串 / 缺属性（测试桩）：缺属性一律按「不在审核中」处理，不误伤。
    """
    if archive is None:
        return False
    status = getattr(archive, "status", None)
    value = str(getattr(status, "value", status) or "")
    return value in IN_REVIEW_STATUSES


async def project_member_read_scope(
    session: AsyncSession, principal: Principal, archive: Any
) -> tuple[str | None, bool]:
    """**项目档案**中当前登录人的成员身份读数：`(member_role, member_confirmed)`。

    - `member_role`：`"OWNER"` / `"CONTRIBUTOR"` / `None`（非成员，或非项目档案）；
    - `member_confirmed`：**仅当** `member_role == "CONTRIBUTOR"` 且该成员
      `status == "ready"` 时为真 —— 其余恒 False。

    这是 Phase 100 §2（确认后锁编辑 / 删除）与 §3（协作人不得看其他成员材料）的
    **唯一**身份真源：材料权限只认「档案状态 + 材料归属 + 本读数」，
    **不再**读 `archive.responsible_user_id`（负责人不得据此删协作人材料）。

    维护档案没有成员行 → 恒 `(None, False)`；**手工建档**（Phase 92 §A 起恒 `PROJECT`）
    自 Phase 136 起也有 OWNER 行（负责人读到 `("OWNER", False)`）。
    """
    if not is_project_archive(archive):
        return None, False
    row = (
        await session.execute(
            select(ArchiveMember.role, ArchiveMember.status).where(
                ArchiveMember.archive_id == int(archive.id),
                ArchiveMember.user_id == int(principal.user_id),
            )
        )
    ).first()
    if row is None:
        return None, False
    role = str(row[0])
    return role, role == "CONTRIBUTOR" and str(row[1]) == "ready"


def normalize_status(raw: Any) -> str:
    """状态字符串归一：历史 `pending/rejected` → `draft`，`archived/ready/...` → `finalized`。"""
    value = str(raw or "")
    return _STATUS_ALIASES.get(value, value)


def entry_status(item: Any) -> str:
    """年度记录状态（读时归一，不改库）。"""
    return normalize_status(getattr(item, "status", ""))


def can_edit_entry(item: Any) -> bool:
    return entry_status(item) in _EDITABLE


# --------------------------------------------------------------------------- #
# Phase 78/81：归档态写入的**共享判据**（能力位与服务层闸门必须同源）
# --------------------------------------------------------------------------- #
# 与 `archive_service.REVIEW_KIND_AMEND_DRAFT` 同值：本模块**不反向依赖**
# `archive_service`（会成环），真源是模型层 `archive.review_kind` 的 CHECK 约束。
_REVIEW_KIND_AMEND_DRAFT = "ARCHIVE_AMEND_DRAFT"


def archive_is_archived(archive: Any) -> bool:
    """`archive.status` 是否「已归档」（兼容 Enum / 字符串；`None` → False）。"""
    if archive is None:
        return False
    return str(getattr(archive.status, "value", archive.status)) == str(ArchiveStatus.ARCHIVED)


def archive_is_closed(archive: Any) -> bool:
    """`archive.status` 是否**终态**（已归档 / 已作废）—— 兼容 Enum / 字符串 / 缺属性。

    Phase 103 §3：终态档案**不得自动补建 draft 材料**（`ensure` 只读返回），
    手动新增材料一律 `400`（须先走「修改」审核链）。

    刻意用 `getattr(archive, "status", None)` 而非 `archive.status`：
    测试桩 / 老数据行可能没有该属性，缺属性一律按「非终态」处理（不误伤）。
    """
    if archive is None:
        return False
    status = getattr(archive, "status", None)
    value = str(getattr(status, "value", status) or "")
    return value in (str(ArchiveStatus.ARCHIVED), str(ArchiveStatus.VOID))


def being_amended_by(principal: Principal, archive: Any) -> bool:
    """档案是否处于「修改中」（`review_kind=ARCHIVE_AMEND_DRAFT`）**且申请人就是本人**。"""
    if archive is None:
        return False
    return (
        str(getattr(archive, "review_kind", None) or "") == _REVIEW_KIND_AMEND_DRAFT
        and getattr(archive, "review_submitter_id", None) is not None
        and int(archive.review_submitter_id) == int(principal.user_id)
    )


def archived_edit_write_blocked(principal: Principal, archive: Any) -> bool:
    """Phase 81：归档态「**编辑类**写入」是否应被拒绝（能力位 / 服务层闸门共用）。

      归档 ∧ ¬超管 ∧ ¬「修改中」申请人  →  True

    - 超管沿用 Phase 52「自由修改、免审」口径；
    - 「修改中」申请人已在审核链里，其写入由 `amend-submit` → 学院审核 → 通过后
      `finalize_pending_entries_for_amend` 收编为新的 `submit` 版本 + PDF（Phase 78 §2.4）；
    - **内容保存**（`save_archive_entry`）不走本判据 —— 它是进「修改中」的**入口**。
    """
    if not archive_is_archived(archive):
        return False
    return not (principal.is_super or being_amended_by(principal, archive))


def ensure_archived_edit_write_allowed(
    principal: Principal, item: Any, archive: Any, *, action: str
) -> None:
    """Phase 81：归档态编辑类写入闸 —— 不过则 403（**文案按编辑权分流**，Phase 78 §8.2-1 教训）。

    `action` 传动词短语（回退版本 / 上传附件 / 删除附件 / 修改材料名），拼进提示里：
    本组织范围内的管理员指路「修改」流程，负责人 / 无关人只告知需联系管理员。
    """
    if not archived_edit_write_blocked(principal, archive):
        return
    if can_administer_maintenance(principal, archive, item):
        raise forbidden(
            f"档案已归档，{action}需提交学院审核：请先在材料列表点「修改」进入修改流程",
            ErrorCode.FORBIDDEN,
        )
    raise forbidden(
        f"档案已归档，本人不可直接{action}；如需变更请联系教研/学院管理员",
        ErrorCode.FORBIDDEN,
    )


def can_edit_maintenance_material(
    principal: Principal,
    item: Any,
    *,
    archive: Any | None = None,
    member_confirmed: bool = False,
) -> tuple[bool, str | None]:
    """材料的编辑权（Phase 73 §5.2：按**档案归档状态**判，替换 Phase 72 截止时间口径）。

    返回 `(可编辑, 只读原因码)`；原因码复用 Phase 71 的 `readonly_reason` 框架
    （取消仍用 `maintenance_cancelled`，新增 `maintenance_archived`）：

      1. `cancelled` → (False, 'maintenance_cancelled')
      1.5 **Phase 154**：档案**审核中**（`submitted` / `reviewing`）→
         (False, 'archive_reviewing') —— **所有人只读**（负责人 / 管理员 / 超管），
         审核动作是唯一出口；退回（`rejected`）后恢复编辑。
      2. **档案已归档**（`archive.status == 'archived'`）—— 归档后只有教研/学院/超管
         能改，改完**必须走审核**（Phase 78 §2.3 (B)：**直接改**，不再强制先 `request_amend`）：
         a. 超管 → (True, None)（与项目档案「超管自由修改」同口径）
         b. 「修改中」（`review_kind=ARCHIVE_AMEND_DRAFT`）且本人是申请人 → (True, None)
         c. **管理员（教研 `maintenance:configure` / 学院 `maintenance:override`，
            本组织范围）→ (True, None)** —— Phase 78 新增：首次保存即进「修改中」，
            提交走 `amend-submit` → 学院审核 → 通过才生效
         d. 其余（负责人本人 / 无关人）→ (False, 'maintenance_archived')
            —— 负责人归档后只读；如需变更由管理员代为修改
      3. **档案未归档**（`draft`，含已提交材料）—— 负责人本人可改（Phase 73：
         截止时间不再是编辑闸门，到期自动归档前一直是未归档态）：
         a. 本人 → (True, None)
         b. 非本人（含管理员）→ (False, None)（纯权限问题，由 `can_write_entry`
            的 403 负责，这里不产生只读原因；管理员未归档只读、但可删 §5.4）

    `archive` 为 None 时按未归档处理（调用方在档案上下文里应显式传入）。
    """
    if entry_status(item) == STATUS_CANCELLED:
        return False, "maintenance_cancelled"
    # Phase 154 §1.1：**档案审核中 → 一律只读**（负责人 / 管理员 / 超管都不例外）。
    # 依据：档案已送审，材料内容必须冻结，否则审核人看到的内容与通过后落库的内容不一致。
    # 动作唯一出口 = 审核弹窗（通过 / 退回）；退回后档案回到 `rejected`，编辑权自然恢复。
    if archive_in_review(archive):
        return False, READONLY_ARCHIVE_REVIEWING
    # Phase 100 §2：协作人**已确认**后，自己那部分材料不可再改（须先「取消确认」）。
    # 判据 = 档案是项目档案 + 材料归属当前人 + 成员已 ready（由 `_entry_reads` 一次查出下发）。
    if (
        member_confirmed
        and is_project_archive(archive)
        and int(getattr(item, "user_id", 0) or 0) == int(principal.user_id)
    ):
        return False, READONLY_MEMBER_CONFIRMED
    is_owner = int(item.user_id) == int(principal.user_id)
    # Phase 73：归档态以 archive.status 为准（建档 draft → auto_submit_due 置 archived）
    # Phase 81：`归档` / 「修改中申请人」两个判据抽成共享函数（与写闸同源）
    if archive_is_archived(archive):
        if principal.is_super:
            return True, None
        if being_amended_by(principal, archive):
            return True, None
        # Phase 78 §2.3（口径 (B)：直接修改、改完的版本走审核）：
        # 归档后**管理员（教研 / 学院 / 超管）直接可改**，不再要求先 `request_amend`。
        # 权限校验落到**保存**上（首次保存即置「修改中」，见 `save_archive_entry`），
        # 改完必须走 `POST /archives/{id}/amend-submit` 审核，通过才生效。
        if can_administer_maintenance(principal, archive, item):
            return True, None
        return False, "maintenance_archived"
    if is_owner:
        return True, None
    return False, None


MATERIAL_DELETE_DIRECT = "direct"
MATERIAL_DELETE_DRAFT_DIRECT = "draft_direct"
MATERIAL_DELETE_REVIEW = "review"
MATERIAL_DELETE_DENY = "deny"


def material_delete_mode(
    principal: Principal,
    archive: Any,
    item: Any = None,
    *,
    member_confirmed: bool = False,
    current_amend_round_id: int | None = None,
) -> str:
    """Phase 191：材料删除只给材料归属人或受控的归档修改审核。

    - 草稿 / 已退回：材料归属人可直删；协作人已确认后不可删；
    - 审核中：所有人不可删；
    - 已归档：管理范围内管理员只能登记待删（review），不能直删；
    - 超管、学院管理员不再享有无审核的直接删除。

    版本文件删除另走 version_delete_mode，二者不复用裁决。
    """
    if not supports_material_chain(archive):
        return MATERIAL_DELETE_DENY

    status = str(getattr(archive.status, "value", archive.status))
    is_owner = item is not None and int(getattr(item, "user_id", 0) or 0) == int(principal.user_id)

    # 负责人不能删除其他成员的材料。
    if (
        is_project_archive(archive)
        and item is not None
        and int(getattr(archive, "responsible_user_id", 0) or 0) == int(principal.user_id)
        and not is_owner
    ):
        return MATERIAL_DELETE_DENY

    # 协作人确认后必须先取消确认，才能回收自己材料的编辑/删除权。
    if member_confirmed and is_project_archive(archive) and is_owner:
        return MATERIAL_DELETE_DENY

    if status in (str(ArchiveStatus.DRAFT), str(ArchiveStatus.REJECTED)):
        return MATERIAL_DELETE_DRAFT_DIRECT if is_owner else MATERIAL_DELETE_DENY

    if status in (str(ArchiveStatus.SUBMITTED), "reviewing"):
        return MATERIAL_DELETE_DENY

    if status == str(ArchiveStatus.ARCHIVED):
        college_id = getattr(item, "college_id", None) or getattr(archive, "college_id", None)
        department_id = getattr(item, "department_id", None) or getattr(
            archive, "department_id", None
        )
        if not _org_scope_ok(principal, college_id=college_id, department_id=department_id):
            return MATERIAL_DELETE_DENY
        # Phase 195：本轮新增材料尚未形成归档产物，删除它不需要再走审核。
        item_round = getattr(item, "amend_round_id", None) if item is not None else None
        if current_amend_round_id is not None and item_round == current_amend_round_id:
            return MATERIAL_DELETE_DRAFT_DIRECT
        if principal.is_super:
            return MATERIAL_DELETE_REVIEW
        if principal.has_permission("maintenance:override"):
            return MATERIAL_DELETE_REVIEW
        if principal.has_permission("maintenance:configure"):
            return MATERIAL_DELETE_REVIEW
        if principal.data_scope == DataScope.COLLEGE:
            return MATERIAL_DELETE_REVIEW
    return MATERIAL_DELETE_DENY


def can_delete_maintenance_material(
    principal: Principal,
    item: Any,
    *,
    archive: Any | None = None,
    member_confirmed: bool = False,
    current_amend_round_id: int | None = None,
) -> bool:
    """材料删除**能力位**（Phase 97 §3.1：等值 `material_delete_mode != deny`）。

    取代 Phase 95 §3 的旧三档（超管直删 / 教研仅「修改中」/ 学院与教师拒绝）：
    学院档**新增**本院直删；教研档**不再**要求已在「修改中」（点「删除」即登记进 amend 草稿）。
    Phase 130 §A3：`current_amend_round_id` 透传（`None` = 不判「本轮新增」档，行为不变）。
    """
    return (
        material_delete_mode(
            principal,
            archive,
            item,
            member_confirmed=member_confirmed,
            current_amend_round_id=current_amend_round_id,
        )
        != MATERIAL_DELETE_DENY
    )


def can_delete_project_content_directly(principal: Principal, archive: Any) -> bool:
    """**学院档**：可否**直接删**档案内容（材料 / 版本 / 附件），**不需要审核**。

    Phase 97 §3.7 收口（推翻 Phase 90 §2.7 的跨院直通）：

    - 超管 → `True`（**唯一**允许跨院者）；
    - 学院 → **必须** `archive.college_id == principal.college_id`（`data_scope=COLLEGE`）；
    - 教研 / 教师 → `False`（教研走 §3.4 的审核删除，教师无删除权）。

    ⚠️ 已**删除** `maintenance:project:dispatch` 的跨院直通 —— 该权限码不再是放行证；
    其调用方（`form_service._assert_instance_visible` / `can_administer_project_revision`）
    随之统一到「同院」口径。
    """
    if archive is None:
        return False
    if principal.is_super:
        return True
    if principal.data_scope != DataScope.COLLEGE:
        return False
    return bool(
        principal.college_id is not None
        and int(principal.college_id) == int(getattr(archive, "college_id", 0) or 0)
    )


def version_delete_mode(principal: Principal, archive: Any) -> str:
    """文件版本删除：普通详情不再直删；已归档仅允许管理员登记修改审核。"""
    if not supports_material_chain(archive):
        return MATERIAL_DELETE_DENY
    status = str(getattr(archive.status, "value", archive.status))
    if status not in (str(ArchiveStatus.ARCHIVED),):
        return MATERIAL_DELETE_DENY

    college_id = getattr(archive, "college_id", None)
    department_id = getattr(archive, "department_id", None)
    if principal.is_super:
        return MATERIAL_DELETE_REVIEW
    if not _org_scope_ok(principal, college_id=college_id, department_id=department_id):
        return MATERIAL_DELETE_DENY
    if principal.has_permission("maintenance:configure") or principal.has_permission(
        "maintenance:override"
    ):
        return MATERIAL_DELETE_REVIEW
    if principal.data_scope == DataScope.COLLEGE:
        return MATERIAL_DELETE_REVIEW
    return MATERIAL_DELETE_DENY


def can_delete_project_version(
    principal: Principal,
    archive: Any,
    *,
    owner_user_id: int | None = None,
) -> bool:
    """项目档案「文件版本」的**删除权**（Phase 99 §5：独立口径，**不再**复用材料删除）。

    等值 `version_delete_mode(principal, archive) != deny` —— 超管直删、学院本院直删、
    教研（本院本室 + **档案已归档**）走审核；**教研草稿 / 教师 / 负责人 403**。
    `draft_direct`（材料删除新增档）**不适用**于文件版本。`owner_user_id` 仅为
    **签名兼容**保留（旧口径「负责人可删自己的版本」已取消），不参与判定。
    **前端不重算规则**，只读能力位 `can_delete_version` 与 `delete_mode`（均版本口径）。
    """
    return version_delete_mode(principal, archive) != MATERIAL_DELETE_DENY


def _delete_capability(
    principal: Principal,
    item: Any,
    archive: Any,
    *,
    member_confirmed: bool = False,
    current_amend_round_id: int | None = None,
) -> bool:
    """材料删除**能力位**（Phase 90 §2.7.3 建立；Phase 97 §3.1 收敛为**单一真源**）。

    与 `delete_maintenance_material` 的闸门**同向**：等值 `material_delete_mode != deny`。
    Phase 100 §2：`member_confirmed` 透传（协作人已确认 → 自己材料 deny）。
    Phase 130 §A3：`current_amend_round_id` 透传（**必须**与真删闸门同传 ——
    否则「本轮新增」材料会出现「按钮能点但后端走审核」的分叉）。
    """
    return (
        material_delete_mode(
            principal,
            archive,
            item,
            member_confirmed=member_confirmed,
            current_amend_round_id=current_amend_round_id,
        )
        != MATERIAL_DELETE_DENY
    )


def delete_mode_for_entry(
    principal: Principal,
    item: Any,
    archive: Any,
    *,
    member_confirmed: bool = False,
    current_amend_round_id: int | None = None,
) -> str:
    """行级 `delete_mode` 下发（Phase 97 §3.1）：前端只读，禁止自拼规则。

    Phase 100 §2：`member_confirmed` 透传（协作人已确认 → 自己材料 `deny`）。
    Phase 130 §A3：`current_amend_round_id` 透传（命中 → 下发 `draft_direct`）。
    """
    return material_delete_mode(
        principal,
        archive,
        item,
        member_confirmed=member_confirmed,
        current_amend_round_id=current_amend_round_id,
    )


async def _find_assignment_successor(
    session: AsyncSession, item: MaintenanceItem, archive: Archive
) -> MaintenanceItem | None:
    """Phase 98 §1：为「即将被删的配置挂接材料」寻找**接棒材料**（唯一真源）。

    判据六条（全部满足）：

    1. `archive_id` 与 `item.archive_id` 相同；
    2. `user_id` 相同；
    3. `form_id` 相同（两侧同为 `NULL` 也算相等）；
    4. `status != 'cancelled'`；
    5. `assignment_id IS NULL`；
    6. `id != item.id`。

    命中多条时取 `id` **最大**的一条（接棒只认一条，不做批量转移）。

    Phase 99 §10：查询带 `FOR UPDATE` 行锁 —— 并发删除时两个删除请求不会抢到同一个
    接棒候选，也就不会出现「双双成功 → 唯一键冲突」。
    """
    if item.archive_id is None:
        return None
    form_cond = (
        MaintenanceItem.form_id.is_(None)
        if item.form_id is None
        else MaintenanceItem.form_id == int(item.form_id)
    )
    return await session.scalar(
        select(MaintenanceItem)
        .where(
            MaintenanceItem.archive_id == int(item.archive_id),
            MaintenanceItem.user_id == int(item.user_id),
            form_cond,
            MaintenanceItem.status != STATUS_CANCELLED,
            MaintenanceItem.assignment_id.is_(None),
            MaintenanceItem.id != int(item.id),
        )
        .order_by(MaintenanceItem.id.desc())
        .limit(1)
        .with_for_update()
    )


async def _material_owner_name(session: AsyncSession, user_id: int | None) -> str | None:
    """审计附属信息：材料责任人姓名（`real_name` 优先，回落 `username`）。

    **取不到就 `None`** —— 查名字失败绝不能把删除主流程拖下水（审计 detail 允许缺姓名，
    但 `owner_user_id` 一定会写）。
    """
    if not user_id:
        return None
    try:
        labels = await user_repository.user_labels(session, [int(user_id)])
    except Exception:  # noqa: BLE001 - 附属信息，失败即降级
        return None
    pair = labels.get(int(user_id))
    if not pair:
        return None
    return pair[1] or pair[0]


async def _cancel_assignment_for_deleted_material(
    session: AsyncSession,
    *,
    principal: Principal,
    item: MaintenanceItem,
    archive: Archive,
    assignment_id: int,
    meta: dict[str, Any] | None = None,
) -> None:
    """Phase 204 §B：无接棒材料时**取消维护配置**（留档不删），随后材料照常删除。

    配置行 `FOR UPDATE` 锁住 —— 与接棒分支的加锁顺序一致（配置行最后），
    并发删除同一配置的两份材料时不会双双写出「已取消」。
    已取消的配置幂等跳过写入（仍留一条审计，说清「这次删除落在哪份材料上」）。
    """
    assignment = await session.get(MaintenanceAssignment, int(assignment_id), with_for_update=True)
    owner_user_id = int(getattr(item, "user_id", 0) or 0) or None
    form_id: Any = getattr(item, "form_id", None)
    if assignment is None:
        # 悬挂引用（配置行已被物理删除）：只告警 + 留审计，不阻断删材料
        logger.warning(
            "maintenance_assignment_missing_on_material_delete",
            extra={"assignment_id": int(assignment_id), "material_id": int(item.id)},
        )
    else:
        owner_user_id = int(getattr(assignment, "user_id", 0) or 0) or owner_user_id
        form_id = getattr(assignment, "form_id", None)
        if str(getattr(assignment, "status", "")) == STATUS_CANCELLED:
            logger.info(
                "maintenance_assignment_already_cancelled",
                extra={"assignment_id": int(assignment_id), "material_id": int(item.id)},
            )
        else:
            # cross-entity: 删材料 → 作废维护配置（须显式确认，见 DR-015）
            assignment.status = STATUS_CANCELLED
            await session.flush()

    owner_name = await _material_owner_name(session, owner_user_id)
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_type=_TARGET_ENTRY,
        target_id=int(item.id),
        target_name=f"{archive.name} {getattr(item, 'title', None) or ''}".strip(),
        detail={
            "action": "assignment_cancelled_material_deleted",
            "assignment_id": int(assignment_id),
            "material_id": int(item.id),
            "archive_id": int(archive.id),
            "owner_user_id": owner_user_id,
            "owner_name": owner_name,
            "form_id": int(form_id) if form_id else None,
            "reason": "material_deleted_without_successor",
        },
        meta=meta,
    )
    logger.info(
        "maintenance_assignment_cancelled_material_deleted",
        extra={
            "assignment_id": int(assignment_id),
            "material_id": int(item.id),
            "archive_id": int(archive.id),
            "owner_user_id": owner_user_id,
            "form_id": int(form_id) if form_id else None,
        },
    )


async def _transfer_assignment_to_successor(
    session: AsyncSession,
    *,
    principal: Principal,
    item: MaintenanceItem,
    archive: Archive,
    meta: dict[str, Any] | None = None,
) -> int | None:
    """Phase 98 §1：真删材料前把维护配置「接棒」给同档案 / 同人 / 同表的未挂接材料。

    - 材料本就没挂配置（`assignment_id IS NULL`）→ 返回 `None`（无需接棒）；
    - 找到接棒材料 → 转移 `assignment_id` + 同步配置的 `year` / `term` / `deadline` + 写审计；
    - 找不到接棒材料 → **取消该配置**（`status='cancelled'`）+ 写审计
      `assignment_cancelled_material_deleted`，返回 `None`（材料照常删除）。

    Phase 204 §B（2026-10-23 用户裁决）：**不再以「唯一承载」为由阻断删除**。
    原实现（2026-10-13 DR-001）在无接棒时抛 400，现场后果是「人已离职 / 唯一一份材料
    删不掉、档案清不了」—— 判据把「配置要有承载者」优先于「档案能收口」，是反的。
    现口径：材料删除是用户的直接动作，配置失去承载者时**随材料一起取消**（留档不删），
    审计里说清「因为哪份材料被删、这条配置被取消」。DR-001 已被
    `docs/decisions/DR-015-material-delete-cancels-orphan-assignment.md` 取代。

    Phase 99 §10：**顺序是契约**。`maintenance_item.assignment_id` 上有唯一索引
    `uq_maintenance_item_assignment`，本函数是「把 A 的配置号搬到 B」。若先把
    `successor.assignment_id` 赋值、再 flush，此刻原材料仍占着同一配置号，flush 必然
    撞唯一约束（生产现象：删 item 271 → 409「数据已存在（唯一约束冲突）」）。
    正确顺序为三段：

    1. 锁定接棒候选（`_find_assignment_successor` 查询自带 `FOR UPDATE`）；
    2. 锁定原材料行（`session.get(..., with_for_update=True)`）；
    3. 锁定配置行（同样 `FOR UPDATE`）—— 同一配置的并发接棒在此串行，杜绝双双成功；
    4. **先把原材料 `assignment_id` 置 `None` 并 flush（释放唯一键）**；
    5. 再让接棒材料占用同一配置号 + 同步 `year` / `term` / `deadline`，二次 flush。

    返回接棒材料 id（未接棒返回 `None`）。
    """
    if item.assignment_id is None:
        return None
    # ★先捕获到局部变量：第 4 步之后 `item.assignment_id` 已为 None，
    #   落库 / 审计 / 日志一律用这个局部值，不再回读属性。
    assignment_id = int(item.assignment_id)
    # 1) 锁定接棒候选（该查询自带 FOR UPDATE）
    successor = await _find_assignment_successor(session, item, archive)
    if successor is None:
        # Phase 204 §B：无接棒 → 取消配置并继续删除（不再 400 阻断）。
        await _cancel_assignment_for_deleted_material(
            session,
            principal=principal,
            item=item,
            archive=archive,
            assignment_id=assignment_id,
            meta=meta,
        )
        return None
    # 2) 锁定原材料行（同一会话里 `get` 返回的就是 `item` 本体）
    locked_item = await session.get(MaintenanceItem, int(item.id), with_for_update=True)
    source = item if locked_item is None else locked_item
    # 3) 锁定配置行：同一配置号的并发接棒在此排队，不会双双成功
    assignment = await session.get(MaintenanceAssignment, assignment_id, with_for_update=True)
    # 4) ★先释放唯一键：原材料置 NULL + flush（此刻该配置号无人占用）
    source.assignment_id = None
    await session.flush()
    # 5) 唯一键已释放，接棒材料占用 + 同步配置属性，再 flush
    # cross-entity: 删材料 → 维护配置接棒给另一份材料（改「谁对这个配置负责」）（须显式确认，见 DR-001）
    successor.assignment_id = assignment_id
    if assignment is not None:
        successor.year = int(assignment.year)
        successor.term = int(assignment.term)
        successor.deadline = assignment.deadline
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_type=_TARGET_ENTRY,
        target_id=int(successor.id),
        target_name=f"{archive.name} {successor.title or ''}".strip(),
        detail={
            "action": "assignment_successor_transfer",
            "archive_id": int(archive.id),
            "assignment_id": assignment_id,
            "from_item_id": int(item.id),
            "to_item_id": int(successor.id),
        },
        meta=meta,
    )
    logger.info(
        "maintenance_assignment_successor_transferred",
        extra={
            "assignment_id": assignment_id,
            "from_item_id": int(item.id),
            "to_item_id": int(successor.id),
        },
    )
    return int(successor.id)


# --------------------------------------------------------------------------- #
# Phase 72「材料化」：命名与编号（§6.6）
# --------------------------------------------------------------------------- #
_ENTRY_NO_TIME_FORMAT = "%Y%m%d-%H%M"
_FALLBACK_EMPLOYEE_NO = "NOEMP"


def _entry_moment(at: dt.datetime | None = None) -> dt.datetime:
    """编号用时间戳：统一换算到业务时区（Asia/Shanghai）本地时间。

    纯函数默认直接用 Asia/Shanghai；服务层可先取 `system_config_service.business_now()`
    再传入 `at`（尊重 system.business_timezone 配置）。
    """
    from zoneinfo import ZoneInfo

    moment = at or dt.datetime.now(tz=dt.UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.UTC)
    return moment.astimezone(ZoneInfo("Asia/Shanghai"))


def build_entry_no(employee_no: str, *, at: dt.datetime | None = None) -> str:
    """材料编号 `{工号}-{yyyyMMdd-HHmm}`，如 `12314-20261006-1844`（Phase 72 §6.6）。"""
    no = str(employee_no or "").strip() or _FALLBACK_EMPLOYEE_NO
    return f"{no}-{_entry_moment(at).strftime(_ENTRY_NO_TIME_FORMAT)}"


def build_entry_title(
    form_name: str | None,
    employee_no: str,
    *,
    at: dt.datetime | None = None,
    attachment_only: bool = False,
) -> str:
    """Readable material name; the separate entry number carries identity."""
    return "附件材料" if attachment_only or not str(form_name or "").strip() else str(form_name).strip()


async def ensure_entry_submission_identity(
    session: AsyncSession,
    item: MaintenanceItem,
    *,
    at: dt.datetime | None = None,
    title: str | None = None,
) -> tuple[str, str]:
    """提交身份：返回 `(entry_no, title)`，缺啥补啥（Phase 72 §6.2 / §6.6）。

    - `entry_no` 为空 → `{工号}-{yyyyMMdd-HHmm}`（生成后**不回改**）；
    - `title`：入参 > 已存材料名 > 自动生成（`{表名}-{工号}-{时间}`；仅附件材料用「维护材料」）。
    """
    owner = await session.get(User, int(item.user_id))
    employee_no = str(getattr(owner, "employee_no", "") or "") if owner is not None else ""
    moment = at or dt.datetime.now(tz=dt.UTC)
    entry_no = str(item.entry_no or "").strip() or build_entry_no(employee_no, at=moment)
    form_name: str | None = None
    if item.form_id is not None:
        form = await session.get(ArchiveForm, int(item.form_id))
        form_name = str(form.name) if form is not None else None
    final_title = (
        str(title or "").strip()
        or str(item.title or "").strip()
        or build_entry_title(form_name, employee_no, at=moment)
    )
    return entry_no, final_title


async def ensure_entry_no(session: AsyncSession, item: MaintenanceItem) -> str:
    """Phase 91 §2.3.1：材料编号提前到「首次落内容」生成；已有编号**原样返回、不覆盖**（幂等）。

    取不到归属人时 `employee_no=""` → `NOEMP-…` 兜底（与 `build_entry_no` 同口径）。
    """
    existing = str(getattr(item, "entry_no", None) or "").strip()
    if existing:
        return existing
    owner = await session.get(User, int(item.user_id))
    employee_no = str(getattr(owner, "employee_no", "") or "") if owner is not None else ""
    entry_no = build_entry_no(employee_no)
    item.entry_no = entry_no
    await session.flush()
    return entry_no


async def archive_has_entries(session: AsyncSession, archive_id: int) -> bool:
    """该档案下是否存在年度记录（Phase 71：编辑闸门的档案级判据）。

    线上 `series_key` / `maintenance_item_id` 都可能为 NULL（alembic 未跑 /
    Phase 24 旧链路），「有没有年度记录」才是稳定事实：有 → Phase 64 真维护
    档案（`archived` 是登记态）；没有 → 手工上传档案（保持归档锁）。
    """
    found = (
        await session.execute(
            select(MaintenanceItem.id)
            .where(MaintenanceItem.archive_id == int(archive_id))
            .limit(1)
        )
    ).scalar()
    return found is not None


def _org_scope_ok(principal: Principal, *, college_id: Any, department_id: Any) -> bool:
    if principal.is_super:
        return True
    if principal.college_id is None or int(principal.college_id) != int(college_id):
        return False
    if principal.department_id is None:  # 学院级：本院全部
        return True
    return int(principal.department_id) == int(department_id)


def can_administer_maintenance(principal: Principal, archive: Any, entry: Any = None) -> bool:
    """**管理维度**策略函数（Phase 65 §5）：超管 → True；`maintenance:override` → 本学院；
    `maintenance:configure` → 本教研室；其余 → False。

    业务代码一律调本函数，不要再散落 `has_permission("maintenance:override")` 判断。
    `entry` 仅为签名与本人维度对齐，管理维度只认**档案**的组织范围（层级只降不升）。
    """
    # Phase 88：项目档案的材料链路共用管理维度（超管 / 院级 override / 室级 configure）
    if not supports_material_chain(archive):
        return False
    if principal.is_super:
        return True
    if not principal.has_permission(
        "maintenance:override", "maintenance:configure", require_all=False
    ):
        return False
    # 组织归属优先取**年度记录**上的值（与 Phase 64 前的判定口径一致），
    # 缺省再落回档案本身（ensure 等档案级调用没有 entry）。
    college_id = getattr(archive, "college_id", None)
    department_id = getattr(archive, "department_id", None)
    if entry is not None:
        college_id = getattr(entry, "college_id", None) or college_id
        department_id = getattr(entry, "department_id", None) or department_id
    if college_id is None:  # 无组织归属的档案：非超管管理员一律拒绝（落不到任何范围）
        return False
    return _org_scope_ok(principal, college_id=college_id, department_id=department_id)


def can_manage_own_archive_content(
    principal: Principal, archive: Any, entry: Any = None
) -> bool:
    """**本人维度**策略函数（Phase 65 §5）：超管 → True；无编辑码 → False；
    年度记录负责人 / 档案负责人 / 档案上传人 = 当前人 → True；否则 False。

    资源范围由**所有权**判定——既已确认「这个档案 / 年度是我的」，就不再叠加组织范围
    （组织范围是管理维度的约束，见 `can_administer_maintenance`）。
    """
    # Phase 88：项目档案同样按「所有权」判 —— 材料归属人 / 档案负责人 / 档案上传人
    if not supports_material_chain(archive):
        return False
    if not principal.has_permission(
        "maintenance:self:edit", "maintenance:override", "maintenance:configure",
        require_all=False,
    ):
        return False
    uid = int(principal.user_id)
    if entry is not None and int(getattr(entry, "user_id", 0) or 0) == uid:
        return True
    for attr in ("responsible_user_id", "uploader_id"):
        value = getattr(archive, attr, None)
        if value is not None and int(value) == uid:
            return True
    return False


def can_write_entry(principal: Principal, item: Any, archive: Any) -> bool:
    """可写 = 已归档档案的管理员 | 本人负责/上传的材料 | 超管。

    Phase 195：归档后材料修改恢复给本组织管理员（教研 `maintenance:configure` /
    学院 `maintenance:override` / 超管）；未归档档案仍坚持 Phase 191 的
    “管理员不代负责人填写”，只允许本人负责/上传。
    """
    if not supports_material_chain(archive):
        return False
    if str(getattr(archive, "lifecycle_status", "active")) == "closed":
        return False
    if archive_is_archived(archive) and can_administer_maintenance(principal, archive, item):
        return True
    return can_manage_own_archive_content(principal, archive, item)


def can_read_entry(principal: Principal, item: Any, archive: Any) -> bool:
    # Phase 88：项目档案纳入（项目**成员**的并集判定由调用方用
    # `is_archive_member()` 补上 —— 本函数保持同步、不打库）
    if not supports_material_chain(archive):
        return False
    if principal.is_super:
        return True
    if int(item.user_id) == int(principal.user_id):
        return True
    # 档案上传人（§3.1.1 ensure 权限口径）——他能补建年度记录，也必须能读回来
    uploader_id = getattr(archive, "uploader_id", None)
    if uploader_id is not None and int(uploader_id) == int(principal.user_id):
        return True
    if can_write_entry(principal, item, archive):
        return True
    if principal.has_permission(
        "maintenance:view_department",
        "maintenance:override",
        "maintenance:configure",
        "maintenance:batch:view",
        # Phase 346（2026-12-09）：档案检查员必须能读「他要打分的那份材料」。
        # 之前这里只认维护链的管理位，导致检查页能看到档案行、点「查看内容」却 403
        # 「超出数据范围，无法查看该档案年度记录」——用户实景截图里的
        # 「该档案下还没有材料 + 无权限访问该资源」就是这条。
        # 只加读，不加写；范围仍由下面的 `_org_scope_ok` 收口（本院 / 本室）。
        "archive:check",
        require_all=False,
    ):
        return _org_scope_ok(
            principal, college_id=item.college_id, department_id=item.department_id
        )
    return False


def can_reopen_entry(principal: Principal, item: Any, archive: Any) -> bool:
    """重新开放只有管理员能做（负责人不能自行解锁）。"""
    return can_administer_maintenance(principal, archive, item)


def parse_series_form_id(series_key: Any) -> int | None:
    """从 `series_key` 解析 `:form=N`（N>0 才有在线表；0 表示「仅附件」档案）。"""
    text = str(series_key or "")
    marker = ":form="
    index = text.rfind(marker)
    if index < 0:
        return None
    digits = ""
    for char in text[index + len(marker) :]:
        if not char.isdigit():
            break
        digits += char
    if not digits:
        return None
    value = int(digits)
    return value if value > 0 else None


def can_ensure_entry(principal: Principal, archive: Any) -> bool:
    """`ensure`（打开详情时自动补建年度记录）的权限口径（§3.1.1 + Phase 65 §6）。

    Phase 65 起 = **本人维度**（档案负责人 / 上传人，需 `maintenance:self:edit`）
    ∪ **管理维度**（`maintenance:configure` / `maintenance:override`，本范围）∪ 超管；
    **以上皆非 → 不报错**（调用方只读返回已有年度记录，不创建）。
    """
    if not is_maintenance_archive(archive):
        return False
    return can_manage_own_archive_content(principal, archive) or can_administer_maintenance(
        principal, archive
    )


async def max_item_deadline(session: AsyncSession, archive_id: int) -> dt.date | None:
    """该档案下全部材料的**最晚**截止日期（无材料 / 全空 → `None`）。

    Phase 74 §3.1：既是 `ArchiveDetail.deadline` 的唯一口径，也是
    `can_add_entry`「未过截止」闸门的输入 —— **两处同源**，避免两套判定漂移。

    刻意**不过滤 `cancelled` 材料**（与 `list_archive_entries` 返回全集一致）。
    """
    value = await session.scalar(
        select(func.max(MaintenanceItem.deadline)).where(
            MaintenanceItem.archive_id == int(archive_id)
        )
    )
    return value if isinstance(value, dt.date) else None


async def can_add_entry(
    session: AsyncSession, principal: Principal, archive: Any
) -> bool:
    """新增材料：未归档只给负责人/项目成员；已归档恢复给本组织管理员。"""
    status = str(getattr(archive.status, "value", archive.status))
    if str(getattr(archive, "lifecycle_status", "active")) != "active":
        return False
    kind = str(getattr(archive, "review_kind", None) or "")

    # Phase 195：已归档档案允许管理员新增材料，新增即进入本轮「修改中」并随修改一起审核。
    if status == str(ArchiveStatus.ARCHIVED):
        if kind not in ("", _REVIEW_KIND_AMEND_DRAFT):
            return False
        return can_administer_maintenance(principal, archive)

    # 未归档仍维持 Phase 191：管理员不代替负责人新增材料。
    if status not in (str(ArchiveStatus.DRAFT), str(ArchiveStatus.REJECTED)):
        return False
    if kind:
        return False
    if is_project_archive(archive):
        return await is_archive_member(session, principal, archive)
    if not is_maintenance_archive(archive):
        return False
    if not can_manage_own_archive_content(principal, archive):
        return False
    deadline = await max_item_deadline(session, int(archive.id))
    return deadline is None or deadline >= dt.date.today()


def can_submit_maintenance(principal: Principal, archive: Any) -> bool:
    """**整档「提交」权限**（Phase 75 §2.2）—— 与「新增材料」同源，但**不设截止闸门**：

    - 管理员（本范围 `maintenance:configure|override` / 超管）→ `True`；
    - 负责人本人 且 维护档案 且 `lifecycle_status == active` → `True`；
    - **已归档 / 已作废 → `False`**（已归档走幂等返回分支，不落到本判定）；
    - **刻意不看 `deadline`**：过截止仍允许提交（整档提交是截止后的兜底，不是新增材料）。

    ⚠️ 唯一真源：路由依赖只验「有任一编辑权限」，终判由本函数
    （+ `submit_maintenance_archive`）做 —— 与 Phase 74 的 `can_add_entry` 同一套路。

    **Phase 101 §B（收紧）**：只允许「草稿 / 已退回」且**不在审核链上**的维护档案整档提交 ——
    `review_kind` 非空（归档后修改中）或 `status` 为 `submitted` 时提交会**绕过 amend 审核**
    直达归档（archive 277 事故根因），故一律 `False`。
    """
    if not is_maintenance_archive(archive):
        return False
    status = str(getattr(archive, "status", ""))
    # 终态：已归档 / 已作废 → False（已归档的幂等分支由 submit_maintenance_archive 单独处置）
    if status in (str(ArchiveStatus.ARCHIVED), str(ArchiveStatus.VOID)):
        return False
    # Phase 101 §B：修改中 / 审核中 → 一律不允许整档提交
    if getattr(archive, "review_kind", None):
        return False
    if status in (str(ArchiveStatus.SUBMITTED), "reviewing"):
        return False
    # Phase 101 §B：只有「草稿 / 已退回」才可整档提交
    if status not in (str(ArchiveStatus.DRAFT), str(ArchiveStatus.REJECTED)):
        return False
    if str(getattr(archive, "lifecycle_status", "active")) != "active":
        return False
    return can_manage_own_archive_content(principal, archive)


# --------------------------------------------------------------------------- #
# 加载 / 审计
# --------------------------------------------------------------------------- #
async def _load_archive(session: AsyncSession, archive_id: int) -> Archive:
    archive = await session.get(Archive, int(archive_id))
    if archive is None or archive.deleted_at is not None:
        raise not_found("档案不存在", ErrorCode.ARCHIVE_NOT_FOUND)
    return archive


async def _load_entry(session: AsyncSession, entry_id: int) -> tuple[MaintenanceItem, Archive]:
    item = await session.get(MaintenanceItem, int(entry_id))
    if item is None:
        raise not_found("年度记录不存在", ErrorCode.NOT_FOUND)
    if item.archive_id is None:
        raise not_found("年度记录未关联档案", ErrorCode.NOT_FOUND)
    archive = await _load_archive(session, int(item.archive_id))
    return item, archive


async def _audit(
    session: AsyncSession,
    principal: Principal,
    operation: OperationType,
    *,
    target_type: str,
    target_id: int | None,
    target_name: str | None,
    detail: dict[str, Any],
    meta: dict[str, Any] | None = None,
) -> None:
    info = meta or {}
    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module=_MODULE,
        operation_type=operation,
        target_type=target_type,
        target_id=target_id,
        target_name=target_name,
        result=ResultType.SUCCESS,
        detail=detail,
        request_ip=info.get("request_ip"),
        user_agent=info.get("user_agent"),
    )


async def _emit(session: AsyncSession, archive_id: int, action: str) -> None:
    from app.services import archive_service

    try:
        await archive_service.emit_archive_changed(
            session, archive_id=int(archive_id), action=action
        )
    except Exception:  # noqa: BLE001 - 实时信号失败不影响业务
        pass


# --------------------------------------------------------------------------- #
# series / 年度记录
# --------------------------------------------------------------------------- #
async def _generate_maintenance_archive_no(
    session: AsyncSession,
    *,
    college_id: int,
    department_id: int,
    owner_user_id: int,
    category_id: int,
    form_id: int | None,
    year: int,
    term: int,
    allow_suffix: bool = False,
) -> str:
    """Phase 101 §B：维护档案编号生成（`M-...`）—— 统一走 `archive_code_service` 唯一入口。

    - 有表：`generate_archive_no` 内部按 `category_id` 所属主题现算表格编号；
    - 仅附件（`form_id=None`）：传 `theme_code=theme_code_for_category(category_id)`；
    - `allow_suffix=False`（默认，首次建档）：同人 / 同学年 / 同表撞号直接 400
      （**不**偷偷加 `.I`）；
    - `allow_suffix=True`：只给 Phase 162 的「提交后新周期」用 —— 那时同人同学年同表
      确实会有第二份，必须显式允许 `.I / .II`，否则新周期建不出来。
    """
    from app.services import archive_code_service

    theme_code = (
        None
        if form_id is not None
        else await archive_code_service.theme_code_for_category(session, int(category_id))
    )
    return await archive_code_service.generate_archive_no(
        session,
        kind=archive_code_service.KIND_MAINTENANCE,
        college_id=int(college_id),
        department_id=int(department_id),
        year=int(year),
        term=int(term),
        user_id=int(owner_user_id),
        form_id=form_id,
        category_id=int(category_id),
        theme_code=theme_code,
        allow_suffix=allow_suffix,
    )


MAX_SERIES_SUFFIX_LEN = 40


def _check_series_suffix(series_suffix: str) -> str:
    """校验 `series_key` 的周期后缀（Phase 162）——只接受内部生成的 `cycle=<数字>`。

    `series_key` 有唯一索引，格式一旦被外部输入拼坏，会直接变成「永远建不出档案」
    或「误命中别人的周期档案」；所以这里只放行本服务自己会写的那一种形态：

    - 必须以 `cycle=` 开头，后面**全是数字**（item id）；
    - 长度 ≤ 40，且不允许再出现冒号（冒号是键的分段符）。

    校验通过后返回原串，方便调用处写成 `f"{key}:{_check_series_suffix(x)}"`。
    """
    text = str(series_suffix or "").strip()
    digits = text[len("cycle=") :] if text.startswith("cycle=") else ""
    if not digits.isdigit() or len(text) > MAX_SERIES_SUFFIX_LEN or ":" in text:
        raise bad_request(
            "周期档案后缀不合法（期望 `cycle=<数字>`）",
            ErrorCode.INVALID_PARAMETER,
        )
    return text


async def get_or_create_archive_series(
    session: AsyncSession,
    *,
    principal: Principal,
    college_id: int,
    department_id: int,
    owner_user_id: int,
    category_id: int,
    form_id: int | None,
    year: int,
    name: str,
    term: int = 0,
    form_version_id: int | None = None,
    meta: dict[str, Any] | None = None,
    series_suffix: str | None = None,
    allow_suffix: bool = False,
) -> Archive:
    """按 `series_key` 取（或建）逻辑档案（Phase 72：**键带 year —— 不同年 = 不同档案**）。

    同一年的重复派发仍命中同一条 archive（幂等保留）；
    2026 / 2027 各自建新档案（不再跨年复用）。

    Phase 101 §B：建档编号统一走 `archive_code_service.generate_archive_no`（`M-...`），
    `term` 只用于编号（`term=0` → 学年口径），**不参与** `series_key`（年度口径不变）。

    Phase 162：`series_suffix` 只用于「提交后的新周期」—— 追到 `series_key` 末尾
    （形如 `:cycle=<item_id>`），让同人 / 同学年 / 同表的**第二条**档案有独立键，
    同时**不改动**旧 archive 的任何字段（旧档案仍 `archived`、仍只读）。
    配合 `allow_suffix=True`，编号撞号时才允许 `.I / .II`。
    """
    key = build_series_key(
        college_id=college_id,
        department_id=department_id,
        owner_user_id=owner_user_id,
        category_id=category_id,
        form_id=form_id,
        year=int(year),
    )
    if series_suffix:
        key = f"{key}:{_check_series_suffix(series_suffix)}"
    found = (
        await session.execute(
            select(Archive).where(
                Archive.series_key == key, Archive.deleted_at.is_(None)
            )
        )
    ).scalar_one_or_none()
    if found is not None:
        return found

    # Phase 101 §B：新档案编号统一 `M-`（维护档案）—— 走 `archive_code_service` 唯一入口，
    # 不再用 `MAINT-{id}` 兜底赋值（旧 `MAINT-*` 存量保留兼容，不回填、不迁移）。
    archive_no = await _generate_maintenance_archive_no(
        session,
        college_id=int(college_id),
        department_id=int(department_id),
        owner_user_id=int(owner_user_id),
        category_id=int(category_id),
        form_id=form_id,
        year=int(year),
        term=int(term),
        allow_suffix=bool(allow_suffix),
    )
    archive = Archive(
        name=name,
        archive_no=archive_no,
        category_id=int(category_id),
        college_id=int(college_id),
        department_id=int(department_id),
        year=int(year),
        responsible_user_id=int(owner_user_id),
        uploader_id=int(principal.user_id),
        task_item_id=None,
        maintenance_item_id=None,
        archive_type=str(ArchiveType.MAINTENANCE),
        # Phase 73 §5.1：建档即「未归档」（draft），概览显示「进行中」；
        # 只有到期自动归档（auto_submit_due）会把它置回 archived。
        status="draft",
        series_key=key,
        lifecycle_status="active",
    )
    session.add(archive)
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.CREATE,
        target_type="archive",
        target_id=int(archive.id),
        target_name=archive.name,
        detail={
            "archive_type": "MAINTENANCE",
            "series_key": key,
            "year": int(year),
            "form_id": form_id,
            "form_version_id": form_version_id,
            "series_suffix": series_suffix,
            "allow_suffix": bool(allow_suffix),
        },
        meta=meta,
    )
    return archive


async def ensure_archive_entry(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    year: int,
    term: int,
    user_id: int,
    form_id: int | None,
    form_version_id: int | None = None,
    entry_id: int | None = None,
    assignment_id: int | None = None,
    deadline: dt.date | None = None,
    remark: str | None = None,
    status: str = STATUS_DRAFT,
    meta: dict[str, Any] | None = None,
    audit: bool = True,
) -> MaintenanceItem:
    """在 archive 下按 (year, term, form_id) 取/建年度记录（幂等）。"""
    stmt = select(MaintenanceItem).where(
        MaintenanceItem.archive_id == int(archive.id),
        MaintenanceItem.year == int(year),
        MaintenanceItem.term == int(term),
    )
    stmt = stmt.where(
        MaintenanceItem.form_id.is_(None)
        if form_id is None
        else MaintenanceItem.form_id == int(form_id)
    )
    existing = (await session.execute(stmt.order_by(MaintenanceItem.id.asc()))).scalars().first()
    if existing is not None:
        if existing.archive_id is None:  # pragma: no cover - 防御
            existing.archive_id = int(archive.id)
        return existing

    item = MaintenanceItem(
        assignment_id=assignment_id,
        form_id=form_id,
        form_version_id=form_version_id,
        entry_id=entry_id,
        user_id=int(user_id),
        college_id=int(archive.college_id),
        department_id=int(archive.department_id),
        year=int(year),
        term=int(term),
        status=status,
        deadline=deadline,
        remark=remark,
        archive_id=int(archive.id),
    )
    session.add(item)
    await session.flush()
    if audit:
        await _audit(
            session,
            principal,
            OperationType.CREATE,
            target_type=_TARGET_ENTRY,
            target_id=int(item.id),
            target_name=f"{archive.name} {year}",
            detail={
                "archive_id": int(archive.id),
                "year": int(year),
                "term": int(term),
                "form_id": form_id,
                "status": status,
            },
            meta=meta,
        )
    return item


async def create_material(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    user_id: int,
    form_id: int | None,
    form_version_id: int | None = None,
    form_instance_id: int | None = None,
    title: str | None = None,
    deadline: dt.date | None = None,
    year: int | None = None,
    term: int | None = None,
    meta: dict[str, Any] | None = None,
    audit: bool = True,
) -> MaintenanceItem:
    """**新建一份材料**（Phase 72 §6.3）—— 每次调用都新建，**不再按 (year, term, form) 取旧**。

    - 材料各自独立：`form_id` 非空 → 新开一份在线表格实例（`seq = max+1`），
      内容 / 附件 / 版本 / PDF 互不干扰；
    - `year` / `term` 退化为档案属性（默认取档案学年），**不参与**分组与幂等；
    - `title` 留空时使用表格名或附件材料，不要求名称唯一。
    """
    default_title = str(title or "").strip()
    if not default_title:
        form = await session.get(ArchiveForm, int(form_id)) if form_id is not None else None
        default_title = build_entry_title(form.name if form is not None else None, "")
    item = MaintenanceItem(
        form_id=form_id,
        form_version_id=form_version_id,
        # Phase 88 §2.1：**手动上传建档 / 存量补建**要把材料直接挂到既有实例上
        form_instance_id=form_instance_id,
        user_id=int(user_id),
        college_id=int(archive.college_id),
        department_id=int(archive.department_id),
        year=int(year) if year is not None else int(archive.year),
        term=int(term or 0),
        status=STATUS_DRAFT,
        deadline=deadline,
        title=default_title,
        archive_id=int(archive.id),
    )
    session.add(item)
    await session.flush()
    if audit:
        await _audit(
            session,
            principal,
            OperationType.CREATE,
            target_type=_TARGET_ENTRY,
            target_id=int(item.id),
            target_name=f"{archive.name} 材料",
            detail={
                "archive_id": int(archive.id),
                "form_id": form_id,
                "title": item.title,
                "status": STATUS_DRAFT,
                "kind": "material",
            },
            meta=meta,
        )
    # 新材料 = 新实例（不复用既有实例；`open_manual_instance` 内部 seq = max+1）
    if form_id is not None and item.form_instance_id is None:
        from app.services import form_service

        instance = await form_service.open_manual_instance(
            session,
            archive_id=int(archive.id),
            form_id=int(form_id),
            year=int(item.year),
            term=int(item.term),
            college_id=item.college_id,
            department_id=item.department_id,
            created_by=int(principal.user_id),
            member_user_id=int(item.user_id),
        )
        item.form_instance_id = int(instance.id)
        item.form_version_id = int(instance.version_id) if instance.version_id else form_version_id
        await session.flush()
    return item


async def _category_requires_evidence(
    session: AsyncSession, archive: Archive
) -> bool:
    """该档案是否属表29（教案书写制度及教案）—— 2026-12-23 用户口径。"""
    category_id = getattr(archive, "category_id", None)
    if not category_id:
        return False
    from app.models.category import ArchiveCategory

    code = await session.scalar(
        select(ArchiveCategory.code).where(ArchiveCategory.id == int(category_id))
    )
    return str(code or "").strip().upper() == EVIDENCE_CATEGORY_CODE


async def ensure_evidence_material(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    user_id: int | None = None,
    year: int | None = None,
    term: int | None = None,
    meta: dict[str, Any] | None = None,
) -> MaintenanceItem | None:
    """**幂等**补一条表29「佐证材料」行（压缩包专用，2026-12-23 用户口径）。

    - 只对表29（`EVIDENCE_CATEGORY_CODE`）生效；其它栏目直接返回 None；
    - 已有未作废的同名材料行 → 直接返回那一条，**不重复建**；
    - 新建行：`form_id=None` / `form_instance_id=None` / `form_version_id=None`，
      归属人 = 传入的 `user_id`（缺省回落首条材料归属人），与正文行同一年度 / 同归属人；
    - 调用点：建档（`archive_service.create_archive`）、上传建材料
      （`upload_archive_entry_with_file`）、年度任务铺材料链（`annual_task_service`）
      以及存量回填脚本（`scripts/backfill_t29_evidence_rows.py`）。
    """
    if not await _category_requires_evidence(session, archive):
        return None
    archive_id = int(archive.id)
    archive = await session.get(Archive, archive_id) or archive
    existing = (
        await session.scalars(
            select(MaintenanceItem).where(
                MaintenanceItem.archive_id == archive_id,
                MaintenanceItem.form_id.is_(None),
                MaintenanceItem.status != STATUS_CANCELLED,
                MaintenanceItem.title == EVIDENCE_TITLE,
            )
        )
    ).first()
    if existing is not None:
        return existing
    if user_id is None:
        user_id = await session.scalar(
            select(MaintenanceItem.user_id)
            .where(MaintenanceItem.archive_id == archive_id)
            .order_by(MaintenanceItem.id.asc())
            .limit(1)
        )
    if not user_id:
        return None
    entry_year = int(year) if year is not None else int(archive.year)
    entry_term = int(term or 0)
    deadline = await _entry_deadline_default(
        session, archive, year=entry_year, term=entry_term
    )
    return await create_material(
        session,
        principal=principal,
        archive=archive,
        user_id=int(user_id),
        form_id=None,
        title=EVIDENCE_TITLE,
        deadline=deadline,
        year=entry_year,
        term=entry_term,
        meta={**(meta or {}), "source": "evidence_row_auto"},
    )


async def _entry_deadline_default(
    session: AsyncSession, archive: Archive, *, year: int, term: int
) -> dt.date | None:
    """材料截止日期兜底 —— **宽松取值**（Phase 77 §2.1 / Phase 110 收敛）。

    按 `(year, term)` 取该**学年结束日**（口径与派发记录**同源、同一处实现**：
    `maintenance_chain_service.resolve_deadline(..., strict=False)`）；
    学年未配置 / 缺对应结束日期 → `None`（**绝不 400**）。

    **严格 / 宽松由调用方决定**（同一个 `strict` 开关）：
    - `add_archive_entry`（用户主动「+ 新增材料」）→ 取到 `None` 后由**本函数调用方**报 400
      （引导去配置学年）；此处保持宽松返回值，便于调用方决定文案；
    - `ensure_archive_entry_for_archive` 补建（打开详情时自动补建）→ 允许 `None` + warning
      （否则老档案连详情都打不开）。
    """
    from app.services import maintenance_chain_service

    return await maintenance_chain_service.resolve_deadline(session, int(year), int(term))


async def add_archive_entry(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    year: int | None = None,
    term: int | None = None,
    form_id: int | None = None,
    user_id: int | None = None,
    deadline: dt.date | None = None,
    title: str | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """新增一份**材料**（Phase 72 §6.3）—— 不创建新 archive、**不取旧记录**。

    `year` / `term` 留空取档案学年（前端已不再要求填年份）。

    Phase 74 §3.2：权限放开到**负责人本人**（未归档 + 未过截止），与能力位
    `can_add_entry` 走**同一个函数** `can_add_entry()`，不再各写一套。
    """
    archive = await _load_archive(session, archive_id)
    if not supports_material_chain(archive):
        raise bad_request("只有维护档案或项目档案支持新增材料", ErrorCode.INVALID_PARAMETER)
    # Phase 154 §1.2：审核中不得新增材料（材料清单已随提交冻结，新增会改变审核对象）。
    if archive_in_review(archive):
        raise forbidden(
            "档案正在审核中，当前不可修改；请等待审核结果，退回后再修改",
            ErrorCode.FORBIDDEN,
        )
    if not await can_add_entry(session, principal, archive):
        raise forbidden("无权限为该档案新增材料", ErrorCode.PERMISSION_DENIED)

    target_year = int(year) if year is not None else int(archive.year)
    target_term = int(term or 0)

    # Phase 92 §7：表绑型「+ 新增材料」入口 —— 解析顺序见 `_resolve_archive_form_id`
    # （维护档案 series_key → 项目档案 TaskBatch.form_ids[0] → 档案既有实例）。
    # 无配置表 → **400**「未配置表格」（明确文案，不静默落空材料）；仅附件档案的
    # 「上传文件」走 `POST /archives/{id}/entries/upload`（`upload_archive_entry_with_file`），
    # 不再经本入口建 `form_id IS NULL` 材料。
    resolved_form_id = (
        int(form_id)
        if form_id is not None
        else await _resolve_archive_form_id(session, archive)
    )
    if resolved_form_id is None:
        raise bad_request(
            "该档案未配置表格，无法新增材料",
            ErrorCode.INVALID_PARAMETER,
        )

    # Phase 77 §2.1：`deadline` 留空 → 兜底该**档案学年**的结束日（`year or archive.year`，
    # 与派发记录同源）。取向**严格**：取不到即 400，引导去「配置中心 → 学年与周期」配置。
    if deadline is None:
        deadline = await _entry_deadline_default(
            session, archive, year=target_year, term=target_term
        )
        if deadline is None:
            raise bad_request(
                "该学年未配置结束日期，请先在「配置中心 → 学年与周期」配置后再新增材料",
                ErrorCode.INVALID_PARAMETER,
            )

    from app.services import form_service

    version = await form_service._active_version(session, resolved_form_id)  # noqa: SLF001
    form_version_id = int(version.id) if version is not None else None

    # Phase 92 §7：项目档案「+ 新增材料」归属 = **操作人本人**（负责人 / 协作人各加
    # 自己的；管理员新增也归管理员自己）。维护档案沿用既有口径（未显式传 → 负责人）。
    default_owner = (
        int(principal.user_id)
        if is_project_archive(archive)
        else int(archive.responsible_user_id)
    )
    item = await create_material(
        session,
        principal=principal,
        archive=archive,
        user_id=int(user_id) if user_id else default_owner,
        form_id=int(resolved_form_id),
        form_version_id=form_version_id,
        title=title,
        deadline=deadline,
        year=target_year,
        term=target_term,
        meta=meta,
    )
    # Phase 130 §A2：**建材料 = 视为修改** —— 已归档档案上「+ 新增材料」同样进「修改中」，
    # 并把该材料登记到本轮（与「保存表格内容」同规则，见 form_service 的 `archived_amend`）。
    await _mark_new_material_amend_round(
        session, principal=principal, archive=archive, item=item
    )
    await _emit(session, int(archive.id), "entry_added")
    return await get_entry_detail(session, principal=principal, entry_id=int(item.id))


# --------------------------------------------------------------------------- #
# 自动补建（打开档案详情时的 ensure，§3.1.1）
# --------------------------------------------------------------------------- #
async def _find_entry(
    session: AsyncSession, *, archive_id: int, year: int, term: int
) -> MaintenanceItem | None:
    """按 `(archive_id, year, term)` 查年度记录 —— **幂等键**（刻意不含 form_id）。"""
    return (
        (
            await session.execute(
                select(MaintenanceItem)
                .where(
                    MaintenanceItem.archive_id == int(archive_id),
                    MaintenanceItem.year == int(year),
                    MaintenanceItem.term == int(term),
                )
                .order_by(MaintenanceItem.id.asc())
            )
        )
        .scalars()
        .first()
    )


async def _find_maintenance_entry(
    session: AsyncSession, *, archive_id: int, year: int
) -> MaintenanceItem | None:
    """**维护档案**的材料查找 —— 幂等键只有 `(archive_id, year)`。

    Phase 103 §1/§5：`term` **不参与**维护档案的材料幂等判定，它只是历史属性
    （同一份材料历史上可能带 `term=1`）。把它并进幂等键会漏查：`ensure` 用默认
    `term=0` 查不到既有 `term=1` 材料 → **自动补出空壳 draft 材料**
    （生产事故：`archive 277` 补出 `item 291`）。

    `status != cancelled`：已作废材料不占用幂等位（作废后可再新增一份）。
    """
    return (
        (
            await session.execute(
                select(MaintenanceItem)
                .where(
                    MaintenanceItem.archive_id == int(archive_id),
                    MaintenanceItem.year == int(year),
                    MaintenanceItem.status != STATUS_CANCELLED,
                )
                .order_by(MaintenanceItem.id.asc())
                .limit(1)
            )
        )
        .scalars()
        .first()
    )


async def _claim_legacy_item(
    session: AsyncSession, *, archive: Archive, year: int, term: int
) -> MaintenanceItem | None:
    """认领存量「一 item 一 archive」时代的年度记录（`archive.maintenance_item_id`）。

    仅当该记录尚未挂到任何档案、且 year/term 与目标一致时认领；否则不动（返回 None）。
    """
    legacy_id = getattr(archive, "maintenance_item_id", None)
    if not legacy_id:
        return None
    legacy = await session.get(MaintenanceItem, int(legacy_id))
    if legacy is None or legacy.archive_id is not None:
        return None
    if int(legacy.year) != int(year) or int(legacy.term) != int(term):
        return None
    legacy.archive_id = int(archive.id)
    await session.flush()
    return legacy


async def _resolve_entry_form_id(
    session: AsyncSession, *, archive: Archive, item: MaintenanceItem
) -> int | None:
    """该年度记录应绑定的表：`series_key` 的 `:form=N` → `item.form_id` → 档案既有实例。"""
    parsed = parse_series_form_id(getattr(archive, "series_key", None))
    if parsed is not None:
        return parsed
    if item.form_id is not None:
        return int(item.form_id)
    existing = (
        await session.execute(
            select(ArchiveFormInstance.form_id)
            .where(ArchiveFormInstance.archive_id == int(archive.id))
            .order_by(ArchiveFormInstance.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return int(existing) if existing is not None else None


async def _resolve_archive_form_id(
    session: AsyncSession, archive: Archive
) -> int | None:
    """**档案级**配置表解析（Phase 92 §7，新增材料时无 `item` 可用 → 走本函数）。

    解析顺序（与 §3.1 写死的口径一致）：

    ① 维护档案：`parse_series_form_id(archive.series_key)`（N>0 才算；
       `:form=0` = 仅附件型 → `None`，落到 ④ 400）；
    ② 项目档案（学院下发）：`archive.project_id` → `task_batch.form_ids[0]`；
    ③ 项目档案（建档时选了表）：该档案下 `archive_form_instance` 的第一条 `form_id`；
    ④ 都取不到 → 调用方应 **400**「该档案未配置表格，无法新增材料」（本函数只返回 `None`）。

    ⚠️ 与 `_resolve_entry_form_id` 的区别：本函数**无 `item`**（新增材料时材料尚未建），
    故不走 `item.form_id` 兜底；`_resolve_entry_form_id` 给「补 form_instance」路径用，
    那里有既有 `item`。维护档案的 `ensure` 路径不调本函数（项目档案 `ensure` → 400）。
    """
    parsed = parse_series_form_id(getattr(archive, "series_key", None))
    if parsed is not None:
        return parsed
    if is_project_archive(archive):
        project_id = getattr(archive, "project_id", None)
        if project_id is not None:
            batch_form_ids = (
                await session.execute(
                    select(TaskBatch.form_ids).where(TaskBatch.id == int(project_id))
                )
            ).scalar_one_or_none()
            if batch_form_ids:
                first = batch_form_ids[0] if isinstance(batch_form_ids, list) else None
                if first is not None:
                    return int(first)
        existing = (
            await session.execute(
                select(ArchiveFormInstance.form_id)
                .where(ArchiveFormInstance.archive_id == int(archive.id))
                .order_by(ArchiveFormInstance.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return int(existing)
    return None


async def _bind_form_instance(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    item: MaintenanceItem,
    form_id: int,
) -> int | None:
    """绑定/创建在线表格实例 —— 先按 `(archive, form, year, term, member)` **查重复用**。

    建实例失败（表已停用 / 无可用版本等）**不阻断** ensure：年度记录仍然可用，返回 None。
    """
    from app.services import form_service

    member_id = int(item.user_id)
    instance = (
        (
            await session.execute(
                select(ArchiveFormInstance)
                .where(
                    ArchiveFormInstance.archive_id == int(archive.id),
                    ArchiveFormInstance.form_id == int(form_id),
                    ArchiveFormInstance.year == int(item.year),
                    ArchiveFormInstance.term == int(item.term),
                    ArchiveFormInstance.member_user_id == member_id,
                )
                .order_by(ArchiveFormInstance.seq.asc(), ArchiveFormInstance.id.asc())
            )
        )
        .scalars()
        .first()
    )
    if instance is not None:
        return int(instance.id)
    try:
        created = await form_service.open_manual_instance(
            session,
            archive_id=int(archive.id),
            form_id=int(form_id),
            year=int(item.year),
            term=int(item.term),
            college_id=archive.college_id,
            department_id=archive.department_id,
            created_by=int(principal.user_id),
            member_user_id=member_id,
        )
    except Exception:  # noqa: BLE001 - 绑定失败不阻断年度记录补建
        return None
    return int(created.id)


async def _ensure_initial_revision(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    item: MaintenanceItem,
    meta: dict[str, Any] | None = None,
) -> ArchiveRevision | None:
    """补初始 `v1`（§3.1.1 第 6 步）：**已有版本 / 无内容无附件无 PDF → 不建**。

    **不重新渲染 PDF**：`pdf_version_id` 直接取档案现存 `current_version_id`（存量归档 PDF）。
    """
    has_any = (
        await session.execute(
            select(func.count(ArchiveRevision.id)).where(
                ArchiveRevision.maintenance_item_id == int(item.id)
            )
        )
    ).scalar_one()
    if int(has_any or 0) > 0:
        return None
    content = await _current_content(session, item)
    manifest = await _build_attachment_manifest(session, item=item)
    pdf_version_id = int(archive.current_version_id) if archive.current_version_id else None
    if not content and not manifest and pdf_version_id is None:
        return None
    revision = ArchiveRevision(
        archive_id=int(archive.id),
        maintenance_item_id=int(item.id),
        revision_no=1,
        change_type=CHANGE_SAVE,
        content_json=content,
        attachment_manifest_json=manifest,
        pdf_version_id=pdf_version_id,
        created_by=principal.user_id,
        note="初始版本（自动生成）",
        created_at=dt.datetime.now(tz=dt.UTC),
    )
    session.add(revision)
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.CREATE,
        target_type=_TARGET_REVISION,
        target_id=int(revision.id),
        target_name=f"{archive.name} v1",
        detail={
            "archive_id": int(archive.id),
            "entry_id": int(item.id),
            "revision_no": 1,
            "change_type": CHANGE_SAVE,
            "backfilled": True,
            "attachments": len(manifest),
            "pdf_version_id": pdf_version_id,
        },
        meta=meta,
    )
    return revision


async def ensure_archive_entry_for_archive(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    year: int | None = None,
    term: int | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """**打开维护档案详情时的幂等补建**（§3.1.1）。

    - 非材料链路档案 → 400（既非维护档案也非项目档案）；
    - 无创建权限（项目档案走这里）→ **不报错**，只读返回既有材料（`created=false`）；
    - 有权限 → 取/建材料，补 `form_instance` 与初始 revision；重复调用不产生重复数据。
      **绝不创建新 archive。**
    - **Phase 103**：维护档案的幂等键 = **`(archive_id, year)`**（`term` 不参与，§1/§5）；
      **已归档 / 已作废档案不自动补建 draft 材料**（§3，只读返回）。
    """
    archive = await _load_archive(session, archive_id)
    if not supports_material_chain(archive):
        raise bad_request("只有维护档案或项目档案支持材料清单", ErrorCode.INVALID_PARAMETER)
    if not can_ensure_entry(principal, archive):
        # Phase 88：项目档案走本分支（`can_ensure_entry` 只认维护档案）——
        # **只读返回**既有材料，不自动建档（项目材料由配置生成 / 由「上传文件」创建）。
        rows = await list_archive_entries(
            session, principal=principal, archive_id=int(archive.id)
        )
        return {
            "archive_id": int(archive.id),
            "created": False,
            "entry_id": None,
            "form_instance_id": None,
            "revision_no": None,
            "entries": rows,
            # Phase 88：**只读分支也必须下发能力位** —— 否则项目档案拿不到
            # `can_add_entry`，「上传文件」入口不出现（能力位需三处对齐，见 phase76 教训）。
            "capabilities": {
                "can_add_entry": await can_add_entry(session, principal, archive),
                "can_ensure": False,
            },
        }

    target_year = int(year) if year is not None else int(archive.year)
    # Phase 103 §1/§2/§5：**维护档案的材料幂等键 = `(archive_id, year)`** —— `term` 只是
    # 历史属性，不参与「材料是否已存在」的判定。原实现用 `_find_entry(year, term=默认0)`
    # 去查既有 `term=1` 材料 → 查不到 → 自动补出一条空壳 draft 材料（archive 277 / item 291）。
    if is_maintenance_archive(archive):
        item = await _find_maintenance_entry(
            session, archive_id=int(archive.id), year=target_year
        )
        # 复用既有材料时沿用其 `term`（只读展示口径）；无材料则新建材料一律 `term=0`。
        target_term = int(getattr(item, "term", 0) or 0) if item is not None else 0
    else:
        target_term = int(term) if term is not None else 0
        item = await _find_entry(
            session, archive_id=int(archive.id), year=target_year, term=target_term
        )
    created = item is None
    if item is None:
        item = await _claim_legacy_item(
            session, archive=archive, year=target_year, term=target_term
        )
    if item is None and archive_is_closed(archive):
        # Phase 103 §3：**已归档 / 已作废的档案不得自动补建 draft 材料** ——
        # 打开详情时的 `ensure` 只做「只读补齐」：已有材料已在上方返回，
        # 查不到就**什么都不建**（绝不凭空造出新的 `maintenance_item`）。
        # 归档档案要新增材料，必须走「修改」审核链（`add_archive_entry` / amend 流程）。
        return {
            "archive_id": int(archive.id),
            "created": False,
            "entry_id": None,
            "form_instance_id": None,
            "revision_no": None,
            "entries": await list_archive_entries(
                session, principal=principal, archive_id=int(archive.id)
            ),
            "capabilities": {
                "can_add_entry": await can_add_entry(session, principal, archive),
                "can_ensure": can_ensure_entry(principal, archive),
            },
        }
    if item is None:
        # Phase 77 §2.1：补建材料同样兜底学年结束日，但取向**宽松** ——
        # 老档案（年份没配学年）取不到时允许 `deadline=None` + warning，
        # **绝不 400**（否则连档案详情都打不开）。
        deadline = await _entry_deadline_default(
            session, archive, year=target_year, term=target_term
        )
        if deadline is None:
            logger.warning(
                "维护档案 %s（%s 学年）未配置学年结束日期，补建材料不带截止日期（不阻断打开详情）",
                archive.id,
                target_year,
            )
        item = await ensure_archive_entry(
            session,
            principal=principal,
            archive=archive,
            year=target_year,
            term=target_term,
            user_id=int(archive.responsible_user_id),
            form_id=None,
            deadline=deadline,
            meta=meta,
        )

    # 补 form_instance（修掉「有年度记录但无法在线填表」的空壳缺口）
    form_id = await _resolve_entry_form_id(session, archive=archive, item=item)
    if form_id is not None:
        if item.form_id is None:
            item.form_id = int(form_id)
        if item.form_version_id is None:
            from app.services import form_service

            version = await form_service._active_version(session, int(form_id))  # noqa: SLF001
            if version is not None:
                item.form_version_id = int(version.id)
        if item.form_instance_id is None:
            instance_id = await _bind_form_instance(
                session, principal=principal, archive=archive, item=item, form_id=int(form_id)
            )
            if instance_id is not None:
                item.form_instance_id = int(instance_id)
        await session.flush()

    revision = await _ensure_initial_revision(
        session, principal=principal, archive=archive, item=item, meta=meta
    )
    if created:
        await _emit(session, int(archive.id), "entry_added")
    detail = await get_entry_detail(session, principal=principal, entry_id=int(item.id))
    return {
        "archive_id": int(archive.id),
        "created": created,
        "entry_id": int(item.id),
        "form_instance_id": item.form_instance_id,
        "revision_no": (
            int(revision.revision_no)
            if revision is not None
            else detail.get("current_revision_no")
        ),
        "entries": await list_archive_entries(
            session, principal=principal, archive_id=int(archive.id)
        ),
        # Phase 65：**档案级**能力（前端据此决定「新增年度」等入口显隐）。
        # Phase 74 §3.2：`can_add_entry` 放开到「负责人本人 + 未归档 + 未过截止」，
        # 与服务层 `add_archive_entry` 走**同一个** `can_add_entry()`（避免「能点但 403」）。
        "capabilities": {
            "can_add_entry": await can_add_entry(session, principal, archive),
            "can_ensure": can_ensure_entry(principal, archive),
        },
    }


async def list_archive_entries(
    session: AsyncSession, *, principal: Principal, archive_id: int
) -> list[dict[str, Any]]:
    archive = await _load_archive(session, archive_id)
    if not supports_material_chain(archive):
        raise bad_request("只有维护档案或项目档案支持材料清单", ErrorCode.INVALID_PARAMETER)
    items = (
        (
            await session.execute(
                select(MaintenanceItem)
                .where(MaintenanceItem.archive_id == int(archive.id))
                .order_by(
                    MaintenanceItem.year.asc(),
                    MaintenanceItem.term.asc(),
                    MaintenanceItem.id.asc(),
                )
            )
        )
        .scalars()
        .all()
    )
    if (
        items
        and not can_read_entry(principal, items[0], archive)
        and not await is_archive_member(session, principal, archive)
    ):
        raise forbidden("超出数据范围，无法查看该档案年度记录", ErrorCode.DATA_SCOPE_DENIED)
    return await _entry_reads(session, principal=principal, archive=archive, items=list(items))


async def get_entry_detail(
    session: AsyncSession, *, principal: Principal, entry_id: int
) -> dict[str, Any]:
    item, archive = await _load_entry(session, entry_id)
    if not can_read_entry(principal, item, archive) and not await is_archive_member(
        session, principal, archive
    ):
        raise forbidden("超出数据范围，无法查看该年度记录", ErrorCode.DATA_SCOPE_DENIED)
    # Phase 100 §3：协作人**不得**查看其他成员的材料详情（负责人 / 管理员不受限）。
    _member_role, _ = await project_member_read_scope(session, principal, archive)
    if _member_role == "CONTRIBUTOR" and int(item.user_id) != int(principal.user_id):
        raise forbidden("协作人只能查看自己的材料", ErrorCode.DATA_SCOPE_DENIED)
    rows = await _entry_reads(session, principal=principal, archive=archive, items=[item])
    detail = rows[0]
    detail["archive"] = {
        "id": int(archive.id),
        "name": archive.name,
        "archive_no": archive.archive_no,
        "series_key": archive.series_key,
        "lifecycle_status": archive.lifecycle_status,
        "status": str(archive.status),
    }
    return detail


async def load_entry_for_write(
    session: AsyncSession, *, principal: Principal, entry_id: int
) -> tuple[MaintenanceItem, Archive]:
    """取年度记录 + 逻辑档案（**校验可写**）—— 供「上传附件」等需要 ORM 对象的端点使用。

    只判权限与数据范围，不判状态；调用方（如 `form_attachment_service.upload`）会另行校验
    可编辑状态。
    """
    item, archive = await _load_entry(session, entry_id)
    if not can_write_entry(principal, item, archive):
        raise forbidden("无权限修改该年度记录", ErrorCode.PERMISSION_DENIED)
    return item, archive


# --------------------------------------------------------------------------- #
# Phase 73：修改信息（PATCH）与删除（真删级联）
# --------------------------------------------------------------------------- #
async def update_maintenance_material_info(
    session: AsyncSession,
    *,
    principal: Principal,
    entry_id: int,
    title: str | None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """**修改信息**（Phase 73 §3.2）：只改材料名等元数据，**不生成 revision**。

    - 权限：`can_edit_maintenance_material`（Phase 73 §5.2 状态矩阵；Phase 78 §2.3 更新）——
      未归档负责人可改；**已归档**：超管 /「修改中」申请人 / **教研·学院管理员**可改，其余只读；
    - 改名不是内容变更：不新增 `archive_revision`、不出 PDF，只写审计；
    - `entry_no` 提交时已生成、**不回改**（Phase 72 §6.6 口径不变）。
    """
    item, archive = await _load_entry(session, entry_id)
    if not can_write_entry(principal, item, archive):
        raise forbidden("无权限修改该材料", ErrorCode.PERMISSION_DENIED)
    editable, reason = can_edit_maintenance_material(principal, item, archive=archive)
    if not editable and reason == "maintenance_cancelled":
        raise bad_request(
            "已作废的材料不可修改，请联系管理员撤销取消", ErrorCode.INVALID_PARAMETER
        )
    # Phase 81：归档后**改名**属「编辑类写入」—— 非超管、非「修改中」申请人一律 403
    # （归档 PDF 在提交那刻已烙入材料名，随意改名会让「名字 ↔ 归档产物」长期失配）。
    # 位置在「作废」判定**之后**、`editable` 兜底**之前**，它同时承接两类命中：
    #   ① 负责人本人（`reason == "maintenance_archived"`，本函数已无单独分支）；
    #   ② 管理员（`editable=True` —— 那是 Phase 78 §2.3 给**填报页进「修改中」**用的，
    #      不能外溢到改名）。
    # Phase 154 §1.2：审核中同样必须先挡（改名与内容写入同属编辑类），否则能绕过冻结。
    if not editable and reason == READONLY_ARCHIVE_REVIEWING:
        raise forbidden(
            "档案正在审核中，当前不可修改；请等待审核结果，退回后再修改",
            ErrorCode.FORBIDDEN,
        )
    ensure_archived_edit_write_allowed(principal, item, archive, action="修改材料名")
    if not editable:
        raise bad_request("当前状态不可修改", ErrorCode.INVALID_PARAMETER)
    new_title = str(title or "").strip()
    if not new_title:
        raise bad_request("材料名不能为空", ErrorCode.INVALID_PARAMETER)
    if len(new_title) > 200:
        raise bad_request("材料名不能超过 200 字", ErrorCode.INVALID_PARAMETER)
    old_title = item.title
    item.title = new_title
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_type=_TARGET_ENTRY,
        target_id=entry_pk_safe(item),
        target_name=f"{archive.name} {new_title}",
        detail={"fields": ["title"], "old": old_title, "new": new_title},
        meta=meta,
    )
    await _emit(session, int(archive.id), "entry_updated")
    return {
        "entry_id": int(item.id),
        "archive_id": int(archive.id),
        "title": new_title,
        "old_title": old_title,
    }


def entry_pk_safe(item: Any) -> int:  # noqa: ANN201 - 仅为审计 target_id 收敛
    return int(item.id)


async def _sync_member_ready_after_file_loss(
    session: AsyncSession,
    *,
    archive: Archive,
    owner_user_id: int | None,
    is_file_material: bool,
) -> None:
    """Phase 154 §2.2 第 6 条：文件材料被删 / 作废后同步成员状态。

    只对**文件材料**（`form_id IS NULL`）且**仅文件模式**（`ATTACHMENT_ONLY`）生效：
    其它模式下 `ready` 的依据是表格，不能因为「文件材料 0 份」被误降级。
    """
    if not is_file_material or owner_user_id is None:
        return
    from app.services import maintenance_chain_service as _chain

    if _chain._mode_or_default(getattr(archive, "archive_mode", None)) != "ATTACHMENT_ONLY":
        return
    await _chain.demote_member_ready_without_file(
        session, archive_id=int(archive.id), user_id=int(owner_user_id)
    )


async def delete_maintenance_material(
    session: AsyncSession,
    *,
    principal: Principal,
    entry_id: int,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """**删除材料**（Phase 97 §3.3/§3.4：`direct` 真删、`review` 登记待删）。

    - 权限：`material_delete_mode`（**唯一真源**）—— 超管 / 学院（本院）→ `direct`；
      教研（本院本室 + 档案已归档）→ `review`；教师与越权 → 403；
    - **direct**：`_ensure_not_last_material` → `_hard_delete_material`，审计
      `material_delete_direct`；**项目档案**删除后置 `edit_pdf_dirty`（复用既有 PDF 重生成链）；
    - **review**：确保档案处于 `ARCHIVE_AMEND_DRAFT`（即「已归档·修改中」）；`prev_status`
      记原状态、`status='cancelled'`，审计 `material_delete_pending`；
      **只登记待删，不自动送审**（2026-10-17 用户裁决 / DR-013）：档案**保持「修改中」**，
      不再当场提交 `ARCHIVE_AMEND`。本轮所有改动（含本条待删）由详情页右上角
      「提交修改并审核」一次性送审；免审档同样要再点一次提交才会真删
      （`purge_amend_cancelled_materials`）。审核退回按 `prev_status` 还原
      （`restore_amend_pending_materials`）；
    - 返回体（**不破坏既有键**）：`pending` = 材料是否仍在「待删、等审核」（review 模式恒 `True`）；
      `submitted` = 本次是否已把档案送入 `ARCHIVE_AMEND` 流程（review 模式恒 `False`，
      送审改由「提交修改并审核」触发）；
      `transferred_to`（v3 §1.1）= 维护配置接棒**真发生**时
      `{"item_id": int, "title": str | None}`，否则 `None`（前端据此提示「配置已转至…」）；
    - **真删**（`_hard_delete_material`）：单事务级联 `archive_revision` /
      `archive_form_attachment` / `archive_form_pdf` / `archive_form_data` /
      `archive_form_instance` / `archive_version` / `archive_file` / `maintenance_item`；
    - `archive.current_version_id` 指向被删版本时置 `NULL`（下次提交重建）；
    - 物理文件在 flush 后删（StorageDriver），失败只记日志不阻断；
    - 前端必须二次确认（文案按 `delete_mode` 分）。
    """
    item, archive = await _load_entry(session, entry_id)
    # Phase 154 §1.2：审核中禁止删材料（能力位已关，这个闸兜住直连 API）。
    if archive_in_review(archive):
        raise forbidden(
            "档案正在审核中，当前不可修改；请等待审核结果，退回后再修改",
            ErrorCode.FORBIDDEN,
        )
    # Phase 130 §A3：先取本档案当前「归档后修改」轮次锚点（必须与 `_entry_reads` 的能力位
    # 同源），供 `material_delete_mode` 判「本轮新增」—— 命中即 `draft_direct` 直删，
    # 否则会出现「按钮显示直接删、后端却登记待删」的分叉。
    _current_amend_round = await current_amend_round_id(session, archive)
    mode = material_delete_mode(
        principal, archive, item, current_amend_round_id=_current_amend_round
    )
    if mode == MATERIAL_DELETE_DENY:
        raise forbidden(
            "无权限删除该材料；只有材料归属人可在草稿/已退回阶段删除，归档后需走修改审核",
            ErrorCode.PERMISSION_DENIED,
        )
    # Phase 95 §4：一个档案至少留 1 条**未作废**材料 —— 真删与作废**两条路径都过本闸**。
    # 2026-12-22 用户反馈「表34 点删除报 只剩一份材料」：仅附件型（ATTACHMENT_ONLY）档案
    # 天生只有一份文件材料，删它 = 清空已上传内容。此时不删材料行，改为清空该材料的
    # 附件 / 版本 / 文件（材料本身留档，仍满足「至少留一份」），见 `_clear_last_file_material`。
    if await _is_last_live_material(session, item, archive) and await _clear_last_file_material(
        session, principal=principal, item=item, archive=archive, meta=meta
    ):
        await _sync_member_ready_after_file_loss(
            session,
            archive=archive,
            owner_user_id=int(item.user_id) if item.user_id is not None else None,
            is_file_material=True,
        )
        return {
            "entry_id": int(item.id),
            "archive_id": int(archive.id),
            "deleted_revisions": 0,
            "deleted_attachments": 0,
            "deleted_pdf_versions": 0,
            "deleted_files": 0,
            "files_pending": 0,
            "transferred_to": None,
            "cleared": True,
        }
    await _ensure_not_last_material(session, item, archive)
    # Phase 154 §2.2 第 6 条：先抓标量 —— 真删之后 `item` 已不在会话里，不能再读属性。
    _file_loss_owner = int(item.user_id) if item.user_id is not None else None
    _is_file_material = item.form_id is None
    if mode == MATERIAL_DELETE_REVIEW:
        result = await _cancel_material_for_amend(
            session, principal=principal, item=item, archive=archive, meta=meta
        )
        # 2026-10-17 用户裁决（DR-013）：**只登记待删、不自动送审**。
        #   删除材料不再触发整档 `ARCHIVE_AMEND`；档案保持「修改中」，
        #   本轮所有改动（含本材料待删）由详情页右上角「提交修改并审核」一次性送审。
        #   免审档同理：也要用户再点一次提交才真删（`purge_amend_cancelled_materials`）。
        result["pending"] = True
        result["submitted"] = False
        # v3 §1.1：**作废留档**（review 档）不发生接棒转移，字段恒为空 ——
        #   保持返回体形状与 direct 档一致，前端统一判 `result.transferred_to`。
        result.setdefault("transferred_to", None)
        # 作废也等于「这份文件没了」→ 成员状态不能停在已确认
        await _sync_member_ready_after_file_loss(
            session,
            archive=archive,
            owner_user_id=_file_loss_owner,
            is_file_material=_is_file_material,
        )
        return result
    audit_action = (
        "material_delete_draft_direct"
        if mode == MATERIAL_DELETE_DRAFT_DIRECT
        else "material_delete_direct"
    )
    result = await _hard_delete_material(
        session,
        principal=principal,
        item=item,
        archive=archive,
        meta=meta,
        audit_action=audit_action,
    )
    await _sync_member_ready_after_file_loss(
        session,
        archive=archive,
        owner_user_id=_file_loss_owner,
        is_file_material=_is_file_material,
    )
    return result


async def _ensure_not_last_material(
    session: AsyncSession, item: MaintenanceItem, archive: Archive
) -> None:
    """Phase 95 §4：删除 / 作废前，该档案必须还剩至少 1 条**未作废**材料。

    统计该档案 `status != 'cancelled'` 的材料数，再扣掉「本次目标若未作废」的那 1 条；
    剩余 < 1 → **400**。`cancelled` 不计入计数（作废留档不占名额）。

    Phase 204 §B（2026-10-23）：这是**唯一**的「至少留一份」判据 —— 负责人 / 协作人 /
    user_id / form_id 都不参与判断（旧口径只对责任人保底，会把档案删成空壳）。
    文案统一为「请删除整个档案」，`maintenance_chain_service` 的「撤销配置」入口
    仍按 `"只剩一份材料"` 子串改写自己的文案，**不要复制判据**。
    """
    live = int(
        await session.scalar(
            select(func.count())
            .select_from(MaintenanceItem)
            .where(
                MaintenanceItem.archive_id == int(archive.id),
                MaintenanceItem.status != STATUS_CANCELLED,
            )
        )
        or 0
    )
    remaining = live - (0 if entry_status(item) == STATUS_CANCELLED else 1)
    if remaining < 1:
        raise bad_request(
            "该档案只剩一份材料，不能删除；如需清空，请删除整个档案",
            ErrorCode.INVALID_PARAMETER,
        )


async def _is_last_live_material(
    session: AsyncSession, item: MaintenanceItem, archive: Archive
) -> bool:
    """该材料是否是该档案**唯一**一条未作废材料（Phase 95 §4 的判据，读同一口径）。"""
    live = int(
        await session.scalar(
            select(func.count())
            .select_from(MaintenanceItem)
            .where(
                MaintenanceItem.archive_id == int(archive.id),
                MaintenanceItem.status != STATUS_CANCELLED,
            )
        )
        or 0
    )
    return live == 1 and entry_status(item) != STATUS_CANCELLED


async def _clear_last_file_material(
    session: AsyncSession,
    *,
    principal: Principal,
    item: MaintenanceItem,
    archive: Archive,
    meta: dict[str, Any] | None = None,
) -> bool:
    """只有一条文件材料（「仅附件型」档案）时，删除 = **清空内容、保留材料**。

    2026-12-22 用户反馈：表34（T34 教师授课质量调查表）点「删除」报「只剩一份材料」。
    仅附件型档案（`ATTACHMENT_ONLY`）天生只有一条文件材料，它没有「第二份材料可留」，
    用户想要的其实是**清掉已上传的文件**再重新上传。

    做法：
    - 仅当该材料是**文件材料**（`form_id IS NULL`）才走本分支；
    - 软删它名下的附件（`archive_form_attachment.deleted_at`，不物理删文件）；
    - 不作废材料本身（`status` 不动），不删 `maintenance_item` —— 仍满足「至少留一份」；
    - 写一条审计，返回 True 让调用方跳过 `_ensure_not_last_material` 的 400。

    在线表格材料（`form_id IS NOT NULL`）不走本分支，仍按原口径 400。
    """
    if item.form_id is not None:
        return False
    if _mode_or_default(getattr(archive, "archive_mode", None)) != "ATTACHMENT_ONLY":
        return False
    now = dt.datetime.now(tz=dt.UTC)
    rows = (
        await session.scalars(
            select(ArchiveFormAttachment).where(
                ArchiveFormAttachment.maintenance_item_id == int(item.id),
                ArchiveFormAttachment.deleted_at.is_(None),
            )
        )
    ).all()
    if not rows:
        # 没有可清的内容：不要给「已删除」的假象，返回 False 走原 400 更诚实；
        # 但仅附件档案且只有一条材料时，用户点删除就是想清空，这里按「已清空」处理。
        pass
    for row in rows:
        row.deleted_at = now
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.DELETE,
        target_type=_TARGET_ENTRY,
        target_id=int(item.id),
        target_name=f"{archive.name} {item.title or ''}".strip(),
        detail={"action": "material_clear_file", "attachments": len(rows)},
        meta=meta,
    )
    await _emit(session, int(archive.id), "entry_updated")
    return True


def _mode_or_default(archive_mode: Any) -> str:
    """档案模式取值归一（`ATTACHMENT_ONLY` 等）；空值回落 FORM_AND_ATTACHMENT。"""
    value = str(getattr(archive_mode, "value", archive_mode) or "").strip().upper()
    return value or "FORM_AND_ATTACHMENT"


async def _ensure_amend_draft_started(
    session: AsyncSession, principal: Principal, archive: Archive
) -> bool:
    """Phase 98 §6：进入 amend 草稿时**一次性**落 `review_record(action='amend_draft')` 锚点。

    - `archive.review_kind` 已非空 → 直接返回 `False`（**不**重复写记录）；
    - 否则置 `review_kind = ARCHIVE_AMEND_DRAFT` + `review_submitter_id`，并写一条
      `ReviewRecord(action='amend_draft')`；
    - 该记录是 `form_service._archive_review_scope_start` 的**第一级**来源，本轮材料 / 版本
      的待删与恢复都以它为作用域起点（不再回落到 `archived_at`）；
    - 幂等键就是 `review_kind`：本轮 amend 结束会清空它，下一次进入即落新锚点。
    """
    kind = str(getattr(archive, "review_kind", None) or "")
    if kind:
        # 本轮草稿已有修改人时，允许后续实际编辑的管理员认领提交权：
        # 否则 A 起了草稿、B 继续改完后仍因 review_submitter_id=A 看不到提交按钮。
        # 只有持有归档修改编辑权的人才会走到这里（服务层已先校验）。
        if kind == _REVIEW_KIND_AMEND_DRAFT:
            archive.review_submitter_id = int(principal.user_id)
            await session.flush()
        return False
    archive.review_kind = _REVIEW_KIND_AMEND_DRAFT
    archive.review_submitter_id = int(principal.user_id)
    session.add(
        ReviewRecord(
            archive_id=int(archive.id),
            reviewer_id=int(principal.user_id),
            action="amend_draft",
            from_status=str(ArchiveStatus.ARCHIVED),
            to_status=_REVIEW_KIND_AMEND_DRAFT,
            reason=None,
        )
    )
    await session.flush()
    logger.info(
        "archive_amend_draft_started",
        extra={"archive_id": int(archive.id), "submitter_id": int(principal.user_id)},
    )
    return True


async def current_amend_round_id(session: AsyncSession, archive: Archive) -> int | None:
    """本档案**当前**「归档后修改」轮次的锚点 id（Phase 130 §A3/A4 的轮次判据）。

    取值 = 该档案最近一条 `review_record(action='amend_draft')` 的 `id`。

    ⚠️ **只在「修改中」（`review_kind=ARCHIVE_AMEND_DRAFT`）时有效**，否则返回 `None`：
    提交审核后（`review_kind=ARCHIVE_AMEND`）或本轮已结束（`review_kind` 已清空）时，
    「最近一条 `amend_draft`」属于**上一轮** —— 拿它当当前轮，会让**已经进过归档产物**的
    材料被误判成「本轮新增」而放行直删。Phase 130 §C-断言 c 正是钉住这个边界。

    纯读函数（**不写库**）—— 供 `material_delete_mode` 的调用方算好传参
    （该函数是纯函数、不查库，见 §A3）。取不到 → `None`（保守：按老材料规则走）。
    """
    if str(getattr(archive, "review_kind", None) or "") != _REVIEW_KIND_AMEND_DRAFT:
        return None
    record_id = await session.scalar(
        select(ReviewRecord.id)
        .where(
            ReviewRecord.archive_id == int(archive.id),
            ReviewRecord.action == "amend_draft",
        )
        .order_by(ReviewRecord.id.desc())
        .limit(1)
    )
    return int(record_id) if record_id is not None else None


async def _mark_new_material_amend_round(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    item: MaintenanceItem,
) -> None:
    """Phase 130 §A2：**建材料 = 视为修改**（已归档档案上一律进入「修改中」）。

    此前「+ 新增材料」什么都不触发（`_ensure_amend_draft_started` 只被「保存表格内容」
    触发）→ 新建材料**不属于任何一轮**，于是「本轮新增可直接删」（§A3）与
    「放弃修改不保留新增」（§A4）都做不到。本函数把「**建**材料」拉到与「**改**材料」
    **同一条规则**上（口径见 DR-009）。

    - **只在档案已归档（`archived` / `void`）时做** —— 未归档档案没有 amend 概念，
      本函数是 no-op（`item.amend_round_id` 保持 `NULL`）；
    - 复用 `_ensure_amend_draft_started`（**幂等**：`review_kind` 非空即不重复写锚点）——
      与 `form_service.save_draft` 的 `archived_amend` 判据（Phase 54）同源；
    - `item.amend_round_id` 取**当时的**当前轮 id：正常归档态会先落锚点再取到它；
      若档案已在 `ARCHIVE_AMEND`（审核中）则取不到 → `NULL`（保守，该材料按老材料规则走）；
    - ⚠️ 本函数是 `amend_round_id` 的**唯一写入入口**（DR-009 不变式）。
    """
    status = str(getattr(archive.status, "value", archive.status))
    if status not in (str(ArchiveStatus.ARCHIVED), str(ArchiveStatus.VOID)):
        return
    await _ensure_amend_draft_started(session, principal, archive)
    item.amend_round_id = await current_amend_round_id(session, archive)
    await session.flush()


async def _cancel_material_for_amend(
    session: AsyncSession,
    *,
    principal: Principal,
    item: MaintenanceItem,
    archive: Archive,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Phase 97 §3.4：教研的「删除」= **登记为待删**（作废留档 + 进 amend 草稿）。

    - `prev_status` 记**删除前状态**（`draft` / `finalized`）—— 审核退回据此还原；
    - `status='cancelled'`（作废留档）；**审核前不动真数据**（不删内容 / 版本 / 附件 / 实例）；
    - 确保档案处于 `ARCHIVE_AMEND_DRAFT`（未归档的在 `material_delete_mode` 已 deny，
      故此处档案必为已归档 / 已作废）；
    - 审核通过后由 `purge_amend_cancelled_materials` 真删；退回则由
      `restore_amend_pending_materials` 按 `prev_status` 还原。
    """
    entry_pk = int(item.id)
    prev_status = entry_status(item)
    # Phase 98 §6：进入 amend 草稿时落一条 `amend_draft` 记录作作用域锚点
    await _ensure_amend_draft_started(session, principal, archive)
    item.prev_status = prev_status
    # Phase 110 归属 —— 材料自身动作：amend 待删 → 作废（权威，勿合并）
    item.status = STATUS_CANCELLED
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_type=_TARGET_ENTRY,
        target_id=entry_pk,
        target_name=f"{archive.name} {item.title or ''}".strip(),
        detail={
            "action": "material_delete_pending",
            "archive_id": int(archive.id),
            "prev_status": prev_status,
            "mode": "amend_review",
        },
        meta=meta,
    )
    await _emit(session, int(archive.id), "entry_cancelled")
    logger.info(
        "maintenance_material_cancelled_for_amend",
        extra={"entry_id": entry_pk, "archive_id": int(archive.id)},
    )
    return {
        "entry_id": entry_pk,
        "archive_id": int(archive.id),
        "cancelled": True,
        "deleted_revisions": 0,
        "deleted_attachments": 0,
        "deleted_pdf_versions": 0,
        "deleted_files": 0,
    }


async def purge_amend_cancelled_materials(
    session: AsyncSession,
    *,
    archive: Archive,
    principal: Principal,
    meta: dict[str, Any] | None = None,
    blocked: list[dict[str, Any]] | None = None,
) -> int:
    """Phase 97 §3.4：**审核通过** → 把**本轮待删**材料**真删**（返回条数）。

    「本轮」= `maintenance_item.updated_at >= form_service._archive_review_scope_start(archive)`
    **且** `prev_status IS NOT NULL` —— 复用既有作用域判据（最近一条 `review_record` 的
    `amend_draft` / `amend_submit` 起始时间），**不新造规则**；
    **历史留档的 `cancelled`**（`prev_status` 为 NULL）一律**不动**。
    维护档案**与项目档案都**调用本函数（项目档案批删后由 `_hard_delete_material` 置
    `edit_pdf_dirty`，审核通过侧再重生成 PDF）。
    **取不到起始时间 → 不删**（宁可不删，也不误删存量留档），并记 warning。
    单条失败不回滚审核结果（与 `finalize_pending_entries_for_amend` 同口径）。

    Phase 204 §3.4：新增**可选出参** `blocked` —— 单条被业务规则挡住时追加
    `{"entry_id", "reason"}` 并记 warning `amend_purge_material_blocked`，调用方把这
    列表写进审核响应的 `sync_detail["entries_purge_blocked"]`，
    这样「某条没删掉」不会再以「审核成功且什么都没说」的形式消失。
    """
    from app.services import form_service

    scope_start = await form_service._archive_review_scope_start(session, archive)
    if scope_start is None:
        logger.warning(
            "amend_purge_skipped_no_scope_start", extra={"archive_id": int(archive.id)}
        )
        return 0
    items = list(
        (
            await session.scalars(
                select(MaintenanceItem)
                .where(
                    MaintenanceItem.archive_id == int(archive.id),
                    MaintenanceItem.status == STATUS_CANCELLED,
                    # Phase 97 §3.4：只认**本轮待删**（prev_status 非空）——
                    # 历史 `cancelled` 留档（prev_status 为 NULL）一律不动。
                    MaintenanceItem.prev_status.is_not(None),
                    MaintenanceItem.updated_at >= scope_start,
                )
                .order_by(MaintenanceItem.id.asc())
            )
        ).all()
    )
    purged = 0
    for item in items:
        try:
            await _hard_delete_material(
                session,
                principal=principal,
                item=item,
                archive=archive,
                meta=meta,
                audit_action="material_delete_purged",
            )
        except BusinessError as exc:
            # Phase 98 §1 / Phase 204 §3.4：业务校验失败（如「只剩一份材料」）→ 跳过该条，
            # 其余条继续；**同时把「哪条没删掉、为什么」交回调用方**，不再静默。
            reason = safe_failure_text(exc)
            logger.warning(
                "amend_purge_material_blocked",
                extra={"entry_id": int(item.id), "reason": reason},
            )
            if blocked is not None:
                blocked.append({"entry_id": int(item.id), "reason": reason})
            continue
        except Exception as exc:  # noqa: BLE001 - 单条失败不影响审核结果
            logger.warning(
                "amend_purge_material_failed",
                extra={"entry_id": int(item.id), "reason": safe_failure_text(exc)},
            )
            continue
        purged += 1
    if purged:
        # Phase 98 §10：批删后兜底重算协作人状态
        await _recalc_member_status_after_material_delete(session, archive)
    return purged


async def restore_amend_pending_materials(
    session: AsyncSession,
    *,
    archive: Archive,
    principal: Principal,
    meta: dict[str, Any] | None = None,
) -> int:
    """Phase 97 §3.4：审核**退回** → 把**本轮待删**材料恢复原状态（返回条数）。

    - 只恢复 `prev_status IS NOT NULL` **且**属于本轮 amend 的材料（作用域起点复用
      `form_service._archive_review_scope_start`）；
    - **历史 `cancelled` 行不得被误恢复**（它们的 `prev_status` 为 NULL）；
    - 恢复后 `prev_status` 清回 `NULL`，写审计 `material_delete_restore`；
    - **取不到起始时间 → 不恢复**（宁可不恢复，也不误动存量留档），并记 warning。
    """
    from app.services import form_service

    scope_start = await form_service._archive_review_scope_start(session, archive)
    if scope_start is None:
        logger.warning(
            "amend_restore_skipped_no_scope_start", extra={"archive_id": int(archive.id)}
        )
        return 0
    items = list(
        (
            await session.scalars(
                select(MaintenanceItem)
                .where(
                    MaintenanceItem.archive_id == int(archive.id),
                    MaintenanceItem.status == STATUS_CANCELLED,
                    MaintenanceItem.prev_status.is_not(None),
                    MaintenanceItem.updated_at >= scope_start,
                )
                .order_by(MaintenanceItem.id.asc())
            )
        ).all()
    )
    restored = 0
    for item in items:
        prev = str(getattr(item, "prev_status", None) or "")
        if prev not in (STATUS_DRAFT, STATUS_FINALIZED):
            # 防御：非法 prev_status 一律不恢复（保持 cancelled 留档）
            logger.warning(
                "amend_restore_invalid_prev_status",
                extra={"entry_id": int(item.id), "prev_status": prev},
            )
            continue
        # Phase 110 归属 —— 材料自身动作：amend 回退 → 还原 prev_status（权威）
        item.status = prev
        item.prev_status = None
        restored += 1
    if restored:
        await session.flush()
        await _audit(
            session,
            principal,
            OperationType.UPDATE,
            target_type=_TARGET_ENTRY,
            target_id=int(archive.id),
            target_name=archive.name,
            detail={
                "action": "material_delete_restore",
                "archive_id": int(archive.id),
                "restored": restored,
            },
            meta=meta,
        )
        logger.info(
            "maintenance_material_delete_restored",
            extra={"archive_id": int(archive.id), "restored": restored},
        )
    return restored


async def discard_amend_new_materials(
    session: AsyncSession,
    *,
    archive: Archive,
    principal: Principal,
    meta: dict[str, Any] | None = None,
) -> int:
    """Phase 130 §A4：**放弃修改**时把**本轮新增**的材料一并撤掉（返回条数）。

    需求④「取消修改 → 新增的不保留」：本轮新增的材料**从没进过归档产物**，
    放弃即**硬删**（不软删）—— 走软删（`cancelled`）会让材料清单多出「已作废」行，
    比直接还原本轮之前的样子更乱。

    - 只认 `amend_round_id == 当前轮锚点 id`（取 `current_amend_round_id()` 的**严格判据**：
      仅 `review_kind=ARCHIVE_AMEND_DRAFT` 时有效）→ 因此只有「**放弃修改**」触发；
      「**审核退回**」此刻 `review_kind=ARCHIVE_AMEND` → 取不到锚点 → **不撤**
      （保守：退回后材料留待申请人继续修改）；
    - 与 `restore_amend_pending_materials`（还原「待删」）**是两回事** —— 那条链认
      `prev_status IS NOT NULL` 的**既有**材料，本函数认 `amend_round_id` 的**新增**材料，
      两条链互不干扰（同一材料即便既新增又被登记待删，最终都被撤掉 → 净效果 = 不保留）；
    - ⚠️ **必须在清 `review_kind` / `review_submitter_id` 之前调用**（与
      `restore_amend_pending_materials` 同约束）—— 否则取不到本轮锚点，**一条都不撤**；
    - 取不到锚点 / 本轮没有新增 → 返回 0；单条失败**不回滚**（与
      `purge_amend_cancelled_materials` 同口径）。
    """
    round_id = await current_amend_round_id(session, archive)
    if round_id is None:
        return 0
    items = list(
        (
            await session.scalars(
                select(MaintenanceItem)
                .where(
                    MaintenanceItem.archive_id == int(archive.id),
                    MaintenanceItem.amend_round_id == int(round_id),
                )
                .order_by(MaintenanceItem.id.asc())
            )
        ).all()
    )
    # 项目档案：硬删会置 `edit_pdf_dirty`（`_mark_pdf_dirty_if_project`），但「放弃修改」
    # 是**还原本轮之前**的样子 —— 归档产物并未真的变化，故恢复调用前的 dirty 标志
    # （与 `discard_amend_draft` 对「待删文件版本」的处理同款）。
    dirty_before = bool(getattr(archive, "edit_pdf_dirty", False))
    discarded = 0
    for item in items:
        try:
            await _hard_delete_material(
                session,
                principal=principal,
                item=item,
                archive=archive,
                meta=meta,
                audit_action="amend_discard_new_material",
            )
        except BusinessError as exc:
            logger.warning(
                "amend_discard_new_material_skipped",
                extra={"entry_id": int(item.id), "reason": safe_failure_text(exc)},
            )
            continue
        except Exception as exc:  # noqa: BLE001 - 单条失败不影响废弃结果
            logger.warning(
                "amend_discard_new_material_failed",
                extra={"entry_id": int(item.id), "reason": safe_failure_text(exc)},
            )
            continue
        discarded += 1
    if discarded:
        if is_project_archive(archive):
            archive.edit_pdf_dirty = dirty_before
        logger.info(
            "amend_new_materials_discarded",
            extra={"archive_id": int(archive.id), "discarded": discarded},
        )
    return discarded


async def rollback_amend_entry_contents(
    session: AsyncSession,
    *,
    archive: Archive,
    principal: Principal,
    meta: dict[str, Any] | None = None,
) -> int:
    """Phase 130 §A4b：放弃修改 → 把本轮**改过内容**的材料回滚到**本轮开始前**（返回条数）。

    口径来源：`docs/phase102-maintenance-delete-and-amend-workflow.md` 的 §4.2 / §4.3 / §6
    三处都写「**恢复修改前内容**」，而实现此前只做了「待删还原」
    （`_settle_amend_products(settle=False)` 里那一步）—— **没兑现口径**，本批补上。

    做法（**复用既有三步**，不新写回改机制）：

    1. `form_service._archive_review_scope_start` 取**本轮起点**（既有作用域判据，不新造）；
    2. 对每份「本轮之前就存在、且本轮**改过**」的材料，取其**本轮开始前**的最后一条
       `archive_revision`；
    3. `_write_entry_data` 写回该版本的 `content_json` → `_apply_attachment_manifest`
       回滚附件软删状态 → `record_entry_revision(change_type='restore')` 落一条「放弃修改」
       版本 —— 与 `restore_entry_revision`（用户手动「回退」）的**三步同源**，只是不再重复走
       那道材料级权限闸（本动作的权限已由 `can_discard_amend` 在入口把关）。

    ⚠️ 与 `discard_amend_new_materials`（撤本轮**新增**）**互补**：那个删掉本轮新建的材料，
    这个把本轮**改过**的老材料内容改回去。两条链都以「本轮」为界、互不干扰。

    ⚠️ 只有「放弃修改」（`review_kind=ARCHIVE_AMEND_DRAFT`）触发 —— 与 §A4 同款**严格判据**
    （「审核退回」`review_kind=ARCHIVE_AMEND` → 取不到锚点 → **不回滚**，退回后申请人接着改）。
    本轮之前**没有任何版本**的材料 → 跳过（无从回滚）；单条失败**不回滚整体**。
    """
    from app.services import form_service

    round_id = await current_amend_round_id(session, archive)
    if round_id is None:
        return 0
    scope_start = await form_service._archive_review_scope_start(session, archive)  # noqa: SLF001
    if scope_start is None:
        logger.warning(
            "amend_content_rollback_skipped_no_scope_start",
            extra={"archive_id": int(archive.id)},
        )
        return 0
    items = list(
        (
            await session.scalars(
                select(MaintenanceItem)
                .where(
                    MaintenanceItem.archive_id == int(archive.id),
                    MaintenanceItem.status != STATUS_CANCELLED,
                    # 本轮新增的已由 `discard_amend_new_materials` 删掉 → 这里只处理老材料
                    or_(
                        MaintenanceItem.amend_round_id.is_(None),
                        MaintenanceItem.amend_round_id != int(round_id),
                    ),
                )
                .order_by(MaintenanceItem.id.asc())
            )
        ).all()
    )
    rolled = 0
    for item in items:
        latest = await session.scalar(
            select(ArchiveRevision)
            .where(ArchiveRevision.maintenance_item_id == int(item.id))
            .order_by(ArchiveRevision.revision_no.desc())
            .limit(1)
        )
        # 本轮没动过（最新版本仍在本轮起点之前）→ 不回滚
        if latest is None or latest.created_at is None or latest.created_at < scope_start:
            continue
        target = await session.scalar(
            select(ArchiveRevision)
            .where(
                ArchiveRevision.maintenance_item_id == int(item.id),
                ArchiveRevision.created_at < scope_start,
            )
            .order_by(ArchiveRevision.revision_no.desc())
            .limit(1)
        )
        if target is None:
            logger.warning(
                "amend_content_rollback_no_target",
                extra={"entry_id": int(item.id), "archive_id": int(archive.id)},
            )
            continue
        payload = copy.deepcopy(target.content_json or {})
        try:
            await _write_entry_data(session, principal=principal, item=item, content=payload)
            await _apply_attachment_manifest(
                session,
                principal=principal,
                item=item,
                manifest=list(target.attachment_manifest_json or []),
            )
            await record_entry_revision(
                session,
                principal=principal,
                item=item,
                archive=archive,
                content=payload,
                change_type=CHANGE_RESTORE,
                note=f"放弃修改：恢复 v{int(target.revision_no)}",
                generate_pdf=False,
                meta=meta,
            )
        except Exception as exc:  # noqa: BLE001 - 单条失败不回滚整体
            logger.warning(
                "amend_content_rollback_failed",
                extra={"entry_id": int(item.id), "reason": safe_failure_text(exc)},
            )
            continue
        rolled += 1
    if rolled:
        logger.info(
            "amend_entry_contents_rolled_back",
            extra={"archive_id": int(archive.id), "rolled_back": rolled},
        )
    return rolled


def version_pending_delete(version: Any) -> bool:
    """Phase 97 §3.6：该文件版本是否处于「待删」（教研登记、等审核）状态。

    判别位是 `source_ref.pending_delete`（**不新增列**）—— 只有教研走审核删除时才会写它；
    历史软删版本（`deleted_at` 非空但无该标记）一律不算「待删」。
    """
    ref = getattr(version, "source_ref", None)
    if not isinstance(ref, dict):
        return False
    return bool(ref.get(VERSION_PENDING_DELETE_KEY))


async def mark_version_pending_delete(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    version: ArchiveVersion,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Phase 97 §3.6：教研的版本「删除」= **登记为待删**（不真删）。

    - 确保档案处于 `ARCHIVE_AMEND_DRAFT`（未归档的档案在 `material_delete_mode` 已 deny）；
    - `deleted_at` = 现在（**待删标记**，列表即不再显示）；`source_ref.pending_delete = True`；
    - 审计 `version_delete_pending`；审核通过由 `purge_pending_versions` 真删，
      退回由 `restore_pending_versions` 撤销标记。
    """
    version_id = int(version.id)
    version_no = int(version.version_no)
    # Phase 98 §6：版本待删与材料待删**同源** —— 同样落 amend 起点记录（幂等）
    await _ensure_amend_draft_started(session, principal, archive)
    version.deleted_at = dt.datetime.now(tz=dt.UTC)
    ref = dict(version.source_ref) if isinstance(version.source_ref, dict) else {}
    ref[VERSION_PENDING_DELETE_KEY] = True
    version.source_ref = ref
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_type=_TARGET_VERSION,
        target_id=version_id,
        target_name=f"{archive.name} v{version_no}",
        detail={
            "action": "version_delete_pending",
            "archive_id": int(archive.id),
            "version_id": version_id,
            "version_no": version_no,
            "mode": "amend_review",
        },
        meta=meta,
    )
    await _emit(session, int(archive.id), "version_deleted")
    logger.info(
        "archive_version_marked_pending_delete",
        extra={"version_id": version_id, "archive_id": int(archive.id)},
    )
    return {
        "archive_id": int(archive.id),
        "version_id": version_id,
        "version_no": version_no,
        "deleted": False,
        "pending": True,
    }


async def hard_delete_version(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    version: ArchiveVersion,
    meta: dict[str, Any] | None = None,
    audit_action: str = "version_delete_direct",
) -> dict[str, Any]:
    """Phase 97 §3.6：**真删**一个 `archive_version`（直删与审核通过批删共用）。

    - 先**解链** `archive_revision.pdf_version_id`（置 NULL），并处理
      `archive.current_version_id` 指向（正常路径已被「当前版本不可删」挡住）；
    - 先删版本并 `flush` 落库，**再**判物理文件是否仍被别的 `archive_version` 引用
      （`file_id` / `pdf_file_id` 两列）—— 顺序错了会撞 RESTRICT 外键（Phase 92 §1 教训）；
    - 项目档案内容变动后置 `edit_pdf_dirty`，供既有 PDF 重生成链消费；
    - 物理文件删除失败只记日志，不回滚业务。
    """
    version_id = int(version.id)
    version_no = int(version.version_no)
    file_ids = [int(version.file_id)]
    if version.pdf_file_id:
        file_ids.append(int(version.pdf_file_id))

    await session.execute(
        update(ArchiveRevision)
        .where(ArchiveRevision.pdf_version_id == version_id)
        .values(pdf_version_id=None)
    )
    if archive.current_version_id is not None and int(archive.current_version_id) == version_id:
        archive.current_version_id = None
    await session.delete(version)
    await session.flush()

    file_rows: list[ArchiveFile] = []
    files_kept: list[int] = []
    for fid in dict.fromkeys(file_ids):
        still_referenced = int(
            await session.scalar(
                select(func.count())
                .select_from(ArchiveVersion)
                .where(or_(ArchiveVersion.file_id == fid, ArchiveVersion.pdf_file_id == fid))
            )
            or 0
        )
        if still_referenced > 0:
            files_kept.append(fid)
            continue
        row = await session.get(ArchiveFile, fid)
        if row is not None:
            file_rows.append(row)
    paths_to_remove = [f.storage_path for f in file_rows]
    if file_rows:
        await session.execute(
            delete(ArchiveFile).where(ArchiveFile.id.in_([int(f.id) for f in file_rows]))
        )
        await session.flush()

    driver = get_storage_driver()
    removed = 0
    for path in paths_to_remove:
        if not path:
            continue
        try:
            if driver.delete(path):
                removed += 1
        except Exception as exc:  # noqa: BLE001 - 物理文件清理失败不回滚业务
            logger.warning(
                "archive_version_file_cleanup_failed",
                extra={
                    "version_id": version_id,
                    "path": path,
                    "reason": safe_failure_text(exc),
                },
            )

    _mark_pdf_dirty_if_project(archive)

    await _audit(
        session,
        principal,
        OperationType.DELETE,
        target_type=_TARGET_VERSION,
        target_id=version_id,
        target_name=f"{archive.name} v{version_no}",
        detail={
            "action": audit_action,
            "archive_id": int(archive.id),
            "version_id": version_id,
            "version_no": version_no,
            "file_deleted": bool(file_rows),
            "files_kept": files_kept,
            "files_removed": removed,
        },
        meta=meta,
    )
    await _emit(session, int(archive.id), "version_deleted")
    logger.info(
        "archive_version_hard_deleted",
        extra={"version_id": version_id, "archive_id": int(archive.id), "action": audit_action},
    )
    return {
        "archive_id": int(archive.id),
        "version_id": version_id,
        "version_no": version_no,
        "deleted": True,
        "pending": False,
        "file_deleted": bool(file_rows),
        "files_kept": files_kept,
        "deleted_files": removed,
    }


async def _pending_versions(session: AsyncSession, archive: Archive) -> list[ArchiveVersion]:
    """Phase 97 §3.6：该档案下**所有**带「待删」标记的版本（Python 侧过滤，兼容假 session）。"""
    rows = list(
        (
            await session.scalars(
                select(ArchiveVersion).where(
                    ArchiveVersion.archive_id == int(archive.id),
                    ArchiveVersion.deleted_at.is_not(None),
                )
            )
        ).all()
    )
    return [v for v in rows if version_pending_delete(v)]


async def purge_pending_versions(
    session: AsyncSession,
    *,
    archive: Archive,
    principal: Principal,
    meta: dict[str, Any] | None = None,
) -> int:
    """Phase 97 §3.6：**审核通过** → 真删本轮「待删」的项目档案文件版本（返回条数）。

    判据是 `source_ref.pending_delete` **本身**（只有教研登记过才有）—— 因此不需要
    再叠加时间窗，也就不会误伤历史软删版本；单条失败不回滚审核结果（与材料批删同口径）。
    """
    if not is_project_archive(archive):
        return 0
    purged = 0
    for version in await _pending_versions(session, archive):
        if archive.current_version_id is not None and int(archive.current_version_id) == int(
            version.id
        ):
            continue
        try:
            await hard_delete_version(
                session,
                principal=principal,
                archive=archive,
                version=version,
                meta=meta,
                audit_action="version_delete_purged",
            )
        except Exception as exc:  # noqa: BLE001 - 单条失败不影响审核结果
            logger.warning(
                "amend_versions_purge_failed",
                extra={"version_id": int(version.id), "reason": safe_failure_text(exc)},
            )
            continue
        purged += 1
    return purged


async def restore_pending_versions(
    session: AsyncSession,
    *,
    archive: Archive,
    principal: Principal,
    meta: dict[str, Any] | None = None,
) -> int:
    """Phase 97 §3.6：审核**退回** → 撤销本轮「待删」标记（返回条数）。

    - 只清 `source_ref.pending_delete` **为真**的版本（历史软删版本一律不动）；
    - `deleted_at` 清回 `NULL`（版本重新出现在「表格清单」里），标记键从 `source_ref` 移除；
    - 写审计 `version_delete_restore`。
    """
    if not is_project_archive(archive):
        return 0
    pending = await _pending_versions(session, archive)
    restored = 0
    for version in pending:
        version.deleted_at = None
        ref = dict(version.source_ref) if isinstance(version.source_ref, dict) else {}
        ref.pop(VERSION_PENDING_DELETE_KEY, None)
        version.source_ref = ref or None
        restored += 1
    if restored:
        await session.flush()
        await _audit(
            session,
            principal,
            OperationType.UPDATE,
            target_type=_TARGET_VERSION,
            target_id=int(archive.id),
            target_name=archive.name,
            detail={
                "action": "version_delete_restore",
                "archive_id": int(archive.id),
                "restored": restored,
            },
            meta=meta,
        )
        logger.info(
            "archive_version_pending_delete_restored",
            extra={"archive_id": int(archive.id), "restored": restored},
        )
    return restored


async def _recalc_member_status_after_material_delete(
    session: AsyncSession, archive: Archive
) -> int:
    """Phase 98 §10：材料真删后重算项目档案协作人状态（返回被改写条数）。

    - 非项目档案 → 返回 `0`（维护档案没有 `archive_member` 行）；
    - 协作人（`role != 'OWNER'`）名下**还有**未作废材料 → 保持原状态；
    - 协作人已**无**未作废材料 → `status = 'pending'`；
    - 负责人（`role = 'OWNER'`）**不**自动改状态。

    「成员名下材料」口径：`maintenance_item.archive_id == archive.id`
    **且** `maintenance_item.user_id == member.user_id`。
    """
    if not is_project_archive(archive):
        return 0
    members = list(
        (
            await session.scalars(
                select(ArchiveMember).where(
                    ArchiveMember.archive_id == int(archive.id),
                    ArchiveMember.role != "OWNER",
                )
            )
        ).all()
    )
    if not members:
        return 0
    rows = await session.execute(
        select(MaintenanceItem.user_id, func.count())
        .select_from(MaintenanceItem)
        .where(
            MaintenanceItem.archive_id == int(archive.id),
            MaintenanceItem.status != STATUS_CANCELLED,
        )
        .group_by(MaintenanceItem.user_id)
    )
    live_by_user: dict[int, int] = {}
    for user_id, total in rows.all():
        if user_id is not None:
            live_by_user[int(user_id)] = int(total or 0)
    changed = 0
    for member in members:
        if live_by_user.get(int(member.user_id), 0) > 0:
            continue
        if str(member.status) == "pending":
            continue
        member.status = "pending"
        changed += 1
    if changed:
        await session.flush()
        logger.info(
            "archive_member_status_recalc_after_delete",
            extra={"archive_id": int(archive.id), "changed": changed},
        )
    return changed


def _mark_pdf_dirty_if_project(archive: Archive) -> None:
    """Phase 97 §3.3/§3.4：项目档案内容变动后置「PDF 待重生成」标记。

    维护档案的归档产物是**逐材料的 PDF**，不用 `edit_pdf_dirty`，故仅项目档案置位。
    """
    if is_project_archive(archive):
        archive.edit_pdf_dirty = True


async def _hard_delete_material(
    session: AsyncSession,
    *,
    principal: Principal,
    item: MaintenanceItem,
    archive: Archive,
    meta: dict[str, Any] | None = None,
    write_audit: bool = True,
    audit_action: str = "delete_material",
    enforce_handover: bool = True,
) -> dict[str, Any]:
    """**真删**（Phase 95 §3 抽出）：直删与「审核通过后的待删清理」共用同一份级联逻辑。

    - `write_audit=False`（Phase 96 §4.5）供「丢弃草稿」复用（丢弃只写**一条**档案级审计，
      不产生 N 条 `delete_material` 噪音）；
    - `enforce_handover=False`（**整档丢弃**用，2026-10-16）→ **跳过**「接棒 / 取消配置」整段。
      ⚠️ 这是**后端内部开关**：调用方是 `archive_service.discard_draft_archive`（整档丢弃），
      **前端不参与**（它只调 `POST /archives/{id}/discard-draft`，不传任何开关）：
      此刻档案本体马上要**物理删除**，「把配置接棒给同档案的另一份材料」**没有落点**；
    - `audit_action`（Phase 97 §3.3/§3.4）由调用方指定审计动作：
      `material_delete_direct`（直删）/ `material_delete_purged`（审核通过批删）；
    - **项目档案**内容变动后置 `edit_pdf_dirty`，供既有 PDF 重生成链消费（Phase 97 §3.3）。
    """
    entry_pk = int(item.id)
    # Phase 98 §1 + Phase 204 §B：删挂接配置的材料前先「接棒」；**找不到接棒 → 取消配置**
    #   （留档不删）后照常删材料 —— 不再 400 阻断，见 DR-015。
    # v3 §1.1（2026-10-13 用户裁决「B 档：告知，不二次确认」）：
    #   接棒**成功**时要把「配置转给了哪份材料」回传给前端提示 —— 仅此处非空；
    #   未发生转移（材料本就没挂配置 / 无接棒被取消）→ `None`：**不能**报「已转走」。
    # ⚠️ `enforce_handover=False` = **整档丢弃**（Phase 96 §4 的 discard-draft）：
    #   跳过接棒 / 取消整段。代价是这条维护配置留在库里「无材料承载」——
    #   可用 Phase 98 §13 的「修复」入口自愈（与 `clear_archives.py`「登记不动配置」同款选择）。
    successor_id = (
        await _transfer_assignment_to_successor(
            session, principal=principal, item=item, archive=archive, meta=meta
        )
        if enforce_handover
        else None
    )
    transferred_to: dict[str, Any] | None = None
    if successor_id is not None:
        # `_find_assignment_successor` 已把该行载入本 session（identity map），
        # 此处只是取回同一对象，**不产生新查询**。
        successor_item = await session.get(MaintenanceItem, int(successor_id))
        transferred_to = {
            "item_id": int(successor_id),
            "title": getattr(successor_item, "title", None),
        }
    # 1) 内容版本与归档 PDF 链：revision → archive_version → archive_file
    revisions = (
        (
            await session.scalars(
                select(ArchiveRevision).where(
                    ArchiveRevision.maintenance_item_id == entry_pk
                )
            )
        ).all()
    )
    pdf_version_ids = [int(r.pdf_version_id) for r in revisions if r.pdf_version_id]
    versions: list[ArchiveVersion] = []
    if pdf_version_ids:
        versions = list(
            (
                await session.scalars(
                    select(ArchiveVersion).where(ArchiveVersion.id.in_(pdf_version_ids))
                )
            ).all()
        )
    file_ids: set[int] = set()
    for v in versions:
        file_ids.add(int(v.file_id))
        if v.pdf_file_id:
            file_ids.add(int(v.pdf_file_id))
    file_rows: list[ArchiveFile] = []
    if file_ids:
        file_rows = list(
            (await session.scalars(select(ArchiveFile).where(ArchiveFile.id.in_(file_ids)))).all()
        )
    # 2) 附件（软删与否都物理清理）—— Phase 98 §11：并集两条锚点
    #    · 材料锚点：`maintenance_item_id == item.id`
    #    · 实例锚点：`instance_id == item.form_instance_id` 且 `maintenance_item_id IS NULL`
    attachment_conds = [ArchiveFormAttachment.maintenance_item_id == entry_pk]
    if item.form_instance_id:
        attachment_conds.append(
            and_(
                ArchiveFormAttachment.instance_id == int(item.form_instance_id),
                ArchiveFormAttachment.maintenance_item_id.is_(None),
            )
        )
    attachments = (
        (
            await session.scalars(
                select(ArchiveFormAttachment).where(or_(*attachment_conds))
            )
        ).all()
    )
    # 3) 在线表格实例（Phase 72：每份材料一份独立实例）
    instance_ids = [int(item.form_instance_id)] if item.form_instance_id else []
    form_pdfs: list[ArchiveFormPdf] = []
    if instance_ids:
        form_pdfs = list(
            (
                await session.scalars(
                    select(ArchiveFormPdf).where(
                        ArchiveFormPdf.instance_id.in_(instance_ids)
                    )
                )
            ).all()
        )
    # Phase 98 §11：`archive_file` 的物理路径要等「引用检查」之后才决定是否进删除集
    paths_to_remove: list[str] = [a.storage_path for a in attachments]
    paths_to_remove += [p.storage_path for p in form_pdfs]

    # 4) DB 级联删除（按 FK 依赖顺序；单事务）
    for obj in attachments:
        await session.delete(obj)
    if instance_ids:
        await session.execute(
            delete(ArchiveFormPdf).where(ArchiveFormPdf.instance_id.in_(instance_ids))
        )
        await session.execute(
            delete(ArchiveFormData).where(ArchiveFormData.instance_id.in_(instance_ids))
        )
        await session.execute(
            delete(ArchiveFormInstance).where(ArchiveFormInstance.id.in_(instance_ids))
        )
    for r in revisions:
        await session.delete(r)
    for v in versions:
        await session.delete(v)
    # Phase 98 §11：先落库删版本，再逐条查 `archive_version` 的 `file_id` / `pdf_file_id`
    # 两列 —— 仍被别的版本引用则**保留物理文件**（只解除本材料的版本链）。
    await session.flush()
    deletable_file_ids: set[int] = set()
    files_kept: list[int] = []
    for fid in sorted(file_ids):
        still_referenced = int(
            await session.scalar(
                select(func.count())
                .select_from(ArchiveVersion)
                .where(or_(ArchiveVersion.file_id == fid, ArchiveVersion.pdf_file_id == fid))
            )
            or 0
        )
        if still_referenced > 0:
            files_kept.append(fid)
            continue
        deletable_file_ids.add(fid)
    if deletable_file_ids:
        await session.execute(
            delete(ArchiveFile).where(ArchiveFile.id.in_(sorted(deletable_file_ids)))
        )
    paths_to_remove += [f.storage_path for f in file_rows if int(f.id) in deletable_file_ids]
    # 档案「当前版本」指向被删版本 → 置 NULL（下次提交自动重建）
    if archive.current_version_id is not None and int(
        archive.current_version_id
    ) in pdf_version_ids:
        archive.current_version_id = None
    await session.delete(item)
    await session.flush()

    # 5) 物理文件（flush 成功后删；失败只记日志，不阻断响应）
    driver = get_storage_driver()
    removed = 0
    pending_paths: list[str] = []
    for path in paths_to_remove:
        if not path:
            continue
        try:
            if driver.delete(path):
                removed += 1
        except Exception as exc:  # noqa: BLE001 - 物理文件清理失败不回滚业务
            pending_paths.append(path)
            logger.warning(
                "maintenance_material_file_cleanup_failed",
                extra={"entry_id": entry_pk, "path": path, "reason": safe_failure_text(exc)},
            )

    _mark_pdf_dirty_if_project(archive)
    # Phase 98 §10：协作人已无未作废材料 → 状态退回 `pending`（负责人不动）
    await _recalc_member_status_after_material_delete(session, archive)

    if write_audit:
        await _audit(
            session,
            principal,
            OperationType.DELETE,
            target_type=_TARGET_ENTRY,
            target_id=entry_pk,
            target_name=f"{archive.name} {item.title or ''}".strip(),
            detail={
                "action": audit_action,
                "revisions": len(revisions),
                "attachments": len(attachments),
                "pdf_versions": len(versions),
                "files_removed": removed,
                "files_kept": files_kept,
            },
            meta=meta,
        )
    await _emit(session, int(archive.id), "entry_deleted")
    logger.info(
        "maintenance_material_deleted",
        extra={
            "entry_id": entry_pk,
            "archive_id": int(archive.id),
            "revisions": len(revisions),
            "attachments": len(attachments),
            "pdf_versions": len(versions),
            "files_removed": removed,
        },
    )
    return {
        "entry_id": entry_pk,
        "archive_id": int(archive.id),
        "deleted_revisions": len(revisions),
        "deleted_attachments": len(attachments),
        "deleted_pdf_versions": len(versions),
        "deleted_files": removed,
        # Phase 163：物理删除失败的对象数（DB 已删、盘上还在，留给清理脚本兜）
        "files_pending": len(pending_paths),
        # v3 §1.1：**仅接棒真发生**时非空（`{"item_id", "title"}`），
        # 前端据此提示「关联维护配置已转至〈材料名〉」；否则为 `None`。
        "transferred_to": transferred_to,
    }


async def _entry_reads(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    items: list[MaintenanceItem],
) -> list[dict[str, Any]]:
    if not items:
        return []
    item_ids = [int(i.id) for i in items]
    # Phase 100 §2/§3：当前人在**本项目档案**里的成员身份（一次查询，循环内复用）。
    _member_role, _member_confirmed = await project_member_read_scope(
        session, principal, archive
    )
    _is_contributor = _member_role == "CONTRIBUTOR"
    # Phase 130 §A3：本档案**当前**「归档后修改」轮次锚点（一次查询，循环内复用）——
    # 供 `delete_mode` / `can_delete` 判「本轮新增」（命中 → `draft_direct` 直接删）。
    # `material_delete_mode` 是纯函数、不查库，故必须在调用方算好传进去。
    _current_amend_round = await current_amend_round_id(session, archive)
    counts: dict[int, int] = {}
    for _item_id, _total in (
        await session.execute(
            select(ArchiveRevision.maintenance_item_id, func.count(ArchiveRevision.id))
            .where(ArchiveRevision.maintenance_item_id.in_(item_ids))
            .group_by(ArchiveRevision.maintenance_item_id)
        )
    ).all():
        if _item_id is not None:
            counts[int(_item_id)] = int(_total)
    latest_rows = (
        (
            await session.execute(
                select(ArchiveRevision)
                .where(ArchiveRevision.maintenance_item_id.in_(item_ids))
                .order_by(
                    ArchiveRevision.maintenance_item_id.asc(),
                    ArchiveRevision.revision_no.desc(),
                )
            )
        )
        .scalars()
        .all()
    )
    latest: dict[int, ArchiveRevision] = {}
    latest_submit: dict[int, ArchiveRevision] = {}  # Phase 73：最新 submit 版本（提交人取这里）
    latest_pdf: dict[int, ArchiveRevision] = {}  # 最近一次有归档 PDF 的版本（保存草稿不覆盖它）
    submit_counts: dict[int, int] = {}
    for row in latest_rows:
        if row.maintenance_item_id is not None:
            latest.setdefault(int(row.maintenance_item_id), row)
            if str(row.change_type) == CHANGE_SUBMIT:
                latest_submit.setdefault(int(row.maintenance_item_id), row)
                submit_counts[int(row.maintenance_item_id)] = (
                    submit_counts.get(int(row.maintenance_item_id), 0) + 1
                )
            if row.pdf_version_id:
                latest_pdf.setdefault(int(row.maintenance_item_id), row)

    creator_ids = [int(r.created_by) for r in latest.values() if r.created_by]
    creator_ids += [int(r.created_by) for r in latest_submit.values() if r.created_by]
    labels = await user_repository.user_labels(session, sorted(set(creator_ids)))
    owner_labels = await user_repository.user_labels(session, [int(i.user_id) for i in items])

    # Phase 74 §3.3：材料列表的**展开行**要显示「附件数」—— 一次分组计数，避免 N+1。
    # 只数未软删的（口径与 `list_entry_attachments` 默认一致）。
    attach_counts: dict[int, int] = {}
    for _item_id, _total in (
        await session.execute(
            select(
                ArchiveFormAttachment.maintenance_item_id,
                func.count(ArchiveFormAttachment.id),
            )
            .where(
                ArchiveFormAttachment.maintenance_item_id.in_(item_ids),
                ArchiveFormAttachment.deleted_at.is_(None),
            )
            .group_by(ArchiveFormAttachment.maintenance_item_id)
        )
    ).all():
        if _item_id is not None:
            attach_counts[int(_item_id)] = int(_total)

    # Phase 91 §2.4.1：协作人状态列 —— 按 (archive_id, user_id) 一次批量取 ArchiveMember（非 N+1）；
    # 维护档案无 ArchiveMember → 查不到行，三字段回落 None。
    member_rows = (
        (
            await session.execute(
                select(ArchiveMember).where(
                    ArchiveMember.archive_id == int(archive.id),
                    ArchiveMember.user_id.in_([int(i.user_id) for i in items]),
                )
            )
        )
        .scalars()
        .all()
    )
    member_by_user: dict[int, ArchiveMember] = {int(m.user_id): m for m in member_rows}

    project_current_pdf = getattr(archive, "current_version_id", None)
    rows: list[dict[str, Any]] = []
    for item in items:
        rev: ArchiveRevision | None = latest.get(int(item.id))
        owner = owner_labels.get(int(item.user_id), (None, None))
        creator = (
            labels.get(int(rev.created_by), (None, None))
            if rev is not None and rev.created_by
            else (None, None)
        )
        # Phase 65：能力字段的公共输入（状态 / 可写 / 版本数）
        status = entry_status(item)
        writable = can_write_entry(principal, item, archive)
        revision_count = int(counts.get(int(item.id), 0) or 0)
        # Phase 100 §3：行级「是否看得到内容」——
        # 项目档案成员对本档案各材料都有元数据；协作人对**别人**的材料只能看元数据
        # （材料名 / 编号 / 状态），预览 / 下载 / 修改 / 删除一律关闭。
        _row_readable = bool(can_read_entry(principal, item, archive) or _member_role is not None)
        _other_member_material = _is_contributor and int(item.user_id) != int(
            principal.user_id
        )
        member_confirmed_self = bool(
            _member_confirmed
            and is_project_archive(archive)
            and int(item.user_id) == int(principal.user_id)
        )
        # Phase 73 §3.1：最近提交人（最新 submit 版本的 created_by）
        submit_rev = latest_submit.get(int(item.id))
        submitter = (
            labels.get(int(submit_rev.created_by), (None, None))
            if submit_rev is not None and submit_rev.created_by
            else None
        )
        # Phase 91 §2.4.1：该材料归属人对应的协作人记录（无 → None）
        member = member_by_user.get(int(item.user_id))
        # Phase 73：状态闸门（归档后本人只读，能力位与后端 403 行为一致）
        state_editable, _state_reason = can_edit_maintenance_material(
            principal, item, archive=archive, member_confirmed=_member_confirmed
        )
        if _other_member_material:
            # 协作人看别人材料：内容类能力位全关（只留元数据）。
            state_editable = False
            _state_reason = "member_scope"
        # Phase 78 §8.2-4：**能力位必须与后端行为一致**，否则会出现「按钮能点但 403」
        # 或「改动绕过审核」。Phase 78 §2.3 让归档 + 管理员 `state_editable=True`
        # （→ 可改内容、首次保存自动进「修改中」），但**只应开放 `can_edit` 这条路**：
        #   - `can_submit` / `can_finalize`：归档态非超管的**材料级提交**被 403（§8.2-2），
        #     能力位同步为 False；
        #   - `can_restore` / `can_manage_attachments`：归档后回退 / 附件改动同样会改内容，
        #     必须走审核 → 对**「尚未进修改中」的管理员**关闭（超管 /「修改中」申请人
        #     沿用 Phase 73 既有能力，不回归）。
        archived_submit_blocked = archive_is_archived(archive) and not principal.is_super
        archived_side_write_blocked = archived_edit_write_blocked(principal, archive)
        # Phase 154 §1.1：档案审核中 → **行级写类能力位一律关闭**（含超管）：
        # `can_edit` / `can_rename` 经 `state_editable=False` 已关闭；
        # 这里补 `can_manage_attachments` / `can_delete` 两条**不读 `state_editable`** 的路径，
        # 否则会出现「材料只读、但还能删 / 还能传附件」的分叉。
        review_blocked = archive_in_review(archive)
        # Phase 92 §7：项目档案的材料**不提供**材料级提交（整档由负责人走）——
        # 能力位与 `submit_archive_entry` 的 400 同步为 False，前端不渲染「提交」。
        project_submit_blocked = is_project_archive(archive)
        # Phase 192：材料预览目标与整档 PDF **拆分语义** —— 项目档材料行此前把
        # `archive.current_version_id` 当成「自己的 PDF」回填进 `pdf_version_id`，
        # 前端 `previewRow()` 又优先读它，导致新建材料一预览就串到整档 PDF
        # （看到其它材料内容）。现拆出独立字段，预览只认**当前材料自己的目标**：
        #   - `entry_pdf_version_id`：材料自己的最新归档 PDF（没有就是没有，不回落）；
        #   - `archive_pdf_version_id`：项目整档当前 PDF（沿用旧回落的可见性口径，
        #     仅作信息下发；协作人受限视角仍为 None）；
        #   - `preview_kind`：预览目标类型，判定顺序固定——
        #     自身 PDF → 在线表格实例 → 文件材料附件 → none（与前端旧三分支一致）；
        #   - `preview_target_id`：对应目标 ID（PDF 版本 / 实例 / 材料本身）；
        #   - `pdf_version_id`：**保留旧语义**（自身 PDF，项目档负责人回落整档），
        #     仅供下载兼容 —— 前端预览不得再读它（禁止整档 PDF 顶替材料预览）。
        row_entry_pdf_rev = latest_pdf.get(int(item.id))
        row_entry_pdf_id = (
            row_entry_pdf_rev.pdf_version_id if row_entry_pdf_rev is not None else None
        )
        row_entry_pdf = int(row_entry_pdf_id) if row_entry_pdf_id else None
        row_archive_pdf = (
            int(project_current_pdf)
            if is_project_archive(archive)
            and isinstance(project_current_pdf, int)
            and project_current_pdf > 0
            and not _is_contributor
            and not _other_member_material
            else None
        )
        _attach_total = int(attach_counts.get(int(item.id), 0) or 0)
        if row_entry_pdf is not None:
            preview_kind, preview_target_id = "entry_pdf", row_entry_pdf
        elif item.form_instance_id is not None:
            preview_kind, preview_target_id = "form_instance", int(item.form_instance_id)
        elif _attach_total > 0:
            preview_kind, preview_target_id = "material_file", int(item.id)
        else:
            preview_kind, preview_target_id = "none", None
        if _other_member_material or not _row_readable:
            preview_blocked_reason = "无权预览该材料内容"
        elif preview_kind == "none":
            # 成因二分（与前端提示口径一致）：有表没填 vs 文件材料没传
            preview_blocked_reason = (
                "该材料还没有上传文件" if item.form_id is None else "该材料尚未填写内容"
            )
        else:
            preview_blocked_reason = None
        rows.append(
            {
                "entry_id": int(item.id),
                "archive_id": int(archive.id),
                "archive_no": archive.archive_no,
                "form_id": item.form_id,
                "form_instance_id": item.form_instance_id,
                "year": int(item.year),
                "term": int(item.term),
                "status": status,
                "raw_status": str(item.status),
                "deadline": item.deadline,
                "remark": item.remark,
                # Phase 72「材料化」：材料名 / 编号 / 提交次数 / 最近提交时间
                "title": item.title,
                "entry_no": item.entry_no,
                "submit_count": int(submit_counts.get(int(item.id), 0) or 0),
                "submitted_at": item.submitted_at,
                # Phase 73 §3.1 + Phase 91 §2.3.2：已提交 → 最新 submit 版本操作人；
                # 未提交 → **回落材料归属人**（材料有内容就不该显示「未提交」）。
                "submitted_by": (
                    int(submit_rev.created_by)
                    if submit_rev is not None and submit_rev.created_by
                    else int(item.user_id)
                ),
                "submitted_by_name": (submitter[1] if submitter else None) or owner[1],
                # Phase 91 §2.4.1：协作人状态（维护档案无成员 → 三字段全 None）
                "member_id": int(member.id) if member is not None else None,
                "member_name": owner[1] if member is not None else None,
                "member_status": str(member.status) if member is not None else None,
                # Phase 105 §四.5：**负责人不显示「未确认」** —— 前端要能区分 OWNER / CONTRIBUTOR，
                # 故把角色一并下发（维护档案无成员 → None）。
                "member_role": str(member.role) if member is not None else None,
                "user_id": int(item.user_id),
                "user_name": owner[1],
                "revision_count": int(counts.get(int(item.id), 0) or 0),
                "current_revision_no": int(rev.revision_no) if rev is not None else None,
                "current_revision_id": int(rev.id) if rev is not None else None,
                "current_revision_at": rev.created_at if rev is not None else None,
                "current_revision_by": rev.created_by if rev is not None else None,
                "current_revision_by_name": creator[1],
                # Phase 105：项目档案的材料 PDF 是**档案级**的（整档提交生成
                # `archive.current_version_id`），材料 revision 只有 save 版本，
                # 因此 `pdf_version_id` 天然为空。负责人 / 管理员在材料行下载时应
                # 回落到整档当前版本；协作人不得借这条回落下载包含别人材料的整档 PDF。
                "pdf_version_id": (
                    int(latest_pdf[int(item.id)].pdf_version_id)
                    if int(item.id) in latest_pdf
                    else int(project_current_pdf)
                    if is_project_archive(archive)
                    and isinstance(project_current_pdf, int)
                    and project_current_pdf > 0
                    and not _is_contributor
                    and not _other_member_material
                    else None
                ),
                # Phase 192：预览目标拆分（判定顺序见上方注释）。
                # `preview_kind ∈ {entry_pdf, form_instance, material_file, none}`；
                # 材料预览只准用 `preview_kind/preview_target_id`，`pdf_version_id`
                # 仅供下载兼容（项目档负责人回落整档 PDF 的行为保持不变）。
                "entry_pdf_version_id": row_entry_pdf,
                "archive_pdf_version_id": row_archive_pdf,
                "preview_kind": preview_kind,
                "preview_target_id": preview_target_id,
                "preview_blocked_reason": preview_blocked_reason,
                # Phase 65 能力字段：前端**只按这些字段**显隐按钮，不再用角色名 / 权限码拼判断。
                # Phase 68：维护档案**没有锁定** —— `finalized` 仍可编辑，保存 / 回退会自动回落到
                # `draft`，故可编辑集合 = (draft, finalized)。附件不再要求「有在线表格实例」，
                # 仅附件型年度也能上传 / 管理附件。
                "can_edit": can_edit_entry(item) and writable and state_editable,
                # Phase 81：**改名**（材料名列点击）不是「内容保存」—— 归档后它与回退 / 附件
                # 同属「编辑类写入」，必须先进「修改中」（归档 PDF 在提交时已烙入材料名，
                # 随意改名会让「名字 ↔ 归档产物」失配）。故独立成位，前端改名入口只读它。
                "can_rename": (
                    can_edit_entry(item)
                    and writable
                    and state_editable
                    and not archived_side_write_blocked
                ),
                # Phase 72：提交 = 「submit 版本 + PDF」，可多次；「确认完成」按钮语义升级为提交
                # Phase 73：能力位与状态闸门（can_edit_maintenance_material）对齐
                # Phase 78 §8.2-2：归档态非超管的材料级提交被 403 → 能力位同步为 False
                # Phase 92 §7：项目档案材料级提交恒 False（整档由负责人提交）
                "can_submit": (
                    can_edit_entry(item)
                    and writable
                    and state_editable
                    and revision_count >= 1
                    and not archived_submit_blocked
                    and not project_submit_blocked
                ),
                "can_finalize": (
                    can_edit_entry(item)
                    and writable
                    and state_editable
                    and revision_count >= 1
                    and not archived_submit_blocked
                    and not project_submit_blocked
                ),
                "can_cancel": can_cancel_entry(principal, item, archive, status),
                # 「撤销取消」只对已作废年度有意义（`finalized` 无需重开）
                "can_reopen": can_reopen_entry(principal, item, archive)
                and status == STATUS_CANCELLED,
                # Phase 78 §8.2-4：归档后回退 / 附件改动同样会改内容 → 未进「修改中」的管理员关闭
                "can_restore": (
                    status != STATUS_CANCELLED
                    and writable
                    and state_editable
                    and revision_count >= 1
                    and _restore_review_available(principal, archive)
                ),
                # Phase 149：附件上传统一走 `upload_entry_attachment`，其写闸只看
                # `can_write_entry` + 档案归档态，不要求材料内容可编辑。因此未归档时
                # 教研/学院管理员也应有附件能力（此前误挂 `state_editable`，被挡成 403 /
                # 按钮不渲染）。归档后仍须先进「修改中」，确认后的协作人仍锁自己的材料。
                "can_manage_attachments": (
                    writable
                    and status != STATUS_CANCELLED
                    and not archived_side_write_blocked
                    and not review_blocked
                    and not member_confirmed_self
                    and not _other_member_material
                ),
                # Phase 73 §5.4：删除能力位（真删不可恢复；前端二次确认后调 DELETE）
                # Phase 90 §2.7.3：项目档案归档后与删除闸门**同向**（学院档 / 「修改中」申请人以外为 false）
                "can_delete": (
                    False
                    if _other_member_material or review_blocked
                    else _delete_capability(
                        principal,
                        item,
                        archive,
                        member_confirmed=_member_confirmed,
                        current_amend_round_id=_current_amend_round,
                    )
                ),
                "delete_mode": (
                    MATERIAL_DELETE_DENY
                    if _other_member_material or review_blocked
                    else delete_mode_for_entry(
                        principal,
                        item,
                        archive,
                        member_confirmed=_member_confirmed,
                        current_amend_round_id=_current_amend_round,
                    )
                ),
                # Phase 100 §3：**行级**预览 / 下载能力位（前端只读它显隐按钮）。
                # 协作人看**其他成员**材料 → 双双 False；其余按可读性放行。
                # ⚠️ 协作人**已确认**后自己的材料仍可预览 / 下载（只锁编辑 / 删除）。
                # Phase 192：`can_preview` 还要求**有预览目标**——`preview_kind=none`
                # （新材料没填 / 文件材料没传）时置 False，前端不再渲染预览按钮，
                # 也绝不允许拿整档 PDF 或任何不属于该材料的内容顶替。
                "can_preview": bool(
                    _row_readable
                    and not _other_member_material
                    and preview_kind != "none"
                ),
                "can_download": bool(_row_readable and not _other_member_material),
                # Phase 100 §2：只读原因码下发（`member_confirmed` / `member_scope`）。
                "readonly_reason": _state_reason,
                # Phase 74 §3.3：展开行「附件数」（未软删计数；一次分组查询，无 N+1）
                "attachment_count": int(attach_counts.get(int(item.id), 0) or 0),
                # 2026-12-23：表29 佐证行标记（`evidence`）—— 前端据此把该行上传入口
                # 改成「只收压缩包」并放开「下载」；其余行恒为 `None`（不改变既有消费方）。
                "entry_purpose": (
                    ENTRY_PURPOSE_EVIDENCE
                    if item.form_id is None and (item.title or "").strip() == EVIDENCE_TITLE
                    else None
                ),
            }
        )
    return rows


# --------------------------------------------------------------------------- #
# 版本
# --------------------------------------------------------------------------- #
async def _next_revision_no(session: AsyncSession, item_id: int) -> int:
    current = (
        await session.execute(
            select(func.coalesce(func.max(ArchiveRevision.revision_no), 0)).where(
                ArchiveRevision.maintenance_item_id == int(item_id)
            )
        )
    ).scalar_one()
    return int(current or 0) + 1


def _attachment_scope_conditions(item: MaintenanceItem) -> list[Any]:
    """年度附件定位条件（Phase 68）：以年度记录为主，有在线实例时**兼容**实例维度。

    ⚠️ 不能写成 `instance_id == item.form_instance_id`：`form_instance_id` 为 None 时
    `== None` 会渲染成 `instance_id IS NULL`，把**别的**「仅附件型」年度的附件也捞进来。
    """
    conditions: list[Any] = [ArchiveFormAttachment.maintenance_item_id == int(item.id)]
    if item.form_instance_id is not None:
        conditions.append(ArchiveFormAttachment.instance_id == int(item.form_instance_id))
    return conditions


async def _build_attachment_manifest(
    session: AsyncSession, *, item: MaintenanceItem
) -> list[dict[str, Any]]:
    """附件清单快照（含软删标记，回退才能还原当时附件）。"""
    rows = (
        (
            await session.execute(
                select(ArchiveFormAttachment)
                .where(or_(*_attachment_scope_conditions(item)))
                .order_by(ArchiveFormAttachment.id.asc())
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "attachment_id": int(row.id),
            "field_key": row.field_key,
            "file_name": row.file_name,
            "file_size": int(row.file_size or 0),
            # 本期不回读存储对象算 sha256（避免每次保存都做一遍 IO），保留键以便后续补齐
            "sha256": None,
            "deleted": row.deleted_at is not None,
        }
        for row in rows
    ]


async def _write_entry_data(
    session: AsyncSession, *, principal: Principal, item: MaintenanceItem, content: dict[str, Any]
) -> None:
    """把内容同步到在线表格（实例存在时），保证 PDF 与页面一致。"""
    if item.form_instance_id is None:
        return
    row = (
        await session.execute(
            select(ArchiveFormData).where(
                ArchiveFormData.instance_id == int(item.form_instance_id)
            )
        )
    ).scalar_one_or_none()
    if row is None:
        session.add(
            ArchiveFormData(
                instance_id=int(item.form_instance_id),
                content=copy.deepcopy(content),
                updated_by=principal.user_id,
            )
        )
    else:
        row.content = copy.deepcopy(content)
        row.updated_by = principal.user_id
    await session.flush()


async def _current_content(session: AsyncSession, item: MaintenanceItem) -> dict[str, Any]:
    """取该年度记录当前在线表格内容（附件类 revision 也要带完整内容快照）。"""
    if item.form_instance_id is None:
        return {}
    row = (
        await session.execute(
            select(ArchiveFormData).where(
                ArchiveFormData.instance_id == int(item.form_instance_id)
            )
        )
    ).scalar_one_or_none()
    if row is None or not isinstance(row.content, dict):
        return {}
    return copy.deepcopy(row.content)


async def record_entry_revision(
    session: AsyncSession,
    *,
    principal: Principal,
    item: MaintenanceItem,
    archive: Archive,
    content: dict[str, Any] | None,
    change_type: str = CHANGE_SAVE,
    note: str | None = None,
    generate_pdf: bool = True,
    meta: dict[str, Any] | None = None,
    title: str | None = None,
    entry_no: str | None = None,
    pdf_name_hint: str | None = None,
) -> ArchiveRevision:
    """新增一条内容版本（**不覆盖历史**）。

    **Phase 129（DR-008）**：提交**不再生成归档 PDF** ——「归档件」从"固定快照"改为
    "**按当前内容渲染的视图**"，由读路径 `form_pdf_service.render_instance_pdf`
    即时渲染（Redis 缓存 + 并发闸）。因此 `revision.pdf_version_id` 对新数据**恒为 None**；
    参数 `generate_pdf` 保留签名但语义降级为**无操作**。
    留痕仍在 `revision.content_json`（完整内容快照，**不变**）。

    Phase 72：`title` / `entry_no` / `pdf_name_hint` 为提交时的材料名 / 编号（文件名）快照。

    `content=None` 表示快照当前在线表格内容（附件类 revision），
    保证任何版本都能独立还原「当时的内容 + 当时的附件」。
    调用方负责权限与可编辑性校验。
    """
    # Phase 91 §2.3.1：首次落内容即补材料编号（幂等，已有编号不覆盖）；
    # submit 路径传了 entry_no=，本调用对它是幂等空操作。
    await ensure_entry_no(session, item)
    payload = (
        copy.deepcopy(content) if isinstance(content, dict) else await _current_content(session, item)
    )
    manifest = await _build_attachment_manifest(session, item=item)
    revision = ArchiveRevision(
        archive_id=int(archive.id),
        maintenance_item_id=int(item.id),
        revision_no=await _next_revision_no(session, int(item.id)),
        change_type=change_type,
        title=(str(title).strip() or None) if title else None,
        entry_no=(str(entry_no).strip() or None) if entry_no else None,
        content_json=payload,
        attachment_manifest_json=manifest,
        created_by=principal.user_id,
        note=note,
        created_at=dt.datetime.now(tz=dt.UTC),
    )
    session.add(revision)
    await session.flush()

    # Phase 129（DR-008）：提交**不再生成归档 PDF** ——
    # 「归档件」从"固定快照"改为"**按当前内容渲染的视图**"，由读路径
    # `form_pdf_service.render_instance_pdf` 即时渲染（Redis 缓存 + 并发闸）。
    # 因此 `revision.pdf_version_id` 对**新数据恒为 None**；留痕仍在
    # `revision.content_json`（完整内容快照，不变）。
    # ⚠️ 存量（27 条 `pdf_version_id` + 149 条 `archive_form_pdf`）与其**解链逻辑保留不动**。
    # ⚠️ 参数 `generate_pdf` 保留签名（调用方未改），本批起语义降级为**无操作**。
    _ = generate_pdf

    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_type=_TARGET_REVISION,
        target_id=int(revision.id),
        target_name=f"{archive.name} v{revision.revision_no}",
        detail={
            "archive_id": int(archive.id),
            "entry_id": int(item.id),
            "revision_no": int(revision.revision_no),
            "change_type": change_type,
            "attachments": len(manifest),
            "pdf_version_id": revision.pdf_version_id,
        },
        meta=meta,
    )
    return revision


async def save_archive_entry(
    session: AsyncSession,
    *,
    principal: Principal,
    entry_id: int,
    content: dict[str, Any] | None,
    note: str | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """**直接保存**（Phase 72：保存 ≠ 提交）。

    写内容 + 新增一条 `save` revision，**不生成 PDF** —— 归档 PDF 只在「提交」时产生
    （Phase 72 §2 决策 1）。响应里 `pdf_version_id` 恒为 `null`。
    """
    item, archive = await _load_entry(session, entry_id)
    if not can_write_entry(principal, item, archive):
        raise forbidden("无权限修改该材料", ErrorCode.PERMISSION_DENIED)
    editable, reason = can_edit_maintenance_material(principal, item, archive=archive)
    if not editable and reason == "maintenance_cancelled":
        raise bad_request(
            "已作废的材料不可编辑，请联系管理员撤销取消", ErrorCode.INVALID_PARAMETER
        )
    # Phase 154 §1.2：**服务层兜底** —— 档案审核中，能力位之外直接调服务也必须 403。
    # 只改能力位不够：旧前端 / 直连 API 都能绕过去写内容。
    if not editable and reason == READONLY_ARCHIVE_REVIEWING:
        raise forbidden(
            "档案正在审核中，当前不可修改；请等待审核结果，退回后再修改",
            ErrorCode.FORBIDDEN,
        )
    if not editable and reason == "maintenance_archived":
        raise forbidden(
            "档案已归档，本人不可直接修改；如需变更请联系教研/学院管理员",
            ErrorCode.FORBIDDEN,
        )
    if not editable:
        raise bad_request("当前状态不可编辑", ErrorCode.INVALID_PARAMETER)
    payload = content if isinstance(content, dict) else {}
    await _write_entry_data(session, principal=principal, item=item, content=payload)
    _mark_pdf_dirty_if_project(archive)
    await session.flush()
    # Phase 78 §2.4（口径 (B)：直接修改、改完的版本走审核）：
    # **已归档**档案上的保存 = 「修改中」的起点 —— 首次保存即置
    # `review_kind=ARCHIVE_AMEND_DRAFT`（复用 phase37/45 两段式），不再要求先「申请修改」。
    # 之后由申请人调 `POST /archives/{id}/amend-submit` 提交审核，**通过才生效**。
    # 未归档档案保持原行为（不动 review_kind / status）。
    if archive_is_archived(archive):
        # Phase 98 §6：首次保存即落 amend 起点记录（作用域锚点，幂等）
        await _ensure_amend_draft_started(session, principal, archive)
    revision = await record_entry_revision(
        session,
        principal=principal,
        item=item,
        archive=archive,
        content=payload,
        change_type=CHANGE_SAVE,
        note=note,
        meta=meta,
        generate_pdf=False,
    )
    if item.status not in (STATUS_DRAFT, STATUS_REJECTED):
        # Phase 105 §六：**已退回（`rejected`）的材料不得被保存打回草稿** —— 退回是审核的
        # 既成事实，编辑 / 保存后仍显示「已退回」，**只有重新提交**才转 `finalized`。
        # 其余状态（`finalized` 等）沿用 Phase 68 口径：保存即回落 `draft`。
        # Phase 110 归属 —— 材料自身动作：归档后保存打回 draft（★ 与同步器对撞处，靠 Phase 110 豁免 2 保住）
        item.status = STATUS_DRAFT
        await session.flush()
    await _emit(session, int(archive.id), "entry_saved")
    return {
        "entry_id": int(item.id),
        "archive_id": int(archive.id),
        "status": entry_status(item),
        "revision_no": int(revision.revision_no),
        "revision_id": int(revision.id),
        "pdf_version_id": None,
    }


async def submit_archive_entry(
    session: AsyncSession,
    *,
    principal: Principal,
    entry_id: int,
    title: str | None = None,
    note: str | None = None,
    by: str = "manual",
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """**提交材料**（Phase 72 §6.2）：落 `submit` 版本 + 生成归档 PDF，**可多次提交**。

    - `status` 只表示「有没有提交过」：提交后 `finalized`，仍可再次提交
      （每次一条 `submit` revision + 一份新 PDF，历史全留）；
    - `entry_no` / `title` 留空时自动生成（`{表名}-{工号}-{yyyyMMdd-HHmm}`），生成后不回改；
    - `by='auto'` 供到期自动提交复用；维护档案**不进审核链**（§2 决策 5）。
    """
    from app.services import system_config_service

    item, archive = await _load_entry(session, entry_id)
    # Phase 92 §7：项目档案的材料**不能单独提交** —— 整档提交由负责人走
    # `owner_submit_project` / `submit_archive`（闸门 = 协作人全部 ready）。
    if is_project_archive(archive):
        raise bad_request(
            "项目档案的材料由负责人整档提交，不能单独提交",
            ErrorCode.INVALID_PARAMETER,
        )
    # Phase 154 §1.2：审核中不得提交材料 —— 提交会落 submit 版本 + 重建 PDF，
    # 等于在审核期间改掉被审对象。自动提交（by='auto'）同样挡。
    if archive_in_review(archive):
        raise forbidden(
            "档案正在审核中，当前不可提交；请等待审核结果，退回后再操作",
            ErrorCode.FORBIDDEN,
        )
    if not can_write_entry(principal, item, archive):
        raise forbidden("无权限提交该材料", ErrorCode.PERMISSION_DENIED)
    if by == "auto":
        # 到期自动提交（§6.5）：必然发生在截止后，**跳过截止闸门**；
        # 作废材料仍然拒绝（扫描条件也不会选中它，双保险）。
        if entry_status(item) == STATUS_CANCELLED:
            raise bad_request("已作废的材料不可提交", ErrorCode.INVALID_PARAMETER)
    else:
        # 先按编辑权给出**精确**原因（顺序关键：归档闸放在其后，否则本人会被误导向
        # 「点『提交修改』」——而本人根本没有该入口）。
        editable, reason = can_edit_maintenance_material(principal, item, archive=archive)
        if not editable and reason == "maintenance_cancelled":
            raise bad_request("已作废的材料不可提交，请联系管理员撤销取消", ErrorCode.INVALID_PARAMETER)
        if not editable and reason == "maintenance_archived":
            # 本人（负责人）/ 无关人：归档后只读，材料级提交同样挡回
            raise forbidden(
                "档案已归档，不能直接提交；如需变更请联系教研/学院管理员",
                ErrorCode.FORBIDDEN,
            )
        if not editable:
            raise bad_request("当前状态不可提交", ErrorCode.INVALID_PARAMETER)
        # Phase 78 §8.2-2：归档态下材料级「提交」会**直接生成 submit 版本 = 绕开审核**
        # （能编辑的管理员也只应「改内容」，改动由**填报页**的「提交审核 / 提交」走
        #  `amend-submit` → 学院审核（有审核人）/ 免审直通（无审核人）→ 才生效）。
        # Phase 83 §2.3：提交入口已从档案详情迁到**填报页**，故文案不再指详情页。
        # 超管沿用 Phase 52「自由修改、免审」口径。
        if not principal.is_super and str(
            getattr(archive.status, "value", archive.status)
        ) == str(ArchiveStatus.ARCHIVED):
            raise forbidden(
                "档案已归档，修改需提交审核：请回到填报页点「提交审核」",
                ErrorCode.FORBIDDEN,
            )
        if int(await _next_revision_no(session, int(item.id)) or 1) <= 1:
            raise bad_request("该材料还没有内容，请先填报并保存", ErrorCode.INVALID_PARAMETER)

    moment = await system_config_service.business_now(session)
    entry_no, final_title = await ensure_entry_submission_identity(
        session, item, at=moment, title=title
    )

    # Phase 110 归属 —— 材料自身动作：提交材料 → finalized（权威）
    item.status = STATUS_FINALIZED
    item.submitted_at = dt.datetime.now(tz=dt.UTC)
    item.title = final_title
    item.entry_no = entry_no
    await session.flush()

    revision = await record_entry_revision(
        session,
        principal=principal,
        item=item,
        archive=archive,
        content=None,
        change_type=CHANGE_SUBMIT,
        note=note,
        generate_pdf=True,
        title=final_title,
        entry_no=entry_no,
        pdf_name_hint=final_title,
        meta=meta,
    )
    await _audit(
        session,
        principal,
        OperationType.SUBMIT,
        target_type=_TARGET_ENTRY,
        target_id=int(item.id),
        target_name=f"{archive.name} {final_title}",
        detail={
            "archive_id": int(archive.id),
            "status": STATUS_FINALIZED,
            "entry_no": entry_no,
            "title": final_title,
            "revision_no": int(revision.revision_no),
            "by": by,
            "note": note,
        },
        meta=meta,
    )
    await _emit(session, int(archive.id), "entry_submitted")
    return {
        "entry_id": int(item.id),
        "archive_id": int(archive.id),
        "status": entry_status(item),
        "revision_no": int(revision.revision_no),
        "revision_id": int(revision.id),
        "pdf_version_id": revision.pdf_version_id,
        "entry_no": entry_no,
        "title": final_title,
        "submitted_at": item.submitted_at.isoformat() if item.submitted_at else None,
    }


async def finalize_archive_entry(
    session: AsyncSession,
    *,
    principal: Principal,
    entry_id: int,
    note: str | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """提交材料（Phase 72 起为 `submit_archive_entry` 的**兼容别名**）。

    旧语义「`draft → finalized` 确认，已确认报 400」已废：Phase 72 允许**多次提交**
    （§2 决策 1 / §4.2）。行为与 `POST /archive-entries/{id}/submit` 完全一致。
    """
    return await submit_archive_entry(
        session, principal=principal, entry_id=entry_id, note=note, meta=meta
    )


# --------------------------------------------------------------------------- #
# Phase 75 §2.2：整档「提交」
# --------------------------------------------------------------------------- #
async def _items_with_revision(session: AsyncSession, item_ids: list[int]) -> set[int]:
    """返回**已有内容版本**的年度记录 id 集合（整档提交前置；一次分组查询，无 N+1）。"""
    if not item_ids:
        return set()
    rows = (
        await session.execute(
            select(ArchiveRevision.maintenance_item_id, func.count(ArchiveRevision.id))
            .where(ArchiveRevision.maintenance_item_id.in_([int(i) for i in item_ids]))
            .group_by(ArchiveRevision.maintenance_item_id)
        )
    ).all()
    return {int(r[0]) for r in rows if r[0] is not None and int(r[1] or 0) > 0}


async def _archive_has_attachments(
    session: AsyncSession, items: list[MaintenanceItem]
) -> bool:
    """整档是否存在**未软删**附件（「仅附件型」放行判据）。"""
    item_ids = [int(i.id) for i in items]
    instance_ids = [int(i.form_instance_id) for i in items if i.form_instance_id]
    conds: list[Any] = []
    if item_ids:
        conds.append(ArchiveFormAttachment.maintenance_item_id.in_(item_ids))
    if instance_ids:
        conds.append(ArchiveFormAttachment.instance_id.in_(instance_ids))
    if not conds:
        return False
    total = await session.scalar(
        select(func.count(ArchiveFormAttachment.id)).where(
            or_(*conds), ArchiveFormAttachment.deleted_at.is_(None)
        )
    )
    return int(total or 0) > 0


async def maintenance_submit_precheck(
    session: AsyncSession, *, archive: Archive
) -> dict[str, Any]:
    """整档提交前置（Phase 75 §2.2）：**三布尔齐算**。

    - `has_form_materials`：存在 `form_id` 非空的材料；
    - `all_have_revision`：**每份**表格材料都 ≥1 条内容版本（口径同 `submit_archive_entry`
      的「该材料还没有内容」判据 = 版本数 0）；
    - `has_attachments`：整档存在未软删附件。

    ⚠️ **作废（`cancelled`）材料不参与**：既不计入「每份都要有内容」，也不生成 submit 版本。
    """
    items = list(
        (
            await session.scalars(
                select(MaintenanceItem)
                .where(MaintenanceItem.archive_id == int(archive.id))
                .order_by(
                    MaintenanceItem.year.asc(),
                    MaintenanceItem.term.asc(),
                    MaintenanceItem.id.asc(),
                )
            )
        ).all()
    )
    active = [i for i in items if entry_status(i) != STATUS_CANCELLED]
    form_items = [i for i in active if i.form_id is not None]
    have = await _items_with_revision(session, [int(i.id) for i in form_items])
    missing = [int(i.id) for i in form_items if int(i.id) not in have]
    return {
        "items": active,
        "has_form_materials": bool(form_items),
        "all_have_revision": bool(form_items) and not missing,
        "has_attachments": await _archive_has_attachments(session, active),
        "missing_revision_ids": missing,
    }


def submit_maintenance_blocked_reason(precheck: Mapping[str, Any]) -> str | None:
    """整档「提交」**被阻塞时的唯一文案**（Phase 107）—— 返回 `None` 表示可提交。

    三态（**只看 `maintenance_submit_precheck` 的产出，不新造判据**）：

    - 没有未作废材料 → `还没有材料，无法提交`；
    - 有表格材料且有材料没有内容版本 → `还有 N 份材料未填写，无法提交`；
    - 仅附件型（无表格材料）且整档没有附件 → `还没有上传附件，无法提交`；
    - 其余 → `None`。

    ⚠️ **唯一真源**：详情下发（`archive_service.get_archive` 的
    `submit_maintenance_blocked_reason`）与 `submit_maintenance_archive` 的 400
    都调本函数 —— 任何地方都**不要**再手写第二份文案（Phase 107 修的就是这个：
    旧实现把「还有 N 份未填写」写成「没有材料无法提交」，把「仅附件无附件」写成
    「没有材料也无法提交」）。
    """
    items = list(precheck.get("items") or [])
    if not items:
        return "还没有材料，无法提交"
    if precheck.get("has_form_materials"):
        missing = list(precheck.get("missing_revision_ids") or [])
        if missing:
            return f"还有 {len(missing)} 份材料未填写，无法提交"
        return None
    if not precheck.get("has_attachments"):
        return "还没有上传附件，无法提交"
    return None


async def submit_maintenance_archive(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    note: str | None = None,
    meta: dict[str, Any] | None = None,
) -> ArchiveDetail:
    """**整档「提交」**（Phase 75 §2.2）：维护档案免审，直接 `→ archived`。

    与项目档案的 `POST /archives/{id}/submit`（进审核链）**语义不同**，故**独立端点**
    `POST /archives/{archive_id}/submit-maintenance`。三条实现约束：

    1. **幂等**：已 `archived` → 返回 200 + 当前 `ArchiveDetail`，**不重复生成** submit 版本；
    2. **审计 + 事件**：`operation_log`（`action=submit_maintenance`，detail 带
       `materials / submitted / rejected` 计数）+ 推 `archives` 事件；
    3. **返回体**：直接返回 `ArchiveDetail`（前端点完刷新 / 关闭，无需二次拉取）。

    前置（三布尔）：有表格材料 → 要求每份都有内容版本；仅附件型 → 要求有附件；否则 400。
    **Phase 107**：400 的文案由 `submit_maintenance_blocked_reason(precheck)` 统一产出
    （与详情下发的 `submit_maintenance_blocked_reason` **同一函数**，不再手写第二份）。
    """
    from app.services import archive_service, system_config_service

    archive = await _load_archive(session, archive_id)
    if not is_maintenance_archive(archive):
        raise bad_request("只有维护档案支持整档提交", ErrorCode.INVALID_PARAMETER)
    # Phase 101 §B：**修改中 / 审核中**禁止整档提交（否则绕过 amend 审核链直达归档）
    if getattr(archive, "review_kind", None):
        raise bad_request(
            "档案正在修改或审核中，不能整档提交",
            ErrorCode.INVALID_PARAMETER,
        )
    if str(archive.status) in (str(ArchiveStatus.SUBMITTED), "reviewing"):
        raise bad_request(
            "档案正在审核中，不能整档提交",
            ErrorCode.INVALID_PARAMETER,
        )
    if str(archive.status) == str(ArchiveStatus.ARCHIVED) and getattr(
        archive, "review_kind", None
    ) is None:
        # 幂等：**已归档且不在审核链上**才直接回当前详情（不重复生成 submit 版本）；
        # 已归档但 `review_kind` 非空（归档后修改中）会被上面的 400 拦下，不静默吞掉。
        return await archive_service.get_archive(
            session, principal=principal, archive_id=int(archive.id)
        )
    if not can_submit_maintenance(principal, archive):
        raise forbidden("无权限提交该维护档案", ErrorCode.PERMISSION_DENIED)

    precheck = await maintenance_submit_precheck(session, archive=archive)
    # Phase 107：阻塞文案**唯一真源**（旧实现此处硬编码了两句错文案）
    blocked = submit_maintenance_blocked_reason(precheck)
    if blocked:
        raise bad_request(blocked, ErrorCode.INVALID_PARAMETER)

    moment = await system_config_service.business_now(session)
    items: list[MaintenanceItem] = precheck["items"]
    submitted = 0
    for item in items:
        entry_no, final_title = await ensure_entry_submission_identity(
            session, item, at=moment
        )
        # Phase 110 归属 —— 材料自身动作：维护档案整档提交 → finalized（权威）
        item.status = STATUS_FINALIZED
        item.submitted_at = dt.datetime.now(tz=dt.UTC)
        item.title = final_title
        item.entry_no = entry_no
        await session.flush()
        await record_entry_revision(
            session,
            principal=principal,
            item=item,
            archive=archive,
            content=None,
            change_type=CHANGE_SUBMIT,
            note=note,
            generate_pdf=True,
            title=final_title,
            entry_no=entry_no,
            pdf_name_hint=final_title,
            meta=meta,
        )
        submitted += 1

    now = dt.datetime.now(tz=dt.UTC)
    archive.status = str(ArchiveStatus.ARCHIVED)
    archive.archived_at = now
    archive.updated_at = now
    await session.flush()

    await _audit(
        session,
        principal,
        OperationType.SUBMIT,
        target_type="archive",
        target_id=int(archive.id),
        target_name=f"{archive.archive_no} {archive.name}",
        detail={
            "action": "submit_maintenance",
            "materials": len(items),
            "submitted": submitted,
            "rejected": 0,
            "missing_revision_ids": list(precheck["missing_revision_ids"]),
        },
        meta=meta,
    )
    await _emit(session, int(archive.id), "maintenance_submitted")
    await session.flush()
    return await archive_service.get_archive(
        session, principal=principal, archive_id=int(archive.id)
    )


async def finalize_pending_entries_for_amend(
    session: AsyncSession,
    *,
    archive: Archive,
    principal: Principal,
    meta: dict[str, Any] | None = None,
) -> int:
    """Phase 78 §2.4：归档修改**审核通过**时把「修改中」期间的改动落到归档产物上。

    归档后管理员在填报页保存只落 `archive_revision(save)`（不出 PDF），
    「原版本保留」的前提是**审核通过**才生成新的 `submit` 版本 + 归档 PDF。
    这里对每份**最新版本不是 `submit`** 的材料补一次提交（口径与
    `submit_maintenance_archive` 的逐条循环一致），返回补提交的材料数。

    - `cancelled` 材料跳过（不参与、不生成版本）；
    - 完全没有内容版本的材料跳过（空材料不该凭空造一条 submit）；
    - 失败不抛出（单条异常不影响审核结果由调用方兜底）。
    """
    from app.services import system_config_service

    items = list(
        (
            await session.scalars(
                select(MaintenanceItem)
                .where(MaintenanceItem.archive_id == int(archive.id))
                .order_by(
                    MaintenanceItem.year.asc(),
                    MaintenanceItem.term.asc(),
                    MaintenanceItem.id.asc(),
                )
            )
        ).all()
    )
    active = [i for i in items if entry_status(i) != STATUS_CANCELLED]
    if not active:
        return 0

    # 每份材料**最新一条** revision 的 change_type（一次查询取回后取首见，避免 N+1）
    latest_kind: dict[int, str] = {}
    rows = (
        await session.execute(
            select(ArchiveRevision.maintenance_item_id, ArchiveRevision.change_type)
            .where(
                ArchiveRevision.maintenance_item_id.in_([int(i.id) for i in active])
            )
            .order_by(
                ArchiveRevision.maintenance_item_id.asc(),
                ArchiveRevision.revision_no.desc(),
            )
        )
    ).all()
    for item_id, change_type in rows:
        if item_id is not None and int(item_id) not in latest_kind:
            latest_kind[int(item_id)] = str(change_type)

    moment = await system_config_service.business_now(session)
    finalized = 0
    for item in active:
        key = int(item.id)
        if key not in latest_kind or latest_kind[key] == CHANGE_SUBMIT:
            continue
        entry_no, final_title = await ensure_entry_submission_identity(
            session, item, at=moment
        )
        # Phase 110 归属 —— 材料自身动作：amend 收编 → finalized（权威）
        item.status = STATUS_FINALIZED
        item.submitted_at = dt.datetime.now(tz=dt.UTC)
        item.title = final_title
        item.entry_no = entry_no
        await session.flush()
        try:
            await record_entry_revision(
                session,
                principal=principal,
                item=item,
                archive=archive,
                content=None,
                change_type=CHANGE_SUBMIT,
                note=None,
                generate_pdf=True,
                title=final_title,
                entry_no=entry_no,
                pdf_name_hint=final_title,
                meta=meta,
            )
        except Exception as exc:  # noqa: BLE001 - PDF 失败不回滚审核结果
            logger.warning(
                "归档修改审核通过：材料 %s 生成提交版本失败：%s",
                key,
                safe_failure_text(exc, subject="PDF"),
            )
            continue
        finalized += 1
    return finalized


async def reopen_archive_entry(
    session: AsyncSession,
    *,
    principal: Principal,
    entry_id: int,
    reason: str | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """撤销取消（**仅管理员**）：`cancelled → draft`。

    Phase 68 起「确认」不再需要「重新开放」—— `finalized` 教师本人即可继续编辑，
    故本动作只剩「撤销取消」一种语义。
    """
    item, archive = await _load_entry(session, entry_id)
    # Phase 154 §1.2：审核中禁止作废 / 撤销取消（材料状态是审核对象的一部分）。
    if archive_in_review(archive):
        raise forbidden(
            "档案正在审核中，当前不可修改；请等待审核结果，退回后再修改",
            ErrorCode.FORBIDDEN,
        )
    if not can_reopen_entry(principal, item, archive):
        raise forbidden("仅管理员可撤销取消年度记录", ErrorCode.PERMISSION_DENIED)
    status = entry_status(item)
    if status != STATUS_CANCELLED:
        raise bad_request(f"当前状态（{status}）无需撤销取消", ErrorCode.INVALID_PARAMETER)
    # Phase 110 归属 —— 材料自身动作：撤销取消 → 回到 draft（权威）
    item.status = STATUS_DRAFT
    item.submitted_at = None
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_type=_TARGET_ENTRY,
        target_id=int(item.id),
        target_name=f"{archive.name} {item.year}",
        detail={
            "archive_id": int(archive.id),
            "action": "reopen",
            "from_status": status,
            "reason": reason,
        },
        meta=meta,
    )
    await _emit(session, int(archive.id), "entry_reopened")
    return await get_entry_detail(session, principal=principal, entry_id=int(item.id))


def can_cancel_entry(principal: Principal, item: Any, archive: Any, status: str) -> bool:
    """作废权限（Phase 98 §4.1：**只**随 `material_delete_mode == direct` 走）：

    - 超管 → `direct`（任意档案）→ **允许**；
    - 学院（本院维护档案）→ `direct` → **允许**；异院 → `deny` → 拒绝；
    - 教研 → `review`（仅已归档档案）→ **拒绝**（必须走 amend 删除：登记待删 + 审核两段式）；
    - 教师 → `deny` → **拒绝**；
    - 项目档案 → **拒绝**（作废是维护档案的生命周期，项目档案不开放本入口）；
    - 仅 `draft` / `finalized` 可作废（已作废由 `reopen` 处理）。

    ⚠️ Phase 98 推翻 Phase 97 §3.5 的两条例外：教师「本人 draft 自助作废」取消、
    `can_administer_maintenance` 未归档管理档放行取消 —— 作废与真删**同一裁决**，
    只放行 `direct` 档。
    """
    if not is_maintenance_archive(archive):
        # Phase 88：项目档案纳入材料链路（**只读 + 上传 + 审核删除**），但「作废」仍是
        # 维护档案的生命周期 —— 项目档案的材料状态由项目流程（提交 / 审核 / 归档）决定，
        # 不提供「作废」动作（Phase 97 §3.5：项目档案不开放作废入口）。
        return False
    if status not in (STATUS_DRAFT, STATUS_FINALIZED):
        return False
    return material_delete_mode(principal, archive, item) == MATERIAL_DELETE_DIRECT


async def cancel_archive_entry(
    session: AsyncSession,
    *,
    principal: Principal,
    entry_id: int,
    reason: str | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """作废年度记录（`draft/finalized → cancelled`）。

    **只改状态**：不新增 revision（内容版本只记内容，状态流转进审计日志）、
    不删内容 / 历史版本 / 附件，也不删 archive。作废后由管理员 `reopen` 撤销取消。
    """
    item, archive = await _load_entry(session, entry_id)
    # Phase 154 §1.2：审核中禁止作废材料。
    if archive_in_review(archive):
        raise forbidden(
            "档案正在审核中，当前不可修改；请等待审核结果，退回后再修改",
            ErrorCode.FORBIDDEN,
        )
    status = entry_status(item)
    if status == STATUS_CANCELLED:
        raise bad_request("该年度记录已作废", ErrorCode.INVALID_PARAMETER)
    if status not in (STATUS_DRAFT, STATUS_FINALIZED):
        raise bad_request(f"当前状态（{status}）不可作废", ErrorCode.INVALID_PARAMETER)
    if not can_cancel_entry(principal, item, archive, status):
        # Phase 98 §4.2：教师与教研拿同一条 403（删掉「需管理员才能作废」那条分支文案）
        raise forbidden("无权限作废该材料", ErrorCode.PERMISSION_DENIED)
    # Phase 97 §3.5：作废前同样保证「该档案至少留 1 条未作废材料」
    await _ensure_not_last_material(session, item, archive)
    # Phase 98 §4.3：direct 作废**不写** `prev_status` —— 该列是「本轮 amend 待删」的
    # 专用标记；作废若也写它，后续 amend 的批删 / 退回恢复会把原件误清、误恢复。
    item.prev_status = None
    # Phase 110 归属 —— 材料自身动作：作废材料 → cancelled（权威）
    item.status = STATUS_CANCELLED
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_type=_TARGET_ENTRY,
        target_id=int(item.id),
        target_name=f"{archive.name} {item.year}",
        detail={
            "archive_id": int(archive.id),
            "action": "cancel",
            "from_status": status,
            "reason": reason,
            "kept": ["content", "revisions", "attachments"],
        },
        meta=meta,
    )
    await _emit(session, int(archive.id), "entry_cancelled")
    return await get_entry_detail(session, principal=principal, entry_id=int(item.id))


async def list_entry_revisions(
    session: AsyncSession, *, principal: Principal, entry_id: int
) -> list[dict[str, Any]]:
    item, archive = await _load_entry(session, entry_id)
    if not can_read_entry(principal, item, archive):
        raise forbidden("超出数据范围，无法查看该年度记录", ErrorCode.DATA_SCOPE_DENIED)
    rows = (
        (
            await session.execute(
                select(ArchiveRevision)
                .where(ArchiveRevision.maintenance_item_id == int(item.id))
                .order_by(ArchiveRevision.revision_no.desc())
            )
        )
        .scalars()
        .all()
    )
    creator_ids = [int(r.created_by) for r in rows if r.created_by]
    labels = await user_repository.user_labels(session, sorted(set(creator_ids)))
    return [
        {
            "revision_id": int(rev.id),
            "entry_id": int(item.id),
            "archive_id": int(archive.id),
            "revision_no": int(rev.revision_no),
            "change_type": rev.change_type,
            "note": rev.note,
            "pdf_version_id": int(rev.pdf_version_id) if rev.pdf_version_id else None,
            "created_by": rev.created_by,
            "created_by_name": labels.get(int(rev.created_by), (None, None))[1]
            if rev.created_by
            else None,
            "created_at": rev.created_at,
            "attachment_count": len(
                [a for a in (rev.attachment_manifest_json or []) if not a.get("deleted")]
            ),
            "has_content": bool(rev.content_json),
            "is_current": bool(
                rev.revision_no
                == max((int(r.revision_no) for r in rows), default=0)
            ),
        }
        for rev in rows
    ]


async def get_entry_revision(
    session: AsyncSession, *, principal: Principal, entry_id: int, revision_id: int
) -> dict[str, Any]:
    item, archive = await _load_entry(session, entry_id)
    if not can_read_entry(principal, item, archive):
        raise forbidden("超出数据范围，无法查看该年度记录", ErrorCode.DATA_SCOPE_DENIED)
    rev = await session.get(ArchiveRevision, int(revision_id))
    if rev is None or int(rev.maintenance_item_id or 0) != int(item.id):
        raise not_found("版本不存在", ErrorCode.VERSION_NOT_FOUND)
    labels = await user_repository.user_labels(
        session, [int(rev.created_by)] if rev.created_by else []
    )
    return {
        "revision_id": int(rev.id),
        "entry_id": int(item.id),
        "archive_id": int(archive.id),
        "revision_no": int(rev.revision_no),
        "change_type": rev.change_type,
        "note": rev.note,
        "content": rev.content_json or {},
        "attachments": rev.attachment_manifest_json or [],
        "pdf_version_id": int(rev.pdf_version_id) if rev.pdf_version_id else None,
        "created_by": rev.created_by,
        "created_by_name": labels.get(int(rev.created_by), (None, None))[1]
        if rev.created_by
        else None,
        "created_at": rev.created_at,
    }


async def _apply_attachment_manifest(
    session: AsyncSession,
    *,
    principal: Principal,
    item: MaintenanceItem,
    manifest: list[dict[str, Any]],
) -> None:
    """回退时把附件软删状态对齐到目标版本清单（**不物理删文件**）。

    - 目标清单里 `deleted=False` 的附件 → 复活（清 `deleted_at/deleted_by`）；
    - 当前存在但**不在**目标清单里（回退之后才上传）或清单里标删的 → 软删。

    这样「回退后的附件清单」与目标 revision 的 `attachment_manifest_json` 一致。
    """
    wanted_alive = {
        int(a["attachment_id"])
        for a in (manifest or [])
        if a.get("attachment_id") is not None and not a.get("deleted")
    }
    rows = (
        (
            await session.execute(
                select(ArchiveFormAttachment).where(or_(*_attachment_scope_conditions(item)))
            )
        )
        .scalars()
        .all()
    )
    now = dt.datetime.now(tz=dt.UTC)
    for row in rows:
        if int(row.id) in wanted_alive:
            if row.deleted_at is not None:
                row.deleted_at = None
                row.deleted_by = None
        elif row.deleted_at is None:
            row.deleted_at = now
            row.deleted_by = principal.user_id
    await session.flush()


async def delete_entry_revision(
    session: AsyncSession,
    *,
    principal: Principal,
    entry_id: int,
    revision_id: int,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """**删除某条历史记录**（Phase 75 §2.5）—— 破坏留痕，**强制审计**。

    - 仅允许删**非当前版本**：此处的「当前版本」= 该材料的**最新 `revision_no`**
      （`current_revision_no`），**不是** `archive.current_version_id`（档案当前文件版本）；
      要删最新版请先回退到别的版本；
    - `pdf_version_id` 对应的 `archive_version` 一并删除；对应**物理文件**仅在没有任何
      `archive_version` 再引用（`file_id` / `pdf_file_id` 两列）时才删 —— 共享引用保留；
      **若该 `archive_version` 恰是 `archive.current_version_id` → 400 拒绝**
      （Phase 92 §1：`archive_version.file_id → archive_file.id` 是 RESTRICT 外键，
      且删文件与删版本的 flush 错序曾撞 409，生产日志实证；其余两处外键
      `archive_revision.pdf_version_id` / `archive.current_version_id` 为 SET NULL）；
    - **回退 ≠ 反向删除**：回退是新增 revision（快照独立），故删掉「被回退来源」的旧版本
      **不影响**已回退出的新版本；
    - 权限：与材料删除同口径（Phase 95 §3：超管直删；教研本组织范围仅「修改中」；学院 / 教师无权）。
    """
    item, archive = await _load_entry(session, entry_id)
    # Phase 154 §1.2：审核中禁止删历史版本（删版本会改材料内容与留痕）。
    if archive_in_review(archive):
        raise forbidden(
            "档案正在审核中，当前不可修改；请等待审核结果，退回后再修改",
            ErrorCode.FORBIDDEN,
        )
    if not can_delete_maintenance_material(principal, item, archive=archive):
        raise forbidden(
            "无权限删除该历史记录；超级管理员可直接删除，教研需在「修改中」操作",
            ErrorCode.PERMISSION_DENIED,
        )
    revision = await session.get(ArchiveRevision, int(revision_id))
    if revision is None or int(revision.maintenance_item_id or 0) != int(item.id):
        raise not_found("历史版本不存在", ErrorCode.VERSION_NOT_FOUND)
    current_no = int(
        await session.scalar(
            select(func.coalesce(func.max(ArchiveRevision.revision_no), 0)).where(
                ArchiveRevision.maintenance_item_id == int(item.id)
            )
        )
        or 0
    )
    revision_no = int(revision.revision_no)
    if revision_no >= current_no:
        raise bad_request(
            "当前版本不可删除；请先回退到其它版本再删除", ErrorCode.INVALID_PARAMETER
        )

    pdf_version_id = int(revision.pdf_version_id) if revision.pdf_version_id else None
    version: ArchiveVersion | None = None
    if pdf_version_id is not None:
        version = await session.get(ArchiveVersion, pdf_version_id)
        # Phase 92 §1.2-2：该文件版本是档案「当前版本」→ 明确 400，不撞外键。
        if (
            version is not None
            and archive.current_version_id is not None
            and int(version.id) == int(archive.current_version_id)
        ):
            raise bad_request(
                "该历史记录对应的文件版本是档案当前版本，不能删除",
                ErrorCode.INVALID_PARAMETER,
            )

    # Phase 92 §1.2-3：先入队并 **flush 落库**「删 revision / 删 version」，再处理文件 ——
    # `session.delete` 只是入队、`execute(delete(ArchiveFile))` 却立即执行，旧写法实际
    # 落库顺序是「先删文件、后删版本」，`archive_version.file_id`（RESTRICT）当场 409。
    await session.delete(revision)
    if version is not None:
        await session.delete(version)
    await session.flush()

    # Phase 92 §1.2-4：物理文件仅在**没有任何 archive_version 再引用**时才删
    # （file_id / pdf_file_id 两列都查；被共享引用的文件保留，只删 revision）。
    file_rows: list[ArchiveFile] = []
    files_kept: list[int] = []
    if version is not None:
        candidate_ids = [int(version.file_id)]
        if version.pdf_file_id:
            candidate_ids.append(int(version.pdf_file_id))
        for fid in dict.fromkeys(candidate_ids):
            still_referenced = int(
                await session.scalar(
                    select(func.count())
                    .select_from(ArchiveVersion)
                    .where(or_(ArchiveVersion.file_id == fid, ArchiveVersion.pdf_file_id == fid))
                )
                or 0
            )
            if still_referenced > 0:
                files_kept.append(fid)
                continue
            row = await session.get(ArchiveFile, fid)
            if row is not None:
                file_rows.append(row)
    paths_to_remove = [f.storage_path for f in file_rows]
    if file_rows:
        await session.execute(
            delete(ArchiveFile).where(ArchiveFile.id.in_([int(f.id) for f in file_rows]))
        )
        await session.flush()

    driver = get_storage_driver()
    removed = 0
    for path in paths_to_remove:
        if not path:
            continue
        try:
            if driver.delete(path):
                removed += 1
        except Exception as exc:  # noqa: BLE001 - 物理文件清理失败不回滚业务
            logger.warning(
                "entry_revision_file_cleanup_failed",
                extra={
                    "entry_id": int(item.id),
                    "path": path,
                    "reason": safe_failure_text(exc),
                },
            )

    await _audit(
        session,
        principal,
        OperationType.DELETE,
        target_type=_TARGET_REVISION,
        target_id=int(revision_id),
        target_name=f"{archive.name} v{revision_no}",
        detail={
            "action": "delete_entry_revision",
            "archive_id": int(archive.id),
            "entry_id": int(item.id),
            "revision_id": int(revision_id),
            "revision_no": revision_no,
            "pdf_version_id": pdf_version_id,
            "file_deleted": bool(file_rows),
            "files_kept": files_kept,
            "files_removed": removed,
        },
        meta=meta,
    )
    await _emit(session, int(archive.id), "entry_revision_deleted")
    return {
        "entry_id": int(item.id),
        "archive_id": int(archive.id),
        "revision_id": int(revision_id),
        "revision_no": revision_no,
        "pdf_version_id": pdf_version_id,
        "file_deleted": bool(file_rows),
        "files_kept": files_kept,
        "deleted_files": removed,
        "current_revision_no": current_no,
    }


async def restore_entry_revision(
    session: AsyncSession,
    *,
    principal: Principal,
    entry_id: int,
    revision_id: int,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """回退到某个历史版本 —— **不删除后续版本**，而是新增一条 revision。"""
    item, archive = await _load_entry(session, entry_id)
    if not can_write_entry(principal, item, archive):
        raise forbidden("无权限回退该年度记录", ErrorCode.PERMISSION_DENIED)
    status = entry_status(item)
    if status == STATUS_CANCELLED:
        raise bad_request("已作废的年度记录不可回退", ErrorCode.INVALID_PARAMETER)
    # Phase 81：归档后回退会写新 revision（且附件清单回滚）→ 属「编辑类写入」，必须走审核。
    # 位置在「作废」判定**之后**：材料已作废是更根本的状态错误，优先报 400。
    editable, _reason = can_edit_maintenance_material(principal, item, archive=archive)
    if not editable:
        raise forbidden("当前无权限回退该材料", ErrorCode.FORBIDDEN)
    if not _restore_review_available(principal, archive):
        raise bad_request("档案正在审核或由其他人修改，暂不能回退", ErrorCode.INVALID_PARAMETER)
    rev = await session.get(ArchiveRevision, int(revision_id))
    if rev is None or int(rev.maintenance_item_id or 0) != int(item.id):
        raise not_found("版本不存在", ErrorCode.VERSION_NOT_FOUND)

    if archive_is_archived(archive):
        await _ensure_amend_draft_started(session, principal, archive)

    payload = copy.deepcopy(rev.content_json or {})
    await _write_entry_data(session, principal=principal, item=item, content=payload)
    # 附件清单也要回到「那时」的软删状态（回退不物理删文件）
    await _apply_attachment_manifest(
        session,
        principal=principal,
        item=item,
        manifest=list(rev.attachment_manifest_json or []),
    )
    await session.flush()
    new_rev = await record_entry_revision(
        session,
        principal=principal,
        item=item,
        archive=archive,
        content=payload,
        change_type=CHANGE_RESTORE,
        note=f"恢复 v{int(rev.revision_no)}",
        meta=meta,
        generate_pdf=False,
    )
    _mark_pdf_dirty_if_project(archive)
    if item.status != STATUS_DRAFT:
        # Phase 110 归属 —— 材料自身动作：回退内容版本 → draft（权威）
        item.status = STATUS_DRAFT
        await session.flush()
    await _emit(session, int(archive.id), "entry_restored")
    return {
        "entry_id": int(item.id),
        "archive_id": int(archive.id),
        "restored_from": int(rev.revision_no),
        "revision_no": int(new_rev.revision_no),
        "revision_id": int(new_rev.id),
        "pdf_version_id": new_rev.pdf_version_id,
        "status": entry_status(item),
    }


# --------------------------------------------------------------------------- #
# Phase 93：档案级内容版本（项目档案「历史记录」，`maintenance_item_id = NULL`）
# --------------------------------------------------------------------------- #
async def _next_archive_revision_no(session: AsyncSession, archive_id: int) -> int:
    """档案级 revision 的下一个编号（**只数** `maintenance_item_id IS NULL` 的行，
    与材料维度的 `_next_revision_no` 各自独立计数，互不干扰）。"""
    current = (
        await session.execute(
            select(func.coalesce(func.max(ArchiveRevision.revision_no), 0)).where(
                ArchiveRevision.archive_id == int(archive_id),
                ArchiveRevision.maintenance_item_id.is_(None),
            )
        )
    ).scalar_one()
    return int(current or 0) + 1


async def archive_aggregate_content(
    session: AsyncSession, archive: Archive
) -> dict[str, dict[str, Any]]:
    """该档案**全部实例内容聚合**（Phase 93 §1 粒度）：`{ "<form_instance_id>": {…} }`。

    整档聚合才能让回退**原子**（一次写回全部实例）；只存字段值，不存渲染结果
    （Phase 93 §7 风险 1）。
    """
    rows = (
        (
            await session.execute(
                select(MaintenanceItem.form_instance_id, ArchiveFormData.content)
                .join(
                    ArchiveFormData,
                    ArchiveFormData.instance_id == MaintenanceItem.form_instance_id,
                )
                .where(
                    MaintenanceItem.archive_id == int(archive.id),
                    MaintenanceItem.form_instance_id.is_not(None),
                )
                .order_by(MaintenanceItem.id.asc())
            )
        )
        .all()
    )
    out: dict[str, dict[str, Any]] = {}
    for instance_id, content in rows:
        if instance_id is None:
            continue
        out[str(int(instance_id))] = copy.deepcopy(content) if isinstance(content, dict) else {}
    return out


async def _archive_attachment_manifest(
    session: AsyncSession, archive: Archive
) -> list[dict[str, Any]]:
    """档案级附件清单快照（逐附件带 `maintenance_item_id` / `instance_id` 归属）。"""
    rows = (
        (
            await session.execute(
                select(ArchiveFormAttachment)
                .join(
                    MaintenanceItem,
                    ArchiveFormAttachment.maintenance_item_id == MaintenanceItem.id,
                )
                .where(MaintenanceItem.archive_id == int(archive.id))
                .order_by(ArchiveFormAttachment.id.asc())
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "attachment_id": int(row.id),
            "maintenance_item_id": int(row.maintenance_item_id)
            if row.maintenance_item_id is not None
            else None,
            "instance_id": int(row.instance_id) if row.instance_id is not None else None,
            "field_key": row.field_key,
            "file_name": row.file_name,
            "file_size": int(row.file_size or 0),
            "sha256": None,
            "deleted": row.deleted_at is not None,
        }
        for row in rows
    ]


async def record_archive_revision(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    change_type: str,
    content: dict[str, Any] | None = None,
    pdf_version_id: int | None = None,
    title: str | None = None,
    note: str | None = None,
    meta: dict[str, Any] | None = None,
) -> ArchiveRevision:
    """**共用写入函数**（Phase 93 §3.1）：新增一条**档案级** revision（不覆盖历史）。

    - 项目档案：`maintenance_item_id = NULL`，`content_json` = 全实例聚合
      （`content=None` 时现场聚合）；
    - 维护档案走材料维度 `record_entry_revision`（`maintenance_item_id` 非空，
      现有行为不变），**不经过本函数** —— 两者共用同一张表、同一套回退/删除语义。

    `pdf_version_id` 只有 `submit` 类型非空（指向整档提交生成的归档 PDF）。
    调用方负责权限与状态校验。
    """
    payload = (
        copy.deepcopy(content) if content is not None else await archive_aggregate_content(session, archive)
    )
    revision = ArchiveRevision(
        archive_id=int(archive.id),
        maintenance_item_id=None,
        revision_no=await _next_archive_revision_no(session, int(archive.id)),
        change_type=change_type,
        title=(str(title).strip() or None) if title else None,
        content_json=payload,
        attachment_manifest_json=await _archive_attachment_manifest(session, archive),
        pdf_version_id=int(pdf_version_id) if pdf_version_id else None,
        created_by=principal.user_id,
        note=note,
        created_at=dt.datetime.now(tz=dt.UTC),
    )
    session.add(revision)
    await session.flush()
    return revision


async def record_archive_attachment_revision(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    note: str | None = None,
    meta: dict[str, Any] | None = None,
) -> None:
    """附件增删 → 档案级 `attachment` revision（Phase 93 §3.2 写入点 ④）。

    **非项目档案零操作**（维护档案的附件版本仍走材料维度 `record_entry_revision`）。
    """
    if not is_project_archive(archive):
        return
    await record_archive_revision(
        session,
        principal=principal,
        archive=archive,
        change_type=CHANGE_ATTACHMENT,
        note=note,
        meta=meta,
    )


def _restore_review_available(principal: Principal, archive: Any) -> bool:
    if str(archive.status) in ("submitted", "reviewing", "void"):
        return False
    return not getattr(archive, "review_kind", None) or being_amended_by(principal, archive)


def can_restore_project_revision(principal: Principal, archive: Any) -> bool:
    return bool(
        is_project_archive(archive)
        and can_administer_maintenance(principal, archive)
        and _restore_review_available(principal, archive)
    )


def can_administer_project_revision(principal: Principal, archive: Any) -> bool:
    """档案级历史删除权；当前版本保护由删除接口单独执行。

    - 超管 / 学院档（`can_delete_project_content_directly`）→ 直通（复用，不新写）；
    - 教研档（`override|configure` + 本组织范围）→ 可删除非当前历史，无需进入修改中；
    - 教师（含负责人 / 协作人）→ **只读**（恒 False）。
    """
    if archive is None or not is_project_archive(archive):
        return False
    if can_delete_project_content_directly(principal, archive):
        return True
    dept_tier = bool(
        principal.has_permission(
            "maintenance:override", "maintenance:configure", require_all=False
        )
        and _org_scope_ok(
            principal,
            college_id=getattr(archive, "college_id", None),
            department_id=getattr(archive, "department_id", None),
        )
    )
    return dept_tier


async def _archive_revision_read_ok(
    session: AsyncSession, principal: Principal, archive: Archive
) -> bool:
    """档案级 revision 的**读权**（预览 = 可读即可）：成员 ∪ 所有权 ∪ 管理档 ∪ 超管。"""
    if principal.is_super:
        return True
    if await is_archive_member(session, principal, archive):
        return True
    for attr in ("responsible_user_id", "uploader_id"):
        value = getattr(archive, attr, None)
        if value is not None and int(value) == int(principal.user_id):
            return True
    if can_administer_maintenance(principal, archive):
        return True
    return bool(
        principal.has_permission(
            "maintenance:view_department",
            "maintenance:override",
            "maintenance:configure",
            "maintenance:batch:view",
            require_all=False,
        )
        and _org_scope_ok(
            principal,
            college_id=getattr(archive, "college_id", None),
            department_id=getattr(archive, "department_id", None),
        )
    )


async def _load_archive_revision(
    session: AsyncSession, *, archive: Archive, revision_id: int
) -> ArchiveRevision:
    """加载一条**档案级** revision（材料维度的行不算 —— 它们走材料端点）。"""
    rev = await session.get(ArchiveRevision, int(revision_id))
    if (
        rev is None
        or int(rev.archive_id) != int(archive.id)
        or rev.maintenance_item_id is not None
    ):
        raise not_found("版本不存在", ErrorCode.VERSION_NOT_FOUND)
    return rev


async def list_archive_revisions(
    session: AsyncSession, *, principal: Principal, archive_id: int
) -> dict[str, Any]:
    """档案级历史版本列表（Phase 93 §3.3）：元数据 + 能力位（回退 / 删除）。"""
    archive = await _load_archive(session, archive_id)
    if not await _archive_revision_read_ok(session, principal, archive):
        raise forbidden("超出数据范围，无法查看该档案", ErrorCode.DATA_SCOPE_DENIED)
    rows = (
        (
            await session.execute(
                select(ArchiveRevision)
                .where(
                    ArchiveRevision.archive_id == int(archive.id),
                    ArchiveRevision.maintenance_item_id.is_(None),
                )
                .order_by(ArchiveRevision.revision_no.desc())
            )
        )
        .scalars()
        .all()
    )
    labels = await user_repository.user_labels(
        session, sorted({int(r.created_by) for r in rows if r.created_by})
    )
    current_no = max((int(r.revision_no) for r in rows), default=0)
    administer = can_administer_project_revision(principal, archive)
    return {
        "archive_id": int(archive.id),
        "can_restore": can_restore_project_revision(principal, archive),
        "can_delete": administer,
        "items": [
            {
                "revision_id": int(rev.id),
                "archive_id": int(archive.id),
                "revision_no": int(rev.revision_no),
                "change_type": rev.change_type,
                "note": rev.note,
                "pdf_version_id": int(rev.pdf_version_id) if rev.pdf_version_id else None,
                "created_by": rev.created_by,
                "created_by_name": labels.get(int(rev.created_by), (None, None))[1]
                if rev.created_by
                else None,
                "created_at": rev.created_at,
                "attachment_count": len(
                    [a for a in (rev.attachment_manifest_json or []) if not a.get("deleted")]
                ),
                "has_content": bool(rev.content_json),
                "is_current": int(rev.revision_no) == current_no,
            }
            for rev in rows
        ],
    }


async def get_archive_revision(
    session: AsyncSession, *, principal: Principal, archive_id: int, revision_id: int
) -> dict[str, Any]:
    """单个档案级历史版本（含聚合内容），供字段级预览。"""
    archive = await _load_archive(session, archive_id)
    if not await _archive_revision_read_ok(session, principal, archive):
        raise forbidden("超出数据范围，无法查看该档案", ErrorCode.DATA_SCOPE_DENIED)
    rev = await _load_archive_revision(session, archive=archive, revision_id=revision_id)
    labels = await user_repository.user_labels(
        session, [int(rev.created_by)] if rev.created_by else []
    )
    return {
        "revision_id": int(rev.id),
        "archive_id": int(archive.id),
        "revision_no": int(rev.revision_no),
        "change_type": rev.change_type,
        "note": rev.note,
        "content": rev.content_json or {},
        "attachments": rev.attachment_manifest_json or [],
        "pdf_version_id": int(rev.pdf_version_id) if rev.pdf_version_id else None,
        "created_by": rev.created_by,
        "created_by_name": labels.get(int(rev.created_by), (None, None))[1]
        if rev.created_by
        else None,
        "created_at": rev.created_at,
    }


async def restore_archive_revision(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    revision_id: int,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """**整档回退**（Phase 93 §1）：新增一条 `restore`（内容 = 被恢复版本），历史全留。

    - 把聚合快照里的每个实例内容**写回**对应材料（整档原子）；
    - **只改内容**：不回滚附件清单、**不动归档 PDF**（新 PDF 仍由「提交」环节生成，
      Phase 93 §7 风险 2）；
    - 维护档案 → 400（材料维度走既有 `restore_entry_revision` 端点）。
    """
    archive = await _load_archive(session, archive_id)
    if not is_project_archive(archive):
        raise bad_request(
            "维护档案的历史版本按材料维度回退，请到材料的历史记录操作",
            ErrorCode.INVALID_PARAMETER,
        )
    if not can_restore_project_revision(principal, archive):
        raise forbidden(
            "无权限回退该档案的历史版本；教师归档后只读", ErrorCode.PERMISSION_DENIED
        )
    rev = await _load_archive_revision(session, archive=archive, revision_id=revision_id)
    payload = copy.deepcopy(rev.content_json or {})
    items = (
        (
            await session.scalars(
                select(MaintenanceItem).where(MaintenanceItem.archive_id == int(archive.id))
            )
        )
        .all()
    )
    by_instance = {
        int(i.form_instance_id): i for i in items
        if i.form_instance_id is not None and entry_status(i) != STATUS_CANCELLED
    }
    instance_keys = {str(i) for i in by_instance}
    if not payload or not any(str(key) in instance_keys for key in payload):
        raise bad_request("该历史版本没有可回退的现存材料内容", ErrorCode.INVALID_PARAMETER)
    if archive_is_archived(archive):
        await _ensure_amend_draft_started(session, principal, archive)
    restored = 0
    for instance_key, content in payload.items():
        try:
            instance_id = int(instance_key)
        except (TypeError, ValueError):
            continue
        item = by_instance.get(instance_id)
        if item is None:
            continue
        await _write_entry_data(
            session,
            principal=principal,
            item=item,
            content=content if isinstance(content, dict) else {},
        )
        await record_entry_revision(
            session, principal=principal, item=item, archive=archive,
            content=content if isinstance(content, dict) else {},
            change_type=CHANGE_RESTORE, note=f"整档回退 v{int(rev.revision_no)}",
            meta=meta, generate_pdf=False,
        )
        # Phase 110 归属 —— 材料自身动作：整档回退 → 全部材料回 draft（权威）
        item.status = STATUS_DRAFT
        restored += 1
    _mark_pdf_dirty_if_project(archive)
    await session.flush()
    new_rev = await record_archive_revision(
        session,
        principal=principal,
        archive=archive,
        change_type=CHANGE_RESTORE,
        content=payload,
        note=f"恢复 v{int(rev.revision_no)}",
        meta=meta,
    )
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_type=_TARGET_REVISION,
        target_id=int(rev.id),
        target_name=f"{archive.name} v{new_rev.revision_no}",
        detail={
            "action": "restore_archive_revision",
            "archive_id": int(archive.id),
            "revision_id": int(rev.id),
            "revision_no": int(rev.revision_no),
            "new_revision_no": int(new_rev.revision_no),
            "change_type": rev.change_type,
            "instances_restored": restored,
        },
        meta=meta,
    )
    await _emit(session, int(archive.id), "entry_restored")
    return {
        "archive_id": int(archive.id),
        "revision_id": int(new_rev.id),
        "revision_no": int(new_rev.revision_no),
        "restored_from": int(rev.revision_no),
        "instances_restored": restored,
    }


async def delete_archive_revision(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    revision_id: int,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """删除一条档案级历史记录（Phase 93 §1）：**当前版本 400 拒删**。

    `pdf_version_id` 指向的归档 PDF / 文件版本**保留不动**（「归档文件」是另一条链，
    Phase 93 §7）—— 本端点只删 revision 行。
    """
    archive = await _load_archive(session, archive_id)
    if not is_project_archive(archive):
        raise bad_request(
            "维护档案的历史版本按材料维度删除，请到材料的历史记录操作",
            ErrorCode.INVALID_PARAMETER,
        )
    if not can_administer_project_revision(principal, archive):
        raise forbidden(
            "无权限删除该档案的历史记录；教师归档后只读", ErrorCode.PERMISSION_DENIED
        )
    rev = await _load_archive_revision(session, archive=archive, revision_id=revision_id)
    current_no = (
        await session.execute(
            select(func.coalesce(func.max(ArchiveRevision.revision_no), 0)).where(
                ArchiveRevision.archive_id == int(archive.id),
                ArchiveRevision.maintenance_item_id.is_(None),
            )
        )
    ).scalar_one()
    if int(rev.revision_no) >= int(current_no or 0):
        raise bad_request(
            "当前版本不能删除；请先回退到其它版本再删", ErrorCode.INVALID_PARAMETER
        )
    revision_no = int(rev.revision_no)
    change_type = rev.change_type
    pdf_version_id = int(rev.pdf_version_id) if rev.pdf_version_id else None
    await session.delete(rev)
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.DELETE,
        target_type=_TARGET_REVISION,
        target_id=int(revision_id),
        target_name=f"{archive.name} v{revision_no}",
        detail={
            "action": "delete_archive_revision",
            "archive_id": int(archive.id),
            "revision_id": int(revision_id),
            "revision_no": revision_no,
            "change_type": change_type,
            "pdf_version_id": pdf_version_id,
            "pdf_version_kept": pdf_version_id is not None,
        },
        meta=meta,
    )
    await _emit(session, int(archive.id), "entry_revision_deleted")
    return {
        "archive_id": int(archive.id),
        "revision_id": int(revision_id),
        "revision_no": revision_no,
        "current_revision_no": int(current_no or 0),
        "pdf_version_kept": pdf_version_id is not None,
    }


def classify_review_change(
    *,
    item: Any,
    round_id: int | None,
    round_start: dt.datetime | None,
    last_revision_at: dt.datetime | None,
) -> str:
    """单条材料在本轮「归档后修改」里的**变更类型**（纯函数，Phase 154 §4.3）。

    判据顺序（先具体、后泛化）：

    1. `item.amend_round_id == round_id` → `ADDED`（本轮新建的材料，DR-009 不变式）；
    2. 已 `cancelled` 且 `prev_status` 非空 → `DELETED`（登记待删，审核通过才真删）；
    3. 最后一条 revision 晚于本轮起点 → `MODIFIED`；
    4. 其余 `UNCHANGED`（「归档后修改」不会把它显示出来）。
    """
    if round_id is None:
        return "UNCHANGED"
    amend_round = getattr(item, "amend_round_id", None)
    if amend_round is not None and int(amend_round) == int(round_id):
        return "ADDED"
    if entry_status(item) == STATUS_CANCELLED and getattr(item, "prev_status", None):
        return "DELETED"
    if last_revision_at is not None and round_start is not None:
        if last_revision_at > round_start:
            return "MODIFIED"
    return "UNCHANGED"


def review_material_display_name(item: MaintenanceItem, *, material_id: int) -> str:
    """材料**稳定展示名**（Phase 202 §4.1 唯一口径，前端不再自己拼兜底链）。

    层级：材料名 `title` → 材料编号 `entry_no` → `未命名材料 #<id>`。

    ⚠️ **`form_name` 故意不在兜底层级里** —— 表单名是「原表」信息，不是材料身份：
    同一张表可以被多名成员各填一份，用表单名冒充材料名会让审核人误以为「在删一张表」。
    """
    title = str(getattr(item, "title", None) or "").strip()
    if title:
        return title
    entry_no = str(getattr(item, "entry_no", None) or "").strip()
    if entry_no:
        return entry_no
    return f"未命名材料 #{int(material_id)}"


def review_material_identity(
    item: MaintenanceItem,
    *,
    change_type: str,
    owner_labels: dict[int, tuple[str, str]],
    owner_roles: dict[int, list[Any]],
) -> dict[str, Any]:
    """单条材料的**身份字段**（Phase 202 §4.1，纯函数 —— 便于单测、不查库）。

    - `owner_name`：`real_name` 优先、回落 `username`（全站人物标签同口径）；
    - `owner_role`：多角色取权级最高（`primary_role_code`），查不到为 `None`；
    - `prev_status`：**只有 `DELETED` 行**才给（它是「删除登记前的状态」，
      别的行给出来只会误导审核人）。
    """
    material_id = int(item.id)
    owner_uid = int(item.user_id) if getattr(item, "user_id", None) else None
    owner_pair = owner_labels.get(owner_uid, (None, None)) if owner_uid else (None, None)
    prev_status = getattr(item, "prev_status", None)
    return {
        "entry_no": (str(item.entry_no) if getattr(item, "entry_no", None) else None),
        "owner_user_id": owner_uid,
        "owner_name": ((owner_pair[1] or owner_pair[0]) if owner_uid else None),
        "owner_role": (
            user_repository.primary_role_code(owner_roles.get(owner_uid)) if owner_uid else None
        ),
        "prev_status": (
            str(prev_status) if change_type == "DELETED" and prev_status else None
        ),
        "material_display_name": review_material_display_name(item, material_id=material_id),
    }


async def list_review_materials(
    session: AsyncSession, *, principal: Principal, archive_id: int
) -> list[dict[str, Any]]:
    """审核弹窗的**材料清单 DTO**（Phase 154 第 2 批 §4，`GET /archives/{id}/review-materials`）。

    一条材料一行，`material_type` 只有两类（与产品模型一致）：

    - `FORM` —— 在线表格材料：`form_id` / `form_no` / `form_name` / `form_instance_id` / `revision_no`；
    - `FILE` —— 文件材料：`file_name` / `file_size`（来自该材料唯一那条 active 附件）。

    `change_type`（仅「归档后修改」有意义，其余类型恒 `UNCHANGED`）：

    - `ADDED`   —— `item.amend_round_id == 本轮 amend_draft 记录 id`（本轮新建的材料）；
    - `DELETED` —— 材料已 `cancelled` 且 `prev_status` 非空（登记待删，审核通过才真删）；
    - `MODIFIED`—— 该材料最后一条 revision 晚于本轮起点；
    - `UNCHANGED` —— 其余。

    「归档后修改」**只返回发生变化 / 被删除的材料**（未变化的不铺满审核页）；
    归档提交返回全部材料；删除申请返回**空列表**（前端只显示删除说明）。

    **材料身份字段（Phase 202 §4.1 / §12.3）**：每行除表单信息外还下发
    `entry_no` / `owner_user_id` / `owner_name` / `owner_role` / `prev_status` /
    `material_display_name` —— 审核人据此分辨「删的是哪份材料、属于谁」，
    不再靠 `form_name` 冒充材料名，也不按数组顺序猜配对。
    """
    from app.services import archive_service, material_preview_service

    archive = await archive_service.ensure_can_view_archive(
        session, principal=principal, archive_id=archive_id
    )
    kind = str(getattr(archive, "review_kind", None) or "")
    if kind == "ARCHIVE_DELETE":
        return []

    items = (
        (
            await session.execute(
                select(MaintenanceItem)
                .where(MaintenanceItem.archive_id == int(archive.id))
                .order_by(
                    MaintenanceItem.year.asc(),
                    MaintenanceItem.term.asc(),
                    MaintenanceItem.id.asc(),
                )
            )
        )
        .scalars()
        .all()
    )
    if not items:
        return []
    item_ids = [int(i.id) for i in items]

    # 本轮「归档后修改」的起点（最后一条 amend_draft 记录）：提交审核后
    # `current_amend_round_id()` 会返回 None（它只在「修改中」有效），所以这里直接查记录。
    round_id: int | None = None
    round_start: dt.datetime | None = None
    if kind in ("ARCHIVE_AMEND", "ARCHIVE_AMEND_DRAFT"):
        row = (
            await session.execute(
                select(ReviewRecord.id, ReviewRecord.created_at)
                .where(
                    ReviewRecord.archive_id == int(archive.id),
                    ReviewRecord.action == "amend_draft",
                )
                .order_by(ReviewRecord.id.desc())
                .limit(1)
            )
        ).first()
        if row is not None:
            round_id, round_start = int(row[0]), row[1]

    # 表格目录（form_no / name）+ 每材料最后一条 revision（时间与版本号）
    form_ids = {int(i.form_id) for i in items if i.form_id is not None}
    forms: dict[int, ArchiveForm] = {}
    if form_ids:
        forms = {
            int(f.id): f
            for f in (
                await session.scalars(
                    select(ArchiveForm).where(ArchiveForm.id.in_(form_ids))
                )
            ).all()
        }
    last_rev: dict[int, tuple[dt.datetime | None, int | None]] = {}
    for iid, created, rev_no in (
        await session.execute(
            select(
                ArchiveRevision.maintenance_item_id,
                func.max(ArchiveRevision.created_at),
                func.max(ArchiveRevision.revision_no),
            )
            .where(ArchiveRevision.maintenance_item_id.in_(item_ids))
            .group_by(ArchiveRevision.maintenance_item_id)
        )
    ).all():
        last_rev[int(iid)] = (created, int(rev_no) if rev_no is not None else None)

    # 每材料唯一那条 active 文件（文件材料正文）
    attachments: dict[int, ArchiveFormAttachment] = {}
    for attach_row in (
        await session.scalars(
            select(ArchiveFormAttachment)
            .where(
                ArchiveFormAttachment.maintenance_item_id.in_(item_ids),
                ArchiveFormAttachment.deleted_at.is_(None),
            )
            .order_by(ArchiveFormAttachment.id.asc())
        )
    ).all():
        attach_row_mid = attach_row.maintenance_item_id
        if attach_row_mid is not None:
            attachments.setdefault(int(attach_row_mid), attach_row)

    # 材料归属人姓名 / 角色：**各一次批量查询**（Phase 202 §4.2，禁止循环里逐条查 —— N+1）
    owner_ids = sorted({int(i.user_id) for i in items if i.user_id})
    owner_labels: dict[int, tuple[str, str]] = {}
    owner_roles: dict[int, list[Any]] = {}
    if owner_ids:
        owner_labels = await user_repository.user_labels(session, owner_ids)
        owner_roles = await user_repository.roles_for_users(session, owner_ids)

    result: list[dict[str, Any]] = []
    for item in items:
        iid = int(item.id)
        status = entry_status(item)
        last_created, _ = last_rev.get(iid, (None, None))
        change_type = classify_review_change(
            item=item,
            round_id=round_id,
            round_start=round_start,
            last_revision_at=last_created,
        )
        if round_id is not None and change_type == "UNCHANGED":
            # 「归档后修改」只列变化过的
            continue

        form = forms.get(int(item.form_id)) if item.form_id is not None else None
        attachment = attachments.get(iid)
        _, rev_no = last_rev.get(iid, (None, None))
        result.append(
            {
                "material_id": iid,
                "title": item.title,
                # ---- Phase 202：材料身份（分辨「哪一份、属于谁」） ----
                **review_material_identity(
                    item,
                    change_type=change_type,
                    owner_labels=owner_labels,
                    owner_roles=owner_roles,
                ),
                "material_type": "FORM" if item.form_id is not None else "FILE",
                "form_id": int(item.form_id) if item.form_id is not None else None,
                "form_no": (form.display_no if form is not None else None),
                "form_name": (form.name if form is not None else None),
                "form_instance_id": (
                    int(item.form_instance_id) if item.form_instance_id else None
                ),
                "change_type": change_type,
                "file_name": attachment.file_name if attachment is not None else None,
                "file_size": (
                    int(attachment.file_size or 0) if attachment is not None else None
                ),
                "revision_no": rev_no,
                # Phase 155：文件材料按**扩展名**判能不能在线预览（与预览端点的
                # 可渲染集合同源：`.pdf` 直读 + `conversion_engine` 能转的）。
                # 以前这里只看「有没有文件」，于是 .zip 也亮着「预览」，点了才 415。
                "preview_available": bool(
                    item.form_instance_id
                    if item.form_id is not None
                    else (
                        attachment is not None
                        and material_preview_service.preview_available_for(
                            attachment.file_name
                        )
                    )
                ),
                "status": status,
            }
        )
    return result


async def get_material_file(
    session: AsyncSession, *, principal: Principal, entry_id: int
) -> ArchiveFormAttachment:
    """**文件材料的唯一正文文件**（Phase 154 §2.3）。

    附件挂载下线后，文件材料（`form_id IS NULL`）只有一条正文文件：

    - 只服务文件材料；在线表格材料没有正文文件（内容在 `archive_form_instance` 里）；
    - 取未软删、最早的一条 —— 契约上每份文件材料只允许 1 条 active 附件；
    - 权限 = `can_read_entry`（只读，不判写）；写入口只有「上传文件即建材料」。
    """
    item, archive = await _load_entry(session, entry_id)
    if not can_read_entry(principal, item, archive):
        raise forbidden("超出数据范围，无法查看该材料", ErrorCode.DATA_SCOPE_DENIED)
    if getattr(item, "form_id", None) is not None:
        raise bad_request(
            "在线表格材料没有正文文件，请在填报页查看内容", ErrorCode.INVALID_PARAMETER
        )
    row = (
        await session.scalars(
            select(ArchiveFormAttachment)
            .where(
                ArchiveFormAttachment.maintenance_item_id == int(item.id),
                ArchiveFormAttachment.deleted_at.is_(None),
            )
            .order_by(ArchiveFormAttachment.id.asc())
            .limit(1)
        )
    ).first()
    if row is None:
        raise not_found("该材料还没有上传文件", ErrorCode.FILE_NOT_FOUND)
    return row



def _sanitize_attachment_name(name: str) -> str:
    """文件名净化（与 `form_attachment_service._sanitize_filename` 同口径）。"""
    cleaned = "".join("_" if c in '\\/:*?"<>|\r\n' else c for c in (name or ""))
    return cleaned.strip() or "attachment"


async def register_entry_attachment(
    session: AsyncSession,
    *,
    principal: Principal,
    item: MaintenanceItem,
    archive: Archive,
    field_key: str,
    file_name: str,
    data: bytes,
    meta: dict[str, Any] | None = None,
) -> ArchiveFormAttachment:
    """**材料附件落库的单一实现**（Phase 106 §四.3）—— **不做权限校验**，权限由调用方把关。

    为什么拆出来：项目档案的「成员附件」上传有自己一套分级权限（学院档可直接传 /
    教研档须处于「修改中」），若强行走 `upload_entry_attachment` 会被其中的
    `can_write_entry` + `ensure_archived_edit_write_allowed` 二次拦截，造成行为回归。
    两条上传路径（材料行内上传 / 成员附件通道）因此共用**同一段落盘 + 落 revision + 审计**。
    """
    from app.services import form_attachment_service

    # 2026-12-23：表29「佐证材料」行（压缩包）走专用校验 —— 只收 zip / rar / 7z，
    # 上限放宽到 100MB（`EVIDENCE_MAX_BYTES`）。原先这里统一走
    # `validate_upload`（全局白名单 + 50MB），会把佐证压缩包按 50MB 拒掉。
    if (str(getattr(item, "title", "") or "")).strip() == EVIDENCE_TITLE:
        message = form_attachment_service.validate_evidence_upload(file_name, len(data))
    else:
        allowed = await form_attachment_service.allowed_extensions_for_upload(session)
        message = form_attachment_service.validate_upload(file_name, len(data), allowed)
    if message:
        raise bad_request(message, ErrorCode.INVALID_PARAMETER)

    driver = get_storage_driver()
    extension = Path(file_name).suffix.lower()
    object_key = (
        f"{form_attachment_service.ATTACHMENT_OBJECT_PREFIX}/{uuid.uuid4().hex}{extension}"
    )
    import tempfile

    with tempfile.TemporaryDirectory(prefix="tams-entry-att-") as tmp:
        path = Path(tmp) / "upload"
        path.write_bytes(data)
        driver.put_stream(path, object_key)

    attachment = ArchiveFormAttachment(
        instance_id=int(item.form_instance_id) if item.form_instance_id else None,
        maintenance_item_id=int(item.id),
        field_key=field_key,
        file_name=_sanitize_attachment_name(file_name),
        storage_path=object_key,
        file_size=len(data),
        uploaded_by=principal.user_id,
        uploaded_at=dt.datetime.now(tz=dt.UTC),
    )
    session.add(attachment)
    await session.flush()
    result = await attach_entry_attachment(
        session,
        principal=principal,
        item=item,
        archive=archive,
        attachment=attachment,
        meta=meta,
    )
    await _audit(
        session,
        principal,
        OperationType.UPLOAD,
        target_type=_TARGET_ATTACHMENT,
        target_id=int(attachment.id),
        target_name=attachment.file_name,
        detail={
            "archive_id": int(archive.id),
            "entry_id": int(item.id),
            "field_key": field_key,
            "size": len(data),
            "revision_no": result.get("revision_no"),
        },
        meta=meta,
    )
    return attachment


async def attach_entry_attachment(
    session: AsyncSession,
    *,
    principal: Principal,
    item: MaintenanceItem,
    archive: Archive,
    attachment: ArchiveFormAttachment,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """附件上传后登记版本（由 `form_attachment_service` 调用）。"""
    revision = await record_entry_revision(
        session,
        principal=principal,
        item=item,
        archive=archive,
        content=None,
        change_type=CHANGE_ATTACHMENT,
        note=f"新增附件 {attachment.file_name}",
        generate_pdf=False,
        meta=meta,
    )
    attachment.revision_id = int(revision.id)
    await session.flush()
    # Phase 93 §3.2 写入点④：项目档案附件新增 → 档案级 `attachment` revision
    # （非项目档案零操作；upload_entry_attachment / 表单字段附件都经此处，单一钩点）。
    await record_archive_attachment_revision(
        session,
        principal=principal,
        archive=archive,
        note=f"新增附件 {attachment.file_name}",
        meta=meta,
    )
    await _emit(session, int(archive.id), "attachment_added")
    return {"attachment_id": int(attachment.id), "revision_no": int(revision.revision_no)}


async def _find_empty_material(
    session: AsyncSession, *, archive_id: int, user_id: int
) -> MaintenanceItem | None:
    """**无表**档案下的一份**空材料**（Phase 105 §五.4「第一次上传优先复用」）。

    空材料 = 同一档案 + 同一归属人 + `form_id IS NULL` + 未作废 + **无内容版本** +
    **无未软删附件**。判定用「最早一条」（`order by id asc`），与 `ensure` 的取用顺序一致。

    背景：用户在「材料清单」点过「+ 新增材料」（或历史遗留）留下一行空材料后，再点
    「上传文件」会**又建一行**，形成「空材料 + 新上传材料」双行噪音。现在第一次上传
    优先把文件挂到那条空材料上；**第二次起**（空材料已被占用，不再满足「无附件」）才新建，
    因此「每次提交 = 一条材料」的语义不丢。
    """
    stmt = (
        select(MaintenanceItem)
        .where(
            MaintenanceItem.archive_id == int(archive_id),
            MaintenanceItem.user_id == int(user_id),
            MaintenanceItem.form_id.is_(None),
            MaintenanceItem.status != STATUS_CANCELLED,
            ~select(ArchiveRevision.id)
            .where(ArchiveRevision.maintenance_item_id == MaintenanceItem.id)
            .exists(),
            ~select(ArchiveFormAttachment.id)
            .where(
                ArchiveFormAttachment.maintenance_item_id == MaintenanceItem.id,
                ArchiveFormAttachment.deleted_at.is_(None),
            )
            .exists(),
        )
        .order_by(MaintenanceItem.id.asc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalars().first()


async def find_or_create_member_material(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    member_user_id: int,
    title: str | None = None,
    meta: dict[str, Any] | None = None,
) -> MaintenanceItem:
    """取该成员在**本档案**下的「对应材料」；没有就新建一条**无表**材料（Phase 106 §四.3）。

    顺序（与「上传文件即建材料」的复用规则同源）：

    1. 该成员的**空材料**（`_find_empty_material`）→ 复用；
    2. 该成员**最早的未作废材料** → 直接挂上去（有表项目档案的材料由 `configure_project`
       生成，每人一条，这一步即「挂到该成员对应材料」）；
    3. 都没有 → 新建一条 `form_id IS NULL` 的无表材料，归属该成员
       （§四.3「没有材料行时，上传附件自动创建一条无表材料」）。

    ⚠️ 调用方须已完成权限校验（本函数只做归属定位，不判权限）。
    """
    existing = await _find_empty_material(
        session, archive_id=int(archive.id), user_id=int(member_user_id)
    )
    if existing is not None:
        if title and not existing.title:
            existing.title = str(title).strip() or None
            await session.flush()
        return existing
    found = (
        (
            await session.execute(
                select(MaintenanceItem)
                .where(
                    MaintenanceItem.archive_id == int(archive.id),
                    MaintenanceItem.user_id == int(member_user_id),
                    MaintenanceItem.status != STATUS_CANCELLED,
                )
                .order_by(MaintenanceItem.id.asc())
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    if found is not None:
        return found
    deadline = await _entry_deadline_default(
        session, archive, year=int(archive.year), term=0
    )
    return await create_material(
        session,
        principal=principal,
        archive=archive,
        user_id=int(member_user_id),
        form_id=None,
        title=(str(title).strip() or None) if title else None,
        deadline=deadline,
        year=int(archive.year),
        term=0,
        meta=meta,
    )


async def upload_archive_entry_with_file(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    file_name: str,
    data: bytes,
    title: str | None = None,
    owner_user_id: int | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """**上传文件即建材料**（Phase 88 §2.1，唯一真源）。

    「材料清单 → 上传文件」（无表档案）与「附件页签 → 上传附件」（仅附件档案）
    **共用本函数**（前者经 `POST /archives/{id}/entries/upload`，后者同端点）。

    - **Phase 105 §五.4（本轮的变更）**：先找同档案 + 同归属人的**空材料**并**复用它**；
      找不到空材料才新建 —— 这样既消灭「空材料 + 新上传材料」双行，又保留
      「第二条起每次上传 = 一条新材料」的语义（复用后该材料已有附件，不再算空）。
      旧口径（Phase 88 §2.1「每次调用恒新建、不要合并」）**已被本口径取代**；
    - 同一请求内**只建一条** —— `create_material` 在本函数里只出现一次；
    - 材料名取**文件名**（§2.3「材料名回落显示文件名」的服务端版本，前端无需再拼）；
    - 附件挂到该材料（`archive_form_attachment.maintenance_item_id`）并落一条
      `attachment` revision（`can_submit` 要求 `revision_count >= 1`，因此上传即时可提交）。

    **Phase 88 §2.6 代传口径**（`owner_user_id`，可选）：

    - 缺省（`None`）→ **谁上传谁的材料**（教师端 / 我的维护档案，行为与 Phase 88 一致）；
    - 传值 → **代该负责人上传**：材料 `user_id = owner_user_id`（归属负责人），
      附件 `uploader_id` 仍记**实际操作人**（`principal`，由 `upload_entry_attachment` 写入）；
    - ⚠️ 传值者**必须是管理员**（`maintenance:configure|override` / 超管，本范围），
      否则 403 —— 否则任何教师都能把材料塞到别人名下。

    **Phase 126 §1.2**：首附件改走**无闸门**的 `register_entry_attachment`，不再经
    `upload_entry_attachment` 的 Phase 81 归档写闸 —— 否则「管理员为已归档档案上传建材料」
    会被该闸 403（仅超管可通），与「绑表新增」行为分叉。见 DR-007。
    """
    from app.services import form_attachment_service

    archive = await _load_archive(session, archive_id)
    if not supports_material_chain(archive):
        raise bad_request("该档案不支持上传材料", ErrorCode.INVALID_PARAMETER)
    if not await can_add_entry(session, principal, archive):
        raise forbidden("无权限为该档案上传文件", ErrorCode.PERMISSION_DENIED)

    # Phase 88 §2.6：代传只在管理员手上才生效（归属负责人，操作痕迹留上传人）
    material_user_id = int(principal.user_id)
    if owner_user_id is not None and int(owner_user_id) != int(principal.user_id):
        if not can_administer_maintenance(principal, archive):
            raise forbidden("仅管理员可代负责人上传材料", ErrorCode.PERMISSION_DENIED)
        material_user_id = int(owner_user_id)

    clean_title = (str(title).strip() if title and str(title).strip() else "") or str(
        file_name or ""
    ).strip()
    # Phase 105 §五.4：先复用空材料（第一次上传），没有才新建（第二次起）
    item = await _find_empty_material(
        session, archive_id=int(archive.id), user_id=int(material_user_id)
    )
    if item is None:
        deadline = await _entry_deadline_default(
            session, archive, year=int(archive.year), term=0
        )
        item = await create_material(
            session,
            principal=principal,
            archive=archive,
            # 「上传即建材料」= 谁上传谁的材料（项目协作人也能在自己名下建材料）；
            # 管理员代传时 = 该负责人的材料（§2.6）
            user_id=material_user_id,
            form_id=None,
            title=clean_title or None,
            deadline=deadline,
            year=int(archive.year),
            term=0,
            meta=meta,
        )
        # Phase 130 §A2：**上传建材料 = 视为修改**（与「+ 新增材料」同规则）。
        # ⚠️ 只在**新建**分支调用 —— 上方「复用空材料」分支是本轮之前就存在的材料，
        # 不属于本轮新增（Phase 105 §五.4 的复用语义），不得登记轮次。
        await _mark_new_material_amend_round(
            session, principal=principal, archive=archive, item=item
        )
    elif not item.title and clean_title:
        # 复用空材料时顺带补材料名（原「空材料」没有名字）
        item.title = clean_title
        await session.flush()
    # Phase 126 §1.2：首附件落**无闸门**的 `register_entry_attachment`（Phase 106 §四.3 同款先例）。
    # 本函数的权威判据是上方那句 `can_add_entry` —— 它就是「新增材料」本身；而
    # `upload_entry_attachment` 里那道 Phase 81 归档写闸（`archived_edit_write_blocked`
    # = 归档 ∧ ¬超管）保护的是「**既有**归档产物的编辑类写入」，对「新建材料 + 首附件」
    # 不成立，且会让两条同义入口行为分叉：绑表新增（`add_archive_entry`，本就无该闸）
    # 放行，而上传建材料对教研 / 学院管理员 403（仅附件型归档档案上 =「按钮能点、一点就 403」）。
    # 白名单 / 50MB 校验、落盘、落 revision、审计全在 `register_entry_attachment` 内，不丢。
    # 详见 docs/decisions/DR-007-admin-add-material-on-archived-archive.md。
    attachment = await register_entry_attachment(
        session,
        principal=principal,
        item=item,
        archive=archive,
        field_key=form_attachment_service.GENERAL_ATTACHMENT_KEY,
        file_name=file_name,
        data=data,
        meta=meta,
    )
    # 2026-12-23：表29 上传正文后自动补一条「佐证材料（压缩包）」行（幂等）。
    await ensure_evidence_material(
        session,
        principal=principal,
        archive=archive,
        user_id=int(material_user_id),
        year=int(archive.year),
        term=0,
        meta=meta,
    )
    await _emit(session, int(archive.id), "entry_added")
    return {
        "entry_id": int(item.id),
        "archive_id": int(archive.id),
        "title": item.title,
        "attachment_id": int(attachment.id),
        "file_name": attachment.file_name,
        "file_size": int(attachment.file_size or 0),
    }


async def replace_material_file(
    session: AsyncSession,
    *,
    principal: Principal,
    entry_id: int,
    file_name: str,
    data: bytes,
    title: str | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """**替换文件材料的正文文件**（Phase 154 第 2 批 §3，`POST /archive-entries/{id}/file`）。

    为什么要这个入口：创建文件材料只有「上传即建材料」一条路，想换文件只能删了重传，
    而 `_ensure_not_last_material` 禁止删最后一份 —— **只有一份文件材料时永远换不了文件**。

    口径：

    - 只服务文件材料（`form_id IS NULL`）；在线表格材料直接 400（它没有正文文件）；
    - 权限与 `save_archive_entry` 同一条序列：`can_write_entry` +
      `can_edit_maintenance_material`（作废 / 审核中 / 归档 各自给明确错误）；
    - **不新建材料、不改 `entry_id`**；材料名默认不动，传 `title` 才改；
    - 旧文件**软删**（`deleted_at`，不物理删、不回写历史 `attachment_manifest_json`），
      新文件走 `register_entry_attachment` 同一条落盘 / revision / 审计链路；
    - 返回 `revision_no` 便于前端提示「已生成 vN」。
    """
    from app.services import form_attachment_service

    item, archive = await _load_entry(session, entry_id)
    if item.form_id is not None:
        raise bad_request(
            "在线表格材料没有正文文件，请直接修改表格内容",
            ErrorCode.INVALID_PARAMETER,
        )
    # 2026-12-23：表29「佐证材料」行只收**压缩包**（zip / rar / 7z）—— 先于权限与状态校验，
    # 避免老师先点了上传再看到“没权限”。正文行（T29 主材料）不受影响。
    if (item.title or "").strip() == EVIDENCE_TITLE:
        evidence_msg = validate_evidence_filename(file_name)
        if evidence_msg:
            raise bad_request(evidence_msg, ErrorCode.INVALID_PARAMETER)
    if not can_write_entry(principal, item, archive):
        raise forbidden("无权限修改该材料", ErrorCode.PERMISSION_DENIED)
    editable, reason = can_edit_maintenance_material(principal, item, archive=archive)
    if not editable and reason == "maintenance_cancelled":
        raise bad_request(
            "已作废的材料不可编辑，请联系管理员撤销取消", ErrorCode.INVALID_PARAMETER
        )
    if not editable and reason == READONLY_ARCHIVE_REVIEWING:
        raise forbidden(
            "档案正在审核中，当前不可修改；请等待审核结果，退回后再修改",
            ErrorCode.FORBIDDEN,
        )
    if not editable and reason == "maintenance_archived":
        raise forbidden(
            "档案已归档，本人不可直接修改；如需变更请联系教研/学院管理员",
            ErrorCode.FORBIDDEN,
        )
    if not editable:
        raise bad_request("当前状态不可编辑", ErrorCode.INVALID_PARAMETER)

    # Phase 195：归档后替换正文文件同样先进入「修改中」，保证本轮 revision
    # 落在 amend 锚点之后，并可由实际编辑人提交审核。
    if archive_is_archived(archive):
        await _ensure_amend_draft_started(session, principal, archive)

    # 旧正文软删（一份文件材料契约上只有 1 条 active，这里按「全部 active」兜住存量脏数据）
    existing = (
        await session.scalars(
            select(ArchiveFormAttachment).where(
                ArchiveFormAttachment.maintenance_item_id == int(item.id),
                ArchiveFormAttachment.deleted_at.is_(None),
            )
        )
    ).all()
    now = dt.datetime.now(tz=dt.UTC)
    for row in existing:
        row.deleted_at = now
    await session.flush()

    attachment = await register_entry_attachment(
        session,
        principal=principal,
        item=item,
        archive=archive,
        field_key=form_attachment_service.GENERAL_ATTACHMENT_KEY,
        file_name=file_name,
        data=data,
        meta=meta,
    )
    clean_title = str(title).strip() if title and str(title).strip() else ""
    if clean_title:
        item.title = clean_title
        await session.flush()
    # 2026-12-23：T29 的佐证行（压缩包）上传成功后，若档案下还没有佐证材料行就补一条；
    # 幂等 —— 已有则不动，避免重复建行。
    if item.form_id is None:
        await ensure_evidence_material(
            session,
            principal=principal,
            archive=archive,
            user_id=int(item.user_id) if getattr(item, "user_id", None) else None,
            year=int(item.year) if getattr(item, "year", None) is not None else None,
            term=int(item.term or 0),
            meta=meta,
        )
    revision_no = await session.scalar(
        select(func.max(ArchiveRevision.revision_no)).where(
            ArchiveRevision.maintenance_item_id == int(item.id)
        )
    )
    await _emit(session, int(archive.id), "entry_saved")
    return {
        "entry_id": int(item.id),
        "attachment_id": int(attachment.id),
        "file_name": attachment.file_name,
        "file_size": int(attachment.file_size or 0),
        "revision_no": int(revision_no) if revision_no is not None else None,
    }



async def entry_for_instance(
    session: AsyncSession,
    instance_id: int,
    *,
    principal: Principal | None = None,
    backfill: bool = False,
    allow_project: bool = False,
) -> tuple[MaintenanceItem, Archive] | None:
    """按在线实例反查年度记录。

    默认只认维护档案（既有调用点语义不变）；`allow_project=True` 供
    `form_service.save_draft` 的项目档案修改链使用，让项目材料保存也落 revision。

    Phase 88 §2.2：`backfill=True` 时，**「有实例无材料」按需幂等补建** ——
    线上实测的 3 条断链（`archive_form_instance` 存在但 `maintenance_item` 缺失）
    会因此首次访问即自愈，不再卡在「提交时找不到材料」。

    - 幂等键 = `form_instance_id`（同一实例最多补建一条；补建前先查一次，补建后再查一次）；
    - **只**对材料链路档案生效，且**只认维护档案**（保持既有调用点语义不变：
      `form_service` 的 4 处调用靠本函数的维护档案 guard 走老路径，不能顺手放开）；
    - `principal` 为空时跳过审计（用于纯读调用链）。
    """
    instance = await session.get(ArchiveFormInstance, int(instance_id))
    item = (
        await session.execute(
            select(MaintenanceItem).where(
                MaintenanceItem.form_instance_id == int(instance_id)
            )
        )
    ).scalars().first()
    if item is not None and item.archive_id is not None:
        archive = await session.get(Archive, int(item.archive_id))
        if archive is None:
            return None
        if not is_maintenance_archive(archive) and not (
            allow_project and is_project_archive(archive)
        ):
            return None
        return item, archive

    if not backfill or instance is None or instance.archive_id is None:
        return None
    archive = await session.get(Archive, int(instance.archive_id))
    if archive is None or not supports_material_chain(archive):
        return None
    if is_project_archive(archive) and await archive_has_entries(session, int(archive.id)):
        # 项目档案的材料由 `configure_project` 生成（含「无表」可见性材料）；
        # 档案下**已有材料**说明它不是「有实例无材料」的断链 → **不补建**，
        # 否则会与配置生成的材料重复计数（§7 风险 3 / §4「项目档案（有表）不变」）。
        return None
    # 再查一次（并发 / 复用调用方已查结果）：同一实例只能有一条材料
    existing = (
        await session.execute(
            select(MaintenanceItem).where(
                MaintenanceItem.form_instance_id == int(instance_id)
            )
        )
    ).scalars().first()
    if existing is not None:
        return existing, archive
    recovered = await create_material(
        session,
        principal=principal or _system_principal(),
        archive=archive,
        user_id=int(archive.responsible_user_id or instance.created_by or 0),
        form_id=getattr(instance, "form_id", None),
        form_version_id=getattr(instance, "version_id", None),
        form_instance_id=int(instance.id),
        year=int(getattr(instance, "year", None) or archive.year),
        term=int(getattr(instance, "term", 0) or 0),
        audit=principal is not None,
    )
    return recovered, archive


def _system_principal() -> Principal:
    """补建材料时的兜底主体（仅用于审计字段非空；调用方无 principal 的纯读链）。"""
    return Principal(
        user_id=0,
        username="system",
        real_name="system",
        college_id=None,
        department_id=None,
        is_super=False,
        permissions=frozenset(),
    )


__all__ = [
    "CHANGE_ATTACHMENT",
    "CHANGE_RESTORE",
    "CHANGE_SAVE",
    "CHANGE_SUBMIT",
    "STATUS_CANCELLED",
    "STATUS_DRAFT",
    "STATUS_FINALIZED",
    "add_archive_entry",
    "attach_entry_attachment",
    "build_entry_no",
    "build_entry_title",
    "build_series_key",
    "can_add_entry",
    "can_administer_maintenance",
    "can_cancel_entry",
    "can_edit_entry",
    "can_edit_maintenance_material",
    "can_ensure_entry",
    "can_manage_own_archive_content",
    "can_read_entry",
    "can_reopen_entry",
    "can_submit_maintenance",
    "can_write_entry",
    "cancel_archive_entry",
    "classify_review_change",
    "create_material",
    "delete_entry_revision",
    "ensure_archive_entry",
    "ensure_archive_entry_for_archive",
    "ensure_entry_no",
    "ensure_entry_submission_identity",
    "entry_for_instance",
    "entry_status",
    "finalize_archive_entry",
    "get_entry_detail",
    "get_entry_revision",
    "get_material_file",
    "get_or_create_archive_series",
    "is_archive_member",
    "is_maintenance_archive",
    "is_project_archive",
    "list_archive_entries",
    "list_entry_revisions",
    "list_review_materials",
    "load_entry_for_write",
    "maintenance_submit_precheck",
    "max_item_deadline",
    "normalize_status",
    "parse_series_form_id",
    "record_entry_revision",
    "reopen_archive_entry",
    "replace_material_file",
    "restore_entry_revision",
    "save_archive_entry",
    "submit_archive_entry",
    "submit_maintenance_archive",
    "submit_maintenance_blocked_reason",
    "supports_material_chain",
    "upload_archive_entry_with_file",
]
