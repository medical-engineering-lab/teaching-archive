"""审核授权契约（Phase 23 阶段二）。

`ReviewGrantRead` 带组织名与被授权人姓名，便于授权页与组织树只读展示；
`ReviewChainHealthItem` 供审核链体检页列出缺审核人的组织。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ReviewGrantCreate(BaseModel):
    grantee_user_id: int = Field(ge=1)
    org_id: int = Field(ge=1)
    target_type: str = Field(default="TASK_ITEM", max_length=16)
    also_handles_lower: bool = False
    can_reject: bool = True
    effective_from: dt.date | None = None
    effective_to: dt.date | None = None
    remark: str | None = Field(default=None, max_length=255)


class ReviewGrantBatchCreate(BaseModel):
    grantee_user_id: int = Field(ge=1)
    college_id: int = Field(ge=1)
    scope_level: str = Field(pattern="^(COLLEGE_ADMIN|ROOM_TEACHER)$")
    department_ids: list[int] = Field(default_factory=list)
    can_reject: bool = True
    effective_from: dt.date | None = None
    effective_to: dt.date | None = None
    remark: str | None = Field(default=None, max_length=255)


class ReviewUserRightsUpdate(BaseModel):
    college_id: int = Field(ge=1)
    college_admin: bool = False
    department_ids: list[int] = Field(default_factory=list)
    can_reject: bool = True
    effective_from: dt.date | None = None
    effective_to: dt.date | None = None
    remark: str | None = Field(default=None, max_length=255)


class ReviewGrantUpdate(BaseModel):
    org_id: int | None = Field(default=None, ge=1)
    can_reject: bool | None = None
    also_handles_lower: bool | None = None
    effective_from: dt.date | None = None
    effective_to: dt.date | None = None
    status: int | None = Field(default=None, ge=0, le=1)
    remark: str | None = Field(default=None, max_length=255)


class ReviewGrantRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    grantee_user_id: int
    grantee_name: str | None = None
    grantee_role: str | None = None
    org_id: int
    org_name: str | None = None
    org_type: str | None = None
    parent_org_id: int | None = None
    target_type: str
    scope_level: str | None = None
    also_handles_lower: bool
    can_reject: bool
    granted_by: int
    granted_by_name: str | None = None
    granted_by_role: str | None = None
    effective_from: dt.date | None = None
    effective_to: dt.date | None = None
    status: int
    remark: str | None = None
    created_at: dt.datetime


class ReviewScopeRead(BaseModel):
    """我的审核范围（个人中心与授权页复用）。"""

    org_id: int
    org_name: str | None = None
    target_type: str
    can_reject: bool


class ReviewResolveRead(BaseModel):
    """解析某对象的审核人（排查用）。"""

    college_id: int | None = None
    department_id: int | None = None
    roles: list[str] = Field(default_factory=list)
    target_type: str = "TASK_ITEM"
    review_org_id: int | None = None
    reviewer_ids: list[int] = Field(default_factory=list)
    exempt: bool = False
    fallback_used: bool = False


class ReviewGrantMutation(BaseModel):
    ok: bool = True
    detail: dict[str, Any] | None = None
