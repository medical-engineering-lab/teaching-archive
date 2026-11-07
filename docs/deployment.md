# TAMS 部署与运维设计

> 文档状态：Phase 0 评审基线  
> 目标：本地开发可一键启动，生产环境可水平扩展、可备份、可回滚

## 1. 部署拓扑

```mermaid
flowchart LR
    C[客户端] --> N[Nginx / TLS]
    N --> F[frontend 静态资源]
    N --> B[backend FastAPI]
    B --> P[(PostgreSQL)]
    B --> R[(Redis)]
    B --> S[(MinIO / 本地卷)]
    R --> W[document-worker]
    W --> P
    W --> S
    W --> L[LibreOffice Headless]
    B --> L
```

生产建议把 `document-worker` 与 API 分开扩容，并要求 Worker 镜像包含固定版本 LibreOffice、字体和 PDF 校验依赖。

## 2. Docker Compose 服务

Phase 15 至少提供以下服务：

| 服务 | 镜像/构建 | 依赖 | 端口/说明 |
|---|---|---|---|
| `postgres` | postgres 固定大版本 | 无 | 仅内部网络，数据卷持久化 |
| `redis` | redis 固定大版本 | 无 | Broker、Result、缓存；生产开启持久化/认证 |
| `backend` | `backend/Dockerfile` | postgres、redis | Uvicorn/Gunicorn，健康检查 |
| `document-worker` | Worker Dockerfile | postgres、redis | Celery Worker，包含 LibreOffice |
| `frontend` | `frontend/Dockerfile` | backend | 构建 Vue 静态资源 |
| `nginx` | nginx 固定版本 | frontend、backend | 唯一公网入口，TLS、上传限制、安全头 |
| `minio`（可选 profile） | MinIO | 无 | S3 存储；本地开发可关闭 |

Compose 只负责启动组件，数据库 Schema、权限、配置和默认管理员必须通过显式初始化命令或迁移脚本创建，禁止在容器启动时静默重置生产数据。

## 3. 环境变量

Phase 1 生成 `.env.example`，至少包含：

```dotenv
DATABASE_URL=postgresql+asyncpg://tams:change-me@postgres:5432/tams
REDIS_URL=redis://redis:6379/0
JWT_SECRET=replace-with-at-least-32-random-bytes
ACCESS_TOKEN_EXPIRE=1800
REFRESH_TOKEN_EXPIRE=1209600
STORAGE_ROOT=/data/storage
MAX_FILE_SIZE=104857600
ALLOWED_EXTENSIONS=.doc,.docx,.xls,.xlsx,.ppt,.pptx,.pdf,.jpg,.jpeg,.png,.gif,.txt,.zip
# MIME 二次校验：依赖系统 libmagic，导入期崩溃会终止进程；确认镜像内稳定后再开启
MIME_SNIFF_ENABLED=false
```

建议同时预留：

```dotenv
ENVIRONMENT=development
APP_BASE_URL=http://localhost
CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173,http://localhost,http://127.0.0.1
JWT_ISSUER=tams
JWT_AUDIENCE=tams-web
COOKIE_SECURE=false
STORAGE_BACKEND=local
MINIO_ENDPOINT=minio:9000
MINIO_ACCESS_KEY=change-me
MINIO_SECRET_KEY=change-me
MINIO_BUCKET=tams
LIBREOFFICE_BIN=libreoffice
CONVERSION_TIMEOUT=180
CONVERSION_MAX_RETRIES=3
CELERY_CONCURRENCY=2
INITIAL_ACADEMIC_YEAR=2026
LOG_LEVEL=INFO
```

敏感变量禁止提交到仓库、写入镜像、打印到日志。生产通过 Secret Manager/容器 Secret 注入。

> **Origin / CORS 说明**：开发环境（`ENVIRONMENT != production`）除 `CORS_ORIGINS` 白名单外，额外放行 `localhost` / `127.0.0.1` / `[::1]` 的**任意端口**，避免 Vite 端口漂移（5173→5174）或使用 `127.0.0.1` 访问时，写请求被 `verify_origin` 以 403 `CSRF_FAILED` 拒绝；生产环境仅接受 `CORS_ORIGINS` 显式列出的来源，不启用该放宽规则。

## 4. Nginx 配置要求

- 静态资源使用长期缓存指纹，SPA fallback 到 `index.html`。
- `/api/` 反向代理到 backend，保留请求 ID 和真实客户端 IP。
- 预览/下载路径支持 Range 和较长响应超时。
- 上传接口的 `client_max_body_size` 与后端一致。
- 设置 `X-Content-Type-Options: nosniff`、`X-Frame-Options`、`Referrer-Policy` 和合理 CSP。
- 不公开 `storage/` 目录，不允许直接访问原文件/PDF 路径。
- 生产强制 HTTPS；Cookie 使用 `Secure`。

## 5. 启动顺序与健康检查

建议启动顺序：

1. `postgres`、`redis` 就绪。
2. 执行 Alembic 迁移和幂等权限初始化。
3. 启动 backend，检查数据库、Redis、存储就绪。
4. 启动 document-worker，检查 LibreOffice 与队列连接。
5. 启动 frontend 静态资源、nginx。

健康检查分层：

- 存活：进程可响应。
- 就绪：数据库可连接、迁移版本匹配、Redis 可用、存储根目录可写。
- 深度诊断：队列积压、LibreOffice 命令可执行、MinIO 桶可用；不向匿名用户暴露敏感细节。

## 6. 数据库初始化

初始化阶段必须：

- 创建扩展/必要权限（若使用 `pg_trgm` 等扩展需单独审批和迁移）。
- 执行 Alembic 到最新版本。
- 幂等 upsert 44 个权限码和 4 个系统角色。
- 幂等创建学年：当前学年及前后各一个学年（`INITIAL_ACADEMIC_YEAR` 缺省时按业务时区推算），并标记 `is_current`。
- 从环境变量读取初始超级管理员用户名和密码，不硬编码。
- 首次登录强制修改密码。
- 初始化系统默认配置。
- 初始化完成后记录 Schema 版本和初始化审计。

开发和测试可以使用演示数据脚本，但必须与生产初始化分离。

## 7. 文件存储部署

### 本地开发

- Docker 命名卷挂载到 `/data/storage`。
- 备份脚本同时备份 PostgreSQL 和该卷。
- 本地驱动只允许单机读取，不适用于多 API 副本共享。

### 生产

- 使用 MinIO/S3 私有桶。
- 开启服务端加密、版本和生命周期策略。
- backend 和 document-worker 使用独立最小权限账号。
- 不把桶公开，前端只通过受权 API/短期 URL 访问。
- 对象键和数据库 `storage_path` 保持一致，迁移时先复制对象再切换配置。

## 8. 备份与恢复

### 备份内容

- PostgreSQL 全量/增量备份。
- 对象存储文件/本地存储目录。
- 环境变量和 Secret 的加密保存（不含到公开仓库）。
- Alembic 当前版本、系统配置版本。
- 备份清单包含时间、数据库版本、对象数量、校验摘要。

### RPO/RTO 建议

- 首版目标：RPO <= 24 小时（生产可缩短到 1 小时或更短），RTO <= 4 小时。
- 每日全量 + 关键时间窗口增量；对象存储启用版本和跨副本。

### 恢复演练

1. 恢复到隔离环境。
2. 执行数据库一致性检查。
3. 校验对象存在、大小、哈希和版本引用。
4. 执行只读验收：登录、档案详情、预览、统计。
5. 生成差异报告，禁止直接把未验证恢复环境切生产。

## 9. 日志与监控

- API 与 Worker 输出结构化 JSON 日志。
- 使用 request_id 串联 Nginx、API、任务和审计。
- 监控：5xx、401/403、上传失败、转换失败、队列延迟、磁盘/对象存储容量、数据库连接池、慢查询。
- 关键告警：转换成功率显著下降、失败队列积压、存储不可写、数据库复制延迟、备份失败。
- 日志脱敏；不输出密码、Token、Cookie、完整对象路径。

## 10. 安全加固

- 容器非 root、只读根文件系统和最小 capability。
- PostgreSQL/Redis/MinIO 不暴露公网。
- 定期轮换 JWT、数据库、对象存储密钥。
- CORS、CSRF、Cookie、TLS、CSP 和请求体限制统一在部署层与后端双重验证。
- 上传目录不允许执行，Worker 不允许访问不相关网络和敏感挂载。
- 对管理员接口增加速率限制和审计。
- 定期扫描镜像、依赖和文件样本。

## 11. 回滚策略

- 应用镜像按不可变 tag 发布，不覆盖已有 tag。
- 数据库迁移必须提供前向兼容策略；破坏性变更采用扩展/回填/切换/清理分阶段。
- 回滚前停止写入或进入维护模式，确认无不兼容迁移。
- 文件对象先保留旧路径，新版本切换验证后再执行生命周期清理。
- 审计日志、任务结果和备份清单必须保留回滚证据。

## 12. 运维命令规范

Phase 15 交付的脚本与既有着落：

- `init-db`：`backend/scripts/init_db.py`（Phase 2，迁移 + 幂等初始化 + 种子管理员）。
- `backup-db`、`backup-storage`：`scripts/backup.sh`（pg_dump 自定义格式 → `backups/db/`，storage 目录 tar → `backups/storage/`，保留最近 `BACKUP_KEEP` 份）。
- `restore`：`scripts/restore.sh`（恢复数据库与 storage；**验收要求在隔离环境恢复后以只读方式核对档案数与抽样文件哈希**，见第 13 节第 8 条）。
- `cleanup-temp` / 孤儿清理：`backend/scripts/cleanup_orphans.py`（Phase 9，默认 dry-run，`--execute` 才删；保护集来自 `archive_file.storage_path` 含软删除记录；Phase 10 起 beat 周期执行）。
- `archive-logs`：`backend/scripts/archive_logs.py`（Phase 15，按 `created_at` 归档 `operation_log`/`sys_login_log` 为 JSONL → `storage/archive/logs/`；超过 `retention_days` 的原行仅在 `--execute` 时删除，默认 dry-run；消费 Q22 归档字段集，无需改模型）。
- `retry-conversions`：`POST /files/{id}/conversion/retry` 端点 + beat 兜底投递（Phase 10）。
- `scan-task-reminders`：beat 每日 **08:00（业务时区）** 触发的 Celery 任务 `send_task_reminders`（Phase 16.6，队列 `document.cleanup`）——按 `notify.due_reminder_days`（默认 7/3/1 天）与逾期规则给任务项负责人发站内通知，并顺带按 `notify.retention_days` 清理**已读**超期通知；**重复执行幂等**（`(user_id, dedup_key)` 唯一）。扫描本身不写操作日志。
- `healthcheck`：`GET /api/v1/system/health`（Phase 1）。

所有脚本默认 dry-run，生产执行要求显式确认和操作日志。

## 12A. Phase 15 生产编排说明

- `docker-compose.prod.yml`：`postgres` / `redis` / `backend`（API）/ `worker`（Celery，含 LibreOffice + 中文字体）/ `frontend`（多阶段静态镜像：node build → nginx 托管 dist）/ `nginx`（入口，静态资源 + `/api` 反代）。无源码挂载、无开发热重载；`.env` 必须显式提供强随机 `JWT_SECRET` 与 `POSTGRES_PASSWORD`。
- Worker 镜像与 backend 共用 `backend/Dockerfile`，通过 `--target worker` 变体追加 LibreOffice 与 `fonts-noto-cjk`（Q19 收口：Office 转换在容器内真跑，本机不验证）。
- 前端生产镜像 `frontend/Dockerfile`：多阶段构建，产物仅 dist + nginx 配置，不含 node_modules 与源码。

## 13. 部署验收

1. 全新主机可通过 Compose 启动所有必需服务。
2. 数据库迁移、权限初始化、默认管理员创建成功。
3. 浏览器可登录并访问 Dashboard。
4. 上传 Word 后 API 快速返回，Worker 能生成 PDF。
5. PDF.js 可预览、下载和打印。
6. 重启 backend 后任务不丢失。
7. 生产镜像不含密钥、测试数据或调试开关。
8. 备份后可在隔离环境恢复并通过只读业务验收。
9. Nginx 不暴露存储目录和后端内部端口。
10. 监控能发现队列积压、转换失败和存储不可用。
