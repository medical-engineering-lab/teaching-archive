# Phase 50：项目档案页面整改（学院 / 教研室统一工作台）

> 需求源：`C:\Users\27560\Desktop\整改.docx`（2026-10-05）+ 会话提示词。
> 性质：**页面与接口整改**，不新增迁移、不新增权限码、不动 Phase 34 核心模型。
> 状态：已实施，**未部署**。

## 1. 现状审查结论

- 现状页面（TaskCenterView）按角色拆 5 个页签：学院=项目下发+项目进度；教研室=我的项目+项目配置+维护进度；共用=维护档案配置+待我审核。
- 页签 `??????` 乱码已在 Phase 49 修复（前端源码 grep 零命中）；线上仍见乱码是因线上版本停在 0037，部署后自愈。
- `create_project` 已支持"学院下发不指定负责人"（Phase 44），但没有"直接建好（负责人+协作人+表格）"的通道；
  `configure_project` 已支持模式三态+逐表逐人（Phase 47），可直接复用为右栏「配置」。
- 教研室在 `list_projects` 的范围条件是 `DepartmentTask.department_id == 本室`，
  教研室**自建**项目（无 department_task）会被过滤掉 —— 本轮修正。
- `ProjectDispatchPanel` / `MyProjectsPanel` / `ProjectProgressPanel` 将随页签收口失去引用 → 删除文件。
  `ProjectProgressPanel` 里负责人「提交审核 / 重新开放」能力迁移到新工作台的「查看」抽屉（成员状态表内联），教师本人提交仍走档案中心。

## 2. 页面结构（新组件 `ProjectArchiveBoard.vue`，学院 / 教研室共用）

```text
项目档案（TaskCenterView 页签 1，取代原 dispatch/progress/mine/config/maintenance 五页签）
  ├─ 顶部选项：我发布的项目档案 | 学院的项目档案（可切换聚焦；≥1280px 默认左右两栏同屏）
  ├─ 左栏 我发布的项目档案（task_batch.created_by = 当前登录人）
  │    ├─ 列：项目名 / 立项人 / 截止日期 / 负责人 / 状态 / 说明 / 操作
  │    ├─ 操作：撤销（待配置/进行中/已退回）、查看（总是）、编辑（待配置/进行中/已退回）
  │    └─ 底部「新增项目档案」→ 弹窗表单（见 §3）
  └─ 右栏 学院的项目档案（数据范围内、非本人发布）
         ├─ 列：同左栏
         ├─ 操作按状态：待配置→配置；进行中/已提交/已退回→查看、变更人员
         ├─ 配置 → 抽屉复用 ProjectConfigPanel（initial-archive-id 带入，模式三态/逐表逐人）
         ├─ 查看 → 抽屉：项目信息 + 成员维护状态表（负责人可在内联提交/重新开放）
         └─ 变更人员 → 弹窗（见 §5）
```

- 两栏 CSS Grid `grid-template-columns: 1fr 1fr`，`@media (max-width: 1279px)` 改单列上下堆叠；
  顶部 el-radio-group 切换只控制"聚焦高亮"（单列时滚动定位），数据常驻。
- 权限显隐（前端）：`maintenance:project:dispatch`（学院）或 `maintenance:project:config`（教研室）任一即可进本页；
  新增/编辑/撤销/变更人员按钮后端同样强制（见 §6），前端只做展示层隐藏。

## 3. 新增项目档案表单（左栏底部按钮）

| 字段 | 说明 |
|---|---|
| 项目名 | 必填 |
| 负责人 | 单选，**必填**（有负责人 → 创建即「进行中」） |
| 协作人 | 多选，可空 |
| 学年 / 学期 | 学年默认当前；学期三选（全学年/第一/第二） |
| 主题 | 必选（先选主题，S1/S2…） |
| 完成形式 | 单选：表格 / 无表格 |
| 表格 | 「表格」时显示：先主题后表格、**多选**（展示 `S{n}-{seq}` 编号）；「无表格」时隐藏 |
| 档案编号 | 可空 = 后端按规则自动生成；手填则后端校验格式 + 唯一（复用 create_archive 手填通道） |
| 截止日期 | 可空；缺省由后端取学年配置（复用 `_deadline_default`：term1/term2/end_date） |
| 说明 | 可空 |

规则（提示词 1–7）：
1. 表格模式：先选主题 → 再选该主题下表格 → 可多选；**每张表默认归属负责人**（后端 form_items=form_ids×owner）。
2. 无表格模式：不显示表格选择，`archive_mode=ATTACHMENT_ONLY`，项目档案只通过附件完成（成员各自上传，负责人汇总提交）。
3. 编号留空自动生成（`archive_code_service`，P 前缀）。
4. 编号手填：后端校验唯一性与格式，冲突报明确错误。
5. 负责人只能有一个（archive_member 全局单 OWNER，双保险校验）。
6. 协作人可多个（CONTRIBUTOR）。
7. 创建后进入「进行中」（已指定负责人）；学院走旧"下发不指定负责人"通道时才是「待配置」。

## 4. 状态机（项目级派生状态，不改 archive.status 枚举）

```text
待配置 pending_config  = archive.status=draft 且 无 OWNER 成员（学院下发未配置）
进行中 in_progress     = archive.status=draft 且 有 OWNER
已提交 submitted       = archive.status ∈ {submitted, reviewing}
已退回 rejected        = archive.status=rejected（回到负责人）
已归档 archived        = archive.status=archived
已撤销 cancelled       = archive.status=void
```

- 审核通过 → 已归档；审核退回 → rejected（负责人可重新开放协作人后再次提交，既有逻辑）。
- 列表接口返回 `project_status`（派生）+ 原始 `status`，前端按 `project_status` 分流操作。

## 5. 编辑 / 变更人员（左栏「编辑」= 右栏「变更人员」，同一端点）

`PUT /maintenance/projects/{archive_id}`，只允许改：

| 字段 | 说明 |
|---|---|
| owner_user_id | 更换负责人（可不变） |
| contributor_ids | 调整协作人（全量替换语义） |
| deadline | 截止日期（可空=清除） |
| description | 说明 |
| keep_progress | **默认 true**：只换角色，已有维护项/附件/进度原样保留 |
| reason | 变更原因（写审计） |

- `keep_progress=false`（须前端二次确认）：原负责人的**未提交**（pending）维护项作废（cancelled），
  并为其原表单重建新负责人的 pending 维护项；已提交/审核中的项不动（审计留痕）。
- 后端强制：
  1. 组织范围校验（§6），不过范围 403；
  2. 写 `sys_operation_log` 审计（module=maintenance，target=archive，detail 带 mode/from/to/reason）；
  3. 通知原负责人、新负责人与全部受影响协作人；
  4. `keep_progress` 缺省 true（保留进度）；
  5. 单 OWNER 双保险：更换后原 OWNER 降 CONTRIBUTOR（不在新协作人名单且名下无维护项则移除成员行）。
- 状态限制：`submitted/reviewing/archived/void` 不允许编辑/变更人员。

## 6. 撤销规则

`POST /maintenance/projects/{archive_id}/cancel`

- 撤销**不是删除**：`archive.status → void`（作废），记录与审计全保留；
- 允许来源状态：draft（待配置/进行中）、rejected；`submitted/reviewing` **拒绝**（提示走审核退回流程），archived/void 幂等拒绝；
- 同时把项目名下未完成的 `maintenance_item`（pending）置 `cancelled`（0039 已放开该状态），assignment 保留不动；
- 通知负责人 + 全部协作人；写审计日志。

## 7. 接口清单（全部在 `/maintenance/projects` 下，复用 router）

| 方法 | 路径 | 权限（require_all=False 双路径） | 说明 |
|---|---|---|---|
| GET | `/maintenance/projects` | `maintenance:project:view` | 加 `published_by=me\|others` 参数；返回加 `created_by/creator_name/description/project_status` |
| POST | `/maintenance/projects` | `project:dispatch` 或 `project:config` | 扩展直建载荷（§3）；教研室强制本院+本室 |
| GET | `/maintenance/projects/{id}` | `project:view` + 范围 | 详情 = 行字段 + 成员列表 |
| PUT | `/maintenance/projects/{id}` | `dispatch`/`config`/`override` + 范围 | 编辑 + 变更人员（§5） |
| POST | `/maintenance/projects/{id}/cancel` | `dispatch`/`config`/`override` + 范围 | 撤销（§6） |
| POST | `/maintenance/projects/{id}/config` | `project:config` | 不变（右栏「配置」复用） |
| 其余 | members/attachments/submit/reopen | 不变 | |

数据范围（服务层 `_assert_project_admin` 强制，前端隐藏只是辅助）：
- 超管：全量；
- 学院管理员：`archive.college_id == 本院`（上级管下级）；
- 教研室管理员：`archive.department_id == 本室` **或** `task_batch.created_by == 本人`；
- 下级不能管上级/同级：教研室碰别室项目、学院碰别院项目一律 403；
- 教师：不进以上端点（`maintenance:project:view` 也不授予教师，教师只经 `/maintenance/mine` 与成员附件通道看自己被分配的）。

## 8. list_projects 范围修正

教研室条件改为：`(DepartmentTask.department_id == 本室) OR (TaskBatch.created_by == 本人)`；
学院不变（本院）；超管全量。`published_by=me` → `TaskBatch.created_by == me`；
`published_by=others` → 范围内 `TaskBatch.created_by != me`（右栏）。

## 9. 测试计划（对应提示词 14 条）

离线可测（`tests/test_phase50_project_page.py` + 前端 spec）：
1. 顶部切换 → 前端 spec（两栏渲染 + radio 切换聚焦）。
2/3. 列表字段 → schema/服务行构造含 created_by/creator_name/description/project_status。
4/5. 操作按状态 → 前端 spec（待配置只显配置；进行中/已提交显查看+变更人员）。
6/7/8. 表格/无表格模式 → schema（archive_mode 映射）+ 前端 spec（无表格隐藏选表）。
9/10. 编号留空/手填 → create_project 对 ArchiveCreate.archive_no 的传递逻辑（打桩断言）。
11–13. 撤销/变更人员/教师不可见 → 服务状态机纯函数 + 端点权限依赖断言。
14. 组织范围 → `_assert_project_admin` 打桩单测（学院本院/教研室本室或自建/越界 403）。

需真实库验证（部署后）：端到端撤销通知、keep_progress=false 的项迁移、编号手填唯一性在并发下表现。

## 10. 明确不做

- 不新增迁移 / 权限码 / 配置项；不删旧表旧数据；不改 `review_grant` 与审核链；
- 不把维护档案 / 项目档案合成一套（两链路继续分治）；
- 旧 `/maintenance/projects` 其余端点与教师端通道零改动。
