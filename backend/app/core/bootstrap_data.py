"""初始化数据定义。

权限、角色、角色权限映射与系统配置的唯一来源。脚本按此执行幂等初始化，
测试按此校验数量与覆盖关系。任何变更必须同步 `docs/rbac.md` 与 `docs/database.md`。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from app.models.enums import ConfigGroup, ConfigValueType, DataScope

# ---------------------------------------------------------------------------
# 权限：68 个原子权限（Phase 24 新增 11 个维护类；Phase 27 新增 3 个学院自身维护 + 1 个直发例外；
# Phase 34 新增项目档案 3 个；Phase 37 新增 archive:amend。**Phase 65 不增不删权限码，只调授予面**）
# ---------------------------------------------------------------------------

PERMISSIONS: list[tuple[str, str, str, str, str]] = [
    # (code, name, module, action, description)
    ("department:view", "查看组织", "department", "view", "查看组织树、学院、教研室"),
    ("department:create", "新增组织", "department", "create", "新增学院或教研室"),
    ("department:update", "编辑组织", "department", "update", "编辑组织、启停、排序、负责人"),
    ("department:delete", "删除组织", "department", "delete", "软删除组织"),
    ("user:view", "查看人员", "user", "view", "查看人员列表与详情"),
    ("user:create", "新增人员", "user", "create", "新增人员"),
    ("user:update", "编辑人员", "user", "update", "编辑人员、启停"),
    ("user:delete", "删除人员", "user", "delete", "软删除人员"),
    ("user:import", "导入人员", "user", "import", "Excel 批量导入人员"),
    ("user:export", "导出人员", "user", "export", "导出人员清单"),
    ("user:assign_role", "分配角色", "user", "assign_role", "分配或替换用户角色"),
    ("user:reset_password", "重置密码", "user", "reset_password", "管理员重置他人密码"),
    ("role:view", "查看角色", "role", "view", "查看角色与权限目录"),
    ("role:create", "新增角色", "role", "create", "新增角色"),
    ("role:update", "编辑角色", "role", "update", "编辑角色与数据范围"),
    ("role:delete", "删除角色", "role", "delete", "删除非系统角色"),
    ("role:assign_permission", "配置角色权限", "role", "assign_permission", "替换角色权限集合"),
    ("archive_category:view", "查看栏目", "archive_category", "view", "查看档案栏目树"),
    ("archive_category:create", "新增栏目", "archive_category", "create", "新增档案栏目"),
    ("archive_category:update", "编辑栏目", "archive_category", "update", "编辑栏目、启停、排序"),
    ("archive_category:delete", "删除栏目", "archive_category", "delete", "删除空栏目"),
    ("archive_category:move", "移动栏目", "archive_category", "move", "移动栏目并校验循环"),
    ("archive_category:assign_responsible", "设置栏目负责人", "archive_category", "assign_responsible", "设置主/协同负责人"),
    ("archive:view", "查看档案", "archive", "view", "查看档案"),
    ("archive:create", "新增档案", "archive", "create", "新增档案并上传首个版本"),
    # Phase 37：归档档案不能直接改，只能申请修改（学院审核）——本码只授教研室管理员
    (
        "archive:amend",
        "申请修改归档档案",
        "archive",
        "amend",
        "对已归档档案发起修改申请，提交学院审核（通过后生成新版本）",
    ),
    ("archive:update", "编辑档案", "archive", "update", "编辑档案元数据"),
    # 2026-11-17：「已归档 → 草稿」的重新打开。与「申请修改」不同：不做版本链审核，
    # 直接把档案退回可编辑态，改完仍需重新提交审核再归档，全过程落操作日志。
    (
        "archive:reopen",
        "重新打开已归档档案",
        "archive",
        "reopen",
        "把已归档档案退回草稿以便直接编辑，改完需重新提交审核并归档",
    ),
    ("archive:delete", "删除档案", "archive", "delete", "软删除档案"),
    ("archive:restore", "恢复档案", "archive", "restore", "恢复软删除档案"),
    ("archive:purge", "永久删除档案", "archive", "purge", "永久删除档案与对象"),
    ("archive:download", "下载档案", "archive", "download", "下载档案文件"),
    ("archive:preview", "预览档案", "archive", "preview", "预览档案 PDF 或图片"),
    ("archive:print", "打印档案", "archive", "print", "记录并执行打印流程"),
    ("archive:version:view", "查看版本", "archive", "version:view", "查看历史版本"),
    ("archive:version:create", "上传新版本", "archive", "version:create", "上传档案新版本"),
    # Phase 31：撤 archive:archive —— 审核通过即归档完成，不再有「归档确认」二次动作
    ("archive:grant:manage", "管理档案授权", "archive", "grant:manage", "管理档案级授权"),
    # Phase 23 阶段三：档案审核（手工上传通道闭环）。能力位；实际「该我审」由 review_grant 判定。
    (
        "archive:review",
        "审核档案",
        "archive",
        "review",
        "审核手工上传档案的归档提交（通过/退回）；需 review_grant(ARCHIVE) 授权",
    ),
    # Phase 346（2026-12-09 用户口径）：新增「档案检查」角色 ——
    # 「审查院系和教研室档案打分，并对打分结果进行统计，评价结果为：完整规范A，较完整B，不完整C，无D」。
    # 打分是**独立于审核链**的质量评价：审核决定「能不能归档」，检查决定「做得怎么样」，
    # 两者互不影响状态机，所以单独一个能力位，不复用 archive:review。
    (
        "archive:check",
        "档案检查打分",
        "archive",
        "check",
        "对院系档案 / 教研室档案打分定级（A 完整规范 / B 较完整 / C 不完整 / D 无）",
    ),
    (
        "archive:check:statistics",
        "档案检查统计",
        "archive",
        "check:statistics",
        "查看档案检查的打分统计（按等级、按教研室、按学年）",
    ),
    # Phase 32：教师端「能收到通知，但没有通知中心」—— 仅声明查看我的通知的能力位，
    # 不新增通知接口 / 通知中心页面 / 通知菜单；教师通知只在工作台卡片里出现。
    ("notification:view", "查看我的通知", "notification", "view", "查看工作台「我的通知」最近条目（无通知中心）"),
    ("task:view", "查看年度任务", "task", "view", "查看学年任务与缺失明细"),
    ("task:manage", "管理年度任务", "task", "manage", "改派 / 催办 / 延期 / 撤回任务项（语义收窄）"),
    # Phase 23 阶段四 4.3：task:generate 废弃，能力由 task:publish 承接
    ("task:publish", "发布任务", "task", "publish", "发布任务（按学年要求生成任务）"),
    (
        "task:submit",
        "提交任务项",
        "task",
        "submit",
        "提交本人负责的任务项（从 task:manage 独立，授予教师）",
    ),
    (
        "task:review",
        "审核年度任务",
        "task",
        "review",
        "审核任务项提交（通过/退回）；SELF 数据范围不可审核",
    ),
    # Phase 23 阶段四 4.3：表格库读写（负责人本人始终可填；form:fill 供管理员代填）
    ("form:view", "查看表格库", "form", "view", "查看 85 张纵表目录与表单实例"),
    ("form:fill", "填写表格", "form", "fill", "填写/保存/上传表单附件（管理员代填）"),
    # 2026-11-18：原「表格库」是只读目录，现改为「表格配置」——表号 / 表名 / 类型可增删改。
    # 只给学院管理员与超管；教研室管理员仍只有 form:view（看得到、改不了）。
    (
        "form:manage",
        "配置表格",
        "form",
        "manage",
        "新增 / 修改 / 停用表格定义（表号、表名、结构类型）；停用为软删，历史档案照旧可读",
    ),
    ("statistics:view", "查看统计", "statistics", "view", "查看统计与 Dashboard"),
    ("statistics:export", "导出统计", "statistics", "export", "导出统计数据集"),
    ("log:view", "查看日志", "log", "view", "查看操作与登录日志"),
    ("log:export", "导出日志", "log", "export", "导出审计日志"),
    ("system:config", "系统配置", "system", "config", "查看与修改系统配置、学年"),
    # Phase 23 阶段二：审核授权（仅超管；决定"这件事该由谁审"）
    ("review:grant:view", "查看审核授权", "review", "grant:view", "查看审核授权与我的审核范围"),
    (
        "review:grant:manage",
        "管理审核授权",
        "review",
        "grant:manage",
        "新增/修改/撤销审核授权（仅超级管理员）",
    ),
    # Phase 24 教师档案维护链路：表库词条 + 学院/教研室维护任务 + 教师维护项（D1–D5 拍板）
    (
        "form_entry:view",
        "查看表库词条",
        "form_entry",
        "view",
        "查看 85 表目录的维护口径（责任人层级 / 周期 / 模式 / 份数）",
    ),
    (
        "form_entry:manage",
        "维护表库词条",
        "form_entry",
        "manage",
        "超级管理员新增/编辑词条的业务属性（仅超管持有）",
    ),
    (
        "maintenance:batch:view",
        "查看学院任务",
        "maintenance",
        "batch:view",
        "查看学院任务（task_batch）与下发状态",
    ),
    (
        "maintenance:batch:publish",
        "发布学院任务",
        "maintenance",
        "batch:publish",
        "新建学院任务、选表库词条、下发给教研室（发布能力仅保留到学院层）",
    ),
    (
        "department_task:view",
        "查看承接任务",
        "department_task",
        "view",
        "查看本教研室承接的学院任务 / 学院查看本院全部",
    ),
    (
        "maintenance:configure",
        "教师维护配置",
        "maintenance",
        "configure",
        "接收学院任务、选教师与词条、设周期/份数/必填/截止",
    ),
    (
        "maintenance:assign",
        "生成维护项",
        "maintenance",
        "assign",
        "按配置批量生成 maintenance_item 并发「新增维护项」通知；撤回重建",
    ),
    (
        "maintenance:view_department",
        "查看本教研室维护进度",
        "maintenance",
        "view_department",
        "汇总本教研室 / 本院教师的维护完成进度",
    ),
    (
        "maintenance:self:view",
        "查看我的档案维护",
        "maintenance",
        "self:view",
        "查看本人的教师维护项（服务端强制 user_id = 本人）",
    ),
    (
        "maintenance:self:edit",
        "维护我的档案",
        "maintenance",
        "self:edit",
        "本人维护项在线填表 / 上传附件 / 保存草稿",
    ),
    (
        "maintenance:self:submit",
        "提交我的档案维护",
        "maintenance",
        "self:submit",
        "提交本人维护项，走现有档案审核链（链空即免审直通）",
    ),
    # Phase 27 学院端例外权限（方案第五章「直发个人」）
    (
        "maintenance:college_direct",
        "学院直发个人",
        "maintenance",
        "college_direct",
        "学院管理员直发教师维护项（例外入口，须留直发原因并通知所属教研室）",
    ),
    # Phase 34：档案体系重构（方案见 docs/phase34-archive-system-rework.md）
    (
        "maintenance:project:view",
        "查看项目档案",
        "maintenance",
        "project:view",
        "查看项目档案 / 项目下发 / 项目配置的成员与维护状态",
    ),
    (
        "maintenance:project:config",
        "项目配置",
        "maintenance",
        "project:config",
        "教研室管理员：为本项目选表格与教师（含负责人）、生成教师维护项",
    ),
    (
        "maintenance:project:dispatch",
        "项目下发",
        "maintenance",
        "project:dispatch",
        "学院管理员：新建项目、选下发教研室并发布（不含逐人配置教师）",
    ),
    (
        "maintenance:override",
        "维护档案延期 / 补交 / 重新开放",
        "maintenance",
        "override",
        "管理员对维护档案执行三个管理动作，必须写日志并通知维护人",
    ),
]

# ---------------------------------------------------------------------------
# 角色：4 个系统角色
# ---------------------------------------------------------------------------

ROLES: list[tuple[str, str, DataScope, str]] = [
    ("SUPER_ADMIN", "超级管理员", DataScope.ALL, "拥有全部权限，可永久删除与系统配置"),
    ("COLLEGE_ADMIN", "学院管理员", DataScope.COLLEGE, "管理本学院组织、人员、任务、档案与统计"),
    (
        # Phase 346（2026-12-09 用户口径）：档案检查是**只读 + 打分**的职能岗，
        # 数据范围取 COLLEGE（要看全院的院系档案和各教研室档案），但**不给任何写档案的能力位**
        # —— 只能写自己的评分记录（见 `archive_check_score`）。
        "ARCHIVE_INSPECTOR",
        "档案检查",
        DataScope.COLLEGE,
        "审查本院院系档案与教研室档案并打分定级（A 完整规范 / B 较完整 / C 不完整 / D 无），"
        "输出打分统计；不改档案内容、不进审核链",
    ),
    ("DEPARTMENT_ADMIN", "教研室管理员", DataScope.DEPARTMENT, "管理本教研室人员、任务、档案与统计"),
    (
        "TEACHER",
        "教师",
        DataScope.SELF,
        "只做本人维护档案（我的档案：在线填表/上传附件→提交归档），不进入任务中心 / 统计 / 表库词条",
    ),
]

# ---------------------------------------------------------------------------
# 角色权限映射
# ---------------------------------------------------------------------------

_COLLEGE_ADMIN_PERMISSIONS = [
    "department:view",
    "department:create",
    "department:update",
    "department:delete",
    "user:view",
    "user:create",
    "user:update",
    "user:delete",
    "user:import",
    "user:export",
    "user:assign_role",
    "user:reset_password",
    # 2026-11-18：**撤掉 `role:view`** —— 角色权限矩阵是系统级配置，学院管理员不应看到「角色权限」页签。
    # `user:assign_role`（给用户分配角色）保留，分配角色不等于修改角色定义。
    "archive_category:view",
    "archive_category:create",
    "archive_category:update",
    "archive_category:delete",
    "archive_category:move",
    "archive_category:assign_responsible",
    "archive:view",
    "archive:create",
    "archive:update",
    "archive:delete",
    "archive:restore",
    "archive:purge",
    # 2026-11-17：学院可把本院已归档档案退回草稿重新编辑（超管经 ALL_PERMISSION_CODES 自动拥有）
    "archive:reopen",
    "archive:download",
    "archive:preview",
    "archive:print",
    "archive:version:view",
    "archive:version:create",
    "archive:review",
    # Phase 31：archive:archive 已撤（无「归档确认」动作与状态，见 docs/archive-status-rework.md）
    "task:view",
    "task:manage",
    "task:publish",
    "task:submit",
    "task:review",
    "form:view",
    "form:fill",
    # 2026-11-18：表格配置（原只读表格库改造为可增删改），学院管理员可维护本院的表目录
    "form:manage",
    # Phase 24：学院层维护任务（方案第五章「项目下发」：下发教研室 + 看进度）
    # Phase 27：「表库词条」撤出学院（方案第九章，词条业务属性只留超级管理员）
    # Phase 27：log:view / log:export 撤出学院（方案第十一章，日志统一由超管查看）
    "maintenance:batch:view",
    "maintenance:batch:publish",
    # Phase 34：学院只做「项目下发 + 项目进度」，**不做逐人配置**（无 maintenance:project:config）
    "maintenance:project:view",
    "maintenance:project:dispatch",
    "maintenance:override",
    # Phase 27 新增例外权限：学院直发个人（方案第五章 + 第十二章）
    "maintenance:college_direct",
    # Phase 27：学院管理员本人也要维护自己的档案（任务中心「我维护的档案项」，方案 3.1）
    "maintenance:self:view",
    "maintenance:self:edit",
    "maintenance:self:submit",
    "department_task:view",
    "maintenance:view_department",
    "statistics:view",
    "statistics:export",
    # Phase 346（2026-12-09）：档案检查打分与统计。
    # 为什么学院管理员也有：本机现网唯一的管理账号就是学院管理员（贾哲 / 079059），
    # 而"院里谁来做检查"往往不单设岗位、由院系管理员兼；把打分能力收窄到只有
    # ARCHIVE_INSPECTOR，会出现"没人能给本院档案打分"的死角。
    # 注意只给**打分与统计**，档案本身的写权限沿用上面的 archive:update 那套，
    # 检查结论仍然只落 `archive_check_score`，不改档案状态。
    "archive:check",
    "archive:check:statistics",
]

_DEPARTMENT_ADMIN_PERMISSIONS = [
    "department:view",
    "user:view",
    "user:create",
    "user:update",
    # Phase 257（2026-12-02 用户裁决）：教研室主任也要能删人 ——
    # 「人员管理应该删除人员的操作」。删除仍是**软删除 + 多道守卫**（`user_service.delete_user`）：
    # 只能删本教研室的人、不能删自己、不能删权限更高的人、名下有未完成任务/未归档档案时直接 409。
    "user:delete",
    "user:import",
    # Phase 186：教研管理员导出本教研室人员清单（5 列，不含归属）。
    # 之前只有 user:import 没有 user:export，前端按钮却无条件显示，
    # 点了必然 403 —— 表现为「请求失败」。
    "user:export",
    "user:assign_role",
    "user:reset_password",
    "archive_category:view",
    "archive_category:update",
    "archive_category:assign_responsible",
    "archive:view",
    "archive:create",
    "archive:update",
    "archive:delete",
    "archive:download",
    "archive:preview",
    "archive:print",
    "archive:version:view",
    "archive:version:create",
    "archive:review",
    # Phase 37：教研室管理员可对已归档档案发起修改申请（学院审核，不直接改）
    "archive:amend",
    "task:view",
    "task:manage",
    "task:submit",
    "task:review",
    # Phase 24：教研室不再发布任务，只做「教师维护配置」（task:publish 已移除）
    "form:view",
    "form:fill",
    # Phase 26：form_entry:view 撤出教研室（表库词条业务属性只留超管，见方案第八章）
    # Phase 26：log:view / log:export 撤出教研室（方案第十一章「日志删除」）
    # maintenance:batch:view **保留**：学院任务入口只在学院管理员端（方案第五章），
    # 前端菜单对教研室隐藏，权限码本身不回收（避免影响学院下发链路的兼容判断）。
    "maintenance:batch:view",
    "department_task:view",
    "maintenance:configure",
    "maintenance:assign",
    "maintenance:view_department",
    "statistics:view",
    # Phase 53：教研室管理员也要配**自己**的维护档案（「我维护的档案」页签）
    "maintenance:self:view",
    "maintenance:self:edit",
    "maintenance:self:submit",
    # Phase 34：项目档案（方案第五章）。教研室**不发布项目**（无 maintenance:project:dispatch），
    # 只做「我的项目 / 项目配置 / 维护进度」与管理员管理动作。
    "maintenance:project:view",
    "maintenance:project:config",
    "maintenance:override",
]

_TEACHER_PERMISSIONS = [
    "department:view",
    "archive_category:view",
    "archive:view",
    "archive:create",
    "archive:update",
    "archive:delete",
    "archive:download",
    "archive:preview",
    "archive:print",
    "archive:version:view",
    "archive:version:create",
    # Phase 24 D1：教师彻底退出任务通道，task:view / task:submit 已移除，
    # 教师只通过「我的档案」提交（maintenance:self:*）。
    # Phase 25 教师端权限与界面整改（本表即"最终权限面"）：
    #   移除 form_entry:view（表库词条仅超管/授权管理员，见方案第五章）
    #   移除 statistics:view（统计分析对教师关闭，见方案第七章）
    # 保留 department:view **仅供查看所属组织**，不含任何管理动作。
    # Phase 65 教师端权限改造（docs/phase65-teacher-permission-rework.md）：
    #   撤 user:view —— 教师不再读人员列表；`GET /users/{本人}` 单独放行，
    #   供「基础信息」页回显所属学院 / 教研室（见用户端点的 self 放行分支）。
    #   保留 archive:create/update/delete/version:create 与 archive_category:view：
    #   教师「手动上传」链路（档案中心右上角按钮 + 栏目树）仍在用，属派生存量例外。
    "form:view",
    "maintenance:self:view",
    "maintenance:self:edit",
    "maintenance:self:submit",
    # Phase 32：教师可以看到工作台「我的通知」最近条目；**不**给通知中心入口，
    # 教师端顶栏无铃铛、无 /notifications 页面（路由层直接重定向到 /dashboard）。
    "notification:view",
]

ALL_PERMISSION_CODES = [item[0] for item in PERMISSIONS]

# Phase 346：档案检查员 —— **只读 + 打分**，一条写档案的能力位都不给。
# 为什么连 `archive:update` 都不给：检查的独立性靠「改不了被检查对象」保证；
# 要改档案得走学院管理员 / 教研室主任那条链路，检查员只在 `archive_check_score` 上落一条记录。
_ARCHIVE_INSPECTOR_PERMISSIONS = [
    "department:view",          # 需要看组织树才能按院系 / 教研室筛选与汇总
    "archive:view",
    "archive:preview",
    "archive:download",
    "archive:check",
    "archive:check:statistics",
]

ROLE_PERMISSIONS: dict[str, list[str]] = {
    "SUPER_ADMIN": ALL_PERMISSION_CODES,
    "COLLEGE_ADMIN": _COLLEGE_ADMIN_PERMISSIONS,
    "ARCHIVE_INSPECTOR": _ARCHIVE_INSPECTOR_PERMISSIONS,
    "DEPARTMENT_ADMIN": _DEPARTMENT_ADMIN_PERMISSIONS,
    "TEACHER": _TEACHER_PERMISSIONS,
}

# ---------------------------------------------------------------------------
# 系统配置：30 项
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ConfigSeed:
    config_key: str
    value: object
    value_type: ConfigValueType
    group: ConfigGroup
    is_public: bool
    description: str


DEFAULT_EXTENSIONS = [
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".pdf",
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".txt",
    ".zip",
]

SYSTEM_CONFIGS: list[ConfigSeed] = [
    ConfigSeed("upload.max_file_size", 104857600, ConfigValueType.INT, ConfigGroup.UPLOAD, True, "单文件字节上限"),
    ConfigSeed("upload.allowed_extensions", DEFAULT_EXTENSIONS, ConfigValueType.ARRAY, ConfigGroup.UPLOAD, True, "全局扩展名白名单，栏目只能收窄（仅项目档案主文件，见 DR-006）"),
    ConfigSeed("upload.max_filename_length", 200, ConfigValueType.INT, ConfigGroup.UPLOAD, False, "原始文件名展示长度上限"),
    ConfigSeed("conversion.enabled", True, ConfigValueType.BOOL, ConfigGroup.CONVERSION, False, "关闭后 Office 文件不投递转换任务"),
    ConfigSeed("conversion.timeout_seconds", 180, ConfigValueType.INT, ConfigGroup.CONVERSION, False, "单次转换硬超时"),
    ConfigSeed("conversion.max_retries", 3, ConfigValueType.INT, ConfigGroup.CONVERSION, False, "自动重试次数"),
    ConfigSeed("conversion.image_to_pdf_enabled", True, ConfigValueType.BOOL, ConfigGroup.CONVERSION, False, "图片转 PDF 开关"),
    ConfigSeed("conversion.processing_reclaim_seconds", 900, ConfigValueType.INT, ConfigGroup.CONVERSION, False, "processing 超时回收阈值"),
    ConfigSeed("archive.archive_no_pattern", "", ConfigValueType.STRING, ConfigGroup.ARCHIVE, True, "编号正则校验，为空时只校验长度与字符集"),
    # Phase 31：archive.auto_archive_on_task_approve 已撤 —— 审核通过恒归档，无「待归档」中间态
    ConfigSeed("archive.archive_no_max_length", 64, ConfigValueType.INT, ConfigGroup.ARCHIVE, True, "编号最大长度"),
    ConfigSeed("archive.archive_no_duplicate_scope", "GLOBAL", ConfigValueType.STRING, ConfigGroup.ARCHIVE, True, "编号唯一范围：GLOBAL 或 COLLEGE"),
    # Phase 91 §2.1.4：`archive.manual_require_review` 种子已**废止删除** ——
    # 「非超管 + 无审核人」在 submit_archive 一律 400，该开关的分支条件恒不可达。
    # 存量库的该配置行保留但已无读取方（本阶段无迁移、不做数据清理）。
    ConfigSeed("security.password_min_length", 10, ConfigValueType.INT, ConfigGroup.SECURITY, True, "新密码最小长度"),
    ConfigSeed("security.login_failure_limit", 5, ConfigValueType.INT, ConfigGroup.SECURITY, False, "登录失败计数阈值"),
    ConfigSeed("security.login_lock_seconds", 900, ConfigValueType.INT, ConfigGroup.SECURITY, False, "触发后的锁定时长"),
    ConfigSeed("security.preview_ticket_ttl", 120, ConfigValueType.INT, ConfigGroup.SECURITY, False, "预览/打印票据有效期"),
    ConfigSeed("system.business_timezone", "Asia/Shanghai", ConfigValueType.STRING, ConfigGroup.SYSTEM, True, "年度与日期边界计算时区"),
    ConfigSeed(
        "task.require_reviewer",
        False,
        ConfigValueType.BOOL,
        ConfigGroup.SYSTEM,
        False,
        "生成任务前校验审核链是否完备，缺审核人则阻断（整改方案 v5 阶段二）",
    ),
    # --- 提醒/催办（Phase 16.6） ------------------------------------------------- #
    ConfigSeed("notify.enabled", True, ConfigValueType.BOOL, ConfigGroup.NOTIFY, True, "站内通知总开关"),
    ConfigSeed("notify.due_reminder_days", [7, 3, 1], ConfigValueType.ARRAY, ConfigGroup.NOTIFY, True, "临近截止提醒天数（逐档各提醒一次）"),
    ConfigSeed("notify.overdue_reminder_enabled", True, ConfigValueType.BOOL, ConfigGroup.NOTIFY, True, "逾期后是否提醒（每个截止日一次）"),
    ConfigSeed("notify.review_pending_enabled", True, ConfigValueType.BOOL, ConfigGroup.NOTIFY, True, "提交进入审核时是否通知审核人"),
    ConfigSeed("notify.retention_days", 180, ConfigValueType.INT, ConfigGroup.NOTIFY, False, "已读通知保留天数，由每日提醒任务顺带清理"),
]

# ---------------------------------------------------------------------------
# 学年
# ---------------------------------------------------------------------------


def default_term_deadlines(start_year: int, end_date: date) -> tuple[date, date]:
    """学期截止时间的**初始默认值**：第一学期 → 次年 01-31；第二学期 → 学年 `end_date`。

    注意：这里只是"创建学年时写入数据的初始值"，**不是生成逻辑里的固定规则**。
    学期截止时间属于**学年配置**，之后可通过 `PUT /academic-years/{year}` 随校历调整。
    """
    return date(start_year + 1, 1, 31), end_date


def default_term_ranges(
    start_date: date, end_date: date, term1_deadline: date
) -> tuple[date, date, date, date]:
    """学期起止日期的初始值：第一学期从学年开始到第一学期截止，第二学期随后到学年结束。"""
    term1_start_date = start_date
    term1_end_date = term1_deadline
    term2_start_date = term1_end_date + timedelta(days=1)
    term2_end_date = end_date
    return term1_start_date, term1_end_date, term2_start_date, term2_end_date


@dataclass(frozen=True)
class AcademicYearSeed:
    label: str
    start_year: int
    end_year: int
    start_date: date
    end_date: date
    term1_start_date: date
    term1_end_date: date
    term1_deadline: date
    term2_start_date: date
    term2_end_date: date
    term2_deadline: date
    current_term: int
    is_current: bool


def build_academic_years(
    base_year: int,
    today: date | None = None,
    start_md: str = "09-01",
    end_md: str = "08-31",
) -> list[AcademicYearSeed]:
    """以 base_year 为中心生成三个学年，并按今天所在区间标记当前学年。"""
    today = today or date.today()
    start_month, start_day = (int(part) for part in start_md.split("-"))
    end_month, end_day = (int(part) for part in end_md.split("-"))

    seeds: list[AcademicYearSeed] = []
    for offset in (-1, 0, 1):
        start_year = base_year + offset
        end_year = start_year + 1
        start_date = date(start_year, start_month, start_day)
        end_date = date(end_year, end_month, end_day)
        term1_deadline, term2_deadline = default_term_deadlines(start_year, end_date)
        term1_start_date, term1_end_date, term2_start_date, term2_end_date = default_term_ranges(
            start_date, end_date, term1_deadline
        )
        seeds.append(
            AcademicYearSeed(
                label=f"{start_year}-{end_year}",
                start_year=start_year,
                end_year=end_year,
                start_date=start_date,
                end_date=end_date,
                term1_start_date=term1_start_date,
                term1_end_date=term1_end_date,
                term1_deadline=term1_deadline,
                term2_start_date=term2_start_date,
                term2_end_date=term2_end_date,
                term2_deadline=term2_deadline,
                current_term=0,
                is_current=start_date <= today <= end_date,
            )
        )
    return seeds


def current_academic_year(today: date | None = None, start_md: str = "09-01") -> int:
    """按学年起始月推算当前学年起始年。"""
    today = today or date.today()
    start_month = int(start_md.split("-")[0])
    return today.year if today.month >= start_month else today.year - 1
