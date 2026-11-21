"""Phase 227（2026-11-19 用户口径）：**勾选多条 → 一次分给同一位老师**。

用户原话（附档案中心截图）：

> 实现可以多选档案分配给一个教师，一个个选择太麻烦了

裁定：档案中心已有的「复选框 + 全选」直接复用（原来只有下载 / 删除 / 永久删除
可用，草稿行勾不上），工具栏加「批量分配」，与单条分配**共用同一个弹窗**。

本文件审查五件事：

1) **语义是逐条尽力而为**，不是全成全败：每条独立 `SAVEPOINT`，中间某条撞闸门
   只回滚那一条，其余照常提交；失败原因逐条回传（`failed`）；
2) **不另写一套闸门**：批量必须复用 `_reassign_one`（从 `reassign_responsible`
   抽出来的内核），否则「单条拒绝、批量放过」迟早出现；
3) **幂等**：本来就是这个人 → `skipped`，不算失败；
4) 请求体**严格**（`extra="forbid"`）+ 上限 100，重复 id 去重；
5) 前端：复选框对「只能分配」的行也要能勾，按钮只在有权限时出现，
   失败清单留在弹窗里（关掉就不知道哪几条没分）。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.schemas.archives import ArchiveBatchAssignRequest

ROOT = Path(__file__).resolve().parents[2]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


SERVICE = _read("backend/app/services/archive_service.py")
ENDPOINTS = _read("backend/app/api/v1/endpoints/archives.py")
SCHEMAS = _read("backend/app/schemas/archives.py")
VIEW = _read("frontend/src/views/ArchivesView.vue")
API = _read("frontend/src/api/archives.ts")


def _func(text: str, name: str) -> str:
    """按缩进取出一个顶层函数（含函数体）；多行签名的收尾 `)` 一并放行。"""
    head = text.index(f"async def {name}(") if f"async def {name}(" in text else text.index(
        f"def {name}("
    )
    body: list[str] = []
    for index, line in enumerate(text[head:].splitlines()):
        if index > 0 and line.strip() and not line.startswith((" ", "\t", ")")):
            break
        body.append(line)
    return "\n".join(body)


def _js_block(text: str, marker: str) -> str:
    """从 `marker` 开始切一段前端代码（Vue 里既有 `function f()` 也有 `const f = computed(...)`）。

    终止条件：遇到列 0 的 `}` / `)` / `})` 收尾行（收进来后停），
    或遇到列 0 的其他内容（那是下一段代码，不收）。
    """
    start = text.index(marker)
    out: list[str] = []
    for index, line in enumerate(text[start:].splitlines()):
        if index > 0 and line and not line.startswith((" ", "\t")):
            if line.rstrip() in ("}", ")", "})", ");"):
                out.append(line)
            break
        out.append(line)
    return "\n".join(out)


BATCH = _func(SERVICE, "batch_reassign_responsible")


# --------------------------------------------------------------------------- #
# 1) 服务层：逐条尽力而为 + 复用同一份闸门
# --------------------------------------------------------------------------- #
def test_batch_reuses_the_single_assign_kernel() -> None:
    """批量不另写闸门 —— 一旦抄一份，「单条拒绝、批量放过」就是时间问题。"""
    assert "await _reassign_one(" in BATCH
    # 内核里该有的闸门，批量一条都不许自己再判
    for gate in ("_can_edit_metadata", "assign_status", "_validate_responsible"):
        assert gate not in BATCH


def test_batch_isolates_each_item_with_a_savepoint() -> None:
    """每条一个 SAVEPOINT：第 7 条在审核中被拒，不该把前 6 条一起回滚。"""
    assert "async with session.begin_nested():" in BATCH
    # 单条失败必须被吃掉并记进 failed，不能让异常冒到请求层（否则整批 500）
    assert "except BusinessError as exc:" in BATCH
    assert "except Exception as exc:" in BATCH


def test_batch_reports_failures_instead_of_raising() -> None:
    """失败回 `failed`（id + 名称 + 原因 + 错误码），不是抛 4xx —— 界面要能逐条说清。"""
    assert '"archive_id": archive_id' in BATCH
    assert '"name": name' in BATCH
    assert '"reason": exc.message' in BATCH
    assert '"code": exc.code' in BATCH


def test_batch_result_buckets_and_dedupe() -> None:
    """三个桶分工：assigned / skipped（本来就是这个人）/ failed；重复 id 去重保序。"""
    assert "list(dict.fromkeys(int(item) for item in archive_ids))" in BATCH
    assert "(assigned if changed else skipped).append(archive_id)" in BATCH
    assert '"total": len(ids)' in BATCH
    assert '"skipped": skipped' in BATCH


def test_single_assign_delegates_to_the_kernel() -> None:
    """单条分配退化成「调内核 + 拼详情」，行为不变（phase226 的断言已跟着搬家）。"""
    body = _func(SERVICE, "reassign_responsible")
    assert "await _reassign_one(" in body
    assert "await _to_detail(session, archive)" in body


def test_kernel_reports_whether_it_changed_anything() -> None:
    """内核返回 `(archive, changed)`：`changed=False` 就等于「本来就是这个人」。"""
    body = _func(SERVICE, "_reassign_one")
    assert "return archive, False" in body
    assert "return archive, True" in body
    # 幂等分支必须在动任何列之前返回
    assert body.index("return archive, False") < body.index(
        "archive.responsible_user_id = int(responsible_user_id)"
    )


# --------------------------------------------------------------------------- #
# 2) 请求体：严格 + 上限
# --------------------------------------------------------------------------- #
def test_batch_request_is_strict_and_bounded() -> None:
    assert 'model_config = ConfigDict(extra="forbid")' in SCHEMAS.split("class ArchiveBatchAssignRequest")[1]
    assert "min_length=1" in SCHEMAS.split("class ArchiveBatchAssignRequest")[1]
    assert "max_length=100" in SCHEMAS.split("class ArchiveBatchAssignRequest")[1]

    ok = ArchiveBatchAssignRequest(archive_ids=[1, 2], responsible_user_id=7)
    assert ok.archive_ids == [1, 2]

    with pytest.raises(ValidationError):
        ArchiveBatchAssignRequest(archive_ids=[], responsible_user_id=7)
    with pytest.raises(ValidationError):
        ArchiveBatchAssignRequest(archive_ids=list(range(101)), responsible_user_id=7)
    with pytest.raises(ValidationError):
        ArchiveBatchAssignRequest(
            archive_ids=[1], responsible_user_id=7, something_else=1  # type: ignore[call-arg]
        )
    with pytest.raises(ValidationError):
        ArchiveBatchAssignRequest(archive_ids=[1], responsible_user_id=0)


# --------------------------------------------------------------------------- #
# 3) 路由：静态段必须在 `{archive_id}` 之前
# --------------------------------------------------------------------------- #
def test_batch_route_registered_before_archive_id_routes() -> None:
    assert '@router.post(\n    "/archives/batch-assign"' in ENDPOINTS
    batch = ENDPOINTS.index('"/archives/batch-assign"')
    # 静态段必须排在 `{archive_id}` 之前：否则 Starlette 会把 "batch-assign" 当成 archive_id
    for later in ('"/archives/{archive_id}/assign"', '"/archives/{archive_id}"'):
        assert ENDPOINTS.index(later) > batch


def test_batch_endpoint_uses_the_same_checker_as_single_assign() -> None:
    block = ENDPOINTS.split('"/archives/batch-assign"')[1].split("@router.post")[0]
    assert "Depends(_update_checker)" in block
    assert "archive_service.batch_reassign_responsible(" in block


# --------------------------------------------------------------------------- #
# 4) 前端：复选框 + 工具栏按钮 + 失败清单
# --------------------------------------------------------------------------- #
def test_selectable_rows_include_assignable_drafts() -> None:
    """草稿行往往只有「分配」一个动作，复选框必须仍然可勾 —— 这是本需求的起点。"""
    body = _js_block(VIEW, "function selectableForBatch(")
    assert "canAssignRow(row)" in body


def test_toolbar_button_counts_only_assignable_rows() -> None:
    assert "assignableSelection" in VIEW
    assert ':disabled="!assignableSelection.length"' in VIEW
    # 计数也必须用可分配集合，不能用全部勾选（勾了审核中的行不该算进去）
    assert "批量分配{{ assignableSelection.length" in VIEW
    assert 'v-if="canBatchAssign"' in VIEW


def test_batch_dialog_and_submit_are_wired() -> None:
    assert "batchAssignArchives(" in VIEW
    assert "async function submitBatchAssign(" in VIEW
    # 失败清单要留在弹窗里（关掉就不知道哪几条没分）
    assert "assignFailures" in VIEW
    assert "以下 {{ assignFailures.length }} 项未分配" in VIEW
    # 分成功的从勾选里摘掉，剩下的还能接着改选
    assert "selection.value = selection.value.filter((item) => !doneIds.has(item.id))" in VIEW


def test_teacher_cannot_use_batch_assign_in_ui() -> None:
    body = _js_block(VIEW, "const canBatchAssign = computed(")
    assert "isTeacher" in body
    assert "archive:update" in body


def test_api_client_posts_batch_payload() -> None:
    assert "'/archives/batch-assign'" in API
    assert "archive_ids: archiveIds" in API
    assert "responsible_user_id: responsibleUserId" in API
