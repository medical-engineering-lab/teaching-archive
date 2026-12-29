"""API v1 路由聚合。

后续 Phase 按领域增量注册：auth / organization / users / roles / archive-categories /
archive-tasks / notifications / archive-forms / archives / versions / files / statistics / dashboard / logs /
system / academic-years。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.endpoints import (
    academic_years,
    archive_check,
    archive_entries,
    archives,
    auth,
    categories,
    dashboard,
    events,
    files,
    forms,
    health,
    logs,
    maintenance,
    notifications,
    organization,
    review_grants,
    roles,
    statistics,
    system_configs,
    tasks,
    uploads,
    users,
    versions,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(organization.router)
api_router.include_router(users.router)
api_router.include_router(roles.router)
api_router.include_router(categories.router)
api_router.include_router(academic_years.router)
api_router.include_router(tasks.router)
api_router.include_router(notifications.router)
api_router.include_router(maintenance.router)
api_router.include_router(review_grants.router)
# Phase 346：档案检查打分（/archive-check/*、/archives/{id}/check-score）
# ⚠️ 必须排在 archives 之前 —— 见 endpoints/archive_check.py 顶部关于
# `/archives/{archive_id}` 吞路径的说明。
api_router.include_router(archive_check.router)
api_router.include_router(archives.router)
# Phase 64：维护档案「年度记录 + 内容版本」端点（/archives/{id}/entries、/archive-entries/*）
api_router.include_router(archive_entries.router)
api_router.include_router(versions.router)
api_router.include_router(files.router)
api_router.include_router(forms.router)
api_router.include_router(statistics.router)
api_router.include_router(dashboard.router)
# Phase 59：实时事件通道（一次性票据 + SSE）
api_router.include_router(events.router)
api_router.include_router(logs.router)
api_router.include_router(system_configs.router)
# Phase 116-(b)：上传策略下发（GET /uploads/policy，登录即可读）—— 前端预检 / accept 的判据真源
api_router.include_router(uploads.router)
