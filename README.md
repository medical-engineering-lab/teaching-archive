# TAMS 教学档案管理系统

Teaching Archive Management System —— 面向高校学院、教研室与教师的教学档案管理系统。
覆盖档案目录管理、责任管理、年度（学年）任务管理、文件版本管理、PDF 转换与预览、统计分析和后端强制的权限控制。

> 本仓库是**不含业务数据的空系统代码**：只包含源代码、空表模板、数据库迁移与自动化测试，
> 不含用户账号、业务档案、上传附件、真实口令或部署记录。首次初始化后需自行配置栏目与组织。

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
backend/
  app/                 FastAPI 应用（api / core / models / repositories / schemas / services / workers）
  migrations/versions/ Alembic 迁移（0001 ~ 0070）
  scripts/             初始化与模板工具（init_db / build_* / db_transfer_json / set_form37_* 等）
  templates/category/  栏目空表模板（docx）
  tests/               pytest 用例
frontend/
  src/                 Vue 3 源码（api / components / composables / router / stores / utils / views）
  public/help/         系统内置帮助文档（4 份 docx，供前端「帮助下载」使用）
  e2e/                 Playwright E2E 脚手架
deployment/nginx/      Docker Compose 挂载的 Nginx 配置（nginx.conf / nginx.prod.conf）
docker-compose.yml      本地开发编排
docker-compose.prod.yml 生产编排
.env.example            环境变量模板（复制为 .env 并修改后再启动）
```

分层约束：`API -> Service -> Repository -> Model`。SQL 只允许出现在 Repository 或专用统计模块，Repository 不做权限决策。

## 环境要求

- Python 3.13（本地开发建议虚拟环境）
- Node.js 22
- PostgreSQL 16 与 Redis 7
- Docker 与 Docker Compose（容器部署必需）

## 快速启动（Docker Compose）

```bash
# 1. 准备环境变量（必须显式修改标了「必改」的项）
cp .env.example .env
#   POSTGRES_PASSWORD / JWT_SECRET(>=32 位随机串) / INITIAL_ADMIN_PASSWORD
#   CORS_ORIGINS（浏览器实际访问地址，须与实际端口一致）
#   COOKIE_SECURE=True（HTTPS）或 ALLOW_INSECURE_HTTP=true（内网明文 HTTP，二选一否则后端无法启动）

# 2. 构建前端 dist（dist/ 不入库，frontend/Dockerfile 直接 COPY dist，因此必须先构建；需 Node.js 22）
cd frontend && npm install && npm run build && cd ..

# 3. 构建并启动全部服务（postgres/redis/backend/worker/beat/frontend/nginx）
docker compose -f docker-compose.prod.yml up -d --build

# 4. 应用数据库迁移（70 个 Alembic 迁移，建表；init_db.py 不建表，不可跳过）
docker compose -f docker-compose.prod.yml exec backend alembic upgrade head

# 5. 幂等初始化（72 权限 / 5 角色 / 22 配置 / 学年 / 初始管理员）
docker compose -f docker-compose.prod.yml exec backend python scripts/init_db.py

# 6. 验收
#    - /health 返回 alive
#    - /api/v1/system/health 返回 db/redis/storage 状态
#    - 登录初始管理员（must_change_password=true，首登强制改密）
#    - 上传 docx → 返回 pending → worker 生成 PDF → 预览/下载/打印
```

初始化后栏目、档案、表单实例均为空，需按实际业务在「系统配置」中建立栏目、组织与任务。

服务说明：

| 服务 | 镜像 | 职责 |
|---|---|---|
| backend | `backend/Dockerfile` target=worker（覆盖 CMD 为 API，含 LibreOffice） | FastAPI API |
| worker | 同镜像 target=worker（+LibreOffice+中文字体） | Celery 转换队列 |
| beat | 同 worker 镜像 | 周期任务：兜底投递/超时回收/孤儿清理 |
| frontend | `frontend/Dockerfile`（node build → nginx 托管 dist） | 静态 SPA |
| nginx | `deployment/nginx/nginx.prod.conf` | 入口：静态资源 + `/api` 反代，`/storage` 拒绝 |

本地开发版 `docker-compose.yml`（dev server + 源码挂载）使用 `deployment/nginx/nginx.conf`。

## 环境变量

完整样例见 [`.env.example`](.env.example)。敏感值（JWT Secret、数据库口令、对象存储密钥）只允许来自环境变量或 Secret Manager，禁止写入代码、镜像与文档。

## 常用命令

| 位置 | 命令 | 说明 |
|---|---|---|
| backend | `pytest` | 单元测试与契约测试 |
| backend | `ruff check app tests` | 静态检查 |
| backend | `mypy app` | 类型检查 |
| backend | `alembic upgrade head` | 应用数据库迁移 |
| backend | `python scripts/init_db.py` | 幂等初始化权限、角色、配置与初始管理员 |
| frontend | `npm run dev` | 开发服务器 |
| frontend | `npm run build` | 类型检查并构建 |
| frontend | `npm run test` | Vitest 单测 |
| frontend | `npm run test:e2e` | Playwright E2E（需完整栈） |
