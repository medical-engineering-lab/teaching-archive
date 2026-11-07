"""Phase 70：教师端菜单精简 + 项目档案协作可见性回归。

需求（`整改建议.docx`）：

1. 教师端删除「基础信息」页及其死代码（前端，见 `menuMatrix.spec.ts`）；
2. 顶栏「表明是什么权限的用户」——角色标签（前端，见 `MainLayout.vue`）；
3. 已归档项目：教师不只看自己负责的档案，**自己协作的档案也能看**；
4. 「我维护的档案」同样要能看（`/maintenance/mine` 口径不变，协作人靠本轮可见性补齐）。

本文件只做无数据库的纯函数 / SQL 映射验证（本机无 PostgreSQL）。
"""

from __future__ import annotations

from app.core.auth import Principal
from app.services import archive_service

TEACHER_ID = 4
OTHER_ID = 7


def _principal(user_id: int = TEACHER_ID) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=1,
        department_id=3,
        permissions=frozenset({"archive:view", "maintenance:self:edit"}),
    )


# --------------------------------------------------------------------------- #
# 协作档案可见性：member 子句 + can_view / can_download
# --------------------------------------------------------------------------- #
def test_teacher_visibility_clauses_include_member() -> None:
    kinds = [c.kind for c in archive_service.visibility_clauses(_principal())]
    assert "member" in kinds
    # 组织条款不能凭空出现（教师数据范围 SELF）
    assert "college" not in kinds and "department" not in kinds


def test_member_clause_maps_to_sql() -> None:
    from sqlalchemy.dialects import postgresql

    from app.repositories.archive_repository import VisibilityClause, visibility_condition

    sql = str(
        visibility_condition((VisibilityClause("member", TEACHER_ID),)).compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "archive_member" in sql
    assert f"archive_member.user_id = {TEACHER_ID}" in sql


def test_can_view_collaborated_project_archive() -> None:
    ctx = archive_service.ArchiveAccessContext(
        college_id=10,
        department_id=21,
        uploader_id=99,
        responsible_user_id=98,
        status="archived",
        member_user_ids=frozenset({TEACHER_ID}),
    )
    assert archive_service.can_view(_principal(), ctx) is True


def test_collaborator_can_download_but_not_edit() -> None:
    """Phase 70：协作人看得到就下载得到（「已归档」页签有「下载」按钮）；
    但**编辑权不放宽** —— 仍只归负责人 / 授权 / 管理范围。"""
    ctx = archive_service.ArchiveAccessContext(
        college_id=10,
        department_id=21,
        uploader_id=99,
        responsible_user_id=98,
        status="archived",
        member_user_ids=frozenset({TEACHER_ID}),
    )
    p = _principal()
    assert archive_service.can_download(p, ctx) is True
    assert archive_service.can_edit(p, ctx) is False


def test_can_view_outsider_still_hidden() -> None:
    ctx = archive_service.ArchiveAccessContext(
        college_id=10,
        department_id=21,
        uploader_id=99,
        responsible_user_id=98,
        status="archived",
        member_user_ids=frozenset({OTHER_ID}),
    )
    assert archive_service.can_view(_principal(), ctx) is False
    assert archive_service.can_download(_principal(), ctx) is False
