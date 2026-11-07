# TAMS 教学档案管理系统

Teaching Archive Management System —— 面向高校学院、教研室与教师的教学档案管理系统。
覆盖档案目录管理、责任管理、年度（学年）任务管理、文件版本管理、PDF 转换与预览、统计分析和后端强制的权限控制。

> 当前进度：**Phase 0-15 全部完成**（设计基线 → 项目初始化 → 数据库 → 认证权限 → 组织 → 人员角色 → 栏目 → 年度任务 → 档案 → 文件服务 → PDF 转换 → 预览打印 → 统计 Dashboard → 日志审计 → 测试加固 → 部署运维）。
> 设计基线见 [`docs/`](docs/README.md)，实施进度见 [`docs/roadmap.md`](docs/roadmap.md) 第 6 节。

## 技术栈

| 层次 | 选型 |
|---|---|
| 前端 | Vue 3 + Vite + TypeScript + Element Plus + Pinia + Vue Router + Axios |
| 后端 | FastAPI + SQLAlchemy 2.x + Alembic + Celery/Redis |
| 数据库 | PostgreSQL 16 |
| 文档转换 | LibreOffice headless（Worker 容器内，中文字体 fonts-noto-cjk） |
| 部署 | Docker Compose + Nginx |

## 目录结构

```text
backend/              FastAPI 应用（api / services / repositories / models / schemas / workers / core）
  migrations/         Alembic 迁移
  scripts/            init_db / cleanup_orphans / archive_logs
  tests/              pytest 用例（234+ 项；集成用例需 PostgreSQL）
frontend/             Vue 3 应用（api / stores / router / layouts / views / components / utils）
  e2e/                Playwright E2E 脚手架（主链路 + 越权反向，部署环境执行）
deployment/           Nginx 配置（开发版 / 生产版）
scripts/              backup.sh / restore.sh（数据库 + 存储备份恢复）
storage/              受控文件存储（original / pdf / temp / quarantine / archive / trash）
docs/                 设计基线文档
```

分层约束：`API -> Service -> Repository -> Model`。SQL 只允许出现在 Repository 或专用统计模块，Repository 不做权限决策。

## 环境要求

- Python 3.13（本地开发建议虚拟环境）
- Node.js 22
- PostgreSQL 16 与 Redis 7
- Docker 与 Docker Compose（生产部署必需）

## 生产部署（全新主机一键启动）

```bash
# 1. 准备环境变量（必须显式修改以下项后再启动）
cp .env.example .env
#   JWT_SECRET=<64+ 字符强随机串>
#   POSTGRES_PASSWORD=<强口令>
#   INITIAL_ADMIN_USERNAME / INITIAL_ADMIN_PASSWORD=<初始管理员>

# 2. 构建并启动全部服务（postgres/redis/backend/worker/beat/frontend/nginx）
docker compose -f docker-compose.prod.yml up -d --build

# 3. 数据库迁移与幂等初始化（43 权限 / 4 角色 / 25 配置 / 学年 / 初始管理员）
docker compose -f docker-compose.prod.yml exec backend python scripts/init_db.py

# 3.5（可选，演示环境）灌入真实业务栏目树：9 大类 + 85 表子栏目 + 组织 + 教师 + 任务
docker compose -f docker-compose.prod.yml exec backend python scripts/seed_demo.py --with-archives

# 4. 验收
#    - http://<host>/health 返回 alive
#    - http://<host>/api/v1/system/health 返回 db/redis/storage 状态
#    - 登录初始管理员（must_change_password=true，首登强制改密）
#    - 上传 docx → 秒级返回 pending → worker 生成 PDF → 预览/下载/打印
#    - 重启 backend 后任务不丢失（Redis 队列 + acks_late + 超时回收）
```

服务说明：

| 服务 | 镜像 | 职责 |
|---|---|---|
| backend | `backend/Dockerfile` target=api | FastAPI API |
| worker | 同镜像 target=worker（+LibreOffice+中文字体） | Celery 转换队列 |
| beat | 同 worker 镜像 | 周期任务：兜底投递/超时回收/孤儿清理 |
| frontend | `frontend/Dockerfile`（node build → nginx 托管 dist） | 静态 SPA |
| nginx | `deployment/nginx/nginx.prod.conf` | 入口：静态资源 + `/api` 反代，`/storage` 拒绝 |

本地开发版 `docker-compose.yml`（dev server + 源码挂载）保留，见下文「快速开始」。

## 备份与恢复

```bash
# 备份（pg_dump 自定义格式 + storage 卷 tar，保留最近 14 份）
BACKUP_KEEP=14 scripts/backup.sh

# 恢复（覆盖目标库与 storage 卷——先在隔离环境演练！）
scripts/restore.sh backups/db/tams-db-<ts>.dump backups/storage/tams-storage-<ts>.tar.gz
```

只读验收清单（`deployment.md` §13 第 8 条）：档案数核对 → 抽样文件 SHA-256 与
`archive_file.sha256` 一致 → 确认完整后再恢复写入。

## 日志归档

```bash
cd backend
python scripts/archive_logs.py                            # dry-run 报告
python scripts/archive_logs.py --retention-days 365 --execute
```

按 `created_at` 将超过保留期的操作/登录日志导出 JSONL 到 `storage/archive/logs/`
（随 storage 备份一并归档），`--execute` 时删除库中原行；归档字段集稳定
（Q22），冷热划分与保留期调整无需改模型。detail 沿用读侧兜底脱敏。

## 环境变量

完整样例见 [`.env.example`](.env.example)。敏感值（JWT Secret、数据库口令、对象存储密钥）只允许来自环境变量或 Secret Manager，禁止写入代码、镜像、文档和 `system_config` 配置表。

## 常用命令

| 位置 | 命令 | 说明 |
|---|---|---|
| backend | `pytest --cov=app` | 测试 + 覆盖率（本地阈值见 `pyproject.toml`，CI 80） |
| backend | `ruff check app tests scripts` | 静态检查 |
| backend | `mypy app` | 类型检查 |
| backend | `alembic upgrade head` | 应用迁移 |
| backend | `python scripts/cleanup_orphans.py` | 孤儿对象清理（默认 dry-run） |
| frontend | `npm run dev` | 开发服务器 |
| frontend | `npm run build` | 类型检查并构建 |
| frontend | `npm run test` | Vitest 单测 |
| frontend | `npm run test:e2e` | Playwright E2E（需完整栈） |

## 文档

设计基线文档位于 [`docs/`](docs/README.md)，任何新表、新权限、新端点或新路由都应先更新设计再改代码。
