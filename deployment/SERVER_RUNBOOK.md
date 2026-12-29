# 服务器运行手册（TAMS @ 10.100.3.5）

> 部署日期：2026-12-07 · 部署人：WorkBuddy（远程） · 形态：Docker Compose

## 一、这台机器上有什么

| 项 | 值 |
|---|---|
| 主机 | `10.100.3.5`（Ubuntu 26.04.1 LTS，64 核 / 123G 内存） |
| 项目目录 | **`/data/tams`**（源码 + `.env` + 部署包） |
| 访问地址 | **http://10.100.3.5** （80 端口，HTTP 明文） |
| Docker 数据 | `/data/docker`（`data-root` 已改到 3.3T 的 /data 分区） |
| 数据卷 | `tams-prod_postgres-data` / `tams-prod_redis-data` / `tams-prod_storage-data` |
| 镜像 | `tams-backend:latest` / `tams-worker:latest` / `tams-frontend:latest` + `postgres:16-alpine` / `redis:7-alpine` / `nginx:1.27-alpine` |
| 初始管理员 | `GM`（沿用迁移过来的口令，**请立即改**） |

启动的 7 个容器：`nginx`（80 入口）、`frontend`（静态 dist）、`backend`（uvicorn）、
`worker`（Celery + LibreOffice）、`beat`（周期任务）、`postgres`、`redis`。

## 二、日常命令（都在 `/data/tams` 下执行）

```bash
cd /data/tams

# 状态 / 日志
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml logs -f backend
docker compose -f docker-compose.prod.yml logs --tail 100 worker

# 重启单个服务
docker compose -f docker-compose.prod.yml restart backend

# 全部停止 / 启动（数据卷不受影响）
docker compose -f docker-compose.prod.yml down
docker compose -f docker-compose.prod.yml up -d
```

## 三、数据库备份（强烈建议加进 crontab）

`sudo crontab -e` 加一行（每天 2:30，保留 14 天）：

```cron
30 2 * * * cd /data/tams && docker compose -f docker-compose.prod.yml exec -T postgres \
  pg_dump -U tams -d tams -Fc > /data/backup/tams-$(date +\%F).dump && \
  find /data/backup -name 'tams-*.dump' -mtime +14 -delete
```

恢复：`docker compose exec -T postgres pg_restore -U tams -d tams --clean < 备份文件`

## 四、升级（换了新代码之后）

```bash
# 1) 把新的 backend/ 与 frontend/dist/ 覆盖到 /data/tams（保持 .env 不动）
# 2) 重建镜像并滚动重启
cd /data/tams
docker compose -f docker-compose.prod.yml build backend worker frontend
docker compose -f docker-compose.prod.yml up -d
# 3) 有新迁移时
docker compose -f docker-compose.prod.yml run --rm -e PYTHONPATH=/app backend alembic upgrade head
```

## 五-1、上传附件报 PermissionError（2026-12-18 已修）

现象：文件材料点「上传文件」→ 页面弹「服务端内部错误 (PermissionError)」，
后端日志 `PermissionError: [Errno 13] Permission denied: '/data/storage/form-attachments/...'`。

原因：部署时把本机 88M 存储包用 `docker run --user 0 ... cp -a` 灌进 `storage-data` 卷，
属主带成了宿主机的 `1001:1001`（ningziyu），而容器里 backend/worker 以 `tams(10001:10001)` 运行。

修复（**灌完存储必须执行**）：

```bash
docker run --rm --user 0 --entrypoint sh -v tams-prod_storage-data:/dst \
  tams-backend:latest -c "chown -R 10001:10001 /dst"
# 验证：docker compose exec backend touch /data/storage/form-attachments/.perm-check
```

## 五、几个必须知道的坑

1. **明文 HTTP 的妥协**：`.env` 里 `COOKIE_SECURE=False` + `ALLOW_INSECURE_HTTP=true`。
   生产默认强制 Secure Cookie，而 Secure Cookie 在 HTTP 下不会被浏览器回传，会导致
   「登录成功但点什么都没反应」（CSRF 拿不到令牌）。等有域名/证书后，改回
   `COOKIE_SECURE=True`、`ALLOW_INSECURE_HTTP=false` 并让 nginx 上 TLS。
2. **CORS_ORIGINS 必须与实际访问地址一致**（当前 `http://10.100.3.5`）。换域名/加端口要同步改，
   否则所有写请求报「请求来源不被允许」。
3. **字体**：镜像里已装宋体/楷体/Times New Roman（`backend/fonts/`），构建期 `fc-match` 会断言；
   缺字体时**构建直接失败**，这是刻意的（不能让 Noto 顶替，学校验收不认）。
4. **首次 PDF 转换慢是正常的**：worker 冷启动要拉起 LibreOffice，一份文档 5–60 秒，之后走缓存。

## 六、部署时的关键决策记录

- **数据搬迁**：`backend/scripts/db_transfer_json.py`（导出/导入）。本机 `pg_dump` 连不上 socket，
  改用 asyncpg 全表 JSON；导入前用 `session_replication_role=replica` 绕外键、导入后回填序列。
  共 44 表 / 5420 行，`archive=179`、`archive_category=105`、`sys_user=26` 与源库逐表核对一致。
- **补了一条缺失的迁移** `0068_department_kind`：`department.kind`（Phase 307）当年是直接改库加的，
  没有迁移文件 —— 任何全新库都会在部门/组织查询时报 `column does not exist`。
- **前端产物**：仓库 `frontend/dist` 是 11-01 的旧构建，服务器上的 dist 取自本机
  `/opt/tams/dist`（`index--Z35quKV.js`，Phase 343 全站分页统一那版）。
- **Docker Hub 直连不可用**，走了镜像加速 `docker.m.daocloud.io` / `docker.1ms.run`
  （写在 `/etc/docker/daemon.json`）。
