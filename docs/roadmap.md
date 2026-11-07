# TAMS 分阶段实施路线图

> 文档状态：Phase 0 基线补充  
> 适用范围：Phase 1 - Phase 15  
> 前置：本文件依赖 `requirements.md`、`architecture.md`、`database.md`、`api.md`、`rbac.md`、`frontend.md`、`file-storage.md`、`pdf.md`、`statistics.md`、`testing.md`、`deployment.md`

## 1. 阶段总览

| Phase | 名称 | 主要交付物 | 退出条件（验收要点） |
|---:|---|---|---|
| 0 | 需求与架构 | 13 份设计文档、20 表、114 端点、43 权限、23 页面基线 | 已确认，进入 Phase 1 |
| 1 | 项目初始化 | 目录骨架、`docker-compose.yml`、`.env.example`、FastAPI 启动、Vue 启动、PostgreSQL/Redis 连通、健康检查 | 5 个基础服务可启动；`/system/health` 返回 db/redis/storage 状态；前端可访问空白布局 |
| 2 | 数据库 | 20 张表 ORM（含 `academic_year`）、Alembic 初始迁移、约束/索引/部分唯一索引、幂等初始化脚本（43 权限、4 角色、25 项默认配置、学年、初始管理员） | 空库迁移与升级迁移均通过；约束测试通过；初始化脚本重复执行无副作用 |
| 3 | 认证与权限 | 登录/刷新/退出/me/改密、Argon2id、JWT、Refresh Token 轮换与撤销、RBAC 依赖、数据范围上下文 | 权限矩阵 13 个场景通过；令牌篡改、重放、停用用户访问被拒绝 |
| 4 | 组织管理 | 学院/教研室 15 个端点、组织树、负责人、启停、排序、引用检查 | 跨学院/跨教研室读写被拒绝；有引用时删除被阻止 |
| 5 | 人员与角色 | 用户 CRUD、启停、角色权限管理、Excel 导入（行级错误）与导出、管理员重置密码 | 导入错误行可定位；角色分配越权被拒绝；导出受数据范围限制 |
| 6 | 档案栏目 | 栏目树 CRUD、移动（循环检测）、排序、年度要求、主/协同负责人 | 移动成环被拒绝；年度要求按 DEPARTMENT > COLLEGE > GLOBAL 解析；主负责人唯一 |
| 7 | 年度任务 | 学年基准、任务生成算法、任务项负责人分配与批量改派、重算领域服务、完成率/待提交/逾期 | 与统计口径一致；一个任务项挂多份档案不使完成率超过 100%；并发上传下汇总正确；重复生成幂等 |
| 8 | 档案管理 | 档案 CRUD、普通/高级搜索、软删除、恢复、永久删除、档案级授权 | 越权 IDOR 全部拒绝；批量接口逐条鉴权；软删除不删对象 |
| 9 | 文件服务 | 存储抽象（local/minio）、流式上传、五重校验、MD5/SHA-256、UUID 对象键、版本链 | 文件路径穿越、MIME 欺骗、伪装扩展名被拒绝；v2 不覆盖 v1；数据库失败无孤儿对象 |
| 10 | PDF 转换 | Celery + Redis 队列、LibreOffice headless、图片转 PDF、状态机、重试与回收 | 6 类 Office + 4 类图片样本转换成功；上传接口秒级返回 `pending`；失败保留原文件 |
| 11 | 预览与打印 | 短期票据、Range 流式内容、PDF.js 工具栏、图片预览、打印审计 | 票据过期/跨文件被拒绝；未完成转换无法读 Office 原文；打印走 PDF |
| 12 | 统计与 Dashboard | 9 个统计端点 + 3 个 Dashboard 端点、7 类 ECharts 图表、年度联动 | 完成率边界正确；权限范围裁剪正确；p95 < 2s |
| 13 | 日志与审计 | 操作日志中间件、登录日志、日志查询/详情/导出、高危动作审计 | 下载/预览/打印/权限变更全部留痕；日志不泄露密码、Token、绝对路径 |
| 14 | 测试与加固 | pytest 分层用例、权限/文件/统计/任务专项、前端 Vitest、Playwright E2E、CI 门禁 | 覆盖率达标；CI 全绿；越权反向 E2E 通过 |
| 15 | 部署与运维 | Docker Compose 全服务、Nginx、初始化/备份/清理脚本、完整 README | 全新主机一键启动；备份可在隔离环境恢复并通过只读验收 |
| 16 | 业务增强（方案 C 完整版 + 审核闭环） | 栏目填报周期 `form_frequency`、任务学期 `term`、学年学期截止配置、按周期拆分任务、`on_change`/`first` 人工触发入口、**任务项提交/审核闭环（提交→受理→通过/退回）**、`task:review` 权限、`term` 过滤与展示名 | 幂等键含 `term`；`semester` 一学年 2 条独立任务；`on_change`/`first` 不自动生成但可人工触发（接口拒绝其他周期）；学期截止读学年配置（不硬编码）；**提交 ≠ 完成，完成率 = 审核通过 / 应完成**；退回必填原因；SELF 不得自审 |

## 2. 阶段依赖

```text
Phase 1 -> Phase 2 -> Phase 3 -> Phase 4 -> Phase 5
                              \-> Phase 6 -> Phase 7 -> Phase 8
Phase 2 ------------------------------> Phase 9 -> Phase 10 -> Phase 11
Phase 7 + Phase 8 ------------------------------> Phase 12
Phase 3 + Phase 8 + Phase 11 -------------------> Phase 13
全部功能阶段 ------------------------------------> Phase 14 -> Phase 15
```

说明：

- Phase 3 是安全基线，必须在任何业务模块之前完成；Phase 4-8 的写接口统一复用其权限与数据范围依赖。
- Phase 9 是 Phase 10/11 的前置，文件校验与存储抽象未定型前不实现转换与预览。
- Phase 12 依赖 Phase 7 的任务汇总口径，避免统计与任务两套算法漂移。
- Phase 13 的审计中间件从 Phase 3 起逐步接入，Phase 13 统一收口与补漏。

## 3. 每个 Phase 的固定执行规则

1. 阅读当前代码与 docs，判断项目状态，不重复创建已有代码。
2. 先更新对应设计文档，再改代码；新增表/权限/端点/路由必须先改设计。
3. 实现遵循分层：`API -> Service -> Repository -> Model`，SQL 不出现在 API 层。
4. 每个写接口必须同时具备权限校验、数据范围校验、事务边界和审计。
5. 编写并运行测试，失败必须修复后再进入下一 Phase。
6. 更新 docs 与本路线图状态，输出本阶段完成报告（含命令、结果、遗留风险、下一阶段入口）。

## 4. Phase 1 详细计划（下一步）

| 步骤 | 内容 | 产出 |
|---:|---|---|
| 1 | 建立 `backend/`、`frontend/`、`deployment/`、`scripts/`、`storage/` 目录骨架 | 目录结构符合需求第四十一条 |
| 2 | Python 依赖锁定（FastAPI、SQLAlchemy 2.x、Alembic、asyncpg、Pydantic v2、Celery、Redis、argon2-cffi、python-magic、Pillow、openpyxl、pytest） | `backend/requirements.txt`、`backend/pyproject.toml` |
| 3 | FastAPI 应用骨架：`main.py`、`core/config.py`、`core/logging.py`、`core/exceptions.py`、`core/database.py`、`core/redis.py` | `/system/health` 可返回依赖状态 |
| 4 | Alembic 初始化与配置接入 `DATABASE_URL` | `migrations/` 可生成版本 |
| 5 | 统一响应包、错误码枚举、异常处理中间件 | 成功/失败/分页结构符合需求第三十九条、第四十条 |
| 6 | Vue 3 + Vite + TypeScript 骨架：布局、路由、Axios 实例、Pinia、Element Plus | 前端可启动并渲染主布局 |
| 7 | `docker-compose.yml`（postgres、redis、backend、frontend、nginx）+ `.env.example` | 一键启动，无硬编码密钥 |
| 8 | CI 骨架与静态检查（ruff、mypy、eslint、vitest） | 后续 Phase 可自动回归 |

## 5. 当前开放问题

| 编号 | 问题 | 结论或现状假设 | 状态 |
|---:|---|---|---|
| Q1 | 年度口径 | **按学年**：`year` 存学年起始年，展示 `start_year-(start_year+1)`，起止默认当年 09-01 至次年 08-31 | 已确认 |
| Q2 | 任务项与档案关系 | **一位老师可负责多个任务项，一个任务项可关联多份档案**；完成率按任务项计数 | 已确认 |
| Q3 | 档案编号 | **手工输入**，系统不自动生成；未删除范围内唯一，可选正则校验，可配置按学院唯一 | 已确认 |
| Q4 | `required_count_mode` 为 `PER_RESPONSIBLE` / `MANUAL` 时任务项拆分规则 | 按负责人数量拆项；`MANUAL` 允许管理员手工增删任务项 | 已确认 |
| Q5 | 学年起止是否需要严格按校历维护 | 默认 09-01 至次年 08-31，管理员可调整，系统不自动推断 | 已确认 |
| Q6 | Refresh Token 是否使用 Cookie | 设计采用 HttpOnly Cookie；若部署跨域需改为 Body 返回 + 前端安全存储 | 待确认 |
| Q7 | Windows 开发环境下 LibreOffice 转换能力 | 容器内验证，Windows 仅做接口与集成测试 | 待确认（技术） |
| Q8 | 首版是否启用 MinIO | 默认本地卷，MinIO 以 compose profile 可选启用 | 待确认 |
| Q9 | 演示栏目树与示例数据是否入库 | 仅演示脚本加载，不进生产初始化 | 待确认 |
| Q10 | 人员 Excel 导入语义 | 单端点 `POST /users/import`，用 `dry_run` 区分“校验预览（默认）”与“确认导入”；导入用户统一使用管理员提供的 `default_password`，并置 `must_change_password=true` | 待确认 |
| Q11 | `must_change_password` 字段 | 设计文档要求“首次登录/重置后强制修改密码”，但原 `sys_user` 遗漏该列；Phase 5 补齐 `boolean` 列（默认 false）承载该行为 | 待确认 |
| Q12 | 年度任务粒度 | **已确认**：任务按组织拆分（`学年 + 栏目 + 学院 + 教研室`，不含负责人）；负责人只挂在**任务项**上，由管理员分配或改派；教师按任务项负责人查看自己的任务 | 已确认 |
| Q13 | 生成/改派细节 | `FIXED/MANUAL` 按 `required_count` 生成任务项并默认指派给教研室负责人（缺失回退学院负责人）；`PER_RESPONSIBLE` 按教研室在岗人数逐人各生成一项并分别指派；改派只改任务项负责人并在同一任务内重算；`required_count == 0` 视为完成（完成率 100%） | 待确认 |
| Q14 | 永久删除的清理时机 | Phase 8 在请求内按「版本引用 → PDF → 原文件 → 数据库记录」顺序同步删除本地对象并返回清理标识；Phase 10 接入 Celery 后改为入队异步执行（API 只确认校验并入队） | 待确认 |
| Q15 | `void` / `archived` 标记权限 | `archive:update` 且数据范围在 `COLLEGE` 及以上才可把档案标记为 `void`（排除统计）或 `archived`；非超管不得再编辑已 `void` 档案；教师仅可修改自己上传/负责或 `EDIT` 授权档案的元数据 | 待确认 |
| Q16 | Phase 8 上传路径与 Phase 9 的边界 | **已确认**：Phase 8 提供**最小可用上传**（流式落盘、大小上限、扩展名白名单、魔数校验、MD5/SHA-256、UUID 对象键、事务失败补偿）以支撑「档案 CRUD」；Phase 9 再补全存储抽象接口化（local/minio 驱动）、隔离区、去重提示、新版本链与孤儿对象清理队列。**不得因 Phase 8 已有上传而提前把 Phase 9 存储架构塞回**。跨阶段守卫清单见 `testing.md` 第 14 节 | 已确认 |
| Q17 | 跨阶段守卫清单（六项） | 上传并发/失败补偿（Phase 9 随存储驱动化一起测）、永久删除幂等性（Phase 9/10）、任务重算边界（防 Phase 9 绕过）、授权过期与撤销（Phase 8 已落地，继续保留）、IDOR 与可见性子句守卫（继续保留）、Phase 8→9 边界（写死） | 已确认 |
| Q18 | Phase 9 实现取舍 | 去重**仅提示不阻断**（`duplicate_hint`，仍存独立对象、不做引用计数）；**ClamAV 未接入**（`upload.scan_enabled` 预留，失败文件进 quarantine 的路径已实现）；MIME 校验为**尽力而为**（libmagic 可用时二次校验，不可用则降级不阻断）；孤儿清理为**脚本 + dry-run 优先**（`scripts/cleanup_orphans.py`），Phase 10 接 Celery 排程；MinIO 驱动**延迟导入** SDK，未安装不影响本地部署 | 待确认 |
| Q19 | Phase 10 实现取舍 | Worker 租约与尝试次数写入 `archive_file.metadata_json.conversion`（**不新增列**，避免为并发控制改表）；`txt` 转 PDF 用 Pillow 渲染，字体探测失败时中文可能不可读（Phase 11 的 `.txt` 预览走文本渲染，不依赖 PDF）；**本机无 LibreOffice 与 Redis**，Office 转换与队列真跑在容器/CI（`office` 标签），本地用注入 runner + 纯函数 + 集成测试（需 PostgreSQL）覆盖状态机与幂等 | 待确认 |
| Q20 | Phase 11 实现取舍 | `batch-download` 首版为**同步小批量 ZIP**（默认上限 50 份档案，超限 409，异步化随 Phase 14/15）；票据撤销依赖**短 TTL 自然失效**（nonce 黑名单预留不实现）；票据 HMAC 复用 `JWT_SECRET`；**PDF.js 前端查看器随前端阶段交付**，本阶段交付后端票据/Range/打印审计与前端 API 契约 | 待确认 |
| Q21 | Phase 12 实现取舍 | 统计**直接读取重算领域写入的持久化汇总**（任务项 `status`、任务 `required/submitted`），不重复实现有效档案 EXISTS 判定——口径单一来源为 `recalculate_task`（满足 `statistics.md` §8「同一套判定」）；档案数量聚合排除 `void` 并叠加档案可见性子句；任务维度统计按任务组织范围 + 教师按任务项负责人裁剪；**首版不做 Redis 缓存**（依赖既有组合索引，`p95<2s` 在 Phase 14 压测验证）；`recent-activity` 提前消费 Phase 3 起已写入的 `operation_log` 表（`log:view` 看全部、否则仅本人）；Dashboard 指标卡对教师隐藏组织/人员总数 | 待确认 |
| Q22 | Phase 13 实现取舍 | 日志查询**不做行级数据范围过滤**，可见性由权限码控制（`log:view` = 超管/学院/教研室管理员；`log:export` = 仅超管）；**查询范围由后端按权限码决定，不向前端暴露 user_id 过滤入口**；`detail` 在**写入期**已脱敏，查询面叠加**读侧兜底过滤**——`sanitize_detail` 为**大小写不敏感的递归键名匹配**（password/passwd/token/secret/authorization/credential/cookie 片段，嵌套 dict/list 逐层剥离），**查询与 xlsx 导出共用同一函数**；导出为**同步 xlsx**（操作日志 + 登录日志双 sheet），**行数上限 5000 超限 400 + 生成超时（30s）与产物大小（20MB）双保护**；日志表 `created_at`/`operation_type`/`target_*`/`request_id` 字段稳定，Phase 14 按时间归档无需改模型；保留策略/归档任务随 Phase 14 处理，本阶段不实现删除 | 已确认 |
| Q23 | Phase 14 测试与加固边界 | 覆盖率：引入 `pytest-cov`，`fail_under` 按**实测基线**设定（本机无 PostgreSQL 会拉低集成覆盖，CI services 环境验证更高值）；**Playwright E2E 本阶段只交付脚手架与用例**（主链路冒烟 + 越权反向），本地不装浏览器，随 Phase 15 部署环境实跑；§11 性能基准（Locust/k6）**不提前引入**，随 Phase 15 压测；本机门禁 = 纯函数 + 契约 + monkeypatch 测试全绿，集成/E2E 以 skipif + CI services 存在 | 待确认 |
| Q24 | Phase 15 部署与运维取舍 | **Worker 与 backend 共用镜像**（`Dockerfile` 增加 `worker` 目标变体：+ LibreOffice + fonts-noto-cjk 中文字体），避免维护两套依赖；前端为**多阶段静态镜像**（node build → nginx:alpine 托管 dist），开发版 compose（dev server + 源码挂载）保留，生产用 `docker-compose.prod.yml`；备份 = **pg_dump 自定义格式 + storage 目录 tar**（`scripts/backup.sh`，保留最近 N 份），恢复 = `scripts/restore.sh`，验收要求在隔离环境恢复后以只读方式核对档案数与抽样文件哈希；日志归档 = `backend/scripts/archive_logs.py`（按 `created_at` 导出 JSONL 到 `storage/archive/logs/`，超过 `retention_days` 删除原行，**默认 dry-run，`--execute` 才删**，消费 Q22 归档字段集）；`system/configs` 3 端点在本阶段收尾（敏感键黑名单：密钥/连接串不走配置表） | 待确认 |

## 6. 阶段执行状态

| Phase | 状态 | 完成时间 | 验证结果 |
|---|---|---|---|
| 0 | 已完成 | 2026-09-27 | 13 份设计文档基线；三项业务口径已确认（学年、任务项一对多、编号手工输入） |
| 1 | 已完成 | 2026-09-27 | 后端 pytest 10 项通过、ruff 与 mypy 通过、uvicorn 启动并响应健康检查；前端类型检查与构建通过；compose 与 CI 就绪 |
| 2 | 已完成 | 2026-09-27 | 20 张表 ORM、初始 Alembic 迁移、约束/索引/部分唯一索引、幂等初始化脚本（43 权限、4 角色、25 配置、学年、初始管理员）；pytest 27 项、ruff、mypy 全通过 |
| 3 | 已完成 | 2026-09-27 | 登录/刷新/退出/me/改密 5 端点；Argon2id + JWT + Refresh 轮换与撤销；RBAC 依赖与数据范围上下文；权限矩阵 13 场景通过；Origin/CORS 开发源放行；前端鉴权契约对齐；后端 pytest 61 通过 1 跳过、ruff/mypy 通过；前端 build/lint/test 通过 |
| 4 | 已完成 | 2026-09-27 | 学院/教研室/组织树 15 端点；数据范围（ALL/COLLEGE/DEPARTMENT/SELF）裁剪；编码唯一校验；负责人须在操作者范围内且启用；删除引用检查（子节点/用户/档案/任务/年度要求→409）；启停与排序；写请求 Origin+CSRF；后端 pytest 79 通过 2 跳过、ruff/mypy 通过 |
| 5 | 已完成 | 2026-09-27 | 人员与角色 19 端点（users 11、roles 8）；数据范围（ALL/COLLEGE/DEPARTMENT/SELF）；组织归属校验（department.parent_id=college_id）；角色分配越权拦截（不可授超管、教研室仅 TEACHER）；重置密码置 `must_change_password` 并撤销全部会话；Excel 导入行级错误 + 模板 + 按筛选导出；新增 `sys_user.must_change_password` 列与迁移 0002；后端 pytest 101 通过 2 跳过、ruff/mypy 通过 |
| 6 | 已完成 | 2026-09-27 | 栏目树 CRUD、移动（循环检测 + 递归更新后代 `level`）、同层排序、启停、删除空栏目（子节点/档案/任务/年度要求/负责人引用→409）、负责人替换（主负责人唯一、范围校验）、年度要求 upsert 与解析优先级 `DEPARTMENT > COLLEGE > GLOBAL`；13 端点；后端 pytest 114 通过 2 跳过、ruff/mypy 通过 |
| 7 | 已完成 | 2026-09-27 | 学年 5 端点（列表/创建/编辑/设当前/删除，含引用检查）+ 年度任务 12 端点；任务生成（解析年度要求优先级、幂等）；**重算领域**（完成率按任务项计数恒 ≤100%、待提交、逾期、任务/任务项状态派生）；任务项增删改与豁免、force 删除；批量改派（改任务项负责人并重算）；我的任务与缺失明细；导出；**任务组织级**（迁移 `0003_task_org_level` 移除任务负责人）；新增组织级唯一性测试（元数据断言 + PG 集成）；后端 pytest 131 通过 3 跳过、ruff/mypy 通过 |

| 8 | 已完成 | 2026-09-27 | 档案 13 端点（搜索/新建+首个版本/编号校验/详情/编辑/软删/恢复/永久删除/下载当前版本/导出/责任视图/授权 GET+PUT）；**可见性与所有权**（组织范围 + 本人上传/负责 + 有效授权 + 任务项负责人，纯函数与 SQL 同源）；**软删除不删对象**、永久删除按「版本引用→PDF→原文件→记录」顺序清理；状态标记（`void`/`archived`）需学院及以上范围；编号格式与唯一（GLOBAL/COLLEGE）即时校验；档案变更即时驱动 `recalculate_task`；最小可用上传路径（流式/大小/白名单/魔数/MD5+SHA-256/UUID 键，失败补偿删对象）；后端 pytest 161 通过 4 跳过、ruff/mypy 通过 |

| 9 | 已完成 | 2026-09-27 | 版本链 4 端点（列表/上传新版本/详情/下载指定版本）；**存储驱动抽象**（`StorageDriver` 协议 + 本地受控卷 + MinIO 延迟导入，`open_stream` 支持 offset/length）；**五重校验补齐 OLE/OOXML 二级结构检查**（伪造 `PK` 头被拒并移入 `quarantine`）；libmagic MIME 二次校验改为**配置开关默认关闭**（本机导入即崩溃，实测确认）；新版本行锁分配 `version_no`、旧对象永不覆盖、冲突 409 `VERSION_CONFLICT`；**去重提示**（同 SHA-256 提示不阻断）；**孤儿对象与临时残留清理**（服务 + `scripts/cleanup_orphans.py`，默认 dry-run）；后端 pytest 184 通过 6 跳过、ruff/mypy 通过 |

| 10 | 已完成 | 2026-09-27 | 文件转换 2 端点（状态查询/手动重试）；**Celery + Redis**（队列 default/office/image/cleanup、`acks_late`、软/硬超时、beat 排程：兜底投递/超时回收/孤儿清理）；**转换引擎**（LibreOffice headless 参数数组 + 独立 profile；Pillow 图片转 PDF 取首帧 + 像素上限；文本转 PDF；`validate_pdf` 文件头 + 解析器页数）；**状态机**（原子申领 `pending→processing`、租约/尝试次数存 `metadata_json.conversion`、指数退避 `next_retry_at`、`processing` 超时回收）；**幂等键** `file_id+format+sha256`；失败保留原文件；上传链路接入投递（broker 不可用不阻塞）；后端 pytest 199 通过 7 跳过、ruff/mypy 通过 |

| 11 | 已完成 | 2026-09-27 | 预览与打印 6 端点（archives/versions 的 preview-ticket 与 print、`GET /files/{id}/content`、batch-download）；**短期票据**（HMAC-SHA256 紧凑令牌：file/archive/version/user/action/exp/nonce，TTL 取 `security.preview_ticket_ttl`，跨文件/跨动作/篡改/过期拒绝）；**内容双路径**（票据无需登录 或 `archive:download` + 资源可见）；**Range 流式**（206/416、ETag、Accept-Ranges）；Office 未完成转换不签发票据（仅 pending）；打印审计统一走 PDF；批量 ZIP 同步小批量（上限 50 份，逐条鉴权）；每次内容请求重查档案未删除；后端 pytest 212 通过 8 跳过、ruff/mypy 通过 |

| 12 | 已完成 | 2026-09-27 | 统计 9 端点（overview/trends/colleges/departments/categories/file-types/completion/missing/export）+ Dashboard 3 端点（summary/todos/recent-activity）；**口径单一来源**（统计直接读重算领域持久化汇总，完成率复用 `completion_rate`，required=0 记 100%）；档案聚合排除 `void` 并叠加可见性子句；任务口径按任务组织范围 + 教师按任务项负责人裁剪；文件类型分布只计当前有效版本；缺失明细（教师只看本人）；Dashboard 待办四类文案；导出多 sheet；后端 pytest 220 通过 9 跳过、ruff/mypy 通过 |

| 13 | 已完成 | 2026-09-28 | 日志与审计 4 端点（operation-logs 列表/详情、login-logs、logs/export xlsx）；权限 `log:view`（超管/学院/教研室管理员）查询、`log:export`（仅超管）导出；日志查询不做行级数据范围（Q22）；`detail` 写入期脱敏 + **读侧兜底过滤**（`sanitize_detail` 纯函数，键名命中 password/token/secret/authorization/credential 片段即剥离，嵌套递归）；列表倒序、过滤条件全命中既有索引；导出双 sheet、单次上限 5000 行超限 400；时间区间倒置在仓储访问前拒绝；后端 pytest 230 通过 10 跳过、ruff/mypy 通过 |

| 14 | 已完成 | 2026-09-28 | 测试与加固：引入 **pytest-cov**（本地基线 **57.42%**，pyproject `fail_under=55`；CI services 环境 `--cov-fail-under=80`）；补齐 §14.1 守卫——**minio/local 双后端上传失败补偿**（守卫测试抓到并修复真实缺陷：`created` 标记晚于 put 置位导致补偿不触发，已改为前置位）+ PG-gated「上传+软删+恢复」一致性；前端 Vitest 5→**13** 用例（http 拦截器 401/CSRF/错误映射 + files API 契约）；**Playwright E2E 脚手架**（主链路冒烟 + 越权反向 spec，Q23：Phase 15 部署环境实跑）；**CI 收口**（PG/Redis services + 迁移 up/down 验证 + coverage 阻断 + e2e manual job）；后端 pytest 234 通过 10 跳过、前端 typecheck/lint/test/build 全绿 |

| 15 | 已完成 | 2026-09-28 | 部署与运维：**生产编排** `docker-compose.prod.yml`（postgres/redis/backend/worker/beat/frontend/nginx，无源码挂载；worker 与 backend 共用镜像 `--target worker` 追加 LibreOffice + fonts-noto-cjk，Q19 收口）；**前端生产镜像** `frontend/Dockerfile`（多阶段 node build → nginx 托管 dist）+ 容器内 SPA 回退配置；**入口 nginx.prod.conf**（静态 + /api 反代 + /storage 拒绝）；**备份/恢复脚本** `scripts/backup.sh`、`restore.sh`（pg_dump -Fc + storage tar，保留 N 份，隔离环境只读验收清单）；**日志归档** `backend/scripts/archive_logs.py`（按 created_at 导出 JSONL + 保留期清理，默认 dry-run，detail 复用 sanitize_detail，Q22 归档字段集落地）；**system/configs 3 端点收尾**（未知键 404 阻断敏感键入库、值类型校验、批量事务更新、CONFIG_CHANGE 审计）；后端 pytest **242 通过 10 跳过**、覆盖率 57.63%、ruff/mypy 全绿 |

### Phase 15 交付清单

- 编排：`docker-compose.prod.yml`（7 服务，`POSTGRES_PASSWORD`/`JWT_SECRET` 强制显式提供）；开发版 compose 保留；YAML 与 nginx 括号配对已静态校验（本机无 Docker，容器内 LibreOffice/队列真跑与一键启动验收在部署环境执行）。
- 镜像：`backend/Dockerfile` 改多目标（api/worker，worker + libreoffice + fonts-noto-cjk）；`frontend/Dockerfile` 多阶段（node:22-alpine build → nginx:1.27-alpine）+ `frontend/deployment/nginx-frontend.conf`（SPA try_files + assets 长缓存）；`deployment/nginx/nginx.prod.conf`。
- 脚本：`scripts/backup.sh`（`pg_dump -Fc` → `backups/db/`，storage tar.gz → `backups/storage/`，`BACKUP_KEEP` 轮转）；`scripts/restore.sh`（`pg_restore --clean --if-exists` + storage 恢复，附只读验收清单）；`backend/scripts/archive_logs.py`（`cutoff_for`/`archive_file_name` 纯函数 + JSONL 导出 + `--execute` 删除，默认 dry-run）。
- 端点收尾（`endpoints/system_configs.py`，3）：`GET /system/configs`、`PUT /system/configs/{config_key}`、`PUT /system/configs`（批量事务）；`system:config` 权限 + CSRF；未知键 404（密钥/连接串禁止入配置表）；值类型按种子声明校验（int/bool/string/array/json）；每次变更审计 `CONFIG_CHANGE` 记录新旧值。基线 114 端点全部实现。
- 文档：`deployment.md` §12/§12A 更新（运维命令实际着落 + 生产编排说明）；根 `README.md` 重写（生产部署一键启动、备份恢复、日志归档、服务清单）。

### Phase 14 交付清单

- 覆盖率（`pyproject.toml` + `requirements-dev.txt`）：`pytest-cov` 接入；`[tool.coverage.run] source=app, omit workers`；本地 `fail_under=55`（实测基线 57.42%），CI `--cov-fail-under=80`（testing.md §15.1）。
- 守卫测试（`tests/test_file_storage.py`）：`_RaisingPutDriver`/`_PutThenRaiseDriver` 双包装驱动，local 与 minio（fake client）各跑「put 失败」「put 成功后失败」两场景，断言无孤儿对象 + temp 清空；修复 `file_service.store_upload` 补偿标记时序缺陷；版本链集成测试并入「v5 → 软删（对象保留）→ 恢复（对象仍在）」断言。
- 前端单测（Vitest）：`http.spec.ts`（Authorization/CSRF 头注入、401 清 token + onUnauthorized 单次触发不弹错、403 走 messageForCode 保留令牌、错误码映射矩阵）；`files.spec.ts`（preview/print/conversion/content/batch 契约与 blob 返回）；合计 13 用例。
- E2E 脚手架（`frontend/e2e/`）：`playwright.config.ts`（E2E_BASE_URL、trace、webServer 复用）；`main-flow.e2e.spec.ts`（登录→Dashboard→退出）；`unauthorized.e2e.spec.ts`（教师直连 `/api/v1/operation-logs` 得 40301 + 前端受保护路由不渲染）；`npm run test:e2e`；eslint 忽略 e2e（@playwright/test 随 Phase 15 安装）。
- CI（`.github/workflows/ci.yml`）：backend 加 postgres16/redis7 services、迁移 up→down→up、coverage 80 阻断 + artifact；frontend 加 typecheck；新增 `workflow_dispatch` e2e job（凭据走 vars/secrets）。

### Phase 13 交付清单

- 端点（`endpoints/logs.py`，4）：`GET /operation-logs`（username 模糊/module/operation_type/target_type/target_id/result/request_id/时间区间过滤 + 分页倒序）、`GET /operation-logs/{log_id}`（含脱敏后 detail）、`GET /login-logs`（username/event_type/result/时间区间）、`GET /logs/export`（双 sheet xlsx，`log:export` 仅超管）。
- 仓储（`repositories/log_repository.py`）：`search_operations`/`search_logins`（全部命中 `ix_operation_*`/`ix_login_log_*` 组合索引）、`fetch_*_for_export`（上限 5000 行）；只读查询面，不做任何写入。
- 服务（`services/log_service.py`）：`sanitize_detail` 读侧兜底脱敏（纯函数：键名不区分大小写含敏感片段即剥离，嵌套 dict/list 递归）；`_validate_time_range` 在仓储访问前拒绝倒置区间；`export_logs` 超限 `VALIDATION_ERROR` 400 提示收窄条件。
- 边界（Q22）：日志保留策略/归档任务随 Phase 14 运维脚本处理；查询行为本身不写审计（避免日志放大）；只读端点不校验 CSRF（无写副作用）。

### Phase 12 交付清单

- 端点（`endpoints/statistics.py`，9）：`GET /statistics/{overview,trends,colleges,departments,categories,file-types,completion,missing,export}`；`completion` 支持维度参数（year/college/department/category/responsible）；导出另需 `statistics:export`。
- 端点（`endpoints/dashboard.py`，3）：`GET /dashboard/{summary,todos,recent-activity}`；已认证即可，`recent-activity` 按 `log:view` 区分全部/本人。
- 仓储（`repositories/statistics_repository.py`）：档案聚合（未删 + 非 void + 可见性子句）、任务项维度聚合（required/submitted/pending/overdue，含逾期天数口径）、文件类型分布（当前有效版本）、转换状态计数、缺失明细、待办素材查询、组织/人员范围计数、学年趋势。
- 服务（`services/statistics_service.py`）：纯函数 `build_dimension_rows`（完成率边界）+ 各端点装配；Dashboard 待办四类（item_due/item_overdue/task_pending/conversion_failed/archive_no_version）；导出多 sheet（概览/学院/教研室/栏目/缺失明细）。
- Schema（`schemas/statistics.py`）：Overview/Dimension/Trend/FileType/Missing/Dashboard 系列，全部带 `generated_at` 数据截止时间。
- 口径（Q21）：**不重复实现有效档案判定**——统计直接读重算领域持久化值；首版不做 Redis 缓存；`recent-activity` 复用 `operation_log` 表。

### Phase 11 交付清单

- 票据原语（`app/core/tickets.py`）：`issue_ticket`/`verify_ticket`；载荷 `act/aid/exp/fid/n/uid/vid`，`base64url(payload).base64url(hmac_sha256)`，`hmac.compare_digest` 校验；`ttl_from_config` 钳制 [30,300]。
- 服务（`services/preview_service.py`）：`resolve_preview_target`（Office 必须有 `pdf_file_id`；PDF/图片/文本直接预览原文件；ZIP 不预览）、`issue_preview_ticket`/`issue_print_ticket`（审计 PREVIEW/PRINT）、`stream_content`（访问路径判定先于任何 DB 访问；票据 inline / 权限 attachment；每次请求重查档案未删除）、`parse_range` 纯函数、`build_batch_zip`（逐条鉴权 + 去重命名 + 审计）。
- 端点：archives.py 增 3（`POST /archives/{id}/preview-ticket`、`POST /archives/{id}/print`、`POST /archives/batch-download` 静态路径先于 `{archive_id}`）；versions.py 增 2；files.py 增 `GET /files/{file_id}/content`（`get_optional_principal` 支持匿名票据路径）。
- 认证（`core/auth.py`）：新增 `get_optional_principal`（无 Bearer 或令牌无效返回 None，不抛 401）。
- 前端（`frontend/src/api/files.ts`）：preview/print/content 契约模块；**PDF.js 查看器 UI 随前端阶段交付**（见 Q20）。

### Phase 10 交付清单

- 端点（`endpoints/files.py`，2）：`GET /files/{file_id}/conversion`、`POST /files/{file_id}/conversion/retry`（队列不可用 503 `DEPENDENCY_UNAVAILABLE`）；`GET /files/{file_id}/content` 属 Phase 11。
- 队列（`app/core/celery_app.py`）：队列划分、`task_acks_late` + `worker_prefetch_multiplier=1`、软/硬超时、beat 排程（`dispatch-pending-conversions` 60s / `reclaim-stale-processing` 300s / `cleanup-orphans-nightly`）；`CELERY_TASK_ALWAYS_EAGER` 供测试与本地同步。
- 转换引擎（`services/conversion_engine.py`）：`convert_office`（参数数组、独立 `UserInstallation` profile、`HOME`/缓存指向临时目录、注入 runner 便于测试）、`convert_image`（Pillow 首帧 + 最长边缩放 + 像素上限）、`convert_text`（字体探测退化）、`validate_pdf`（文件头 + PyMuPDF 页数 + 大小区间，解析器缺失降级）。
- 领域服务（`services/conversion_service.py`）：纯函数 `next_retry_delay`/`should_reclaim`/`is_dispatchable`/`build_error_text`/`parse_error_code`；`claim_file`（原子 `UPDATE ... RETURNING`）、`mark_success`（同事务建 pdf 文件 + 回写 `version.pdf_file_id` + 原文件 success）、`mark_failed`、`reclaim_stale_processing`、`dispatch_pending`、`enqueue_conversion`（失败返回 False 不抛出）、`run_conversion`；查询/重试复用 `archive_service` 可见性判定。
- Worker（`app/workers/tasks.py`）：`convert_document` / `dispatch_pending_conversions` / `reclaim_stale_processing` / `cleanup_orphans`；失败重试用 `next_retry_at` + 周期投递（不依赖 Celery retry 语义）。
- 上传接入：`create_archive`/`create_version` 在 `conversion_status == pending` 时投递，响应新增 `conversion_queued`。
- 数据约定（`database.md` §3.15）：`metadata_json.conversion` 存 `attempt/worker/started_at/next_retry_at/error_code`，不新增列。

### Phase 9 交付清单

- 端点（`endpoints/versions.py`，4）：`GET /archives/{archive_id}/versions`、`POST /archives/{archive_id}/versions`、`GET /archive-versions/{version_id}`、`GET /archive-versions/{version_id}/download`；`preview-ticket`/`print` 属 Phase 11，`/files/*` 3 个端点属 Phase 10/11（见 `api.md` §2.8/§2.9 说明）。
- 存储驱动（`app/core/storage_drivers.py`）：`StorageDriver` 协议（`put_stream`/`open_stream(offset,length)`/`move`/`exists`/`delete`/`stat_size`/`last_modified`/`list_keys`/`generate_download_url`）；`LocalStorageDriver`（受控根目录、拒绝穿越、不签发 URL）；`MinioStorageDriver`（延迟导入 SDK、私有桶、预签名 URL、可注入 client 便于单测）；`get_storage_driver()` 按后端缓存。
- 文件服务（`services/file_service.py`）：全部读写经驱动；`validate_secondary_structure` 做 OOXML（`[Content_Types].xml` + `word/`/`xl/`/`ppt/` 匹配）与 OLE（字节序标记 + 扇区位移）二级检查；失败内容 `quarantine_temp` 隔离留证；`build_download_response` 统一本地/对象存储下载；`list_temp_files`/`delete_stale_temp_files` 供清理使用。
- 版本链（`services/archive_service.py`）：`list_versions`/`create_version`/`get_version`/`download_version`，全部复用 Phase 8 的 `visibility_clauses` 与 `can_view`/`can_edit`/`can_download`（不另起过滤逻辑）；`archive_repository.lock_archive` 行锁；`max_version_no + 1` 与唯一键双保险；上传后触发任务重算；审计 `UPLOAD`/`DOWNLOAD`。
- 去重提示（`archive_file_repository.find_duplicate_source`）：同 SHA-256 返回既有 `file_id`/`archive_id`/`archive_no`，**仅提示不阻断**、不做引用计数。
- 清理（`services/maintenance_service.py` + `scripts/cleanup_orphans.py`）：`is_stale`/`split_orphans` 纯函数 + `scan_orphans(dry_run/execute)`；保护集来自 `archive_file.storage_path`（含软删除记录）；CLI 默认 dry-run，无数据库时以 `ok:false` + 退出码 2 明确失败。
- 配置：新增 `MIME_SNIFF_ENABLED`（默认 false）；`.env.example` 与 `deployment.md` 同步并说明崩溃风险。

### Phase 8 交付清单

- 端点（`endpoints/archives.py`，13）：`GET/POST /archives`、`GET /archives/archive-no/check`、`GET /archives/export`、`GET /archive-responsibilities`、`GET/PUT/DELETE /archives/{id}`、`POST /archives/{id}/restore`、`DELETE /archives/{id}/purge`、`GET /archives/{id}/download`、`GET/PUT /archives/{id}/grants`；静态 `/archives/archive-no/check`、`/archives/export` 先于 `/archives/{archive_id}` 注册。
- Schema（`schemas/archives.py`）：ArchiveCreate/Update/Read/Detail、VersionBrief、TaskItemBrief、ArchiveCreated、ArchiveNoCheck、PurgeResult、GrantItem/GrantsReplace/GrantRead、ResponsibilityRow/Result。
- 仓储（`repositories/archive_repository.py`、`archive_file_repository.py`、`archive_grant_repository.py`、`system_config_repository.py`）：搜索与排序白名单、编号唯一查询、可见性子句→SQL 翻译、生命周期写入、责任视图聚合（档案数 + 任务项应/已提交）、版本与对象键枚举、授权 upsert 与到期过滤；系统配置读取（缺行回退 `bootstrap_data` 默认值）。
- 服务（`services/archive_service.py`、`file_service.py`）：纯函数 `visibility_clauses`/`can_view`/`can_edit`/`can_delete`/`can_restore`/`can_purge`/`can_download`/`grant_level_allows`/`status_marker_allowed`/`check_archive_no_format`；异步编排创建（含首个版本与失败补偿）、搜索、详情、编辑（含结构变更校验）、软删/恢复/永久删除、下载、导出、责任视图、授权替换；文件服务提供流式落盘、扩展名规范化、魔数校验、哈希、UUID 对象键与幂等删除。
- 口径：可见性 = 组织范围 ∪ {上传人、负责人、有效授权、任务项负责人}；因任务项可见的档案仅可下载/预览/打印；教师删除仅限本人草稿；非超管不可编辑已作废档案。
- 分期说明：`preview-ticket`、`print`、`batch-download` 依赖 PDF 转换与票据链路，随 Phase 10/11 交付（见 `api.md` §2.7 说明与 Q14-Q16）。

### Phase 7 交付清单

- 端点：`endpoints/academic_years.py`（5）与 `endpoints/tasks.py`（12）；静态 `/archive-tasks/my|generate|export` 与 `/archive-task-items/assign` 先于动态 `{task_id}` / `{item_id}`。
- Schema（`schemas/academic_years.py`、`schemas/tasks.py`）：学年 Create/Update/Read；任务 TaskRead/Update、TaskItemRead/Create/Update、Assign*/Generate*/MyTasks。
- 仓储（`repositories/academic_year_repository.py`、`task_repository.py`）：学年唯一与引用计数、切换当前标记；任务/任务项查询、按任务项统计**有效档案数**（未删除 + 非 `void` + 含未删除版本）、最大 `item_no`、按用户查询。
- 服务（`services/academic_year_service.py`、`services/task_service.py`）：纯函数 `derive_item_status`/`compute_counts`/`completion_rate`/`derive_task_status`/`planned_missing`；`recalculate_task` 幂等重算；`generate_tasks`（按 `DEPARTMENT > COLLEGE > GLOBAL` 解析要求、幂等、预演/确认）；`assign_items`（改任务项负责人并重算该任务）；`my_tasks`、导出。
- 表结构（迁移 `0003_task_org_level`）：任务为**组织级**（`学年 + 栏目 + 学院 + 教研室`），移除任务负责人字段；负责人只存在于任务项；`uq_task_scope` 相应收窄，索引改为 `(year,status)`。
- 口径：`required` 排除 `waived/cancelled`；`submitted` 按“关联了有效档案的任务项数”，一个任务项挂多份档案只计 1 项，因此完成率恒不超过 100%。

### Phase 6 交付清单

- 端点（`endpoints/categories.py`，13）：`GET /archive-categories/tree`、`GET/POST /archive-categories`、`GET/PUT/DELETE /archive-categories/{id}`、`PATCH /archive-categories/{id}/move|sort|status`、`GET/PUT /archive-categories/{id}/responsibles`、`GET /archive-categories/{id}/annual-requirements`、`PUT /archive-categories/{id}/annual-requirements/{year}`；`/tree` 先于 `{category_id}` 注册。
- Schema（`schemas/categories.py`）：CategoryCreate/Update/Move/Sort/Status、CategoryRead/TreeNode、ResponsibleItem/Update/Read、AnnualRequirementUpsert/Read；扩展名统一小写带点去重，负责人日期区间校验。
- 仓储（`repositories/category_repository.py`）：树/平铺查询、唯一码、子节点、引用计数（子栏目/档案/任务/年度要求/负责人）、负责人替换、年度要求按 `category+year+scope+college+department` 唯一键 upsert。
- 服务（`services/category_service.py`）：level 由父节点推导；移动前用 `compute_descendants` 检测循环并递归更新后代 level；删除前引用检查；年度要求严格按 `DEPARTMENT > COLLEGE > GLOBAL` 解析（纯函数 `resolve_requirement`）并校验字段一致性与数据范围；负责人主唯一 + 用户范围校验。

### Phase 5 交付清单

- 端点：`endpoints/users.py`（11：列表/新增/详情/编辑/软删/启停/角色替换/重置密码/导入/模板/导出）与 `endpoints/roles.py`（8：角色 CRUD、角色权限查看/替换、权限目录）；`/users/import`、`/users/import/template`、`/users/export` 先于 `/users/{id}` 注册。
- Schema（`schemas/users.py`、`schemas/roles.py`）：UserCreate/Update、UserStatusUpdate、UserRolesUpdate、PasswordResetRequest、UserRead、UserImportResult/Error；RoleCreate/Update/Read/Detail、RolePermissionsUpdate、PermissionRead。
- 仓储（`repositories/user_repository.py`、`role_repository.py`）：分页/搜索/组织状态角色筛选、唯一性、角色与权限的替换（先清后插）、名称装配、导入去重集合、角色占用统计。
- 服务（`services/user_service.py`、`role_service.py`）：数据范围、组织归属校验、唯一约束、角色分配越权判定、重置密码、Excel 导入（dry_run 预览 / 确认写入 + 行级错误）、导出；系统角色保护（不可创建/删除/改权限，数据范围不可降级）；均写操作日志。
- 数据模型：新增 `sys_user.must_change_password`（迁移 `0002_must_change_password`），承载“首次登录/重置后强制修改”；认证链同步：`Principal`、`GET /auth/me`、`PUT /auth/password`（成功后清除）、初始化管理员（置 true）。
- 依赖：`pyproject.toml` mypy 新增 `openpyxl` 忽略缺失存根。

### Phase 4 交付清单

- 端点（`app/api/v1/endpoints/organization.py`，共 15）：`GET/POST /colleges`、`GET/PUT/DELETE /colleges/{id}`、`PATCH /colleges/{id}/status`、`PATCH /colleges/{id}/sort`；`GET/POST /rooms`、`GET/PUT/DELETE /rooms/{id}`、`PATCH /rooms/{id}/status`、`PATCH /rooms/{id}/sort`；`GET /departments/tree`。
- Schema（`app/schemas/organization.py`）：`CollegeCreate/Update`、`RoomCreate/Update`、`OrgStatusUpdate`、`OrgSortUpdate`、`OrgRead`、`OrgTreeNode`。
- 仓储（`app/repositories/organization_repository.py`、`audit_repository.py`）：按类型/关键字/状态/父节点/允许集合分页查询、唯一码查询、引用计数、软删除、按主键取用户与批量取名；操作日志写入。
- 服务（`app/services/organization_service.py`）：数据范围过滤与读写判定、编码唯一、负责人合法性、删除引用检查、事务内启停/排序，并写入操作日志。
- 安全（`app/core/auth.py`）：新增路由级依赖 `enforce_write_security`，对 POST/PUT/PATCH/DELETE 统一执行 Origin 与双提交 CSRF 校验。
- 缺陷修复（Phase 3 遗留）：`User.roles` 关系因 `sys_user_role` 同时含 `user_id` 与 `created_by` 两个指向 `sys_user` 的外键而连接歧义，导致 SQLAlchemy mapper 配置抛 `AmbiguousForeignKeysError`；已显式指定 `primaryjoin`/`secondaryjoin`（`Role.permissions` 同步显式化）。`require_permissions` 拒绝时返回 `40301 PERMISSION_DENIED`。

### Phase 3 交付清单

- 安全原语（`app/core/security.py`）：Argon2id 密码哈希/校验/重哈希；JWT Access Token（HS256，载荷 `sub`/`jti`/`type`/`iss`/`aud`/`iat`/`nbf`/`exp`/`pwd`）；Refresh Token 为不透明随机密钥、仅存 SHA-256 哈希，支持轮换与撤销；CSRF 双提交令牌；认证 Cookie 写入/清除。
- 主体与依赖（`app/core/auth.py`）：`Principal`（有效权限并集、最宽数据范围、`is_super` 无条件通过）；`get_current_principal`、`require_permissions` 依赖工厂；`verify_origin`、`verify_csrf`、`verify_refresh_cookie`。
- 仓储与服务（`app/repositories/identity_repository.py`、`app/services/auth_service.py`）：按用户名取启用用户并一次性加载角色+权限；`load_principal` 校验密码版本实现无状态撤销；登录/刷新（轮换）/退出/改密（撤销全部会话）；登录日志。
- 端点（`app/api/v1/endpoints/auth.py`）：`POST /auth/login`、`POST /auth/refresh`、`POST /auth/logout`、`GET /auth/me`、`PUT /auth/password`；登录与刷新写入 `tams_refresh`（HttpOnly）与 `tams_csrf`（可读）Cookie。
- 前端对齐：`frontend/src/api/auth.ts`（对齐 `/auth/*` 契约）；`http.ts` CSRF 改为读 `tams_csrf` Cookie 的双提交；`stores/auth.ts` 增登录/刷新/加载/退出/改密动作与字段映射；启动静默续期与路由守卫。
- 测试：后端 `tests/test_security.py`、`tests/test_rbac.py`（13 场景矩阵）、`tests/test_auth_endpoints.py`；前端 `src/stores/auth.spec.ts`。

### Phase 2 交付清单

- 模型（`app/models/`）：20 张表拆分为 `enums.py`、`department.py`、`user.py`、`academic_year.py`、`category.py`、`task.py`、`archive.py`、`log.py`、`system.py`，共享 `base.py`（ORM 基类 + Timestamp/SoftDelete/Status/SortOrder Mixin）。包含外键、`CheckConstraint`、`Index`、部分唯一索引（`postgresql_where`）、组合索引（`year, college_id, department_id, category_id`）。
- 迁移（`migrations/versions/0001_init_schema.py`）：由 `scripts/gen_initial_migration.py` 从元数据生成，20 张表、62 个索引、13 个部分唯一索引；循环外键（`archive.current_version_id`、`department.leader_id`）后置创建；在 PostgreSQL 方言下 DDL 编译通过。
- 初始化（`app/core/bootstrap_data.py` + `scripts/init_db.py`）：43 权限、4 角色（`SUPER_ADMIN` 全权、`COLLEGE_ADMIN`/`DEPARTMENT_ADMIN`/`TEACHER` 按范围裁剪）、角色权限映射、25 项系统配置、学年种子（当前学年 + 前后各一）、初始超级管理员（Argon2id）。全部幂等 upsert，重复执行无副作用。
- 测试（`tests/test_models.py`、`tests/test_bootstrap_data.py`）：表数量与命名、软删除字段、档案字段、任务项关联方向（档案指向任务项、无 archive_id）、组合索引、部分唯一索引、Check 约束、权限数量/唯一性/覆盖、角色范围、超管全权、教师无管理权限、配置数量/唯一性、学年边界推导。

### Phase 1 交付清单

- 后端：应用工厂、配置校验（生产环境强制 32 位 JWT Secret 与 Cookie Secure）、结构化 JSON 日志、统一响应包与错误码体系、请求上下文中间件（request_id、请求体大小前置拦截、安全响应头）、异步数据库会话与 Redis 客户端、受控存储根目录与路径穿越防护、Alembic 骨架、`/health` 与 `/api/v1/system/health`、10 项测试。
- 前端：Vite + Vue 3 + TypeScript + Element Plus 骨架、Axios 封装（Token、请求 ID、错误码映射、401 回调）、Pinia store、路由与布局、登录/首页/403/404 占位页面，首页可显示后端健康状态。
- 工程：根目录 `docker-compose.yml`（postgres/redis/backend/frontend/nginx）、Nginx 配置、两个 Dockerfile、`.env.example`、`.gitignore`、GitHub Actions CI、根 README。

### 本机验证命令

```bash
# 后端
cd backend && pytest            # 27 passed
ruff check app tests scripts    # All checks passed
mypy app                        # Success: no issues found in 36 source files
python scripts/init_db.py       # 幂等初始化：43 权限 / 4 角色 / 25 配置 / 学年 / 管理员

# 数据库迁移（需 PostgreSQL + 设置 DATABASE_URL）
cd backend && alembic upgrade head   # 从空库创建 20 张表

# 前端
cd frontend && npm run build    # vue-tsc 通过，dist 生成成功
```

### Phase 3 验证命令

```bash
# 后端（无需 PostgreSQL 时集成流程自动跳过）
cd backend && pytest            # Phase 3 收口：61 passed, 1 skipped
ruff check app tests scripts    # All checks passed
mypy app                        # Success: no issues found in 42 source files

# 前端
cd frontend && npm run build    # vue-tsc + vite build 通过
npm run lint                    # eslint 通过
npm run test                    # vitest 5 用例通过
```

> 本机无 PostgreSQL/Docker，`/auth/*` 的端到端流程（真实登录/刷新）需在容器或部署环境实跑；本地以契约测试与权限矩阵测试覆盖。

### Phase 4 验证命令

```bash
# 后端（无需 PostgreSQL 时集成流程自动跳过）
cd backend && pytest            # 79 passed, 2 skipped
ruff check app tests            # All checks passed
mypy app                        # Success: no issues found in 47 source files

# mapper 配置自检（防止关系连接歧义）
python -c "import app.models; from sqlalchemy.orm import configure_mappers; configure_mappers()"
```

### Phase 5 验证命令

```bash
# 后端（无需 PostgreSQL 时集成流程自动跳过）
cd backend && pytest            # 101 passed, 2 skipped
ruff check app tests scripts    # All checks passed
mypy app                        # Success: no issues found in 55 source files

# 迁移（需 PostgreSQL）
cd backend && alembic upgrade head   # 追加 sys_user.must_change_password
```

### Phase 6 验证命令

```bash
# 后端（无需 PostgreSQL 时集成流程自动跳过）
cd backend && pytest            # 114 passed, 2 skipped
ruff check app tests scripts    # All checks passed
mypy app                        # Success: no issues found in 59 source files
```

### Phase 7 验证命令

```bash
# 后端（无需 PostgreSQL 时集成流程自动跳过）
cd backend && pytest            # 131 passed, 3 skipped
ruff check app tests scripts    # All checks passed
mypy app                        # Success: no issues found in 67 source files
```

> 组织级唯一性：`tests/test_task_scoping.py` 的元数据测试断言 `uq_task_scope = (year, category_id, college_id, department_id)`（不含负责人、部分索引 `deleted_at IS NULL`）；同文件的集成测试在 PostgreSQL 可达时实跑「同元组唯一 / 跨教研室可多任务 / 同任务多负责人任务项 / 软删后可重建」，本机无 PostgreSQL 时跳过。

> Phase 7 表结构变更：迁移 `0003_task_org_level` 将任务改为组织级并移除任务负责人字段，需在部署时执行 `alembic upgrade head`。

### Phase 8 验证命令

```bash
# 后端（无需 PostgreSQL 时集成流程自动跳过）
cd backend && pytest            # 161 passed, 4 skipped
ruff check app tests scripts    # All checks passed
mypy app                        # Success: no issues found in 75 source files
```

> 档案专项：`tests/test_archives.py` 的纯函数矩阵覆盖四类角色的可见性/编辑/删除/恢复/永久删除/下载判定与三种授权级别；`test_every_clause_kind_has_sql_mapping` 保证每个可见性子句都有 SQL 映射且未知子句退化为 `false`（防止「列表查得出、详情打不开」或反向漂移）；`test_grant_validity_predicate_is_shared_and_enforces_expiry` 保证有效授权只有一处谓词（未软删 + 未过期）且列表可见性与级别查询复用同一谓词；文件服务用例覆盖伪装扩展名、超限、空文件、路径穿越与失败后不留残留；集成用例在 PostgreSQL 可达时实跑「新建驱动任务重算 → 跨用户 IDOR 拒绝 → 软删不删对象 → 恢复 → 授权（过期拒绝/有效放行/撤销即失效）→ 永久删除清理对象」，本机无 PostgreSQL 时跳过。

> **Phase 8 → Phase 9 边界（写死，Q16/Q17）**：Phase 8 只交付**最小可用上传**（流式、大小上限、扩展名白名单、魔数、MD5/SHA-256、UUID 对象键、失败补偿），仅够支撑档案 CRUD；**存储驱动抽象（local/minio 统一接口）、隔离区、去重提示、新版本链、孤儿对象清理队列属 Phase 9**；Celery/Redis 队列与 LibreOffice 转换属 Phase 10；预览票据、打印、批量 ZIP（`preview-ticket`/`print`/`batch-download`）属 Phase 11 才注册端点。六项跨阶段守卫清单（上传并发与失败补偿、永久删除幂等、任务重算边界、授权过期与撤销、IDOR 与可见性子句、边界表）见 [testing.md](testing.md) 第 14 节。

### Phase 9 验证命令

```bash
# 后端（无需 PostgreSQL 时集成流程自动跳过）
cd backend && pytest            # 184 passed, 6 skipped
ruff check app tests scripts    # All checks passed
mypy app                        # Success: no issues found in 79 source files

# 孤儿对象与临时残留清理（默认 dry-run，需 --execute 才删除）
python scripts/cleanup_orphans.py --dry-run
python scripts/cleanup_orphans.py --execute --temp-age-minutes 120
```

> 文件专项：`tests/test_file_storage.py` 覆盖驱动往返（含 offset/length 读）、路径穿越拒绝、本地驱动不签发 URL、MinIO 键映射（注入假 client）、OLE/OOXML 二级结构校验、quarantine 留证、`is_stale`/`split_orphans` 纯函数、孤儿清理 dry-run 与执行幂等、版本端点权限与 CSRF；集成用例（需 PostgreSQL）实跑「v2 不覆盖 v1 → 去重提示 → 跨用户 IDOR 拒绝 → 版本号冲突 409 → 数据库失败无孤儿对象 → 永久删除幂等」。
>
> 环境注意：`python-magic` 在本机 Windows 上**导入即触发 libmagic 加载崩溃**（access violation，不可捕获），因此 MIME 二次校验默认关闭（`MIME_SNIFF_ENABLED=false`），并有回归测试断言开关关闭时不会 import `magic`。

### Phase 10 验证命令

```bash
# 后端（无需 PostgreSQL 时集成流程自动跳过）
cd backend && pytest            # 199 passed, 7 skipped
ruff check app tests scripts    # All checks passed
mypy app                        # Success: no issues found in 86 source files

# Worker 与 beat（需 Redis + LibreOffice，容器/CI 执行）
celery -A app.workers.tasks:celery_app worker -Q document.office,document.image,document.default,document.cleanup -c 2
celery -A app.workers.tasks:celery_app beat
```

> 转换专项：`tests/test_conversion.py` 覆盖退避/回收/投递/错误码纯函数、`validate_pdf`（伪 PDF/无页/过大）、图片与文本转 PDF 真实生成（Pillow 本地可跑）、Office 用注入 runner（参数数组、独立 profile、非零退出）、队列路由与 beat 排程、端点权限与 503、CSRF；集成用例（需 PostgreSQL）实跑「上传 pending → 同步转换成功建 PDF + 回写 `version.pdf_file_id` → 重复投递幂等（already）→ 坏图失败保留原文件 + 无 PDF → 超时 `processing` 回收 → 手动重试」。
>
> 环境边界（Q19）：本机无 LibreOffice 与 Redis，Office 真实转换与队列真跑在容器/CI（`office` 标签）；本地以注入 runner + 纯函数 + 集成测试覆盖状态机与幂等。

### Phase 11 验证命令

```bash
# 后端（无需 PostgreSQL 时集成流程自动跳过）
cd backend && pytest            # 212 passed, 8 skipped
ruff check app tests scripts    # All checks passed
mypy app                        # Success: no issues found in 89 source files
```

> 预览专项：`tests/test_previews.py` 覆盖票据签发/校验/过期/跨文件/跨动作/篡改/TTL 钳制、Range 解析（206 区间与 416 不可满足）、端点权限与 CSRF、匿名无票据 401、票据路径免登录（monkeypatch 会话，断言 inline/ETag/206/416）；集成用例（需 PostgreSQL）实跑「图片档案签发预览票据 → 票据访问内容 → 打印审计 → **档案删除后票据立即失效** → 批量 ZIP 逐条鉴权（越权 skipped）」。

### Phase 12 验证命令

```bash
# 后端（无需 PostgreSQL 时集成流程自动跳过）
cd backend && pytest            # 220 passed, 9 skipped
ruff check app tests scripts    # All checks passed
mypy app                        # Success: no issues found in 94 source files
```

> 统计专项：`tests/test_statistics.py` 覆盖维度行合并纯函数（验收场景 1：5 项提交 2 项 → 40%/待提交 3；required=0 → 100%）、学年 label 回退、端点权限（view/export/log:view 三档）、无效 dimension 422、recent-activity 范围（log:view → all / 否则 self）；集成用例（需 PostgreSQL）实跑「上传 pending → overview 20% → 软删完成率下降 → 恢复回升 → 文件类型只计当前有效版本 → 缺失明细 4 项 → Dashboard 指标卡与待办（教师隐藏组织数量）→ 导出多 sheet」。

### Phase 13 验证命令

```bash
# 后端（无需 PostgreSQL 时集成流程自动跳过）
cd backend && pytest            # 230 passed, 10 skipped
ruff check app tests scripts    # All checks passed
mypy app                        # Success: no issues found in 98 source files
```

> 日志专项：`tests/test_logs.py` 覆盖 `sanitize_detail` 纯函数（敏感键剥离/嵌套/列表/None）、端点权限三档（无 `log:view` 40301、`log:view` ≠ `log:export`、导出仅超管）、时间区间倒置 400（仓储访问前拒绝，无 DB 也稳定）、result/event_type 非法值 422、导出 Content-Disposition；集成用例（需 PostgreSQL）实跑「写入操作/登录日志 → 模块/用户名/结果过滤 → 详情读侧脱敏（password/token 不外泄）→ 导出双 sheet 行数 → 超 EXPORT_ROW_LIMIT 拒绝」。

### Phase 14 验证命令

```bash
# 后端（无需 PostgreSQL 时集成流程自动跳过；覆盖率按本地基线阈值）
cd backend && pytest --cov=app            # 234 passed, 10 skipped; Total coverage: 57.42% (fail_under=55)
ruff check app tests scripts              # All checks passed
mypy app                                  # Success: no issues found in 98 source files

# 前端
cd frontend && npm run typecheck && npm run lint && npm run test   # 13 tests passed
npm run build                             # 全绿

# E2E（Phase 15 部署环境执行，Q23）
cd frontend && npx playwright install --with-deps chromium && npm run test:e2e
```

> 加固专项：§14.1 守卫测试抓到并修复 `store_upload` 补偿标记时序缺陷（`created` 晚于 put 置位）；覆盖率缺口集中在仓储层（22-40%，由 CI 集成用例覆盖）与 DB 依赖 Service（CI 环境 80 阈值兜底）；E2E 与性能基准随 Phase 15（Q23）。

### Phase 15 验证命令

```bash
# 后端（无需 PostgreSQL 时集成流程自动跳过）
cd backend && pytest --cov=app            # 242 passed, 10 skipped; coverage 57.63% (fail_under=55)
ruff check app tests scripts              # All checks passed
mypy app                                  # Success: no issues found in 101 source files
python scripts/archive_logs.py            # 日志归档 dry-run（--execute 才落盘删除）

# 前端
cd frontend && npm run typecheck && npm run lint && npm run test && npm run build   # 全绿

# 生产部署（部署环境）
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml exec backend python scripts/init_db.py
scripts/backup.sh && scripts/restore.sh backups/db/<ts>.dump backups/storage/<ts>.tar.gz
```

> 部署专项（Q24）：本机无 Docker，`docker compose config` 渲染、LibreOffice 转换真跑、一键启动验收、备份恢复只读验收、E2E 实跑均在部署环境执行；CI（Phase 14）提供 PostgreSQL/Redis services 的迁移与集成验证。

---

## 7. Phase 16（业务增强，2026-09-28 起）

### Phase 16.1 方案 C 完整版：填报周期 → 学期粒度（已交付，仅后端）

背景：85 表映射发现「填报粒度是学期而非学年」；轻量版 C 只把周期写进栏目备注。本阶段把它升级为**可机读字段**并驱动任务生成，**学年基准（Q1）不变**——学年是主维度，学期是学年的**子维度**（不是与学年平级的另一套时间体系）。

**正式口径（2026-09-28 用户拍板，作为 C 完整版规则）：**

| 项目 | 规则 |
|---|---|
| 学期截止时间 | **配置化，不硬编码**：作为学年配置 `academic_year.term1_deadline` / `term2_deadline`（创建学年写入默认值，随校历可改） |
| `annual` | 每学年自动生成 **1 条**（`term=0`） |
| `semester` | 每学年自动生成 **2 条**（`term=1` / `term=2`） |
| `on_change` | **不自动生成**，发生变动时人工触发 |
| `first` | **不自动生成**，首次发生时人工触发 |
| 完成率 | `semester` 两次都作为**独立任务**计入年度分母（不做"压成一条"的特殊处理） |

交付：

- 迁移 `0004_term_and_form_frequency`：栏目 `form_frequency`（默认 `annual`）+ 任务 `term`（默认 0）+ CHECK；幂等键升级为 `year + term + category_id + college_id + department_id`。
- 迁移 `0005_term_deadlines`：学年增加 `term1_deadline` / `term2_deadline` + `CHECK(term1 < term2)`；创建学年写入默认值（第一学期 = 次年 01-31；第二学期 = 学年 `end_date`），`PUT /academic-years/{year}` 可改。
- 生成规则（纯函数 `plan_terms` / `term_deadline` / `term_name`）：`on_change`/`first` 返回空 → **不生成**并计入 `skipped`（`details` 说明「人工触发」）；`semester` → 两学期各一条；`annual`/`na`/缺省 → 全学年一条。截止时间**只读学年配置**，缺省回退学年 `end_date`；年度要求 `deadline` 只作用于 `term=0`。
- 读出/筛选：`TaskRead.term` + `term_name`；`GET /archive-tasks` 支持 `term` 过滤；任务导出增加「学期」列；`GET /academic-years` 返回学期截止配置。
- 演示种子 `scripts/seed_demo.py` 按种子声明写入 `form_frequency`（幂等补齐旧演示库）；`init_db.py` 初始化学年时写入学期截止默认值。
- 文档：`database.md`（3.9 口径表 / 3.12 截止规则 / 3.20 学期配置）、`api.md`（生成规则表、`term` 过滤、学年创建与学期配置）、`statistics.md`（学期计数口径）、`archive-forms-mapping.md`。

未做（本阶段刻意不做）：前端任务列表的「学期」列与筛选（用户要求先做后端）。

### Phase 16.3 `on_change`/`first` 人工触发入口（已交付）

补齐 C 的**功能断点**：规则上这两类不自动生成，但此前没有任何入口能创建它们的任务。

- 新增 `POST /archive-tasks/trigger`（权限 `task:generate`，文档 `api.md` §4.5b）：入参 `year` / `category_id` / `responsible_user_id` / `title?` / `deadline?` / `remark?`(触发原因) / `department_id?`(缺省取负责人所属教研室)。
- **周期守卫**：栏目 `form_frequency` 非 `on_change`/`first` → **400**，杜绝绕过 `annual`/`semester` 的正常周期规则。
- 任务按 `(year, term=0, category, college, department)` 找或建；**同栏目多次触发在同一任务下追加任务项**（每次事件一条），触发原因存任务项 `remark`；随后 `recalculate_task` + 写操作日志。
- 复用既有原语：`_resolve_target_pairs`（组织范围校验）、`_validate_assignee`（负责人数据范围）、`task_repository.max_item_no`/`create_item`、`recalculate_task`。未新增表或列。

### Phase 16 验证命令

```bash
cd backend && pytest -q --cov=app            # 254 passed, 10 skipped; coverage 57.72% (fail_under=55)
ruff check app tests scripts                 # All checks passed
mypy app                                     # Success: no issues found in 101 source files
python -c "from sqlalchemy.orm import configure_mappers; import app.models; configure_mappers()"
# 迁移（需 PostgreSQL）
alembic upgrade head                         # 0003 -> 0004 -> 0005
```

### 后续路线（2026-09-28 用户排定优先级）

- **阶段一**：C 完整版（✅）→ `on_change`/`first` 人工触发（✅）→ 任务/审核闭环（提交 → 审核 → 通过 / 退回，退回必留原因）（✅ 后端 + ✅ 前端入口）→ **提醒催办（站内通知 + 未读数）**（✅）→ 首页工作台（本学期待办 / 即将到期 / 已逾期 / 待审核 / 完成率 + 我的任务 / 最近提交 / 退回 / 上传 / 通知）。
- **阶段二**：D MVP（首选 **表18-1 教师任课情况**）→ 85 表字段字典（配置化表单，做到「新增一张表 = 配字段」）→ 在线填写 → Excel 空白模板 → 导入/导出闭环。
- **阶段三**：检索增强（关键词 / 栏目 / 表号 / 学年 / 学期 / 文件类型 / 上传人 / 状态 / 时间范围 + 保存搜索条件）→ 版本管理强化 → 统计驾驶舱 → 批量扩展 85 张表。
- **暂缓（不急着做）**：复杂审批引擎、多级会签、OCR、AI 自动归档、电子签名、复杂消息平台；企业微信/钉钉、邮件、HTTPS、对象存储、全文检索等基础设施另行评估。

### Phase 16.4 任务项提交与审核闭环（已交付，后端）

用户 2026-09-28 定稿口径（①-⑦）：

| # | 口径 | 落地 |
|---|---|---|
| ① | 状态 `pending/submitted/reviewing/rejected/completed/overdue/waived/cancelled` | 枚举 + CHECK 约束扩展（迁移 `0006_task_review`） |
| ② | **`completed`（审核通过）才计入完成率**；待审核、退回单独统计 | 任务汇总新增 `completed_count`/`reviewing_count`/`rejected_count`/`overdue_count`；`completion_rate = completed / required`；统计/概览/趋势/导出同步切换分子 |
| ③ | 新增 `task:review`；超管/学院管理员/教研室管理员可审核，SELF 不得自审 | 权限 43 → **44**；API 层权限码 + 服务层数据范围**两层校验**；另禁止审核本人负责的任务项 |
| ④ | 审核字段 `reviewed_by` / `reviewed_at` / `reject_reason` | 任务项新增 3 列 |
| ⑤ | 通过 → 任务项 `completed`；**档案不自动归档** | 审核动作只改任务项与汇总，不动 `archive.status` |
| ⑥ | 退回必须填写原因 | `TaskReviewRequest` schema 校验（空白/缺省 → 422） |
| ⑦ | 多次退回历史依赖 audit log，不建 history 表 | 写操作日志 `SUBMIT` / `REVIEW`（detail 含 action/status/reject_reason） |

关键语义变化（**提交 ≠ 完成**）：`derive_item_status` 不再因"有档案"自动置 `submitted`——`submitted/reviewing/rejected/completed` 只由显式动作驱动，重算仅负责未提交项的逾期标记；`submitted_at` 改为首次提交时写入。

新增端点：`POST /archive-task-items/{id}/submit`、`POST /archive-task-items/{id}/review`（任务路由 13 → **15**）。

未做（刻意）：审核**历史表**（等确有"查某材料被退回几次"需求再建）、审核通过后自动归档（保持解耦）。

### Phase 16.5 前端任务列表学期列/筛选 + 提交/审核入口（已交付，仅前端，2026-09-29）

- **年度任务列表**：新增「学期」列（读 `term_name`）与**学期筛选**（全部 / 全学年 / 第一学期 / 第二学期）、状态筛选；新增 **已完成 / 待审核 / 已退回 / 待提交 / 逾期** 计数列与状态中文标签。
- **我的任务项**：新增「所属学期」列（由 `/archive-tasks/my` 的 `tasks` 映射）、状态中文标签、退回原因列；**提交**按钮（负责人本人或 `task:manage`，仅 `pending/overdue/rejected`）；**审核**入口（`task:review`，对话框受理 / 通过 / 退回，退回必填原因，隐藏本人负责项）。
- **人工触发**：`task:generate` 可见「人工触发任务」对话框，栏目下拉**只列 `on_change`/`first`**（无可用时给出提示）；`views/CategoriesView.vue` 同步支持**填报周期**（`form_frequency`）的编辑与展示，否则这两类周期无法配置。
- **口径对齐**：`StatisticsView` / `DashboardView` 指标卡与环图由「已提交」改为 **已完成 / 待审核 / 已退回 / 待提交 / 逾期**，完成率标注「审核通过口径」。
- **新增** `src/utils/taskStatus.ts`（状态标签/色值统一映射 + `TERM_OPTIONS` + `canSubmitItem`），配套 `taskStatus.spec.ts`。
- 门禁（本机）：typecheck 0 / lint 0 / **37 测试通过**（27 → 37）/ build 成功；`dist/` 已重建。

未做（下一步）：提醒催办（站内通知 + 未读数）、首页工作台改造；随后进入阶段二 D MVP（表18-1）。

### Phase 16.6 提醒/催办（站内通知 + 未读数，2026-09-29）

范围：**v1 只做站内通知**，不接邮件/企业微信/钉钉（用户明确的"第一版甚至不用接外部平台"）。

- **新表 `sys_notification`**（第 21 张业务表，迁移 `0007_notification`）：`user_id`（接收人，CASCADE）、`type`、`level`、`title`、`message`、`ref_type`/`ref_id`、`dedup_key`、`is_read`、`read_at`、`created_at`；部分唯一索引 `(user_id, dedup_key)` 保证**重复扫描/重复事件不产生重复通知**。**个人资源表**：读接口服务层强制 `user_id = 当前用户`，**不新增权限码**。
- **5 类通知**：`item_due`（距截止 7/3/1 天，逐档一次）、`item_overdue`（逾期，每个截止日一次）、`item_rejected`（被退回，事件驱动）、`review_pending`（提交后通知范围覆盖的审核人，事件驱动）、`manual_remind`（管理员手动催办）。
- **每日扫描**：Celery beat `crontab(hour=8)`（业务时区）→ `send_task_reminders`（队列 `document.cleanup`）；候选仅 `pending/overdue` 且未提交项；顺带按 `notify.retention_days` 清理**已读**超期通知。扫描本身不写操作日志。
- **配置**：新增 `notify` 分组 5 项（`enabled`/`due_reminder_days`/`overdue_reminder_enabled`/`review_pending_enabled`/`retention_days`），默认配置 25 → **30 项**。
- **端点**（5 个，117 → **122**）：`GET /notifications`、`GET /notifications/unread-count`、`POST /notifications/{id}/read`、`POST /notifications/read-all`、`POST /notifications/remind`（`task:manage`，一次 ≤100 项，同日幂等，写 `OperationType.REMIND` 审计）。
- **前端**：顶栏铃铛 + 未读角标 + 最近通知下拉（未读优先、标记已读/全部已读，60s 轮询）+ 路由 `/notifications` 通知中心页（分页 + 状态/类型筛选）；「我的任务项」可勾选**催办**（`task:manage`，只放开待提交/逾期/已退回项）。业务页 23 → **24**。
- 未做（刻意）：邮件/企业微信/钉钉推送、通知偏好按人配置、WebSocket 实时推送（轮询未读数即可满足 v1）。

门禁（2026-09-29 交付时）：后端 `282 passed / 10 skipped`、coverage 58.66%、ruff 0、mypy 0、`configure_mappers()` OK（122 端点 / 21 表与文档一致）；前端 typecheck 0 / lint 0 / **41 测试通过**（37 → 41）/ build 成功。

### Phase 16.7 首页工作台（已交付，2026-09-29）

- **新端点 `GET /dashboard/workbench`**（单次聚合，Dashboard 3 → 4 端点，共 **123**）：指标 + `due_soon_count`（deadline ∈ [今天, 今天+7] 且未提交，与逾期计数不重叠）+ 我的待办任务项（本人负责未提交项，按截止升序）+ 最近提交 / 最近退回（含原因）/ 最近上传 + 最新通知（未读优先）。
- **关键口径**：工作台列表**走领域数据而非审计日志**——教师无 `log:view` 也能看全；「提交/退回」读任务项持久化状态（`submitted_at` / `rejected+reviewed_at`），「上传」复用档案可见性子句，「通知」读本人记录。列表条数由服务端固定（8/8/8/8/5），不接受 `limit` 入参。
- **前端**：`DashboardView` 改造为工作台——指标卡（本学期待办/即将到期/已逾期/待审核/已退回 + 完成率审核通过口径，逾期/退回 >0 标红）+ 五个面板（我的待办、系统通知、最近提交、最近退回、最近上传），各面板跳转对应模块；旧 `summary/todos/recent-activity` 端点保留（API 兼容）。
- 门禁：后端 `284 passed / 10 skipped`、coverage 58.80%、ruff 0、mypy 0（123 端点与文档一致）；前端 typecheck 0 / lint 0 / **42 测试通过** / build 成功。

**阶段一至此全部完成**（C 完整版 → 人工触发 → 审核闭环 → 提醒催办 → 首页工作台）。

### Phase 17-24：在线表单与 PDF 归档（阶段二，2026-09-29 定稿）

方案定稿见 [archive-forms.md](archive-forms.md)（总原则 6 条 / 表类型 A-F / 数据模型 / PDF 管线）。要点：**只有 PDF 是正式输出**（不做 Excel/Word 导出）；模板版本化、历史数据绑定版本；通用表单引擎 + 85 张表配置，不做 85 个页面；审核单元仍是任务项，审核通过 → 生成 PDF（锁定、留哈希与版本）→ 归档。

| Phase | 内容 | 状态 |
|---|---|---|
| 17 | 6 张表模型 + 迁移 `0008_archive_forms` + **85 张表目录种子**（`scripts/seed_forms.py`，表号/名称/类型/周期）+ 表18-1 v1 字段（权威 docx 表头：序号/姓名/课程/职称/对象/起止时间/学时（理论/实验）/授课形式） | ✅ |
| 18 | 表单引擎服务与端点（实例 CRUD、草稿保存、提交联动「档案或表单其一即可」、审核通过锁表、字段校验；5 端点） | ✅ 2026-09-29 |
| 19 | 通用渲染组件（重复表动态行 / 矩阵网格 / 平铺字段）+ 三张试点（表18-1 / 表1 / 表11）+ `FormFillView` 填报页 + 任务项「在线填报」入口 | ✅ 2026-09-29 |
| 20 | PDF 生成引擎（`form_pdf_service`：合成版式/模板表头匹配两档渲染 → LibreOffice → 校验落盘登记；3 端点） | ✅ 2026-09-29（转换 mock 验证，容器实跑见 22.0） |
| 21 | 审核通过自动生成 PDF + 锁定 + `archive_form_pdf` 归档登记（尽力而为不阻断审核，可幂等重试；前端成果列表/下载） | ✅ 2026-09-29 |
| 22 | 剩余表批量配置：**22.0** 表18-1 容器 PDF 烟雾测试（`scripts/smoke_test_pdf.py`）→ **22.1** 清单 `docs/form-catalog-checklist.md`（81 张逐表状态）→ **22.3** 批量字段（`scripts/extract_form_fields.py`，68 张·319 个，精配不覆盖、无默认值）→ **22.5** 模板抽取（`scripts/build_form_templates.py`，dry-run 77 张） | 🔄 22.0 待容器实跑；待人工 10 张（矩阵 19/35/41/45、空白框 42/43、无表格 21-2/39/40/78） |
| 23 | 档案查询 / PDF 预览 / 归档检索 | 待做 |
| 24 | 历史版本 / 学年切换 / 批量归档 | 待做 |

Phase 17 交付说明：业务表 21 → **27**；端点未变（Phase 18 才加）；85 张目录种子为独立幂等脚本 `scripts/seed_forms.py`（不在生产 `init_db` 内——在线表单属可选能力，管理员按需启用）。
