"""Phase 226（2026-11-19 用户口径）：学年档案任务发布 + 档案中心逐项分配。

用户描述的主线：

> 每年教研室主任在项目管理中发布一学年档案任务，教研室主任在档案中心看到档案任务，
> 将档案逐项分配给不同的老师做档案，每个老师有若干项档案需要做，老师在自己账号中的
> 档案中心完成档案，提交，由教研主任审核，院系管理员可以看到所有教研室和院系的档案。

裁定（AskUserQuestion）：
- 「发布一学年档案任务」→ **每年建一个年度项目**；
- 「逐项分配」入口 → **档案中心列表内直接分配**。

本文件审查四件事：

1) **分配**只换负责人：不动状态、不产生版本、不打 `review_kind=EDIT`
   （那会让「换人」变成「档案被修改」），并且要同步 `OWNER` 成员行 + 写审计；
2) 分配的**闸门**：作废 / 审核中 / 未分配池 / 越权一律拒绝；
3) **发布**的幂等与载体口径：同 (学年, 组织, 栏目) 已有档案就跳过；
   `entry_mode=UPLOAD` 的栏目走仅附件，`FORM` 挂该栏目的表；
4) 路由注册顺序（`/archives/annual-task/*` 必须在 `/archives/{archive_id}` 之前）
   与前端入口（负责人一列 + 行内「分配」）。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError
from app.models.enums import DataScope
from app.schemas.archives import ArchiveAssignRequest
from app.services import annual_task_service

ROOT = Path(__file__).resolve().parents[2]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


SERVICE = _read("backend/app/services/archive_service.py")
ANNUAL = _read("backend/app/services/annual_task_service.py")
ENDPOINTS = _read("backend/app/api/v1/endpoints/archives.py")
VIEW = _read("frontend/src/views/ArchivesView.vue")
API = _read("frontend/src/api/archives.ts")


def _func(text: str, name: str) -> str:
    """按缩进取出一个顶层函数（含函数体），不靠行号。

    多行签名的收尾 `) -> X:` 也在第 0 列，不能当「函数结束」判据 —— 与 `)` 一并放行。
    """
    head = text.index(f"async def {name}(") if f"async def {name}(" in text else text.index(
        f"def {name}("
    )
    body: list[str] = []
    for index, line in enumerate(text[head:].splitlines()):
        if index > 0 and line.strip() and not line.startswith((" ", "\t", ")")):
            break
        body.append(line)
    return "\n".join(body)


def _principal(
    *,
    user_id: int = 1,
    department_id: int | None = None,
    college_id: int | None = 1,
    scope: DataScope = DataScope.DEPARTMENT,
    is_super: bool = False,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=college_id,
        department_id=department_id,
        roles=("DEPARTMENT_ADMIN",),
        permissions=frozenset({"archive:update", "archive:create"}),
        data_scope=scope,
        is_super=is_super,
    )


# --------------------------------------------------------------------------- #
# 1) 分配：只换负责人
# --------------------------------------------------------------------------- #
def test_assign_only_touches_responsible_and_member_rows() -> None:
    body = _func(SERVICE, "_reassign_one")
    # 正面：改负责人 + 同步 OWNER 成员行 + 写分配审计
    assert "archive.responsible_user_id = int(responsible_user_id)" in body
    assert "ArchiveMember(" in body
    assert "role=\"OWNER\"" in body
    assert '"action": "assign"' in body
    assert "await _validate_responsible(" in body
    # 反面：不碰状态、不产生版本、不改审核语义
    assert "archive.status =" not in body
    assert "archive.review_kind" not in body
    assert "ArchiveVersion(" not in body


def test_assign_syncs_material_owner_and_instance_member() -> None:
    """分配必须连带「材料归属」与「实例成员」—— 否则老师分到了却填不了。

    2026-11-19 实测踩到的坑：只改 `archive.responsible_user_id` 时，老师点保存
    直接被 400「当前状态不可编辑」（真因是 `can_edit_maintenance_material()` 用
    `maintenance_item.user_id == 本人` 判「是不是我的材料」）。
    """
    body = _func(SERVICE, "_reassign_one")
    assert "update(MaintenanceItem)" in body
    assert "MaintenanceItem.user_id == previous_id" in body
    assert ".values(user_id=int(responsible_user_id))" in body
    assert "update(ArchiveFormInstance)" in body
    assert "ArchiveFormInstance.member_user_id == previous_id" in body
    # 两处同步都要在 `if previous_id:` 之内 —— 没有旧负责人的档案不该误伤
    assert body.index("if previous_id:") < body.index("update(MaintenanceItem)")


def test_assign_renames_member_row_instead_of_deleting_it() -> None:
    """成员行优先「就地改名」——删行会 CASCADE 掉旧负责人已上传的成员附件。"""
    body = _func(SERVICE, "_reassign_one")
    assert "old_row.user_id = int(responsible_user_id)" in body
    # 只有新负责人本来就是协作人（行已存在）时才删旧行，且删之前先把附件搬过去
    assert "update(ArchiveMemberAttachment)" in body
    assert body.index("update(ArchiveMemberAttachment)") < body.index(
        "delete(ArchiveMember).where(ArchiveMember.id == old_row.id)"
    )


def test_assign_is_a_separate_path_from_metadata_update() -> None:
    """分配不能复用 `update_archive` —— 那条路对已归档档案会写 `review_kind=EDIT`。"""
    update = _func(SERVICE, "update_archive")
    assert "archive.review_kind = REVIEW_KIND_EDIT" in update
    # 只针对**赋值语句**：docstring 里为了解释原因会提到 `review_kind=EDIT`，那是说明不是行为
    assert "archive.review_kind =" not in _func(SERVICE, "_reassign_one")


def test_assign_blocks_void_reviewing_deleted_and_pool() -> None:
    body = _func(SERVICE, "_reassign_one")
    assert "档案已作废，不能分配" in body
    assert "档案正在审核中，不能改负责人" in body
    assert "档案已删除，不能分配" in body
    assert "该档案还在院系未分配池，请先认领到本教研室再分配" in body


def test_assign_reuses_metadata_gate_so_frontend_and_backend_agree() -> None:
    body = _func(SERVICE, "_reassign_one")
    assert "_can_edit_metadata(principal, ctx)" in body
    assert "ErrorCode.DATA_SCOPE_DENIED" in body


def test_assign_is_idempotent_for_same_owner() -> None:
    """同一个人再分一次：直接返回「没变」，不写审计、不重建成员行。

    Phase 227 起内核返回 `(archive, changed)`，`changed=False` 表示幂等命中。
    """
    body = _func(SERVICE, "_reassign_one")
    assert "if previous_id == int(responsible_user_id):" in body
    # 早退必须在「改字段 / 写成员行 / 写审计」之前
    assert body.index("return archive, False") < body.index('"action": "assign"')


def test_assign_request_schema_is_strict() -> None:
    payload = ArchiveAssignRequest(responsible_user_id=7)
    assert payload.responsible_user_id == 7
    with pytest.raises(Exception):
        ArchiveAssignRequest(responsible_user_id=0)
    with pytest.raises(Exception):
        # extra="forbid"：别顺手把 status / review_kind 一起塞进来
        ArchiveAssignRequest(responsible_user_id=7, status="archived")


# --------------------------------------------------------------------------- #
# 2) 发布：幂等 + 载体口径
# --------------------------------------------------------------------------- #
def test_annual_publish_skips_existing_rows() -> None:
    """逐目标算缺口 —— 已有档案的栏目一律不进 missing，重复发布只补缺口。"""
    body = _func(ANNUAL, "publish")
    assert "missing = [c for c in leaves if int(c.id) not in existing]" in body
    # 跳过数 = 该目标「叶子栏目里已有档案」的那部分
    assert "have = len(leaf_ids & existing)" in body
    assert "skipped=have" in body


def test_annual_publish_uses_entry_mode_to_pick_carrier() -> None:
    body = _func(ANNUAL, "publish")
    # UPLOAD 类不挂表、走仅附件
    assert 'if entry_mode != "UPLOAD":' in body
    assert 'archive_mode = "ATTACHMENT_ONLY"' in body
    # FORM 类挂栏目的表；没配表时退化成仅附件而不是整批报错
    assert "await _form_of_category(" in body


def test_annual_publish_uses_target_owner_as_responsible() -> None:
    """负责人按目标取：教研室那套 = 该室主任，院系那套 = 发布人（见 `_Target.owner_user_id`）。"""
    body = _func(ANNUAL, "publish")
    assert "responsible_user_id=int(target.owner_user_id)" in body
    assert "archive_type=str(ArchiveType.PROJECT)" in body
    # 名称不带「台账-」前缀（Phase 218 起界面统一去前缀，新数据不写）
    assert 'NAME_PREFIX = ""' in ANNUAL
    # 室主任缺失时回落到发布人 —— 不能因为一个室没配主任就整批不发
    assert "director or principal.user_id" in ANNUAL


def test_annual_task_total_is_leaf_categories() -> None:
    """叶子栏目数 = 全体栏目里「不当爹」的那些（当前 81）。"""

    class _Result:
        def __init__(self, rows):
            self._rows = rows

        def all(self):
            return self._rows

    class _Session:
        def __init__(self, rows):
            self._rows = rows

        async def scalars(self, _stmt):
            class _S:
                def __init__(self, rows):
                    self._rows = rows

                def all(self):
                    return self._rows

            return _S(self._rows)

    rows = [
        SimpleNamespace(id=1, parent_id=None, code="S1", name="基本建设"),
        SimpleNamespace(id=10, parent_id=1, code="T01", name="发展史"),
        SimpleNamespace(id=11, parent_id=1, code="T02", name="历届负责人"),
        SimpleNamespace(id=2, parent_id=None, code="S2", name="师资队伍"),
        SimpleNamespace(id=20, parent_id=2, code="T11", name="教师统计"),
    ]
    leaves = asyncio.run(annual_task_service._leaf_categories(_Session(rows)))
    assert [c.code for c in leaves] == ["T01", "T02", "T11"]


def test_annual_task_department_admin_is_pinned_to_own_room() -> None:
    """教研室主任替别室发布 → 403（后台判定，不靠前端挡）。"""
    principal = _principal(department_id=2)

    class _Session:
        async def get(self, _model, _pk):
            return SimpleNamespace(id=4, parent_id=1, name="信息系统教研室", deleted_at=None)

    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            annual_task_service.resolve_targets(_Session(), principal, department_ids=[4])
        )
    assert exc.value.status_code == 403
    assert "只能为本教研室发布档案任务" in exc.value.message


def test_annual_task_department_admin_defaults_to_own_room() -> None:
    """教研室主任不传参 = 本室（保留这个通道，方便单室补发）。"""
    principal = _principal(department_id=2)

    class _Session:
        async def get(self, _model, pk):
            return SimpleNamespace(id=pk, parent_id=1, name="计算机应用教研室", deleted_at=None)

    targets = asyncio.run(annual_task_service.resolve_targets(_Session(), principal))
    assert len(targets) == 1
    target = targets[0]
    assert (target.college_id, target.department_id) == (1, 2)
    # 教研室主任自己发的那套，负责人就是他自己
    assert target.owner_user_id == principal.user_id


def test_annual_task_requires_explicit_targets_for_college() -> None:
    """院系负责人什么都没选 → 400，不静默落一个默认目标（否则一点就多 81 份没人认领的）。"""
    principal = _principal(scope=DataScope.COLLEGE, is_super=False, department_id=None)

    class _Session:
        async def get(self, _model, _pk):
            return None

    with pytest.raises(BusinessError) as exc:
        asyncio.run(annual_task_service.resolve_targets(_Session(), principal))
    assert "请选择要发布的教研室" in exc.value.message


def test_annual_task_college_publish_fans_out_to_rooms_and_college() -> None:
    """院系负责人一次发布 = 各教研室（负责人=该室主任）+ 院系本身（负责人=发布人）。

    这是 2026-11-19 第二轮口径：**发布人是院系负责人，入口在项目管理**。
    """

    class _Session:
        def __init__(self):
            self.directors = {2: 201, 4: 202}

        async def get(self, model, pk):
            names = {
                1: "医学信息学系",
                2: "计算机应用教研室",
                4: "信息系统教研室",
            }
            return SimpleNamespace(
                id=pk, parent_id=None if pk == 1 else 1, name=names[pk], deleted_at=None
            )

        async def scalar(self, stmt):
            text = str(stmt)
            for dept_id, user_id in self.directors.items():
                if f"department_id = :department_id_1" in text:
                    pass
            # 简化：按顺序返回（第 1 次调 = 室 2，第 2 次 = 室 4）
            self.calls = getattr(self, "calls", 0) + 1
            return self.directors.get(2 if self.calls == 1 else 4)

    principal = _principal(scope=DataScope.COLLEGE, is_super=False, department_id=None, college_id=1)
    targets = asyncio.run(
        annual_task_service.resolve_targets(
            _Session(), principal, department_ids=[2, 4], include_college=True
        )
    )
    assert [t.department_id for t in targets] == [2, 4, 1]
    assert [t.owner_user_id for t in targets] == [201, 202, principal.user_id]
    assert [t.is_college for t in targets] == [False, False, True]
    assert all(t.college_id == 1 for t in targets)


def test_annual_task_rejects_foreign_college_room() -> None:
    """院系负责人不能给别院教研室发布。"""

    class _Session:
        async def get(self, model, pk):
            return SimpleNamespace(id=pk, parent_id=9, name="别院教研室", deleted_at=None)

        async def scalar(self, _stmt):
            return None

    principal = _principal(scope=DataScope.COLLEGE, is_super=False, department_id=None, college_id=1)
    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            annual_task_service.resolve_targets(_Session(), principal, department_ids=[4])
        )
    assert exc.value.status_code == 403
    assert "只能为本院教研室发布档案任务" in exc.value.message


# --------------------------------------------------------------------------- #
# 3) 路由：静态段必须先注册
# --------------------------------------------------------------------------- #
def test_annual_task_routes_registered_before_dynamic_archive_id() -> None:
    preview_at = ENDPOINTS.index('"/archives/annual-task/preview"')
    publish_at = ENDPOINTS.index('"/archives/annual-task/publish"')
    detail_at = ENDPOINTS.index('@router.get("/archives/{archive_id}"')
    assert preview_at < detail_at
    assert publish_at < detail_at


def test_assign_route_uses_update_permission() -> None:
    head = ENDPOINTS.index('"/archives/{archive_id}/assign"')
    block = ENDPOINTS[head : head + 900]
    assert "Depends(_update_checker)" in block
    assert "archive_service.reassign_responsible(" in block


# --------------------------------------------------------------------------- #
# 4) 前端：负责人一列 + 行内「分配」+ 发布入口
# --------------------------------------------------------------------------- #
def test_frontend_shows_responsible_in_card() -> None:
    assert "负责人：${owner}" in VIEW
    assert "row.responsible_name ?? '未指定'" in VIEW


def test_frontend_assign_button_follows_backend_gates() -> None:
    head = VIEW.index("function canAssignRow(")
    block = VIEW[head : head + 700]
    assert "isTeacher.value" in block
    assert "archive:update" in block
    assert "row.deleted_at" in block
    assert "assign_status === 'unassigned'" in block
    assert "'submitted'" in block and "'void'" in block
    assert 'data-action="assign"' in VIEW


def test_frontend_publish_entry_lives_in_project_center() -> None:
    """发布入口在**项目管理**（院系负责人的地方），不在档案中心。

    2026-11-19 第二轮用户口径原话：「每年**院系负责人**在**项目管理**中发布一学年档案任务」。
    """
    panel = _read("frontend/src/components/CollegeProjectPanel.vue")
    assert "发布学年档案任务" in panel
    assert "canPublishAnnualTask" in panel
    assert "publishAnnualTask(" in panel
    assert "previewAnnualTask(" in panel
    # 判据：学院范围 + archive:create
    assert "dataScope === 'COLLEGE'" in panel
    assert "archive:create" in panel
    # 档案中心不再有发布入口（避免两个入口两种口径）
    assert "annual-task" not in VIEW
    assert "发布本学年档案任务" not in VIEW


def test_frontend_api_paths() -> None:
    assert "'/archives/annual-task/preview'" in API
    assert "'/archives/annual-task/publish'" in API
    assert "`/archives/${archiveId}/assign`" in API
    assert "responsible_user_id: responsibleUserId" in API
