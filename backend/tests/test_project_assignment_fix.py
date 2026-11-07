"""项目下发维护项「逐项目配置行」修复的契约测试（离线，无 DB）。

2026-10-05 线上实测发现的 BUG：
- create_project 旧实现按 (user_id, form_id) 复用历史配置行，item_create 的
  「一个配置行只能有一条维护项」会直接返回**别的项目**的维护项；
- 可见性维护项旧实现 assignment_id=None →「我维护的档案」永远看不到。

本文件锁定修复后的两个不变量：
1. 可见性维护项必须有自己的配置行（assignment_id 非空）；
2. create_project 不再查找/复用历史配置行，逐项目新建。
"""

from __future__ import annotations

import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.models.maintenance import MaintenanceAssignment, MaintenanceItem
from app.services import archive_service
from app.services import maintenance_chain_service as service

SERVICE_SRC = (
    Path(__file__).resolve().parents[1] / "app" / "services" / "maintenance_chain_service.py"
).read_text(encoding="utf-8")


class _FakeSession:
    """够用的假 session：scalar 恒空、add 收集、flush 发号。"""

    def __init__(self) -> None:
        self.added: list[object] = []
        self._seq = 0

    async def scalar(self, _stmt: object) -> None:  # noqa: ANN001
        return None

    def add(self, obj: object) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                self._seq += 1
                obj.id = 1000 + self._seq  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_visibility_item_gets_own_assignment() -> None:
    session = _FakeSession()
    user = SimpleNamespace(id=6, college_id=1, department_id=3)

    created = await service._ensure_project_member_visibility_item(
        session,  # type: ignore[arg-type]
        archive_id=173,
        user=user,  # type: ignore[arg-type]
        year=2026,
        term=0,
        deadline=None,
        created_by=7,
        fallback_college_id=1,
        fallback_department_id=3,
    )

    assert created is True
    assignments = [o for o in session.added if isinstance(o, MaintenanceAssignment)]
    items = [o for o in session.added if isinstance(o, MaintenanceItem)]
    assert len(assignments) == 1
    assert len(items) == 1
    # 关键不变量：可见性项也必须挂自己的配置行（否则「我维护的档案」看不到）
    assert items[0].assignment_id == assignments[0].id
    assert items[0].form_id is None
    assert items[0].archive_id == 173


def test_create_project_creates_assignment_per_project_item() -> None:
    """create_project 表单项：逐项目新建配置行，不再复用历史配置行。"""
    assert "项目档案下发（逐项目配置行）" in SERVICE_SRC

    # 定位 create_project 内表单项创建段落（锚点在调用之前的注释），确认逐项目新建配置行
    marker = "修复：配置行**逐项目新建**"
    assert marker in SERVICE_SRC
    window_start = SERVICE_SRC.index(marker)
    window = SERVICE_SRC[window_start : window_start + 2600]
    assert "await repo.assignment_create(" in window
    assert "assignment_id=int(assignment.id)," in window
    # 旧实现的“先找历史配置行再复用”必须消失
    assert "existing_assignment = await session.scalar" not in window

# ---------------------------------------------------------------------------
# 2026-10-05 全链路测试追加发现的两个 bug
# ---------------------------------------------------------------------------


def _function_body(name: str) -> str:
    """按顶层 def 边界截取函数体（比固定字符窗口严谨，避免张冠李戴）。"""
    lines = SERVICE_SRC.split("\n")
    start = None
    for i, line in enumerate(lines):
        if line.startswith(f"async def {name}(") or line.startswith(f"def {name}("):
            start = i
            break
    assert start is not None, f"未找到函数 {name}"
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if lines[j].startswith(("async def ", "def ", "class ")):
            end = j
            break
    return "\n".join(lines[start:end])


def test_owner_submit_resolves_reviewers_with_real_submitter() -> None:
    """提交时必须先把 review_submitter_id 写成负责人，再解析审核人。

    旧实现先解析（用 archive.uploader_id = 学院立项人）→ 学院层级 → 免审空集
    → 报「尚未配置审核人」，学院下发的项目负责人永远提交不了。
    """
    body = _function_body("owner_submit_project")
    set_idx = body.index("archive.review_submitter_id = principal.user_id")
    resolve_idx = body.index("reviewers = await archive_service._archive_reviewers")
    assert set_idx < resolve_idx, "必须先写 review_submitter_id 再解析审核人"


def test_project_member_item_queries_are_archive_scoped() -> None:
    """成员相关查询必须限定本档案，避免同一(人,表)在多个项目间串档。

    覆盖：成员列表的 item 统计 / 协作人标记完成 / 负责人重新开放。
    """
    for name in ("list_project_members", "mark_member_ready", "reopen_project_members"):
        body = _function_body(name)
        assert "MaintenanceItem.archive_id == archive.id" in body, f"{name} 缺档案限定"

def test_owner_submit_delegates_to_submit_archive() -> None:
    """提交必须委托 submit_archive，且不得先手动置 submitted。

    旧实现先置 submitted、再（仅 confirm 分支）调 submit_archive，
    后者会报「当前状态（submitted）不可重复提交」→ 二次确认提交必失败。
    """
    body = _function_body("owner_submit_project")
    assert "await archive_service.submit_archive(" in body
    assert "archive.status = ArchiveStatus.SUBMITTED" not in body


def test_mark_member_ready_uses_member_channel() -> None:
    """协作人「标记完成」必须走成员通道，不能用只放负责人/管理员的取档函数。"""
    body = _function_body("mark_member_ready")
    assert "_project_archive_for_member(" in body
    assert "_get_project_archive(session, principal=principal, archive_id=archive_id)" not in body

def test_owner_submit_blocks_when_collaborators_pending() -> None:
    """协作人没做完时**不允许提交**（不再返回 need_confirm 二次确认放行）。"""
    body = _function_body("owner_submit_project")
    assert "暂不能提交" in body
    assert "need_confirm" not in body

def test_member_attachment_file_type_is_constraint_safe() -> None:
    """成员附件**不再写 `archive_member_attachment`**（Phase 106 §四.3 → Phase 154 下线）。

    历史：该表 `file_type` 受 `ck_member_attachment_file_type` 约束（只允许
    original / pdf / image_pdf），旧实现写文件扩展名（txt/docx…）→ CheckViolationError 500。
    Phase 106 起成员附件改落材料附件；**Phase 154 起整个成员附件上传通道删除**
    （建文件材料的唯一入口是「上传即建材料」），因此本用例守卫「旧函数不存在」，
    并钉住新入口仍走 `archive_form_attachment`（无该 CHECK 约束）。
    """
    assert not hasattr(service, "upload_member_attachment"), (
        "成员附件上传通道已随 Phase 154 下线"
    )
    from app.services import archive_entry_service

    upload_src = inspect.getsource(archive_entry_service.upload_archive_entry_with_file)
    assert "register_entry_attachment(" in upload_src
    assert "ArchiveMemberAttachment(" not in upload_src


def test_reassign_syncs_assigned_scope() -> None:
    """改派后必须按实际维护项重建双方 assigned_scope（keep_progress 同步 old/new）。"""
    body = _function_body("reassign_project_owner")
    assert "_sync_member_scope(" in body
    assert "member=old_owner)" in body
    assert "member=new_member)" in body


def test_reassign_reset_dedupes_existing_item() -> None:
    """reset 改派：新负责人已有同表项时必须复用，不能建第二条重复维护项。"""
    body = _function_body("reassign_project_owner")
    assert "existing_new_item" in body

ARCHIVE_SRC = (
    Path(__file__).resolve().parents[1] / "app" / "services" / "archive_service.py"
).read_text(encoding="utf-8")


def _slice_function(src: str, name: str) -> str:
    """在任意源码里按顶层 def 边界截取函数体（`_function_body` 只扫链服务源码）。"""
    lines = src.split("\n")
    start = next(
        (
            i
            for i, line in enumerate(lines)
            if line.startswith(f"async def {name}(") or line.startswith(f"def {name}(")
        ),
        None,
    )
    assert start is not None, f"未找到函数 {name}"
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if lines[j].startswith(("async def ", "def ", "class ")):
            end = j
            break
    return "\n".join(lines[start:end])


def test_attachment_only_submit_skips_version_requirement() -> None:
    """仅文件项目没有在线表格实例，提交时不能再用「尚无有效版本」挡死。

    Phase 91 §2.8：豁免判据从「档案形态（ATTACHMENT_ONLY）」换成「实际有内容」
    （`_has_any_material_content`）——FORM_ONLY 下只有仅文件材料的档案同样放行。

    Phase 154 修订：`ATTACHMENT_ONLY` 又回到 `submit_archive`，但**不是**用来豁免，
    而是**实时复核**文件材料（A 通道也拦「确认后把文件删了」）。故这里断言：
    内容闸仍走 `_has_any_material_content`，而仅文件项目另加
    `_member_file_material_counts` 复核。
    """
    # 注：原断言用「起始 idx + 5000 字符」窗口，Phase 154 让 submit_archive 变长后
    # 窗口截不到内容闸（HANDOFF 未提，属实现变化）→ 改成按 def 边界截全函数体。
    body = _slice_function(ARCHIVE_SRC, "submit_archive")
    assert "_has_any_material_content" in body
    assert "ATTACHMENT_ONLY" in body
    assert "_member_file_material_counts" in body

def test_archive_submit_blocks_pending_collaborators_for_projects() -> None:
    """底层提交通道也要拦：填报页「保存并提交审核」走 /archives/{id}/submit。

    只在 /maintenance/projects/{id}/submit 拦会被绕过（用户实测就绕过了）。
    """
    idx = ARCHIVE_SRC.index("async def submit_archive")
    body = ARCHIVE_SRC[idx : idx + 6000]
    assert "协作人没确认完不能提交" in body
    assert "位协作人未完成，暂不能提交" in body

def test_self_assignment_cancelled_creates_new_instead_of_reviving() -> None:
    """撤销后允许重新新增同类维护档案 —— 但**不再复活旧行**（Phase 163A / 165D）。

    用户诉求没变（「撤销之后还能建同样的表」），实现换了两次：

    - 旧：命中 `cancelled` 配置 → 把它改回 `active`、把旧材料重置成 `pending`；
    - 163A：不看 `cancelled`，改成「旧行只读，另建一条 assignment + item」；
    - 165D：连「看配置行状态」这一步都去掉了 —— 判据换成一个入口
      `find_blocking_maintenance_scope()`（scope × **档案状态**），
      因为撤销只改配置行、档案还在草稿时，那份档案仍然是「手上有一份」。

    所以这里守的只剩两件事：仍要认得旧配置（自愈要用），且**没有任何**按
    `assignment.status` 分流 / 复活旧行的写法。
    """
    body = _function_body("create_self_assignments")
    assert "assignment_find_self(" in body  # 仍要认出旧配置：自愈要看它
    # 判重只认一个入口（不按 assignment.status 自己再推一遍）
    assert "find_blocking_maintenance_scope(" in body
    assert "is_blocking(" in body
    assert 'str(existing.status) == "cancelled"' not in body
    # 复活的三件套一个都别再出现
    assert "self_revive" not in body
    assert 'existing.status = "active"' not in body
    assert "revived_ids" not in body

def test_auto_archive_is_item_driven() -> None:
    """到期任务必须以 maintenance_item 为驱动（含无档案 / 仅附件）——**保留自动建档**。

    Phase 37 修的真 bug：仅附件 / 从未填报的维护项没有 archive 行，教师端根本看不到。
    Phase 72：到期升级为**自动提交**（by='auto'，落 submit 版本 + PDF + 通知）；
    `item.status` 只会被置 `finalized`（绝不 `locked`）。
    """
    body = _function_body("auto_archive_due")
    assert "select(MaintenanceItem)" in body
    assert "_create_plain_archive_for_item(" in body
    assert "_create_archive_for_item(" in body
    assert "archive_type" in body  # 项目档案不自动提交
    assert 'item.status = "locked"' not in body
    assert "record_entry_revision(" not in body


def test_archive_status_syncs_to_maintenance_items() -> None:
    """提交/归档/退回必须把状态同步到维护项，否则「列表待维护、点进去锁定」。"""
    assert "async def _sync_project_items_status(" in ARCHIVE_SRC
    submit_idx = ARCHIVE_SRC.index("async def submit_archive")
    submit_body = ARCHIVE_SRC[submit_idx : submit_idx + 8000]
    assert "_sync_project_items_status(session, archive=archive)" in submit_body
    review_idx = ARCHIVE_SRC.index("async def review_archive")
    review_body = ARCHIVE_SRC[review_idx : review_idx + 9000]
    assert "_sync_project_items_status(session, archive=archive)" in review_body


def test_archived_amend_terminal_paths_sync_item_status() -> None:
    """Phase 109：**归档后修改**的三条终态路径也必须同步材料状态。

    漏同步的后果是材料永久停在保存时被打回的 `draft` → 已归档档案同时出现在
    「我维护中的档案」并从「已归档」漏掉（`docs/phase109-*.md` §1.1）。

    ⚠️ 本用例是**调用点清单的契约** —— 以后新增任何「会改 `archive.status` 的终态路径」，
    必须同时把符号名加进来，否则这处漂移会再犯一次。
    """
    for fn in (
        archive_service.submit_amend,
        archive_service._review_amend,  # noqa: SLF001 - 契约测试直取私有函数源码
        archive_service.discard_amend_draft,
    ):
        src = inspect.getsource(fn)
        assert "_sync_project_items_status(session, archive=archive)" in src, fn.__name__
