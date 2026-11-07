# Phase 61：修复「恢复档案撞编号」+ 整个程序的结构优化（Agent 施工方案）

> 范围：**整个程序**（后端 128 文件 / 43,312 行，前端 109 文件 / 26,238 行，docs 71 篇）。
> 原则：**先修 bug，再拆结构；行为不变、接口路径不变、数据不动；一步一交付、一步一部署。**
> 铁律：docs 先行 / 每步跑门禁 / **部署必须重启 nginx**。

---

## 0. 本次要修的具体问题（证据已核实）

现场：教研管理员在「在线填报」页看到两条红色报错。

```
POST /api/v1/archives/86/restore                      ← 恢复一条已删除档案
UPDATE archive SET deleted_at = NULL WHERE archive.id = 86
→ duplicate key value violates unique constraint "uq_archive_no"
  DETAIL: Key (archive_no)=(M-C-JX-R-JX-RJ-S1-1-202600-12314) already exists.
```

时间线（北京时间，证据取自 `docker logs tams-prod-backend-1` 与 `operation_log`）：

| 时间 | 谁 | 动作 | 结果 |
|---|---|---|---|
| 10-04 17:15 | GM | CREATE 档案 86（编号 …-12314） | OK |
| 10-04 17:42 | GM | DELETE 档案 86（软删） | OK |
| 10-05 08:37 | 教研管理员 | CREATE 档案 **101（同一编号）** | OK |
| 10-05 09:22 | 院系管理员 | 101 审核通过 → 已归档 | OK |
| **10-05 20:31:14 / 20:31:19** | — | `POST /archives/86/restore` ×2 | ❌ **500 重复键** |
| **10-05 20:31:24** | 院系管理员 | PURGE 档案 86 | OK（冲突自愈） |

**三层问题，必须分开修：**

| # | 问题 | 层 |
|---|---|---|
| **A** | `restore_archive` **没做编号可用性校验**，直接 `deleted_at=None` → 撞 DB 部分唯一索引 `uq_archive_no`（仅对 `deleted_at IS NULL` 生效） | 领域校验缺失 |
| **B** | `IntegrityError` 没有映射：走 `handle_unexpected_error` → 500，且**把 SQLAlchemy/asyncpg 原文（含 SQL 与绑定参数）回给前端** | 错误映射 |
| **C** | 同一个错误**弹两次**：`api/http.ts` 拦截器 `notifyError()` + 组件 `catch` 里又 `ElMessage.error()` | 前端提示 |
| **D**（附加发现） | 生产 `/root/tams-prod/.env` 里 **`ENVIRONMENT=development`** → `/docs`、`/openapi.json` 对外可见、dev 来源白名单生效、`is_production=False` 影响 Cookie Secure 等 | 环境配置 |

> **P0-0 一条命令先判定 B 的严重度**（施工前跑）：
> ```bash
> docker exec tams-prod-backend-1 python -c "from app.core.config import get_settings as g;print(g().DEBUG, g().ENVIRONMENT)"
> curl -s -i -X POST http://127.0.0.1/api/v1/archives/999999/restore -H 'Authorization: Bearer <token>' | head -20
> ```
> 若响应里出现 `str(exc)` 原文 → 说明外泄路径必须修（无论 DEBUG 取值）。

---

## 1. 总原则（agent 必须遵守）

1. **行为不变优先**：接口路径、请求/响应字段名、错误码语义、业务口径**一律不变**。
2. **先建安全网，再动手搬代码**：没有"行为不变"的判据就不许拆（见 §7）。
3. **拆文件用 facade 重导出**：模块名与函数名保持不变 → 调用方零改动。
   > `archive_service` 目前被引用 **295 处**，直接改 import 路径 = 改动面爆炸，**禁止**。
4. **一次只动一个域**，独立门禁 + 独立部署 + 独立回滚。
5. **不顺手改业务逻辑**：重构 PR 里只允许"移动 + 重导出 + 类型注解"，不允许改条件/分支/口径。
6. **大文件拆分不与 bug 修复混在同一个 PR**。

---

## 2. 现状体检（实测）

| 维度 | 数值 |
|---|---|
| 后端 `app/**.py` | 128 文件 / **43,312 行** |
| 后端 `tests/**.py` | 47 文件 / 14,277 行 |
| 前端 `src/**` | 109 文件 / **26,238 行** |
| docs | 71 篇 md |
| 门禁基线 | pytest **610 passed** / 9 条本机无 PG 环境红 / ruff 全绿 / **mypy 19 条历史欠债**；vue-tsc 0 / eslint 0 / vitest **170 passed** |

**后端最大的文件（拆分目标）**

| 文件 | 行数 |
|---|---|
| `services/maintenance_chain_service.py` | **5,836** |
| `services/archive_service.py` | **3,387** |
| `services/task_service.py` | 2,717 |
| `services/form_service.py` | 1,509 |
| `services/user_service.py` | 1,213 |
| `api/v1/endpoints/maintenance.py` | 1,121 |
| `repositories/statistics_repository.py` | 961 |

**前端最大的文件（拆分目标）**

| 文件 | 行数 |
|---|---|
| `views/ArchivesView.vue` | **2,328** |
| `components/MyMaintenancePanel.vue` | 1,174 |
| `api/maintenance.ts` | 1,040 |
| `components/ProjectArchiveBoard.vue` | 919 |
| `views/UsersView.vue` | 917 |
| `components/MaintenanceConfigPanel.vue` | 866 |

**已确认的重复逻辑（低风险、先清）**

| 重复点 | 位置 | 处理 |
|---|---|---|
| 「一张表一行」按 `form_instance_id` 去重 | **4 处**：`ArchivesView.vue:772`、`ArchiveDetailDialog.vue:37`、`MyMaintenancePanel.vue:124`、`TaskCenterView.vue:193` | 抽 `utils/archiveTableList.ts` |
| 图片 vs PDF 预览分流 | `utils/preview.ts` 已抽，但 `ArchivesView`（compareA/B）、`TeacherBasicInfoView` 仍各自判断 | 全部改用 `isImagePreview()` |
| 错误提示 | 拦截器 + 组件 catch 双弹（§P0-3） | 统一单出口 |
| 编号唯一性校验 | 只在 create 侧调用（`_ensure_archive_no_available` @1034/1628），restore/改号漏 | 抽单一入口（§P1-3） |

---

## 3. P0：修 bug（**第一个 PR，先上这个**）

### P0-1 恢复前校验编号（复用现成函数）

**文件**：`backend/app/services/archive_service.py` → `restore_archive`（约 2756 行）
在 `archive_repository.restore(...)` **之前**插入：

```python
    config = await _config(session)
    await _ensure_archive_no_available(
        session,
        archive_no=archive.archive_no,
        college_id=archive.college_id,
        duplicate_scope=config.get(CONFIG_KEYS["archive_no_duplicate_scope"]),
        exclude_archive_id=archive.id,          # 排除自己（它现在 deleted，本不参与唯一）
    )
```

并把 `_ensure_archive_no_available` 的报错**说清是谁占了**（便于用户处理）：

```python
    if existing is not None:
        raise conflict(
            f"档案编号 {archive_no} 已被「{existing.name}」占用（#{existing.id}）；"
            "请先处理那条档案（作废 / 删除）或改用新编号后再恢复",
            ErrorCode.DUPLICATE_KEY,          # 409，已有码
        )
```

**验收**：构造「一活一删同号」数据 → 调 restore → **409 + 人话文案**（不再 500），且 86 的 `deleted_at` 保持不变。

### P0-2 兜底：`IntegrityError` → 409，且不再外泄 DB 原文

**文件**：`backend/app/core/exceptions.py`

```python
from sqlalchemy.exc import IntegrityError

    @app.exception_handler(IntegrityError)
    async def handle_integrity_error(request: Request, exc: IntegrityError) -> JSONResponse:
        """唯一/外键等数据约束冲突：转 409，**不回显数据库原文**（含 SQL 与绑定参数）。"""
        pgcode = getattr(getattr(exc, "orig", None), "pgcode", None)
        logger.warning(
            "integrity_error",
            extra={"route": request.url.path, "pgcode": pgcode,
                   "request_id": request_id_var.get()},
            exc_info=True,                    # 细节只进日志
        )
        if pgcode == "23505":                 # unique_violation
            return JSONResponse(status_code=409,
                content=error_body(ErrorCode.DUPLICATE_KEY, "数据已存在（唯一约束冲突），请刷新后重试"))
        return JSONResponse(status_code=409,
            content=error_body(ErrorCode.CONFLICT, "数据约束冲突，请检查后重试"))
```

同时收紧 500 的文案（**任何环境**都不回显 `str(exc)`）：

```python
    @app.exception_handler(Exception)
    async def handle_unexpected_error(...):
        logger.exception("unhandled_error", extra={...})   # 堆栈只进日志
        message = f"服务内部错误（{type(exc).__name__}）"     # 恒定，不含 SQL / 参数
        # 需要调试细节时：仅 development 下放 data={"detail": str(exc)}，且必须在文档里标注
```

**验收**：`POST /archives/86/restore`（同号冲突）→ **409 + `40901` + 人话**；日志里仍有完整堆栈。

### P0-3 前端「一个错误只弹一次」

**规则**：**谁离用户近谁弹** —— 采用「拦截器弹 + 组件不弹」，组件只做业务分支。

**文件**：`frontend/src/api/http.ts`（保持现状：非 401 且非 `silent` → `notifyError`）+ 各调用方
把「恢复/删除/提交」这类**需要自定义文案**的调用方 catch 改成：

```ts
try {
  await restoreArchive(id)
  ElMessage.success('已恢复')
} catch (err) {
  // 提示已由 http 拦截器统一弹出，这里只做「失败后不刷新列表」等业务处理
  if (!isHandledByInterceptor(err)) ElMessage.error(...)
}
```
具体做法（择一，写进 PR 说明）：
- **A（推荐）**：调用方一律不再 `ElMessage.error(err.message)`，改为依赖拦截器；需要自定义文案时给请求加 `silent: true` 并自行提示。
- B：拦截器去掉 `notifyError`，全部由调用方提示（改动面大，不推荐）。

**验收**：触发同一次失败 → **只出现 1 条**提示。

### P0-4 生产环境配置对齐

**文件**：服务器 `/root/tams-prod/.env`（**不进代码库**）+ `docs/DEPLOY.txt` 记录

```
ENVIRONMENT=production
DEBUG=false
```
（`is_production=True` 会关掉 `/docs`、`/openapi.json`，并让 Cookie Secure 生效 —— **改完必须回归登录/预览**，因为 `COOKIE_SECURE` 在 http 直连下可能导致 Cookie 不下发。）

**验收**：`curl -o /dev/null -w '%{http_code}' http://112.124.62.53/docs` → 404；登录、预览、下载全部正常。

---

## 4. P1：低风险结构优化（行为不变，可独立 PR）

### P1-1 前端「一张表一行」去重抽成 util（4 处 → 1 处）

**新增** `frontend/src/utils/archiveTableList.ts`：

```ts
export interface VersionLike {
  id: number
  form_instance_id?: number | null
  file_name?: string | null
  version_no?: number | null
}

/**
 * 「表格清单」口径：一张表一行。
 * 同一张表（form_instance_id）可能被重新生成多版 → 只留最新一版；
 * 没有实例的手工上传行按文件名兜底去重。
 */
export function dedupeByFormInstance<T extends VersionLike>(versions: T[]): T[] {
  const seen = new Set<string>()
  const out: T[] = []
  for (const row of versions) {
    const key = row.form_instance_id ? `i${row.form_instance_id}` : `f${row.file_name || row.id}`
    if (seen.has(key)) continue
    seen.add(key)
    out.push(row)
  }
  return out
}
```

替换 4 处：`ArchivesView.vue` / `ArchiveDetailDialog.vue` / `MyMaintenancePanel.vue` / `TaskCenterView.vue`
**验收**：4 个页面的表格清单行数与替换前**逐一相同**（用同一条档案对比截图或 console 输出）。

### P1-2 预览分流统一

把 `ArchivesView`（compareA/B）、`TeacherBasicInfoView` 的图片判断换成 `isImagePreview()`；
`PdfViewer` 使用点全部确认：**图片必经 `<img>`**（原因：`X-Frame-Options` 会挡 iframe 兜底，见 `docs/phase60` §8）。

### P1-3 后端「编号唯一性」单一真源

抽出 `backend/app/services/archive_no_guard.py`：

```python
async def ensure_archive_no_available(session, *, archive_no, college_id,
                                      duplicate_scope, exclude_archive_id=None) -> None:
    """编号唯一性唯一入口：create / restore / 改编号 三处共用（消除口径漂移）。"""
```
- create 侧两处（`archive_service.py:1034 / 1628`）改为调用它；
- restore 侧（P0-1）也调它；
- **顺带记录已知口径差异**：DB 索引 `uq_archive_no` 是 **GLOBAL**，而服务层支持 `archive.archive_no_duplicate_scope=COLLEGE` → 该配置在 DB 层**没有被强制**。方案里**先只写注释 + 测试**，不动索引（动索引需要产品确认，见 §9 风险）。

### P1-4 错误码 ↔ 前端文案一致性

- 后端 `app/core/errors.py::ErrorCode` 与前端 `utils/error-message.ts` 做**对齐检查脚本**（`scripts/check_error_codes.py`）：枚举后端码，断言前端至少有兜底映射；
- 新增 `40901` 的专用文案：「数据已存在，请刷新后重试」。

---

## 5. P2：大文件拆分（facade 策略，逐域交付）

**统一手法**：原文件变**门面**，实现搬到子包，**显式重导出**（不要 `import *`）。

```python
# backend/app/services/archive_service.py（拆后：只剩门面）
"""档案领域服务门面 —— 保持既有 import 路径与函数名，实现见 app/services/archive/*。"""
from app.services.archive.access import (            # noqa: F401
    can_delete, can_edit, can_purge, can_restore, can_view, visibility_clauses,
)
from app.services.archive.lifecycle import (         # noqa: F401
    delete_archive, purge_archive, request_amend, restore_archive,
    review_archive, submit_amend, submit_archive,
)
# …其余分组按同法显式重导出

__all__ = [ ... ]                                     # 与原公开面一一对应
```

**后端拆分顺序（依赖从少到多）**

| 顺序 | 目标文件 | 拆成 | 关键边界 |
|---|---|---|---|
| 1 | `archive_service.py` 3,387 | `services/archive/{access,validation,serialization,query,lifecycle,versions,attachments,grants}.py` | 权限/校验/装配/查询/生命周期/版本/附件/授权 |
| 2 | `task_service.py` 2,717 | `services/task/{query,submit,review,recalc,forms}.py` | 保持 `recalculate_task` 公开 |
| 3 | `maintenance_chain_service.py` 5,836 | `services/maintenance/{project,assignment,item,submit,archive,direct}.py` | 先切「项目/配置」两块（最大头） |
| 4 | `form_service.py` 1,509 / `user_service.py` 1,213 | 各自 `*/` 子包 | 表单实例 / 人员与权限 |
| 5 | `repositories/statistics_repository.py` 961 / `endpoints/maintenance.py` 1,121 | 按域拆 | 端点只做 IO，业务留 service |

**前端拆分顺序**

| 顺序 | 目标 | 拆成 |
|---|---|---|
| 1 | `ArchivesView.vue` 2,328 | `views/archives/ArchiveListView.vue` + `components/ArchiveDetailDrawer.vue` + `composables/{useArchiveList,useArchiveDetail,useArchiveCompare,useArchivePreview}.ts` |
| 2 | `MyMaintenancePanel.vue` 1,174 / `ProjectArchiveBoard.vue` 919 / `MaintenanceConfigPanel.vue` 866 | 各抽 `composables/use*.ts`（加载/提交/校验）+ 子弹窗组件 |
| 3 | `api/maintenance.ts` 1,040 | `api/maintenance/{project,assignment,item,self}.ts` + `api/maintenance/index.ts` barrel 重导出（**调用方零改动**） |

**每个拆分 PR 的硬性验收**
1. 被拆文件行数下降 ≥ 70%，且**新文件单文件 ≤ 800 行**；
2. `git diff --stat` 里**只有移动与重导出**（用 `--color-moved` 复核，逻辑行改动必须为 0）；
3. 门禁全绿 + 路由快照一致（§7）；
4. 部署后按 §8 的 3 条线上验收跑通。

---

## 6. P3：工程化治理（可选，按需排期）

1. **清 mypy 19 条历史欠债**（逐条，都是小改）：
   `system_config_repository.py:104`、`system_config_service.py:149`、`task_service.py:537/1719/1761/1934/1971/1972`、`archive_service.py:1985/2631`、`form_pdf_service.py:528/532`、`maintenance_chain_service.py:191/193/4632`、`review_grants.py:69/70/71`。
2. **打开 CI**：`.github/workflows/ci.yml` 已存在（含 postgres/redis service），补 `vue-tsc / eslint / vitest / vite build` 与 `scripts/` 的 ruff。
3. **docs 目录整理**：71 篇 `phaseNN-*.md` → `docs/archive/`，`docs/README.md` 做索引（含"当前有效口径"入口：`phase57/59/60`）。
4. **加自动校验脚本**：路由快照、错误码↔文案、`alembic` 单头检查。

---

## 7. 安全网：拆之前必须先建（**顺序不能反**）

| 安全网 | 文件 | 作用 |
|---|---|---|
| **路由清单快照** | `backend/tests/test_route_inventory.py` + `tests/snapshots/routes.json` | 枚举 `app.routes` 的 `(path, methods)` 存盘；重构后必须**逐字一致**（防接口被搬没/改路径） |
| **关键端点响应字段快照** | 扩 `tests/test_archives.py` | `archives` 的 list/detail/submit/review/restore/purge 六个端点，断言顶层字段名集合不变 |
| **前端组件契约** | 扩 `frontend/src/**/*.spec.ts` | 表格清单行数、预览分流、按钮可见性（已有 170 条，补 archives 相关） |
| **DB 唯一索引回归** | `tests/test_archives.py` | 新增「一活一删同号 → restore 必须 409」用例（P0-1） |

```python
# tests/test_route_inventory.py 骨架
def test_route_inventory_snapshot() -> None:
    import json
    from pathlib import Path
    from app.main import app

    routes = sorted(
        (r.path, tuple(sorted(getattr(r, "methods", []) or [])))
        for r in app.routes
        if str(getattr(r, "path", "")).startswith("/api/")
    )
    snap = json.loads(Path("tests/snapshots/routes.json").read_text(encoding="utf-8"))
    assert routes == [tuple(x) for x in snap], "路由清单变了：确认是否有意为之，再更新快照"
```

---

## 8. 每步的固定门禁 / 部署 / 验收

**门禁**
```powershell
cd D:\work\jaioxuedangan\backend
.venv\Scripts\python.exe -m ruff check app tests scripts
.venv\Scripts\python.exe -m mypy app        # 基线 19 条，只允许减少
.venv\Scripts\python.exe -m pytest -q       # 基线 610 passed + 9 条无 PG 环境红

cd D:\work\jaioxuedangan\frontend
npx vue-tsc --noEmit ; npx eslint . ; npx vitest run ; npx vite build
```

**部署（三步缺一不可）**
```powershell
cd D:\work\jaioxuedangan
backend\.venv\Scripts\python.exe scripts\make_deploy_package.py
# scripts/_deploy_probe.py: 上传 → tar 解包 → up -d --build backend worker beat frontend
# ★ 容器重建后必须：docker compose -f docker-compose.prod.yml restart nginx
curl -s -o /dev/null -w 'home=%{http_code}\n' http://127.0.0.1/
curl -s -o /dev/null -w 'health=%{http_code}\n' http://127.0.0.1/api/v1/system/health
```

**线上验收（每步都跑这 3 条）**
1. `scripts/_verify_fixes.py`（组织树 parent_id / 编辑表格指定实例 / 预览头 / SSE）
2. `scripts/_verify_sse.py`（SSE 端到端 + 跨范围不收）
3. 本步专属：如 P0 用「一活一删同号 → 恢复必须 409」

---

## 9. 风险与回滚

| 风险 | 说明 | 对策 |
|---|---|---|
| 拆文件改坏行为 | 移动代码时顺手改逻辑 | 用 §7 快照 + `git diff --color-moved` 复核；一个 PR 只搬一个域 |
| 循环导入 | facade 与子模块互相引用 | 子模块只依赖 `repositories` / `schemas`，**禁止**互相 import；公共工具放 `services/archive/_shared.py` |
| `import *` 隐患 | 掩盖真实公开面、mypy 失效 | **显式重导出 + `__all__`** |
| DB 索引与配置口径不一致（`uq_archive_no` GLOBAL vs 配置 COLLEGE） | 改索引会影响存量数据 | **本阶段不动索引**，只写注释 + 测试；要动先出数据评估（同号存活记录数） |
| `ENVIRONMENT=production` 改动 | Cookie Secure / docs 关闭可能影响登录 | 单独一次部署 + 立刻回归登录/预览/下载；异常可秒回滚 `.env` |
| 大重构期间线上 bug | 重构 PR 与紧急修复冲突 | 每步都可独立回滚（facade 保留旧入口 → 回滚 = 还原一个 commit） |

---

## 10. 交付节奏建议

| PR | 内容 | 预估 | 是否必须 |
|---|---|---|---|
| **#1** | **P0**：restore 校验 + IntegrityError 映射 + 前端单弹 + 生产 ENVIRONMENT | 半天 | ✅ 先上 |
| **#2** | §7 安全网（路由快照 + 端点字段快照 + restore 回归用例） | 半天 | ✅ 拆之前必须 |
| **#3** | P1：去重 util / 预览分流 / 编号唯一单一入口 / 错误码对齐 | 1 天 | ✅ |
| **#4** | P2-1：`archive_service` → `services/archive/*` + facade | 1–1.5 天 | ✅ |
| **#5** | P2-2：`ArchivesView.vue` → 列表页 + DetailDrawer + composables | 1–1.5 天 | ✅ |
| **#6** | P2-3：`task_service` / `maintenance_chain_service` 拆分 | 2–3 天 | 建议 |
| **#7** | P3：mypy 清零 + CI 打开 + docs 整理 | 1 天 | 建议 |

**每个 PR 都遵守**：改完 → 门禁 → 打包 → 部署（含 restart nginx）→ 3 条线上验收 → 记录到 `docs/`。

---

## 11. 实施记录：PR #1（P0 四项，2026-10-05，**未部署**）

### P0-1 恢复前校验编号 ✅

`backend/app/services/archive_service.py`：

- `_ensure_archive_no_available` 加 `action_hint: str = ""`，报错带占用者：
  `档案编号 M-…-12314 已被「同号那份」占用（#101）` + 场景提示（`，请改用其它编号` / `；请先处理那条档案（作废 / 删除）或改用新编号后再恢复`），
  错误码仍是 `DUPLICATE_KEY(40901)` → **409**。
- `restore_archive`：在 `can_restore` 之后、`archive_repository.restore(...)` **之前**取 `_config(session)`
  并调 `_ensure_archive_no_available(..., exclude_archive_id=archive.id, action_hint=...)`。

### P0-2 IntegrityError → 409，且不再外泄 SQL ✅

`backend/app/core/exceptions.py`：

- 新增 `@app.exception_handler(IntegrityError)`：`pgcode == "23505"` → **409 + 40901**「数据已存在（唯一约束冲突），请刷新后重试」；
  其它约束冲突 → **409 + 40900**；`pgcode` 与完整堆栈**只进日志**（`integrity_error` + `request_id`）。
  ⚠ **2026-10-05 晚修正**：本项目驱动是 **asyncpg，它只有 `sqlstate`、没有 psycopg2 的 `pgcode`**
  （实测 `asyncpg.exceptions.UniqueViolationError.sqlstate == "23505"`）→ 原来按 `pgcode` 取时恒为 `None`，
  40901 分支是**死代码**、假异常测试也因此"假通过"。现改为 `getattr(orig,"pgcode",None) or getattr(orig,"sqlstate",None)`，
  假异常改设 `sqlstate`，并新增驱动守卫 `test_asyncpg_unique_violation_exposes_sqlstate`。
- 收紧 500：`message` 恒为 `服务内部错误（<ExceptionType>）`，**任何环境都不再回显 `str(exc)`**；
  开发环境额外把原文放 `data.detail`（前端 `message` 不变），`is_production` 时 `data=None`。

### P0-3 前端「一个错误只弹一次」 ✅

**采用方案 A 的变体**：不删调用方提示，而是让**调用方也走同一个去重入口** —— `utils/notify.ts::notifyError`
已是「同文案 1.2s 内只弹一次」，拦截器与页面提示同源后，一次失败自然只剩一条；
且页面本地抛错（无拦截器）时提示能力不变（符合总原则「行为不变」）。

- 25 个业务文件把 `ElMessage.error(` 换成 `notifyError(`（`utils/notify.ts` 自身保留），并补
  `import { notifyError } from '@/utils/notify'`；不再使用的 `ElMessage` 具名导入一并清掉。
- **未**给 `40901` 加固定前端文案：让它透出后端的精确文案（「已被『X』占用（#101）」），
  否则会被固定文案覆盖（与 P1-4 的原计划相反，已在下面标注）。

### P0-4 生产环境配置 ⛔ **未实施，需先决策（有硬约束）**

查到两件必须先说清的事：

1. `backend/app/core/config.py` 的 `_validate_secrets`：`ENVIRONMENT=production` 时
   **强制校验 `COOKIE_SECURE is True`，否则应用直接启动失败**（`raise ValueError("生产环境必须开启 COOKIE_SECURE")`）。
   也就是说 P0-4 不是「改两行」，必须**同时**把 `COOKIE_SECURE=true`。
2. 线上是 **HTTP 直连**（`http://112.124.62.53`，无 TLS）：`Secure` Cookie 在 http 下**不会下发** →
   refresh token Cookie 失效 → access token 过期后无法静默续期，用户会被踢回登录页。

因此 P0-4 的正确做法是**先上 HTTPS**（或反代注入 `X-Forwarded-Proto` + 让后端据此前置 https 判定），
再切 `ENVIRONMENT=production`；否则「关掉 /docs」的收益远小于「刷新登录失效」的代价。
`DEPLOY.txt` 已补该注意事项；**本轮不动线上 `.env`**。

### 测试与门禁（2026-10-05）

| 项 | 结果 |
|---|---|
| 后端 ruff | 全绿（app / tests / scripts） |
| 后端 mypy | **19 条**历史欠债（本轮新增 0） |
| 后端 pytest | **615 passed**（新增 5）/ 9 条本机无 PG 环境红 / 10 skipped |
| 前端 vue-tsc | 0 |
| 前端 eslint | 0 |
| 前端 vitest | **31 files / 175 tests**（在 Phase 60 回滚后的基线上，新增 `utils/notify.spec.ts` 4 条 + `http.spec.ts` P0-3 用例 1 条） |
| 前端 vite build | 成功（23.35s） |

新增 `backend/tests/test_phase61_restore_conflict.py`（5 条，DB 访问打桩 + 直接取 `app.exception_handlers` 断言响应体）：
①一活一删同号 → 409/40901 + 说清占用者 + **不落库**（`restore` 未被调用）；
②校验时 `exclude_archive_id=自己`；③无冲突时恢复流程照常；④`23505` → 409 且响应体无 SQL；
⑤其它 pgcode → 409/40900；另加 1 条「500 不回显 `str(exc)`」。前端 `utils/notify.spec.ts`：
同文案只弹一次 / 不同文案都弹 / 空文案不弹 / 超窗口再弹。

### 范围决定（2026-10-05，用户拍板）——**只修 bug，不做结构优化**

- **保留**：P0-1（restore 校验）、P0-2（IntegrityError 映射 + 不回显 SQL）、P0-3（前端一个错误只弹一次）。
- **P0-4 暂不处理**：保持线上 `ENVIRONMENT=development`，接受 `/docs`、`/openapi.json` 对外可见的现状
  （理由：production 会强制 `COOKIE_SECURE=true`，而线上是 HTTP 直连，Secure Cookie 不下发会导致刷新登录失效）。
- **PR #2 ~ #7 全部不启动**：路由快照/端点快照（#2）、P1 去重与编号单一入口（#3）、
  P2 大文件拆分（#4~#6）、P3 mypy/CI/docs 治理（#7）。
- **同时回滚了 Phase 60 的实时铺开（P0-1~P0-3）**：那属于功能优化，不在「修 bug」范围内
  （见 `docs/phase60-realtime-rollout.md` §10 的回滚记录）。

### 部署与线上验收（**待用户确认后执行**）

```text
1) make_deploy_package.py（含 frontend/dist，已重新构建）
2) 上传 → tar 解包 → up -d --build backend worker beat frontend
3) ★ docker compose -f docker-compose.prod.yml restart nginx
4) home=200 / health=200
5) 本步专属验收：造「一活一删同号」→ POST /archives/{deleted_id}/restore → 必须 409 + 40901 + 人话
   （线上现场：档案 86 已被 purge，可新建一条 → 软删 → 再用同编号建一条 → 恢复被删那条）
6) scripts/_verify_fixes.py / scripts/_verify_sse.py 回归
```

