# TAMS 项目交接说明

## 当前生产版本

- 交接代码提交：`413fdcd6761394b31ab32428725206d73d573276`（413fdcd）
- 部署日期：2026-10-24
- Alembic head：`0065_form_field_options`
- 前端生产资源：`index-DftUtyXo.js`
- 本包按当前生产部署代码生成。

## 已包含

- 后端源码、数据库迁移、运维与业务脚本、测试
- 前端源码、`package-lock.json`
- 生产可直接使用的 `frontend/dist`
- worker / PDF 构建所需字体（宋体、楷体、Times New Roman）
- `教学档案纵表格式(85).docx` 权威原表
- Docker Compose、Nginx、部署配置和项目文档
- 最近 Phase 208 / 209 实施与部署记录

## 未包含

- `.git` 历史（原仓库存在历史对象损坏，未放入包）
- 任何 `.env`、密钥、数据库导出
- 生产存储、用户上传文件、业务数据
- `node_modules`、Python 虚拟环境、测试缓存和旧部署包

## 本地启动

```powershell
cd frontend
npm ci
npm run build

cd ..\backend
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

环境变量参考根目录 `.env.example`，部署步骤参考 `DEPLOY.txt` 和 `docker-compose.prod.yml`。

## 注意事项

- 前端生产镜像直接复制 `frontend/dist`，服务器不会执行 npm build；改前端源码后必须本地重新构建。
- 后端 worker 镜像需要字体文件，本包已包含。
- 数据库结构以 `backend/migrations/versions` 为准；上线前需单独迁移数据库。
- 本机无 PostgreSQL 时，全量测试有 9 条既有的 `ConnectionRefused` 基线失败。
- 生产 `.env`、数据库和存储文件必须单独迁移，不在代码包内。

## 当前关键业务口径

- 手动上传建档未提交：关闭手动建档详情时提示并物理删除草稿。
- “我维护的档案”里的项目档案：关闭详情只关闭，不触发手工草稿删除。
- 维护档案撤销：整档物理删除，不再产生 `void` 维护档案。
- 项目档案撤销配置：只撤配置，项目档案本体保留。
- 已归档 / 已撤销项目记录：具备权限的教研 / 学院管理员可删除记录。
