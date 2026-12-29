"""初始化数据测试：数量、唯一性与口径一致性。"""

from __future__ import annotations

from datetime import date

from app.core.bootstrap_data import (
    ALL_PERMISSION_CODES,
    PERMISSIONS,
    ROLE_PERMISSIONS,
    ROLES,
    SYSTEM_CONFIGS,
    build_academic_years,
    current_academic_year,
)


def test_permission_count_and_uniqueness() -> None:
    # Phase 23 阶段四 4.3：-task:generate +task:publish/task:submit/form:view/form:fill → 47 - 1 + 4 = 50，
    # 阶段七/手工通道再补 task:submit 等 → 现行 51（見 docs/rbac.md §4）
    # Phase 27：+1 例外码 maintenance:college_direct（学院直发个人）→ 63
    #   （maintenance:self:* 本已存在，学院端本轮**授予**但不新增码）
    # Phase 31：-1 archive:archive（撤「归档确认」，审核通过即归档，见 archive-status-rework.md）→ 62
    # Phase 32：+1 notification:view（教师端「有通知、无通知中心」，仅授予 TEACHER）→ 63
    # Phase 34：档案体系重构 +4 项目档案码（view/config/dispatch/override 前三个落菜单，见 phase34-archive-system-rework.md）→ 67
    # Phase 37：+1 archive:amend（归档档案修改申请，仅授予教研室管理员，学院按审核链审）→ 68
    # Phase 346（2026-12-09）：+2 档案检查码（archive:check / archive:check:statistics）→ 72
    #   ⚠️ 68 → 70 之间还有一次漂移：后续阶段加过码但没回来刷新这条注释，
    #   本条计数一直是**失败**状态。这次一并校准到 72，往后加码请同步这里。
    assert len(PERMISSIONS) == 72
    assert len(ALL_PERMISSION_CODES) == len(set(ALL_PERMISSION_CODES))


def test_required_permissions_exist() -> None:
    required = {
        "department:view",
        "department:create",
        "department:update",
        "department:delete",
        "user:view",
        "user:create",
        "user:update",
        "user:delete",
        "role:view",
        "role:create",
        "role:update",
        "role:delete",
        "archive_category:view",
        "archive_category:create",
        "archive_category:update",
        "archive_category:delete",
        "archive:view",
        "archive:create",
        "archive:update",
        "archive:delete",
        "archive:download",
        "archive:preview",
        "archive:print",
        "statistics:view",
        "log:view",
        "system:config",
    }
    assert required.issubset(set(ALL_PERMISSION_CODES))


def test_roles_and_scopes() -> None:
    # Phase 346（2026-12-09 用户口径）：新增第 5 个内置角色「档案检查」。
    # 它的数据范围是 COLLEGE（要审全院院系档案 + 各教研室档案），但没有任何档案写权限。
    assert len(ROLES) == 5
    codes = {code for code, *_ in ROLES}
    assert codes == {
        "SUPER_ADMIN",
        "COLLEGE_ADMIN",
        "ARCHIVE_INSPECTOR",
        "DEPARTMENT_ADMIN",
        "TEACHER",
    }
    scopes = {code: str(scope) for code, _, scope, _ in ROLES}
    assert scopes["SUPER_ADMIN"] == "ALL"
    assert scopes["COLLEGE_ADMIN"] == "COLLEGE"
    assert scopes["ARCHIVE_INSPECTOR"] == "COLLEGE"
    assert scopes["DEPARTMENT_ADMIN"] == "DEPARTMENT"
    assert scopes["TEACHER"] == "SELF"


def test_archive_inspector_is_read_only_scorer() -> None:
    """Phase 346：档案检查员只能读 + 打分，**改不了被检查对象**。

    这是「检查独立性」的硬约束：一旦授予 archive:update / delete / purge，
    检查员就可以先改档案再打 A，评分失去意义。也刻意不给 archive:review ——
    审核是流程（能不能归档），检查是质量评价（做得怎么样），两条链路不合并。
    """
    inspector = set(ROLE_PERMISSIONS["ARCHIVE_INSPECTOR"])
    assert {"archive:view", "archive:preview", "archive:check"} <= inspector
    forbidden = {
        "archive:create",
        "archive:update",
        "archive:delete",
        "archive:purge",
        "archive:restore",
        "archive:review",
        "archive:reopen",
        "user:create",
        "user:update",
        "department:update",
        "form:manage",
        "maintenance:override",
    }
    assert not (inspector & forbidden), inspector & forbidden


def test_role_permissions_reference_valid_codes() -> None:
    valid = set(ALL_PERMISSION_CODES)
    for role_code, codes in ROLE_PERMISSIONS.items():
        assert codes, f"{role_code} 权限不能为空"
        assert set(codes).issubset(valid), f"{role_code} 引用了不存在的权限"


def test_super_admin_has_all_permissions() -> None:
    assert set(ROLE_PERMISSIONS["SUPER_ADMIN"]) == set(ALL_PERMISSION_CODES)


def test_teacher_has_no_admin_permissions() -> None:
    """Phase 25 教师端权限与界面整改：教师只剩「个人档案维护 + 查看所属组织」。

    `department:view` 属**只读**保留，因此断言其管理性同族权限
    （department:create/update/delete、user:create/update/…）全部不在手。
    Phase 65 起 `user:view` 也已撤（仅放行查本人，见 `test_teacher_final_permission_surface`）。
    """
    teacher = set(ROLE_PERMISSIONS["TEACHER"])
    forbidden = (
        # 系统级
        "system:config",
        "log:view",
        "archive:purge",
        # 人员/组织的管理动作（只读 user:view / department:view 仍保留）
        "user:create",
        "user:update",
        "user:delete",
        "user:import",
        "user:export",
        "user:assign_role",
        "user:reset_password",
        "department:create",
        "department:update",
        "department:delete",
        # 统计与表库词条（方案第五 / 第七章）
        "statistics:view",
        "statistics:export",
        "form_entry:view",
        "form_entry:manage",
        # 任务通道（Phase 24 D1 + 方案第九章）
        "task:view",
        "task:publish",
        "task:submit",
        "task:manage",
        "task:review",
        # 审核授权（仅超管）
        "review:grant:view",
        "review:grant:manage",
    )
    assert set(forbidden).isdisjoint(teacher)


def test_teacher_final_permission_surface() -> None:
    """Phase 65 教师最终权限面（以此表为准；原 Phase 25 方案第九条已被本表取代）。

    撤 `user:view`（仅放行 `GET /users/{本人}`）；`archive:create/update/delete/version:create`
    与 `archive_category:view` 因「手动上传」链路在用而**保留**——见
    docs/phase65-teacher-permission-rework.md §3.3。
    """
    teacher = set(ROLE_PERMISSIONS["TEACHER"])
    assert {
        "maintenance:self:view",
        "maintenance:self:edit",
        "maintenance:self:submit",
        "archive:view",
        "archive:download",
        "archive:preview",
        "archive:print",
        "archive:version:view",
        "form:view",
        "department:view",
        "notification:view",
    } <= teacher
    assert "user:view" not in teacher
    # Phase 186：导出是管理岗能力，教师仍然明确没有（连查看都没有，更不会有导出）
    assert {"user:export", "user:import"}.isdisjoint(teacher)
    # 手动上传链路的派生存量例外（原案要撤，本机决定保留）
    assert {
        "archive:create",
        "archive:update",
        "archive:delete",
        "archive:version:create",
        "archive_category:view",
    } <= teacher
    assert len(teacher) == 16


def test_department_admin_permission_surface() -> None:
    """Phase 26 教研室管理员最终权限面（方案第十二章，以此表为准）。

    移除：`log:view`（方案十一章「日志删除」）、`form_entry:view`（第八章「表库词条删除」）、
    `task:publish`（Phase 24 起教研室不再发布任务）。
    `maintenance:batch:view` 仍保留但不用于教研室界面（学院任务入口只在学院端）。
    """
    dept = set(ROLE_PERMISSIONS["DEPARTMENT_ADMIN"])
    assert {
        # 组织与人员（方案第十二章保留项）
        "department:view",
        "user:view",
        "user:create",
        "user:update",
        "user:import",
        # Phase 186：导出本教研室人员清单（5 列，不含归属列）
        "user:export",
        "user:assign_role",
        "user:reset_password",
        # 档案与审核（审核机制本轮不改）
        "archive:view",
        "archive:create",
        "archive:update",
        "archive:delete",
        "archive:review",
        # 任务通道（只做「我维护的档案项」，不再发布）
        "task:view",
        "task:manage",
        "task:submit",
        "task:review",
        # 档案配置（维护管理合并进任务中心）
        "department_task:view",
        "maintenance:configure",
        "maintenance:assign",
        "maintenance:view_department",
        # 统计（承接任务管理大盘）
        "statistics:view",
    } <= dept
    assert {"log:view", "log:export", "form_entry:view", "form_entry:manage", "task:publish"}.isdisjoint(
        dept
    )


def test_college_admin_permission_surface() -> None:
    """Phase 27 学院管理员最终权限面（方案第十二章，以此表为准）。

    移除：`form_entry:view`（第九章「表库词条只留超管」）、`log:view` / `log:export`
    （第十一章「日志审计从学院端删除」）。
    新增例外：`maintenance:college_direct`（第五章「直发个人」，仅此一处使用）。
    """
    college = set(ROLE_PERMISSIONS["COLLEGE_ADMIN"])
    assert {
        # 组织与人员（方案第十二章保留项）
        "department:view",
        "department:update",
        "user:view",
        "user:create",
        "user:update",
        "user:import",
        "user:export",
        "user:assign_role",
        "user:reset_password",
        # 档案与审核（审核机制本轮不改）
        "archive:view",
        "archive:create",
        "archive:update",
        "archive:delete",
        "archive:review",
        # Phase 31：archive:archive 已撤（审核通过即归档，无「归档确认」）
        # 项目下发链路（学院 → 教研室）
        "maintenance:batch:view",
        "maintenance:batch:publish",
        "maintenance:college_direct",
        "department_task:view",
        "maintenance:view_department",
        # 统计（第七章：任务管理统计移入统计分析）
        "statistics:view",
        "statistics:export",
        # 学院管理员本人也要维护自己的档案（方案 3.1「我维护的档案项」）
        "maintenance:self:view",
        "maintenance:self:edit",
        "maintenance:self:submit",
    } <= college
    assert {"log:view", "log:export", "form_entry:view", "form_entry:manage"}.isdisjoint(college)


def test_config_count_and_uniqueness() -> None:
    # Phase 23 阶段二起 SYSTEM_CONFIGS 精简为 23 项（以 bootstrap_data.SYSTEM_CONFIGS 为准）
    # Phase 31：-1 archive.auto_archive_on_task_approve（撤「待归档」中间态）→ 22
    # Phase 35：+1 archive.manual_require_review（手工上传必须走审核授权）→ 23
    # Phase 91：-1 archive.manual_require_review（§2.1.4 废止：非超管+无审核人一律 400）→ 22
    assert len(SYSTEM_CONFIGS) == 22
    keys = [seed.config_key for seed in SYSTEM_CONFIGS]
    assert len(keys) == len(set(keys))


def test_notify_config_defaults() -> None:
    """Phase 16.6：提醒配置存在且默认值符合口径。"""
    by_key = {seed.config_key: seed for seed in SYSTEM_CONFIGS}
    for key in (
        "notify.enabled",
        "notify.due_reminder_days",
        "notify.overdue_reminder_enabled",
        "notify.review_pending_enabled",
        "notify.retention_days",
    ):
        assert key in by_key, f"缺少提醒配置 {key}"
    assert by_key["notify.enabled"].value is True
    assert by_key["notify.due_reminder_days"].value == [7, 3, 1]
    assert by_key["notify.retention_days"].value == 180


def test_manual_upload_review_config_removed() -> None:
    """Phase 91 §2.1.4：`archive.manual_require_review` 种子已废止（分支条件恒不可达）。"""
    by_key = {seed.config_key: seed for seed in SYSTEM_CONFIGS}
    assert "archive.manual_require_review" not in by_key


def test_academic_year_seed_rules() -> None:
    seeds = build_academic_years(2026, today=date(2027, 3, 15))
    assert len(seeds) == 3
    for seed in seeds:
        assert seed.end_year == seed.start_year + 1
        assert seed.start_date < seed.end_date
    current = [seed for seed in seeds if seed.is_current]
    assert len(current) == 1
    assert current[0].start_year == 2026


def test_academic_year_boundary_before_start_month() -> None:
    # 2026-08-31 仍属于 2025-2026 学年
    seeds = build_academic_years(2026, today=date(2026, 8, 31))
    current = [seed for seed in seeds if seed.is_current]
    assert current[0].start_year == 2025


def test_current_academic_year_derivation() -> None:
    assert current_academic_year(today=date(2026, 9, 1)) == 2026
    assert current_academic_year(today=date(2026, 12, 31)) == 2026
    assert current_academic_year(today=date(2026, 6, 1)) == 2025
