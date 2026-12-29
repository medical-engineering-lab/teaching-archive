"""档案检查打分端点（Phase 346，2026-12-09 用户口径）。

用户原话：

> 增加一类用户，名称为档案检查，具体的职责是审查院系和教研室档案打分，
> 并对打分结果进行统计，评价结果为：完整规范A，较完整B，不完整C，无D

路由设计（**为什么统计挂在 `/archive-check` 而不是 `/archives/check-scores`**）：

```text
`/archives/{archive_id}` 是已存在的路径参数路由。`/archives/check-scores` 这种
"看起来像固定段、实际会被 `{archive_id}` 匹配"的写法，一旦注册顺序靠后就退化成
422（`int` 解析失败，`archive_id='check-scores'`）—— 这个坑在 Phase 344 已经踩过一次。
所以汇总类接口统一放在独立前缀 `/archive-check/` 下，只把**单档案读写**留在
`/archives/{archive_id}/check-score`（多一级路径段，不产生歧义）。
```

权限：
- 打分 / 撤销 → `archive:check`
- 列表与统计 → `archive:check` 或 `archive:check:statistics`（服务层判）
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import get_session
from app.core.auth import Principal, enforce_write_security, require_permissions
from app.core.request import request_meta
from app.core.response import ApiResponse, success
from app.schemas.archive_check import (
    ArchiveCheckScoreRead,
    ArchiveCheckScoreUpsert,
    ArchiveCheckStatistics,
)
from app.services import archive_check_service

router = APIRouter(tags=["archive-check"], dependencies=[Depends(enforce_write_security)])

_checker = require_permissions("archive:check")
_read_checker = require_permissions(
    "archive:check", "archive:check:statistics", require_all=False
)


@router.get(
    "/archive-check/scores",
    response_model=ApiResponse[list[ArchiveCheckScoreRead]],
    summary="某学年全部检查结论",
    description=(
        "返回当前主体可见范围内的全部评分记录（含院系档案与教研室档案）。"
        "前端一次拉回来按 `archive_id` 建 Map，档案列表就能直接渲染等级，避免逐行请求。"
    ),
)
async def list_check_scores(
    year: int | None = Query(None, ge=2000, le=2100),
    session=Depends(get_session),
    principal: Principal = Depends(_read_checker),
) -> list[ArchiveCheckScoreRead]:
    items = await archive_check_service.list_scores(session, principal=principal, year=year)
    return success(items)


@router.get(
    "/archive-check/scores/statistics",
    response_model=ApiResponse[ArchiveCheckStatistics],
    summary="检查打分统计",
    description=(
        "总览（总数 / 已评 / 未评 / A B C D / A 档占比）+ 按档案类型（院系 / 教研室）"
        "+ 按归属部门分组。分母是该范围内未删除、未作废的全部档案。"
    ),
)
async def check_statistics(
    year: int | None = Query(None, ge=2000, le=2100, description="留空=全部学年"),
    scope_kind: str | None = Query(None, description="college=只看院系档案 / department=只看教研室档案"),
    session=Depends(get_session),
    principal: Principal = Depends(_read_checker),
) -> ArchiveCheckStatistics:
    data = await archive_check_service.statistics(
        session, principal=principal, year=year, scope_kind=scope_kind
    )
    return success(data)


@router.get(
    "/archives/{archive_id}/check-score",
    response_model=ApiResponse[ArchiveCheckScoreRead | None],
    summary="读取单份档案的检查结论",
    description="没评过返回 `null`（不报错）—— 前端用它区分「未评」与「已评」。",
)
async def get_check_score(
    archive_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_read_checker),
) -> ArchiveCheckScoreRead | None:
    data = await archive_check_service.get_score(
        session, principal=principal, archive_id=archive_id
    )
    return success(data)


@router.put(
    "/archives/{archive_id}/check-score",
    response_model=ApiResponse[ArchiveCheckScoreRead],
    summary="打分 / 重评",
    description=(
        "一份档案始终只有一条有效结论，重复提交即覆盖（记最后一位检查员与时间）。"
        "**不改档案状态、不生成版本、不进审核链**。"
    ),
)
async def upsert_check_score(
    archive_id: int,
    payload: ArchiveCheckScoreUpsert,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_checker),
) -> ArchiveCheckScoreRead:
    data = await archive_check_service.upsert_score(
        session,
        principal=principal,
        archive_id=archive_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data)


@router.delete(
    "/archives/{archive_id}/check-score",
    response_model=ApiResponse[dict],
    summary="撤销检查结论",
    description="软删该档案的评分，档案回到「未评」，统计里计入未评数。",
)
async def delete_check_score(
    archive_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_checker),
) -> dict:
    await archive_check_service.delete_score(
        session, principal=principal, archive_id=archive_id
    )
    return success({"archive_id": archive_id, "deleted": True})
