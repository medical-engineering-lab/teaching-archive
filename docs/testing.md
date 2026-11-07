# TAMS 测试策略

> 文档状态：Phase 0 评审基线  
> 原则：每个 Phase 先设计、再实现、必须运行测试、修复后更新文档

## 1. 测试目标

测试覆盖真实数据库、真实权限、真实文件校验、真实异步任务和真实统计。前端组件测试不能替代 API 测试，Mock 不能替代关键集成测试。

质量门禁：

- 后端核心 Service 行覆盖率建议 >= 85%，整体 >= 80%。
- 权限、文件、统计和事务模块必须有专项回归用例。
- 所有新增 API 必须有成功、参数错误、未认证、无权限、越权和不存在资源测试。
- 所有 Schema 变更必须执行空库迁移和升级迁移测试。
- 前端关键页面必须有组件/路由/权限测试，核心链路有 E2E。

## 2. 测试分层

| 层级 | 范围 | 工具建议 |
|---|---|---|
| 单元测试 | Service 规则、哈希、扩展名、计算、状态机 | pytest、pytest-asyncio |
| 集成测试 | Repository、事务、迁移、PostgreSQL 约束 | pytest + Testcontainers/测试库 |
| API 测试 | 路由、认证、响应包、错误码、分页 | FastAPI TestClient/httpx |
| 权限测试 | RBAC、数据范围、资源 grant、越权 | 参数化 pytest |
| 文件测试 | 上传、魔数、哈希、Range、路径穿越 | 测试文件工厂 |
| 任务测试 | Celery、幂等、重试、超时、恢复 | 内存/真实 Redis 测试 |
| 前端单元 | Store、工具、权限指令、表单校验 | Vitest + Vue Test Utils |
| E2E | 登录到统计的完整业务链 | Playwright |
| 性能测试 | 列表、统计、上传、转换队列 | Locust/k6 或自建基准 |

## 3. 测试环境

- `test` 环境使用独立数据库 Schema 或独立测试数据库，不复用开发数据。
- Redis 测试使用独立 DB/namespace，任务键添加随机前缀。
- 文件测试使用临时目录，每个测试结束后验证无多余文件。
- 测试不依赖公司网络；LibreOffice 类型测试通过标注 `office` 的专用环境运行。
- 所有迁移和初始化在 CI 中从空库执行。
- 固定随机种子或构造确定性数据，避免统计测试偶发。

## 4. 数据库测试

### 4.1 约束测试

- 用户名、工号、角色码、权限码、栏目码、档案编号的活动唯一性。
- 软删除后相同唯一值可重新创建（若业务允许）。
- 学院父节点为空、教研室父节点必须为学院。
- 用户学院与教研室父子关系一致。
- 创建任务项时 required/submitted 统计不能被客户端任意覆盖。
- 版本号在并发下唯一。
- 外键删除限制和软删除行为符合设计。

### 4.2 事务测试

- 新增档案失败时 archive、version、file 全回滚。
- 文件保存成功但数据库失败时物理文件被补偿删除。
- 新版本并发时只有一个请求获得下一个版本号。
- 永久删除流程中断后不会出现数据库存在但文件不存在且无补偿记录的状态。
- 任务重算在并发上传下最终结果正确。

### 4.3 学年、任务项与编号规则

- 学年 `end_year = start_year + 1`、`start_date < end_date` 约束生效；非法学年被拒绝。
- 同一时刻只有一个 `is_current`；切换当前学年失败时不出现零个或两个当前学年。
- 有年度要求、任务或档案引用的学年删除被拒绝，禁用后仍可查询历史数据。
- 业务表 `year` 写入不存在的学年时由 Service 拒绝。
- 一个任务项可关联多份档案；档案数增加不改变 `submitted_count`，完成率不超过 100%。
- 一份档案重复关联第二个任务项返回 409。
- 删除已关联有效档案的任务项默认拒绝；`force` 解除后 `archive.task_item_id` 置空且汇总重算。
- 档案编号重复返回 409；切换 `archive.archive_no_duplicate_scope` 后唯一索引行为符合配置；编辑时排除自身编号。
- 批量分配负责人时任一目标用户越权，整批回滚且无部分写入。

## 5. API 测试

每个端点至少覆盖：

- 未登录 -> 401。
- 用户禁用 -> 401/403 明确错误。
- 缺少权限 -> 403。
- 数据范围外资源 -> 404 或 403，策略保持一致且不泄露存在性。
- 不存在资源 -> 404。
- 参数校验 -> 422。
- 唯一冲突 -> 409。
- 成功 -> 统一响应结构和业务数据。
- 分页边界与最大 page_size。
- 排序白名单和非法排序拒绝。
- 请求 ID、审计记录存在。

文件端点另测：

- 下载、预览、打印分别校验对应权限。
- 票据过期、篡改、跨文件使用失败。
- Range 合法、越界、无内容。
- `Content-Disposition` 和 MIME 安全。

## 6. RBAC 和数据权限测试

使用角色 × 动作 × 组织范围矩阵参数化：

| 场景 | 期望 |
|---|---|
| SUPER_ADMIN 访问任意学院档案 | 允许 |
| COLLEGE_ADMIN 访问本学院档案 | 允许 |
| COLLEGE_ADMIN 访问其他学院档案 | 拒绝 |
| DEPARTMENT_ADMIN 访问本教研室档案 | 允许 |
| DEPARTMENT_ADMIN 访问同学院其他教研室档案 | 拒绝 |
| TEACHER 访问本人上传档案 | 允许（有权限动作） |
| TEACHER 访问本人负责档案 | 允许 |
| TEACHER 访问有效 grant 档案 | 按 grant 动作允许 |
| TEACHER 访问授权过期档案 | 拒绝（`expires_at` 已过） |
| TEACHER 访问已撤销授权档案 | 立即拒绝（软删除 grant 后当次请求即失效） |
| `VIEW` 授权执行下载或编辑 | 拒绝 |
| `EDIT` 授权执行下载 | 拒绝（`EDIT` 只含查看与编辑） |
| `DOWNLOAD` 授权执行编辑 | 拒绝 |
| TEACHER 修改他人档案 | 拒绝 |
| 普通角色授予 SUPER_ADMIN | 拒绝 |
| 停用用户使用旧 Access Token | 拒绝 |
| 撤销 Refresh Token 后刷新 | 拒绝 |
| TEACHER 查看本人任务项下他人代传档案 | 允许查看/下载，编辑被拒绝 |
| TEACHER 调用学年创建/编辑/设为当前 | 拒绝 |
| COLLEGE_ADMIN 分配其他学院老师为任务项负责人 | 整批拒绝 |

同时测试列表、详情、下载、预览、版本、统计、日志、导出和批量接口，防止只验证单一路由。

## 7. 文件测试

测试样本应包含：

- 每种合法扩展名的正常文件。
- 伪造扩展名、错误 MIME、错误文件头。
- 空文件、刚好达到上限、超过上限。
- 中文文件名、超长文件名、非法字符、路径穿越。
- GIF 动图、超大像素图片、多页 Office/PDF。
- 损坏 ZIP、损坏 OOXML、损坏 PDF。
- 带宏的 Office 文件（不得执行宏，按策略拒绝或隔离）。
- 同名文件不同内容、不同文件同内容。

验证：

- 物理名 UUID 且不覆盖。
- MD5/SHA-256 正确。
- 原文件、PDF 路径分离。
- 失败清理无孤儿。
- 软删除不删对象，永久删除按顺序清理。

## 8. PDF 与异步任务测试

- Celery 任务幂等：同一 task payload 执行两次只有一个逻辑 PDF。
- Worker 崩溃后用超时回收重新处理。
- LibreOffice 非零退出、超时、输出非法 PDF。
- Redis 不可用时上传仍可靠失败/降级，无半提交。
- 文件保存成功但 PDF 转换失败，原始文件仍可下载。
- 状态从 pending 到 processing 到 success/failed 的转换。
- 中文文档字体和分页。
- PDF.js 预览接口只返回已转换成功的 PDF。
- 打印日志只在有权限且票据有效时写入。

## 9. 统计测试

- 完成率公式边界：required=0、submitted>required、删除/恢复/作废。
- 档案版本增加不改变档案总数。
- 任务项和档案关联幂等。
- 年度、学院、教研室、栏目筛选与权限范围叠加。
- 父栏目包含后代和仅本栏目口径分别正确。
- 文件类型按当前版本统计。
- 缺失数与待提交明细一致。
- 统计接口在预置大量数据下满足性能目标。

## 10. 前端测试

Vitest/Vue Test Utils：

- 登录表单、错误映射、重复提交保护。
- 路由守卫和权限指令。
- 组织和栏目级联选择。
- 档案筛选参数序列化/还原。
- 上传进度、状态切换和失败重试。
- 表格操作按钮的资源能力判断。
- Axios 401 单飞刷新和并发请求等待。
- PDF.js 工具栏事件。
- Dashboard/统计图表空数据和错误态。

Playwright E2E 主链路：

```text
管理员登录
-> 创建学院/教研室/教师
-> 分配角色
-> 创建栏目/年度要求/负责人
-> 生成年度任务
-> 教师登录查看任务
-> 上传 Word
-> 等待 PDF 转换
-> 在线预览、下载、打印
-> 上传 v2
-> 管理员查看版本、统计和日志
```

同时增加一条“越权用户直接访问 URL”的反向 E2E。

## 11. 性能与安全测试

### 性能

- 100 万档案规模的列表分页、组合筛选和统计基准。
- 100 并发分块/普通上传和并发版本号测试。
- 转换队列积压/恢复测试。
- 统计缓存失效和冷缓存测试。
- 数据库慢查询记录和 EXPLAIN 审查。

### 安全

- 暴力登录、Refresh Token 重放、JWT 篡改/过期。
- CORS 非白名单 Origin、CSRF、缺少 Origin。
- SQL 注入、XSS、路径穿越、Unicode 绕过。
- 危险文件上传和 MIME 欺骗。
- 越权 IDOR、批量接口逐条权限验证。
- 日志中密码、Token、绝对路径泄露检查。

## 12. CI 质量门禁

每次提交执行：

1. 后端静态检查、类型检查、单元测试。
2. PostgreSQL/Redis 集成测试。
3. 迁移向上/向下验证。
4. 前端 lint、typecheck、Vitest、构建。
5. API contract/OpenAPI 变更检查。
6. 安全扫描和依赖漏洞检查。
7. `office` 标签的转换测试在专用 Runner 执行。

失败即阻断合并。测试报告、覆盖率、慢查询和失败队列指标保留在 CI artifact。

## 13. 每个 Phase 完成定义

- 代码和文档一致。
- 新增/修改测试已编写。
- 本地或 CI 实际运行通过。
- 失败用例已修复或记录为明确阻塞。
- 明确列出未覆盖风险。
- 完成报告包含命令、结果和下一阶段入口。

## 14. 跨阶段守卫清单（Phase 8 → Phase 9/10）

Phase 8 已交付档案元数据、可见性与最小可用上传；以下六项为**必须延续**的守卫，
后续阶段改动文件/版本/状态逻辑时不得绕过。

### 14.1 上传的并发与失败补偿（Phase 9 存储驱动化时补）

- 文件写入成功、数据库提交失败 → 不得留下未被记录的正式对象。
- 数据库提交成功、对象移动失败 → 不得留下指向缺失对象的记录（回滚 + 清理）。
- 同一档案并发上传（两请求同时建版本）→ 版本号唯一由唯一键兜底，冲突返回 409 `VERSION_CONFLICT`。
- 同一档案并发「上传 + 软删除」→ 结果必须落在两种一致状态之一，不得出现「已删除档案仍被计入完成率」。
- 服务进程在上传中途被终止 → `storage/temp/` 残留由清理任务回收，不得产生孤儿正式对象。
- 同上场景在 local 与 minio 两种后端下各跑一遍（本地驱动与对象存储共用同一套集成测试）。

### 14.2 永久删除幂等性（Phase 9/10）

- 连续两次 `purge` 同一档案：第二次必须明确失败（404 或已删除语义），**不得**产生半清理状态。
- 对象删除失败后再 purge：只重试缺失对象，数据库记录不重复删除、审计不重复记账。
- purge 与「同时下载/预览」并发：不得出现读取到半删除对象的成功响应。

### 14.3 任务重算边界（防止 Phase 9 绕过）

- 档案侧的**任何**状态或版本变更（新增版本、作废、恢复、软删、永久删除、改负责人）都必须经
  `task_service.recalculate_task` 刷新任务项状态与任务汇总；禁止在档案服务或 Worker 中直接写
  `submitted_count` / `completion_rate`。
- 回归断言：改动后仍满足「一个任务项挂多份档案只计 1 项、完成率恒 ≤100%」。
- Phase 9 新增版本、Phase 10 转换完成后都必须补一条「变更 → 重算」的断言。

### 14.4 授权过期与撤销（已在 Phase 8 落地，继续保留）

- 有效授权判定只有一处谓词 `archive_grant_repository.valid_grant_condition`（未软删 + 未过期），
  列表可见性子句与授权级别查询共用，禁止各自手写条件。
- 回归测试 `test_grant_validity_predicate_is_shared_and_enforces_expiry` 断言两处 SQL 使用同一谓词
  且包含 `deleted_at IS NULL` / `expires_at IS NULL OR expires_at > now`。
- 集成断言：已过期 → 拒绝；未过期 → 按级别放行；撤销后 → 当次请求即拒绝。

### 14.5 IDOR 与可见性子句守卫（已在 Phase 8 落地，继续保留）

- `test_every_clause_kind_has_sql_mapping`：每个可见性子句种类都必须有 SQL 映射，未知种类退化为 `false`。
- 后续**每个**新增的档案相关端点（版本、文件内容、票据、批量下载、统计明细、日志明细）都必须
  复用 `archive_service.visibility_clauses` 或对单条资源调用同一套 `can_*` 判定，禁止只按路由参数过滤。
- 反向用例必须保留：教师对他人档案在列表、详情、下载、版本、授权四个入口均被拒绝。

### 14.6 Phase 8 → Phase 9 边界（不得提前回收）

| 能力 | 归属 | 说明 |
|---|---|---|
| 最小可用上传（流式、大小上限、扩展名白名单、魔数、MD5/SHA-256、UUID 对象键、失败补偿） | Phase 8 已交付 | `services/file_service.py`，仅够支撑档案 CRUD |
| 存储驱动抽象（local/minio 统一接口）、隔离区、去重提示、新版本链、孤儿对象清理队列 | Phase 9 | 不得因 Phase 8 已有上传而提前实现或绕过本清单 |
| Celery + Redis 队列、LibreOffice 转换、状态机与重试 | Phase 10 | 转换失败必须保留原文件 |
| 预览/打印票据、Range 流式内容、批量 ZIP | Phase 11 | `preview-ticket`、`print`、`batch-download` 三个端点此时才注册 |

## 15. Phase 14 加固清单（测试与加固）

本阶段目标：把 Phase 3-13 积累的测试从「每阶段专项」升级为「可持续回归的门禁体系」。

### 15.1 覆盖率

- 引入 `pytest-cov`，`pyproject.toml` 配置 `[tool.coverage.run]`（source=app，omit migrations/scripts）与 `[tool.coverage.report]`（`fail_under` 按实测基线设定，见 §15.5 验证命令）。
- **实测基线（2026-09-28，本机无 PostgreSQL，PG-gated 集成跳过）**：整体 **57.42%**；纯函数/Schema/核心原语（tickets 99%、errors 97%、maintenance 97%、file_service 85%、storage_drivers 85%、security 89%）已达标；仓储与依赖 DB 的 Service（archive/task/category 等 20-35%）由 CI services 环境的集成用例覆盖。
- 阈值口径：**本地 fail_under=55**（pyproject 默认，与基线匹配）；**CI fail_under=80**（含 PostgreSQL/Redis services，集成全跑后应远高于此）。
- 覆盖率报告保留为 CI artifact；缺口（未覆盖行数最多的模块）作为下一阶段测试补强输入。

### 15.2 §14.1 守卫补测（Phase 14 补齐，已落地）

- Phase 16.6 新增 `tests/test_notifications.py`（15 用例，无需数据库）：提醒阈值解析（缺省/空数组关闭/非法标量回退/去重升序截断）、提醒决策纯函数（临近/逾期/当天不提醒/无截止不提醒/可关闭）、扫描分组落库与幂等跳过、开关关闭零扫描、保留期规则（正数按配置且不低于 7、非法回退 180）、手动催办（构造行内容与幂等键、已完成项跳过、范围校验失败整体拒绝、审计 REMIND）、schema 边界（item_ids 1-100、note ≤200）、`notify` 配置分组 CHECK、beat 排程（08:00、cleanup 队列）、通知路由数量与静态路径顺序、`TEACHER` 无催办权限且不存在 `notification:*` 权限码。

- MinIO 驱动失败补偿：注入 fake client 使 `put_stream` 失败 → 不得留下半写入对象；**put 成功后失败必须触发补偿删除**——该守卫测试**抓到并修复了一个真实缺陷**（`store_upload` 的 `created` 标记在 put 之后才置位，put 成功但置位前抛错会留下孤儿对象；已改为 put 前置位，两个驱动的 `delete` 均幂等）。
- 并发「上传 + 软删除」一致性（需 PostgreSQL）：软删后对象保留、不计入统计，恢复后重新计入（并入版本链集成测试）。
- 已有覆盖：版本号并发唯一键兜底 409、DB 失败删对象补偿（local）、purge 幂等、超时 processing 回收、temp 残留清理。

### 15.3 前端测试扩展（Vitest）

- 新增 `http.spec.ts`：401 统一清 Access Token 并触发 `onUnauthorized`；非 401 错误码走 `messageForCode` 提示；401 不重复弹错。
- 新增 `files.spec.ts`：preview/print/conversion/content API 契约（URL、方法、参数序列化）。
- 新增 `pagination.spec.ts`（跨模块契约守卫）：静态扫描 `src/**/*.{ts,vue}`，断言不存在超过后端上限（**100**，见 `docs/api.md`、`backend/app/api/deps.py::pagination_params` le=100）的 `page_size` 字面量。**该守卫对应一个真实线上缺陷**：组织页 `load()` 里 `listRooms` / `listUsers` 传 `page_size: 200` → 后端 422，导致整页数据加载失败、表现为「无法创建组织」；已统一改为 100（涉 `OrganizationView`/`CategoriesView`/`ArchivesView`/`TasksView`/`api/organization.ts`）。
- 新增 `admin.spec.ts` 契约用例（2026-09-28 排查后补）：**栏目负责人 body 字段名必须是 `responsibles`**（传 `items` 会被后端当成空数组从而清空负责人）；**新增人员必须带 `employee_no` 与 `password(≥10)`**（后端 `UserCreate` 必填）。对应两个真实契约缺陷。
- `http.spec.ts` 增补：`silent: true` 的请求失败不弹全局提示（用于下拉候选/后台加载）。
- 新增（2026-09-29，Phase 16.5 审核闭环前端）：`admin.spec.ts` 增 4 条——`submitTaskItem` 命中 `/archive-task-items/{id}/submit` 且不带 body；`reviewTaskItem` 的 `action`/`reject_reason` 透传（`reject` 必带原因）；`triggerTask` 命中 `/archive-tasks/trigger` 并透传栏目/负责人/触发原因；`createCategory` 透传 `form_frequency`。`business.spec.ts` 增 `listTasks` **`term` 学期筛选透传**，并把 `fetchMyTasks` 的响应形状修正为 `{ tasks, items }`（与后端 `MyTasksResult` 一致）。新增 `utils/taskStatus.spec.ts`（3 用例）：8 个任务项状态 + 5 个任务汇总状态的中文标签/色值映射、未知状态回退、`canSubmitItem` 仅允许 `pending/overdue/rejected`（与后端 `submit_item` 前置一致）。
- 新增（2026-09-29，Phase 19 表单前端）：`forms.spec.ts`（4 用例）——打开任务项实例端点、读取实例/表单详情、保存草稿 body `{content}`、矩阵 options 解析与 `<行>__<列>` 单元格键。
- 新增（2026-09-29，Phase 16.6 提醒/催办）：`notifications.spec.ts`（4 用例）——列表已读过滤与分页透传、`/notifications/unread-count` 与 `/notifications/{id}/read`、全部已读返回受影响条数、催办 body 字段名 `item_ids` 且 note 去空白/空串转 `null`。
- 新增（2026-09-29，Phase 16.7 工作台）：后端 `tests/test_workbench.py`（2 用例）——Dashboard 路由数量与顺序（workbench 注册为第 4 条）；`workbench` 聚合装配验证（指标透传、`due_soon` 带学年与角色范围、我的待办按 **SELF+本人** 裁剪、提交/退回按角色范围且上限 8、上传复用可见性、通知读本人且条数=5）。前端 `business.spec.ts` 增 `fetchWorkbench` 命中 `/dashboard/workbench` 契约。
- 新增（2026-09-29，Phase 21 审核通过自动生成 PDF）：后端 `test_tasks.py` 增 3 条——`approve` 自动调用 PDF 引擎并记 `pdf_no` 入 `REVIEW` 审计、无表单实例跳过（`pdf_generated=None`）、生成失败**不阻断审核**（`pdf_generated=False` + `pdf_error`，审核仍 `completed`）；`test_form_engine.py` 路由守卫更新为 8 条路由（生成 POST 与成果列表 GET 同路径各占一条，且在 catch-all `/archive-forms/{form_id}` 之前）。前端 `forms.spec.ts` 增 1 条——成果列表 GET、生成 POST、下载走 `responseType: 'blob'` 并经 `saveBlob` 落盘（`file_name` 保留档案化命名）。
- 已有：`auth.spec.ts`（登录/会话/权限判定 5 用例）。

### 15.4 Playwright E2E（分期交付）

- 本阶段交付**脚手架**：`frontend/e2e/`（playwright.config.ts + 主链路冒烟 spec + **越权反向 spec**——教师直接访问管理员 URL 被路由守卫与后端 403 双重拒绝）；`package.json` 增 `test:e2e`。
- **本地不安装浏览器、不执行**：E2E 需完整栈（PostgreSQL/Redis/LibreOffice/前端），随 Phase 15 部署环境实跑（Q23）。

### 15.5 CI 质量门禁收口（已落地于 `.github/workflows/ci.yml`）

- backend job：PostgreSQL/Redis services、迁移 `upgrade head` + `downgrade base` + 再 `upgrade` 验证、pytest + coverage（`--cov-fail-under=80` 阻断）、ruff、mypy；coverage.xml 保留为 artifact。
- frontend job：lint、typecheck、vitest、build。
- e2e job：`workflow_dispatch` 手动触发（部署环境执行，凭据走 vars/secrets）；`office` 标签转换测试留在 Phase 15 专用 Runner。

### 15.6 性能与 E2E 的边界（Q23）

- §11 性能基准（100 万档案、100 并发上传）与 E2E 实跑**随 Phase 15** 在部署环境执行；本阶段不引入 Locust/k6 依赖。
- 本机无 PostgreSQL/Docker/浏览器栈，集成与 E2E 用例以 skipif/CI services 方式存在，本地门禁 = 纯函数 + 契约 + monkeypatch 测试全绿。
