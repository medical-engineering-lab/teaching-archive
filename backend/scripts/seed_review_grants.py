"""审核授权（review_grant）演示种子：让「提交审核 → 退回 / 通过」链路真正可用。

背景：`review_grant` 为空时，`resolve_reviewers` 解析不到审核人，按 DR-010 一律
**免审直通**（提交即归档）。于是演示里根本看不到「审核中 / 退回」这两种状态 ——
不是功能坏了，而是没人被授权审核。

本脚本按「谁提交、上一级审」的既定规则补授权（幂等，可重复执行）：

| 提交人 | 审核方组织 | 范围层级 | 审核人 |
| --- | --- | --- | --- |
| 教师 | 所在教研室 | `ROOM_TEACHER` | 该教研室管理员 |
| 教研室管理员 | 所在学院 | `COLLEGE_ADMIN` | 该院系管理员 |
| 学院管理员 / 超管 | —— | —— | 免审（终审权，不建授权） |

用法（backend 目录）：
    python scripts/seed_review_grants.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.database import get_session_factory, init_engine  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402
from app.models.department import Department  # noqa: E402
from app.models.enums import ReviewTargetType  # noqa: E402
from app.models.review import ReviewGrant  # noqa: E402
from app.models.user import User  # noqa: E402

# 教研室 code → 负责审核该室的教研管理员账号
ROOM_REVIEWERS = {
    "R-JX-RJ": "教研管理员",
    "R-JX-AI": "AI-ADMIN",
    "R-DZ-TX": "TX-ADMIN",
    "R-DZ-DZ": "DZ-ROOM-ADMIN",
}
# 学院 code → 负责审核该院的学院管理员账号
# 2026-11-17：合并为单一学院「医学信息学系」，两位学院管理员都挂在该院下。
COLLEGE_REVIEWERS = [
    ("C-JX", "院系管理员"),
    ("C-JX", "DZ-ADMIN"),  # 原电子工程学院管理员，合并后同为医学信息学系管理员
]

ROOM_SCOPE = "ROOM_TEACHER"
COLLEGE_SCOPE = "COLLEGE_ADMIN"


async def _user_id(session, username: str) -> int | None:
    return await session.scalar(
        select(User.id).where(User.username == username, User.deleted_at.is_(None))
    )


async def _org(session, code: str) -> Department | None:
    return (
        await session.scalars(
            select(Department).where(Department.code == code, Department.deleted_at.is_(None))
        )
    ).first()


async def seed_review_grants(session) -> dict[str, object]:
    """幂等补授权：同一个（审核人, 组织, 层级）只留一条有效记录。"""
    stats: dict[str, object] = {"created": [], "skipped": []}
    granted_by = await _user_id(session, "GM") or await _user_id(session, "admin")
    if granted_by is None:
        raise SystemExit("缺少超管账号，无法写入授权人")
    plan: list[tuple[str, str, str]] = []
    for college_code, username in COLLEGE_REVIEWERS:
        plan.append((college_code, COLLEGE_SCOPE, username))
    for room_code, username in ROOM_REVIEWERS.items():
        plan.append((room_code, ROOM_SCOPE, username))

    for org_code, scope_level, username in plan:
        org = await _org(session, org_code)
        user_id = await _user_id(session, username)
        if org is None or user_id is None:
            stats["skipped"].append(f"{org_code} / {username} 组织或账号缺失")
            continue
        exists = await session.scalar(
            select(ReviewGrant.id).where(
                ReviewGrant.grantee_user_id == user_id,
                ReviewGrant.org_id == org.id,
                ReviewGrant.scope_level == scope_level,
                ReviewGrant.deleted_at.is_(None),
            )
        )
        if exists:
            stats["skipped"].append(f"{org.name} / {username}")
            continue
        session.add(
            ReviewGrant(
                grantee_user_id=user_id,
                org_id=org.id,
                target_type=str(ReviewTargetType.BOTH),
                scope_level=scope_level,
                can_reject=True,
                also_handles_lower=False,
                status=1,
                granted_by=granted_by,
                remark="演示种子：按「上一级审」补授权",
            )
        )
        stats["created"].append(f"{org.name} / {username} ({scope_level})")
    await session.commit()
    return stats


async def main() -> int:
    settings = get_settings()
    setup_logging(settings.LOG_LEVEL, settings.LOG_JSON)
    init_engine()
    factory = get_session_factory()
    async with factory() as session:
        stats = await seed_review_grants(session)
    stats["created_count"] = len(stats["created"])  # type: ignore[arg-type]
    print(json.dumps(stats, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
