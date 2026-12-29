"""在线表单端点（8 个，Phase 18/20 表单引擎与 PDF 归档）。

**不新增权限码**：目录全员可读；填报/保存沿用「负责人本人或 `task:manage`」
（服务层 `_ensure_edit_rights`）；查看复用任务数据范围（`task:review` 审核人天然在范围内）。
可编辑性由**任务项状态**派生：`pending/overdue/rejected` 可改，`submitted/reviewing/completed`
锁定（服务层 409）。PDF 生成（Phase 20）要求任务项已 `completed`（审核通过），
仅 `task:review` 持有者可生成且不得对本人负责项生成；成果不可变，同实例同版本幂等。

静态路径 `/archive-forms/task-items/...`、`/archive-forms/instances/...`、
`/archive-forms/revisions/...`、`/archive-forms/pdfs/...` 均带固定前缀段，
与 `/archive-forms/{form_id}` 不冲突；写请求经路由级依赖校验 Origin 与 CSRF。
"""

from __future__ import annotations

from io import BytesIO
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from app.api.deps import get_session
from app.core.auth import (
    Principal,
    enforce_write_security,
    get_current_principal,
    require_permissions,
)
from app.core.errors import ErrorCode, bad_request
from app.core.request import request_meta
from app.core.response import ApiResponse, success
from app.core.storage_drivers import get_storage_driver
from app.schemas.forms import (
    DraftSaveRequest,
    DraftSaveResult,
    FormCreate,
    FormDetailRead,
    FormFieldsUpdate,
    FormInstanceRead,
    FormRead,
    FormTopicRead,
    FormTopicsUpdate,
    FormUpdate,
    InstanceForFormRequest,
)
from app.services import archive_service, form_pdf_service, form_service

router = APIRouter(tags=["archive-forms"], dependencies=[Depends(enforce_write_security)])

# Phase 23 阶段四 4.3：表格库读取改用 form:view（四角色均有；填报仍走「负责人本人或 form:fill」）
_form_view_checker = require_permissions("form:view")
# 阶段六 6.1：主题归属属配置中心结构管理（不新增权限码）
_form_topic_manage_checker = require_permissions("archive_category:update")
# 2026-11-18「表格配置」：表目录行本身的增删改（仅学院管理员与超管）
_form_manage_checker = require_permissions("form:manage")


@router.get(
    "/archive-forms",
    response_model=ApiResponse[list[FormRead]],
    summary="表单目录",
    description="85 张纵表的目录；全员可读（不含敏感数据）。",
)
async def list_forms(
    form_type: str | None = Query(None, max_length=20, description="按结构类型筛选"),
    status: int | None = Query(None, ge=0, le=1),
    keyword: str | None = Query(None, max_length=50, description="表名关键词"),
    session=Depends(get_session),
    principal: Principal = Depends(_form_view_checker),
) -> dict:
    items = await form_service.list_forms(
        session, form_type=form_type, status=status, keyword=keyword
    )
    return success([item.model_dump() for item in items])


@router.get(
    "/archive-forms/{form_id}/topics",
    response_model=ApiResponse[list[FormTopicRead]],
    summary="表的主题列表",
    description="阶段六 6.1：表 ↔ 主题多对多；主题为栏目树顶层节点。",
)
async def list_form_topics(
    form_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_form_view_checker),
) -> dict:
    items = await form_service.list_form_topics(session, form_id)
    return success([item.model_dump() for item in items])


@router.put(
    "/archive-forms/{form_id}/topics",
    response_model=ApiResponse[list[FormTopicRead]],
    summary="替换表的主题集合",
    description=(
        "全量替换（配置中心结构管理）；主题必须为未删除的顶层栏目节点；写审计。"
    ),
)
async def replace_form_topics(
    form_id: int,
    payload: FormTopicsUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_form_topic_manage_checker),
) -> dict:
    items = await form_service.replace_form_topics(
        session,
        principal=principal,
        form_id=form_id,
        topic_ids=payload.topic_ids,
        meta=request_meta(request.scope),
    )
    return success([item.model_dump() for item in items])


# --------------------------------------------------------------------------- #
# 2026-11-18「表格配置」：表目录行增删改（表号 / 表名 / 类型）
# --------------------------------------------------------------------------- #


@router.post(
    "/archive-forms",
    response_model=ApiResponse[FormRead],
    summary="新增表格",
    description=(
        "只建目录行（表号 / 表名 / 结构类型）；字段定义仍走模板版本。"
        "表号 `S9-1` 会拆成主题内序号，`T99` 为无主题表号；重号返回 409。"
    ),
)
async def create_form(
    payload: FormCreate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_form_manage_checker),
) -> dict:
    data = await form_service.create_form(
        session,
        principal=principal,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.put(
    "/archive-forms/{form_id}",
    response_model=ApiResponse[FormRead],
    summary="编辑表格",
    description=(
        "表号 / 表名 / 结构类型可改；`status` 传 0/1 即停用或启用。"
        "内部 `form_no` 不随表号变化（历史档案引用它），只有无主题的表才会同步。"
    ),
)
async def update_form(
    form_id: int,
    payload: FormUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_form_manage_checker),
) -> dict:
    data = await form_service.update_form(
        session,
        principal=principal,
        form_id=form_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.delete(
    "/archive-forms/{form_id}",
    response_model=ApiResponse[FormRead],
    summary="停用表格（软删）",
    description=(
        "只置 `status=0`，不物理删除 —— 表格被档案 / 材料 / 维护配置引用时硬删会让历史数据指向空记录。"
        "停用后目录列表不再出现，历史档案与已填写的材料照旧可读；可用 `PUT` 传 `status=1` 启用回来。"
    ),
)
async def deactivate_form(
    form_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_form_manage_checker),
) -> dict:
    data = await form_service.deactivate_form(
        session,
        principal=principal,
        form_id=form_id,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.get(
    "/archive-forms/task-items/{task_item_id}/instance",
    response_model=ApiResponse[FormInstanceRead],
    summary="打开任务项的表单实例",
    description=(
        "不存在则按栏目绑定的表单自动创建并锁定当前启用版本；"
        "栏目未配置在线表单返回 404（提示改走档案附件路径）。"
    ),
)
async def open_instance(
    task_item_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    data = await form_service.open_instance(session, principal=principal, task_item_id=task_item_id)
    return success(data.model_dump())


@router.get(
    "/archive-forms/task-items/{task_item_id}/instances",
    response_model=ApiResponse[list[FormInstanceRead]],
    summary="任务项的全部在线表格实例",
    description=(
        "审核人 / 负责人查看任务项下所有表格实例（含选表多表、copies 多份），"
        "仅供只读渲染，不会创建实例。"
    ),
)
async def list_item_instances(
    task_item_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    data = await form_service.list_item_instances(
        session, principal=principal, task_item_id=task_item_id
    )
    return success([item.model_dump() for item in data])


@router.post(
    "/archive-forms/task-items/{task_item_id}/instance-for-form",
    response_model=ApiResponse[FormInstanceRead],
    summary="打开任务项上指定表的实例（6.6）",
    description=(
        "应提交清单 / 主题内自主选表：不存在则创建并锁定当前启用版本；"
        "仅负责人本人或 form:fill，任务项须可编辑。"
    ),
)
async def open_instance_for_form(
    task_item_id: int,
    payload: InstanceForFormRequest,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    data = await form_service.open_instance_for_form(
        session, principal=principal, task_item_id=task_item_id, form_id=payload.form_id
    )
    return success(data.model_dump())


@router.delete(
    "/archive-forms/instances/{instance_id}",
    response_model=ApiResponse[dict],
    summary="删除空白在线表格实例",
    description="只允许删除空白表：有内容 / 附件 / 归档成果，或被维护项引用的一律 400。",
)
async def delete_instance(
    instance_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    await form_service.delete_empty_instance(
        session, principal=principal, instance_id=instance_id
    )
    return success({"instance_id": instance_id, "deleted": True})


@router.get(
    "/archive-forms/instances/{instance_id}/siblings",
    response_model=ApiResponse[list[FormInstanceRead]],
    summary="同一档案下本人的全部在线表格实例",
    description="只读返回本人同档案的全部表实例（供审核端 / 任务项查看 copies>1 的多份表）。",
)
async def list_instance_siblings(
    instance_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    data = await form_service.list_instance_siblings(
        session, principal=principal, instance_id=instance_id
    )
    return success([item.model_dump() for item in data])


@router.get(
    "/archive-forms/instances/{instance_id}",
    response_model=ApiResponse[FormInstanceRead],
    summary="读取填报实例",
    description="实例内容 + 字段定义 + editable 标记（供审核人查看；复用任务数据范围）。",
)
async def get_instance(
    instance_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    data = await form_service.get_instance(session, principal=principal, instance_id=instance_id)
    return success(data.model_dump())


@router.put(
    "/archive-forms/instances/{instance_id}/draft",
    response_model=ApiResponse[DraftSaveResult],
    summary="保存草稿",
    description=(
        "宽松校验（类型/选项/行数上限）；任务项锁定状态（submitted/reviewing/completed）返回 409；"
        "负责人本人或 task:manage 可保存。"
    ),
)
async def save_draft(
    instance_id: int,
    payload: DraftSaveRequest,
    request: Request,
    archive_id: int | None = Query(None, ge=1),
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    _ = request_meta(request.scope)  # 草稿保存不写审计（避免日志放大），保留上下文接口一致性
    data = await form_service.save_draft(
        session,
        principal=principal,
        instance_id=instance_id,
        payload=payload,
        archive_id=archive_id,
    )
    return success(data.model_dump())


@router.get(
    "/archive-forms/pdfs/{pdf_id}/download",
    summary="下载归档 PDF",
    description="流式下发 `archive_form_pdf` 成果；文件名为档案化命名；复用任务数据范围。",
)
async def download_form_pdf(
    pdf_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> StreamingResponse:
    pdf, _instance = await form_pdf_service.pdf_for_download(
        session, principal=principal, pdf_id=pdf_id
    )
    driver = get_storage_driver()

    def _stream() -> Any:  # noqa: ANN202 - StreamingResponse 迭代器
        yield from driver.open_stream(pdf.storage_path)

    return StreamingResponse(
        _stream(),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{pdf.pdf_no}.pdf"'},
    )


@router.post(
    "/archive-forms/instances/{instance_id}/pdf",
    response_model=ApiResponse[dict],
    summary="生成归档 PDF",
    description=(
        "任务项须已 completed（审核通过）；同实例同版本幂等返回已有成果；"
        "仅 task:review 持有者可生成且不得对本人负责项生成。"
    ),
)
async def generate_form_pdf(
    instance_id: int,
    request: Request,
    force: bool = Query(False),
    archive_id: int | None = Query(None, ge=1),
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    _ = request_meta(request.scope)
    archive = None
    if archive_id is not None:
        archive = await archive_service.ensure_can_edit_archive(
            session, principal=principal, archive_id=archive_id
        )
        instance, _form, _version, _item, _data = await form_service._load_instance(  # noqa: SLF001
            session, instance_id
        )
        if archive.task_item_id is None:
            if instance.archive_id != archive.id:
                raise bad_request("档案与表格实例不匹配", ErrorCode.INVALID_PARAMETER)
        elif archive.task_item_id != instance.task_item_id:
            raise bad_request("档案与表格实例不匹配", ErrorCode.INVALID_PARAMETER)
        force = True
    pdf = await form_pdf_service.generate_pdf(
        session, principal=principal, instance_id=instance_id, force=force
    )
    if archive is not None:
        await archive_service.attach_form_pdf_to_archive(
            session, archive=archive, pdf=pdf, principal=principal
        )
    await session.commit()
    return success(form_pdf_service.pdf_read(pdf))


@router.get(
    "/archive-forms/instances/{instance_id}/pdf",
    response_model=ApiResponse[list[dict]],
    summary="实例的归档件（按当前内容渲染的视图）",
    description=(
        "**Phase 129**：默认返回 1 条**虚拟视图项**（`virtual=true`，无存储对象、不占编号）；"
        "`include_history=true` 时**追加**存量的 `archive_form_pdf` 成果（默认不显示、可查）。"
    ),
)
async def list_form_pdfs(
    instance_id: int,
    include_history: bool = Query(False, description="是否附带存量成果（149 条那批）"),
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    items = await form_pdf_service.list_pdfs(
        session, principal=principal, instance_id=instance_id, include_history=include_history
    )
    return success(items)


@router.get(
    "/archive-forms/instances/{instance_id}/pdf/render",
    summary="预览归档件（按当前内容即时渲染）",
    description=(
        "**Phase 129 读路径**：按当前内容渲染并**内联**返回，**不落** `archive_file` / "
        "`archive_version` / `archive_form_pdf`，也不写存储对象；产物只进 Redis 缓存。"
        "首次约 5s（含 soffice 转换），命中缓存毫秒返回。"
    ),
)
async def render_form_pdf_inline(
    instance_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> StreamingResponse:
    content, file_name, _hit = await form_pdf_service.render_instance_pdf(
        session, principal=principal, instance_id=instance_id
    )
    return StreamingResponse(
        BytesIO(content),
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(file_name)}"},
    )


@router.get(
    "/archive-forms/instances/{instance_id}/pdf/download",
    summary="下载归档件（按当前内容即时渲染）",
    description="与 `/pdf/render` 同源，区别只在 `Content-Disposition: attachment`（落盘）。",
)
async def download_form_pdf_rendered(
    instance_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> StreamingResponse:
    content, file_name, _hit = await form_pdf_service.render_instance_pdf(
        session, principal=principal, instance_id=instance_id
    )
    return StreamingResponse(
        BytesIO(content),
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(file_name)}"},
    )


@router.get(
    "/archive-forms/revisions/{revision_id}/pdf/render",
    summary="预览历史版本（按该版本内容快照即时渲染）",
    description=(
        "**Phase 134 读路径**：按 `archive_revision.content_json`（该版本的**内容快照**，"
        "不是当前内容）渲染并**内联**返回，**不落** `archive_file` / `archive_version` / "
        "`archive_form_pdf`，也不写存储对象；产物只进 Redis 缓存。"
        "材料级版本单段渲染；档案级（聚合）版本逐实例分段后在 **DOCX 层合并**、只转一次 PDF。"
        "权限沿用既有一族判据（材料级 `can_read_entry`、档案级 `_archive_revision_read_ok`）。"
    ),
)
async def render_revision_pdf_inline(
    revision_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> StreamingResponse:
    content, file_name, _hit = await form_pdf_service.render_revision_pdf(
        session, principal=principal, revision_id=revision_id
    )
    return StreamingResponse(
        BytesIO(content),
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(file_name)}"},
    )


# --------------------------------------------------------------------------- #
# Phase 154 §2.3：**表单附件端点已整体下线**
#
# 产品模型只剩两类材料：在线表格材料（只有表格字段）与文件材料（一份材料 = 一个文件）。
# 原「任务附件 / 字段附件」的增删查预览全部废弃，前端也不再有任何附件入口。
# 表 `archive_form_attachment` **保留**：它是文件材料的单文件存储 + 历史版本快照来源。
# --------------------------------------------------------------------------- #


@router.get(
    "/archive-forms/{form_id}/empty-pdf",
    summary="空表 PDF 预览",
    description="直接返回当前启用版本的空表 PDF；所有已登录用户可看。",
)
async def empty_form_pdf(
    form_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> StreamingResponse:
    _ = principal
    content, file_name = await form_pdf_service.render_empty_pdf(session, form_id=form_id)
    return StreamingResponse(
        BytesIO(content),
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(file_name)}"},
    )


@router.put(
    "/archive-forms/{form_id}/fields",
    response_model=ApiResponse[FormDetailRead],
    summary="修改表格字段（生成新版本）",
    description=(
        "Phase 294（2026-12-03 用户口径）：「如何修改表格，如表39」。\n\n"
        "整表字段覆盖，**每次保存生成一个新版本**（`version_no+1`）：\n"
        "旧版本与已填报的数据完全不动，新填报走新结构。"
    ),
)
async def replace_form_fields(
    form_id: int,
    payload: FormFieldsUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_form_manage_checker),
) -> dict:
    data = await form_service.replace_fields(
        session,
        principal=principal,
        form_id=form_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    await session.commit()
    return success(data.model_dump())


@router.delete(
    "/archive-forms/{form_id}/purge",
    response_model=ApiResponse[None],
    summary="物理删除表格（仅未被引用时）",
    description=(
        "Phase 290（2026-12-03 用户口径）：「在表格配置中应该有对表格的增删改功能」。\n\n"
        "**停用**只是软删；这里是真删：删除表 + 全部版本 + 字段。\n"
        "被材料 / 填报实例 / 分配引用过的一律 409，提示改用「停用」（避免历史档案指向空记录）。"
    ),
)
async def purge_form(
    form_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_form_manage_checker),
) -> dict:
    await form_service.purge_form(
        session,
        principal=principal,
        form_id=form_id,
        meta=request_meta(request.scope),
    )
    await session.commit()
    return success(None)


@router.get(
    "/archive-forms/{form_id}",
    response_model=ApiResponse[FormDetailRead],
    summary="表单详情",
    description="目录行 + 当前启用版本 + 字段定义（动态表单按此渲染）。",
)
async def get_form_detail(
    form_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    data = await form_service.get_form_detail(session, form_id=form_id)
    return success(data.model_dump())


# --------------------------------------------------------------------------- #
# Phase 241：表格「附件列」的佐证 PDF（表81「佐证」一格一份）
# --------------------------------------------------------------------------- #
@router.post(
    "/archive-forms/instances/{instance_id}/field-attachments",
    response_model=ApiResponse[dict],
    summary="上传佐证 PDF（附件列）",
    description=(
        "Phase 241：重复表的 `field_type='attachment'` 列，**一格一份 PDF**。"
        "写权限与保存草稿同一套闸门（本人 / 超管；审核中一律 409/403）。"
        "`replace_attachment_id` 传当前附件 id 表示「换一份」——旧行软删。"
        "返回可直接写进 `content` 行里的 `{attachment_id, file_name, file_size}`。"
    ),
)
async def upload_field_attachment(
    instance_id: int,
    request: Request,
    field_key: str = Query(..., min_length=1, max_length=50, description="字段 key（如 col8）"),
    replace_attachment_id: int | None = Query(
        None, ge=1, description="替换目标：被换掉的附件 id（软删）"
    ),
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    from app.services import form_field_attachment_service

    form_data = await request.form()
    upload = form_data.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise bad_request("缺少文件（multipart 字段名 file）", ErrorCode.INVALID_PARAMETER)
    data: bytes = await upload.read()
    result = await form_field_attachment_service.upload_pdf(
        session,
        principal=principal,
        instance_id=int(instance_id),
        field_key=str(field_key),
        file_name=getattr(upload, "filename", "") or "佐证.pdf",
        data=data,
        replace_attachment_id=replace_attachment_id,
        meta=request_meta(request.scope),
    )
    return success(result)


@router.delete(
    "/archive-forms/field-attachments/{attachment_id}",
    response_model=ApiResponse[dict],
    summary="删除佐证 PDF（软删）",
    description="Phase 241：只软删附件行，文件本体保留（与材料附件同口径）。",
)
async def delete_field_attachment(
    attachment_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    from app.services import form_field_attachment_service

    data = await form_field_attachment_service.delete_attachment(
        session,
        principal=principal,
        attachment_id=int(attachment_id),
        meta=request_meta(request.scope),
    )
    return success(data)


@router.get(
    "/archive-forms/field-attachments/{attachment_id}/file",
    summary="读取佐证 PDF（预览 / 下载）",
    description=(
        "Phase 241：`inline=true` 浏览器内联预览，默认下载。"
        "可见性由实例级读权限决定（与填报页同一判据）。"
    ),
)
async def get_field_attachment_file(
    attachment_id: int,
    inline: bool = Query(False),
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> StreamingResponse:
    from app.services import form_field_attachment_service

    row = await form_field_attachment_service.resolve_for_read(
        session, principal=principal, attachment_id=int(attachment_id)
    )
    driver = get_storage_driver()
    if not driver.exists(row.storage_path):
        raise bad_request("附件文件不存在", ErrorCode.FILE_NOT_FOUND)
    disposition = "inline" if inline else "attachment"

    def _stream() -> Any:  # noqa: ANN202 - StreamingResponse 迭代器
        yield from driver.open_stream(row.storage_path)

    return StreamingResponse(
        _stream(),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(row.file_name)}",
            "X-Original-Filename": quote(row.file_name),
        },
    )


@router.post(
    "/archive-forms/instances/{instance_id}/import-word",
    response_model=ApiResponse[dict],
    summary="从 Word 导入重复表行",
    description=(
        "2026-12-21：上传 .docx，按表头匹配表单字段 label，把 Word 表格解析成 "
        "`content.rows` 的行对象。**只解析不写库**（前端确认后并入内容，仍走「保存草稿」）。"
        "仅可编辑状态允许；行数上限由保存侧 `MAX_ROWS` 统一约束。"
    ),
)
async def import_word_rows(
    instance_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    from app.services import form_word_import_service

    view = await form_service.get_instance(
        session, principal=principal, instance_id=int(instance_id)
    )
    if not view.editable:
        raise bad_request("当前状态不可编辑，不能导入内容", ErrorCode.INVALID_PARAMETER)
    form_data = await request.form()
    upload = form_data.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise bad_request("缺少文件（multipart 字段名 file）", ErrorCode.INVALID_PARAMETER)
    data: bytes = await upload.read()
    try:
        result = form_word_import_service.parse_word_rows(
            data, fields=[field.model_dump() for field in view.fields]
        )
    except form_word_import_service.WordImportError as exc:
        raise bad_request(str(exc), ErrorCode.INVALID_PARAMETER) from exc
    return success(result)


@router.post(
    "/archive-forms/instances/{instance_id}/import-pdf",
    response_model=ApiResponse[dict],
    summary="从 PDF 导入重复表行",
    description=(
        "2026-12-22：上传文字版 .pdf，按表头匹配表单字段 label，把 PDF 表格解析成 "
        "`content.rows` 的行对象。**只解析不写库**（前端确认后并入内容，仍走「保存草稿」）。"
        "仅可编辑状态允许；扫描件 PDF 不支持。"
    ),
)
async def import_pdf_rows(
    instance_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    from app.services import form_word_import_service

    view = await form_service.get_instance(
        session, principal=principal, instance_id=int(instance_id)
    )
    if not view.editable:
        raise bad_request("当前状态不可编辑，不能导入内容", ErrorCode.INVALID_PARAMETER)
    form_data = await request.form()
    upload = form_data.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise bad_request("缺少文件（multipart 字段名 file）", ErrorCode.INVALID_PARAMETER)
    data: bytes = await upload.read()
    try:
        result = form_word_import_service.parse_pdf_rows(
            data, fields=[field.model_dump() for field in view.fields]
        )
    except form_word_import_service.WordImportError as exc:
        raise bad_request(str(exc), ErrorCode.INVALID_PARAMETER) from exc
    return success(result)
