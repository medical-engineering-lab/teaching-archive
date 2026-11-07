# TAMS 系统架构设计

> 文档状态：Phase 0 评审基线  
> 架构风格：模块化单体 + 异步任务 Worker + 可替换文件存储

## 1. 架构目标

系统优先保证业务一致性、权限安全和部署可维护性，而不是过早拆分微服务。首版采用一个 FastAPI 应用承载组织、用户、栏目、任务、档案、统计和日志领域，将耗时的 Office 转 PDF、批量导出、大文件打包等操作交给独立 Worker。领域边界保持清晰，后续可按负载拆出文档服务或统计服务。

## 2. 总体架构

```mermaid
flowchart LR
    U[浏览器] --> N[Nginx]
    N --> F[Vue 3 静态资源]
    N --> B[FastAPI API]
    B --> P[(PostgreSQL)]
    B --> R[(Redis)]
    B --> S[文件存储抽象]
    R --> W[Celery Worker]
    W --> P
    W --> S
    W --> L[LibreOffice Headless]
    S --> V[本地卷 / MinIO]
    B --> A[审计日志]
    W --> A
```

### 2.1 运行组件

| 组件 | 职责 | 扩展策略 |
|---|---|---|
| frontend | Vue 3 单页应用，权限菜单与业务交互 | 静态多副本 |
| nginx | TLS、静态资源、反向代理、上传大小限制、安全头 | 无状态多副本 |
| backend | FastAPI API、认证、权限、领域服务、同步事务 | 无状态多副本 |
| document-worker | Celery Worker，执行文档转换、批量导出、清理任务 | 按队列水平扩展 |
| postgres | 业务数据、事务和审计索引 | 主备/托管数据库 |
| redis | Celery Broker/Result、限速计数、短期缓存 | Sentinel/托管 Redis |
| file storage | 原文件与 PDF 存储 | 本地卷开发；MinIO/S3 生产 |
| libreoffice | Office 转 PDF 运行时 | 与 Worker 同镜像或独立转换服务 |

## 3. 后端分层

```text
app/
├── main.py
├── core/          # 配置、安全、数据库、日志、异常、依赖
├── models/        # SQLAlchemy ORM 模型
├── schemas/       # Pydantic 请求/响应模型
├── api/           # 路由、参数解析、响应封装
├── services/      # 领域规则、事务边界、数据范围
├── repositories/  # SQL 查询与持久化
├── tasks/         # Celery 任务与队列定义
└── utils/         # 通用工具，不承载业务状态
```

依赖方向固定为：

`API -> Service -> Repository -> Model`，以及 `API/Service -> Schema -> Core`。

禁止 API 直接执行 SQL；禁止 Repository 负责权限决策；禁止 Model 中出现跨领域业务流程；禁止 Worker 绕过 Service 直接改统计值。

## 4. 领域模块

| 模块 | 核心职责 | 主要数据 |
|---|---|---|
| Auth | 登录、刷新、退出、密码、令牌撤销 | user、role、refresh token、登录日志 |
| Organization | 学院/教研室树、负责人、启停和排序 | department、user |
| Identity | 用户、角色、权限和数据范围 | user、role、permission、关联表 |
| Category | 栏目树、年度要求、栏目责任 | archive_category、annual requirement、responsible |
| Annual Task | 任务生成、任务项、完成率重算 | annual task、task item、archive |
| Archive | 档案主数据、搜索、版本、授权、软删除 | archive、version、view grant |
| File | 存储抽象、上传校验、下载、生命周期 | archive_file |
| Conversion | 转换队列、状态、重试 | Redis、archive_file、version |
| Statistics | 年度/学院/教研室/栏目统计与缓存 | archive、task 聚合查询 |
| Audit | 登录、业务操作、导出和权限变更审计 | login log、operation log |
| System | 系统配置、学年基准、健康检查、运行参数 | system_config、academic_year |
| Academic Year | 学年定义、当前学年切换、年度基准校验 | academic_year |

学年是所有"年度"维度的唯一基准：`archive_category_annual_requirement`、`archive_annual_task`、`archive` 的 `year` 均为学年起始年，由 Service 校验学年存在且启用。年度任务的负责人分配与改派属于 Annual Task 领域，写入 `assigned_by`、`assigned_at` 并触发同一重算服务。

## 5. 核心数据流

### 5.1 登录与会话

1. 客户端提交用户名和密码。
2. Auth Service 查询启用用户并校验 Argon2id 哈希。
3. 成功后签发短期 Access Token 和可轮换 Refresh Token；Refresh Token 仅保存哈希。
4. 返回用户摘要、角色和权限码；前端生成动态菜单。
5. 后续 API 通过 Bearer Access Token 认证，服务端再次检查权限与数据范围。
6. 刷新时旧 Refresh Token 撤销并签发新令牌，防止重放。
7. 退出时撤销当前 Refresh Token，并记录登录/退出日志。

### 5.2 档案上传与转换

1. API 接收 multipart 请求并使用流式临时文件保存。
2. File Service 执行大小、扩展名、MIME、文件头和路径安全检查。
3. 计算 MD5/SHA-256，使用 UUID 生成最终存储名。
4. 在数据库事务内创建 `archive_file`、`archive`（如为新增）和 `archive_version`。
5. 数据库提交后投递 `convert_document` Celery 任务，状态为 `pending`。
6. Worker 将任务置为 `processing`，调用 LibreOffice 或图片转换器。
7. 成功后保存 PDF 文件并创建 PDF `archive_file`，更新版本 `pdf_file_id` 和状态 `success`。
8. 失败时更新 `failed` 与错误摘要，不删除原文件；允许有权限的管理员重试。

### 5.3 统计重算

- 上传、版本提交、档案软删除/恢复、任务项变更以及有效期变化会触发任务重算事件。
- 任务重算使用数据库行锁或原子更新，避免并发上传导致计数器丢失。
- `required_count`、`submitted_count`、`pending_count`、`completion_rate` 以服务端计算为准。
- 统计页优先查预聚合任务表，复杂图表从归档主表和时间索引聚合；可增加 Redis 短缓存。

## 6. 权限与数据范围执行链

```text
身份认证 -> 账号状态 -> RBAC 权限 -> 资源存在性 -> 数据范围 -> 业务状态/所有权 -> 执行
```

- RBAC 回答“能不能执行某类动作”。
- 数据范围回答“能对哪些组织或档案执行动作”。
- 资源级规则回答“对这一个档案/版本/任务项具体能否操作”。
- 后端 Repository 的查询默认带数据范围条件，禁止先查全量再由 API 过滤。
- 前端菜单、按钮和路由守卫使用同一权限码，但不作为安全边界。

详细规则见 `docs/rbac.md`。

## 7. 事务与一致性

必须事务化的用例：

| 用例 | 事务内容 | 文件处理 |
|---|---|---|
| 新增档案 | archive + version + file 记录 | 先落临时文件，提交后移动或提交后补偿 |
| 上传新版本 | 锁定 archive、version_no、file、current_version_id | 失败删除新文件 |
| 软删除档案 | archive.deleted_at + 日志 + 任务重算 | 默认不删物理文件 |
| 恢复档案 | 清理 deleted_at + 日志 + 任务重算 | 校验文件仍存在 |
| 新增/更新任务项 | item + task 汇总 | 无文件 |
| 删除栏目/用户 | 引用检查 + 软删除 + 日志 | 无文件 |
| 永久删除档案 | 引用检查、标记清理任务、删除记录 | PDF -> 原文件 -> 文件记录 |

外部系统不能参与数据库事务。文件写入与 PDF 转换采用补偿和状态机处理，不伪造分布式事务。

## 8. 可靠性与可观测性

- 结构化 JSON 日志包含 `request_id`、`user_id`、`route`、`latency_ms`、`result_code`。
- Celery 使用持久化队列、确认后再删除消息、有限次指数退避重试。
- 转换任务以 `file_id + target_format + source_hash` 实现幂等，重复消息不重复生成版本。
- 健康检查分为 `/system/health/live` 与就绪检查；数据库和 Redis 不可用时返回明确状态。
- 关键指标：请求延迟、5xx 比例、上传字节数、转换成功率、队列延迟、失败任务数、数据库连接池。
- 错误码稳定；日志详情不包含密码、Token、文件绝对路径或其他敏感信息。

## 9. 性能设计

- PostgreSQL 为主数据源；列表分页使用稳定排序和组合索引。
- 档案搜索先按年、组织和栏目等强选择条件收窄，模糊名称为辅助条件。
- 统计查询避免 N+1；复杂图表通过单次分组查询或受控预聚合实现。
- 文件上传和下载都走流式 I/O；Nginx 与 FastAPI 分别限制请求体大小。
- 大批量 ZIP、Excel 导出和永久清理进入 Worker，并提供任务状态查询。
- 热门但可容忍短暂延迟的统计可缓存 30-300 秒，写操作主动失效相关年度缓存。

## 10. 安全架构

- 密码：Argon2id，参数通过配置管理并在算法升级时重哈希。
- 令牌：Access Token 短期有效；Refresh Token 轮换、哈希存储、设备/IP 审计、可撤销。
- 浏览器：Refresh Token 使用 `HttpOnly + Secure + SameSite=Lax` Cookie；写请求校验 Origin 和 CSRF Token。
- API：CORS 白名单、请求体大小限制、限速、Pydantic 严格验证和统一错误处理。
- 文件：白名单扩展名、MIME 与文件头双重验证、UUID 物理名、受控根目录、禁止路径穿越。
- 预览：后端签发分钟级、单文件、只读票据；票据不可用于其他 API。
- 输出：用户文本转义，下载响应设置 `Content-Disposition` 和不可执行 MIME。
- 审计：高风险操作记录旧值与新值摘要，但不得记录密码和令牌。

## 11. 部署拓扑

### 开发环境

- Docker Compose 启动 PostgreSQL、Redis、backend、worker、frontend、nginx。
- 本地卷保存原文件、PDF 和临时文件。
- 可选 MinIO 容器验证 S3 兼容路径。

### 生产环境

- Nginx/TLS 入口；frontend 与 backend 多副本。
- PostgreSQL 托管或主备；Redis 托管或高可用。
- Worker 和 LibreOffice 独立伸缩，使用受限系统用户和非特权容器。
- 文件存储使用 MinIO/S3，开启服务端加密、版本和生命周期策略。
- 备份覆盖数据库、对象存储元数据和配置，执行定期恢复演练。

## 12. 关键架构决策

| 决策 | 选择 | 理由 |
|---|---|---|
| 服务形态 | 模块化单体 | 首版团队和业务规模下减少分布式复杂度，同时保留拆服务边界 |
| ORM | SQLAlchemy 2.x | 事务成熟、类型支持好、适合 Repository |
| 迁移 | Alembic | 可审计、可回滚、与 ORM 模型同步 |
| 任务队列 | Celery + Redis | 重试、队列、定时任务生态成熟 |
| PDF 转换 | LibreOffice headless | 覆盖 doc/docx/xls/xlsx/ppt/pptx |
| 文件存储 | 抽象接口 + 本地/MinIO | 开发和部署解耦，生产可水平扩展 |
| 权限模型 | RBAC + 数据范围 + 资源规则 | 满足组织层级和档案级授权 |
| 年度任务 | 汇总表 + 任务项 | 保留可追溯的应提交/已提交/缺失明细 |
| 删除策略 | 默认软删除 | 档案和审计场景要求可恢复 |
| 前端 | Vue 3 + Element Plus + Pinia | 与需求技术栈一致，适合后台管理界面 |

## 13. 待 Phase 1 验证的环境风险

- Windows 开发环境与 Linux 容器中的 LibreOffice 字体、中文文件名和并发能力可能存在差异。
- PostgreSQL 部分索引、JSONB 和数组类型的具体版本能力需在依赖锁定后验证。
- 大文件与多 Worker 并发下的存储后端一致性需以 MinIO 和本地驱动分别测试。
- 若使用统一 `department` 表，必须通过服务层和数据库约束共同保证学院/教研室类型正确。
