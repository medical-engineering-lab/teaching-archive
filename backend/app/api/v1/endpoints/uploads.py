"""上传策略端点（Phase 116-(b)）：`GET /uploads/policy` —— **登录即可读**。

形态照 `system_configs.py` 的 `GET /system/password-policy`（先例已在仓，
**不是新权限决策**）：前端只有拿到「该入口真正使用的白名单 + 上限」才能与后端
**同一份**地做预检与 `accept`；取不到时前端一律从宽（服务端仍是最终准）。

契约与入口取值表见 `docs/api.md` §2.22。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_session
from app.core.auth import Principal, enforce_write_security, get_current_principal
from app.core.response import ApiResponse, success
from app.services import upload_policy_service

router = APIRouter(tags=["uploads"], dependencies=[Depends(enforce_write_security)])


@router.get(
    "/uploads/policy",
    response_model=ApiResponse[dict],
    summary="上传策略（所有登录用户可读）",
)
async def upload_policy(
    entry: str = Query(
        ...,
        description="上传入口：material（材料链）/ attachment（表单附件）/ amend（归档后修改申请）",
    ),
    purpose: str | None = Query(
        None,
        description="材料用途（可选）：evidence = 表29「佐证材料」行（只收 zip/rar/7z 压缩包）",
    ),
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    _ = principal
    if purpose:
        special = await upload_policy_service.policy_for_purpose(session, purpose)
        if special is not None:
            allowed, max_bytes = special
            return success({"allowed_extensions": allowed, "max_bytes": max_bytes})
    allowed, max_bytes = await upload_policy_service.policy_for(session, entry)
    return success({"allowed_extensions": allowed, "max_bytes": max_bytes})
