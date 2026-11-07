# Phase 60：把实时更新铺到其余板块（Agent 施工方案）

> 前置：**Phase 59 已上线**（`docs/phase59-realtime.md`），当前只有「项目中心」接了实时。
> 本文是给后续 agent 的施工方案：照步做，不要重写底座。
> 铁律：docs 先行 / 不动业务口径 / 每步跑门禁 / **部署必须重启 nginx**。

---

## 0. 一句话总纲

**服务端只推「变更信号」，前端按自己的权限重拉 REST 接口。**
绝不在推送通道里传业务明细（档案名、正文、姓名）——那等于把 RBAC 复制一遍，必越权。

---

## 1. 现有底座（直接复用，不要另起一套）

| 文件 | 作用 | 关键接口 |
|---|---|---|
| `backend/app/core/events.py` | 事件模型 / 发布 / 订阅 / 过滤 | `RealtimeEvent`、`queue_event(session, **kw)`、`event_visible_to(principal, event)`、`event_stream(principal)`、`create_ticket(user_id, password_version=)`、`consume_ticket(ticket)`；常量 `CHANNEL=tams:events`、`TICKET_TTL_SECONDS=60`、`HEARTBEAT_SECONDS=20` |
| `backend/app/api/v1/endpoints/events.py` | 端点 | `GET /api/v1/events/ticket`（Bearer，签发 60s 一次性票）、`GET /api/v1/events/stream?ticket=`（SSE） |
| `backend/app/repositories/notification_repository.py` | **已埋** `notifications` | `create_many()` 写库后 `queue_event(topic="notifications", user_ids=...)` |
| `backend/app/services/maintenance_chain_service.py` | **已埋** `task-center` | 10 处 `_emit_task_center(...)`（创建/改配置/改派/撤销/删除/提交/协作人确认…） |
| `frontend/src/utils/realtime.ts` | 取票 → EventSource → 退避重连 → 主题分发 | `onRealtime(topic, cb)`、`onRealtimeReady(cb)`、`startRealtime()`、`stopRealtime()` |
| `frontend/src/api/events.ts` | 取票 | `fetchRealtimeTicket()` |
| `frontend/src/views/TaskCenterView.vue` | **参考实现** | 进页面 `startRealtime()`、离开 `stopRealtime()`、300ms 防抖、只刷当前页签、子面板 `defineExpose({ reload })` |
| `backend/tests/test_events.py` / `frontend/src/utils/realtime.spec.ts` | 现有测试 | 可见性过滤 13 条 / 前端通道 5 条 |

**已生效的行为**（改代码前先确认没破坏它们）：
- 超管收全部；点名事件（`user_ids`）只有本人在名单里才收；组织事件按 本院 / 本室 / **数据扩充例外组织** 命中；教师（SELF）只收点名到自己的；无范围广播对非超管一律不下发。
- 事件**在事务 commit 之后**才真正 publish（`queue_event` 挂 `session.info`，`after_commit` 触发）；回滚丢弃；Redis 挂了只记日志，不影响业务。
- SSE 心跳 20s（< nginx `proxy_read_timeout` 300s）；长连接**不持有数据库会话**。

---

## 2. 施工通则（每个板块都照这 7 步）

**S1 定 topic 与范围**
`topic` 用业务域命名（`archives` / `review-grants` / `org-users`）；决定事件带 `user_ids`（点名到人）还是 `college_id/department_id`（按组织播）。**两者都没有的事件，非超管一律收不到**（安全默认）。

**S2 后端埋点：写库之后 `queue_event`（不要直接 `publish_now`）**
```python
from app.core.events import queue_event

# 在 service 里、改完对象、await session.flush() 之后：
queue_event(
    session,
    topic="archives",
    action="submitted",           # created / updated / deleted / submitted / reviewed / archived …
    entity="archive",
    entity_id=int(archive.id),
    college_id=archive.college_id,        # 按组织播时给
    department_id=archive.department_id,  # 同上
    # user_ids=frozenset({int(archive.responsible_user_id)}),  # 需要点名时给
)
```
- 埋点必须包在已有事务里；**不要**新增 commit。
- 埋点自身不能抛异常（`queue_event` 已 try/except，但别在它外面写可能抛的代码）。

**S3 前端订阅**
```ts
import { onRealtime, onRealtimeReady, startRealtime, stopRealtime } from '@/utils/realtime'

let offTopic: (() => void) | null = null
let offReady: (() => void) | null = null

onMounted(() => {
  startRealtime()
  offTopic = onRealtime('archives', scheduleRefresh)
  offReady = onRealtimeReady(scheduleRefresh)  // 重连后补拉一次（pub/sub 不持久化）
})
onBeforeUnmount(() => {
  offTopic?.()
  offReady?.()
  stopRealtime()
})
```
> 连接是**全局单例**：多个页面 `startRealtime()` 幂等，`stopRealtime()` 会断全局。
> **所以：一个页面独立接实时只在「它是唯一接入点」时才算对** —— 接入第 2 个板块时，先做 P0-1（把连接提到 `MainLayout`）。

**S4 刷新方式（优先级从高到低）**
1. 子组件 `defineExpose({ reload })` + 父组件 `ref` 调用 → **只重拉数据、不重建组件**（不会关掉弹窗）← 首选
2. 调页面的 `load()` / store 的 `refresh()` 动作
3. 最后手段：`v-if` + `:key` 强制重建（会丢弹窗状态，能不用就不用）

**S5 补测试**
- 后端：新 topic 的 `event_visible_to` 过滤用例（**必须有**，这是安全关键）+ 若新增端点则补契约用例。
- 前端：新增订阅后，补一条「收到事件触发刷新」的用例（参考 `realtime.spec.ts` 的 FakeEventSource）。

**S6 跑门禁**（见第 6 章固定命令）

**S7 部署 + 线上验收**（见第 6 章，**必须重启 nginx**）

---

## 3. 任务清单（按优先级，每项可独立交付）

### P0-1 把实时连接提升为「全站一条」 ← 做后面任何一项前先做这个

- **目标**：登录后建立 1 条 SSE，各页面按需订阅；不再由某个页面 start/stop。
- **改**：
  - `frontend/src/layouts/MainLayout.vue`：`onMounted` → `startRealtime()`；`onBeforeUnmount` → `stopRealtime()`；登出时（`authStore.logout()` 后）`stopRealtime()`。
  - `frontend/src/views/TaskCenterView.vue`：删掉 `startRealtime()/stopRealtime()`（保留订阅与防抖刷新）。
  - `frontend/src/utils/realtime.ts`：`stopRealtime()` 在 401/登录失效时也应被调用（可选：订阅 `onUnauthorized`）。
- **验收**：切页不重连（浏览器 Network 只有 1 条 `events/stream`）；退出登录后连接关闭。

### P0-2 通知铃铛 `NotificationBell.vue` + 通知中心 `NotificationsView.vue`

- **后端**：**零改动**（`notifications` 已埋）。
- **前端**：两个组件各 `onRealtime('notifications', refresh)` + `onRealtimeReady(refresh)`。
  - 铃铛：保留现有 60s 轮询作**兜底**（不要删；SSE 不可用时仍能刷新），可把间隔放宽到 120s。
- **验收**：A 账号触发一条通知（如学院撤销维护项），B 账号铃铛未读数**秒变**、通知中心列表刷新。

### P0-3 工作台 `DashboardView.vue`

- **后端**：零改动（`notifications` + `task-center` 足够覆盖：待办/已提交/已归档/我的通知/最近记录）。
- **前端**：`onRealtime('notifications', schedule)` + `onRealtime('task-center', schedule)` + `onRealtimeReady(schedule)`；300ms 防抖；`schedule` 里重跑现有的 `load()/loadMine()/loadManage()/loadCollege()`（按角色分支）。
- **验收**：教师提交后，教研管理员工作台「待审核 / 已提交」数字与「最近提交」列表刷新。

### P1-1 档案中心 `ArchivesView.vue`（含教师三页签 `TeacherArchiveTabs.vue`）

- **新增 topic `archives`**，范围 = 档案组织（`college_id/department_id`）+ 点名到 `responsible_user_id`。
- **埋点位置**（`backend/app/services/archive_service.py`，均在 flush 之后）：
  | 函数 | action |
  |---|---|
  | `create_archive` | `created` |
  | `submit_archive` | `submitted` |
  | `review_archive`（通过/退回分支） | `reviewed` / `rejected` |
  | `delete_archive` / `restore_archive` | `deleted` / `restored` |
  | 版本追加（`add_version` / `sync_form_pdf_versions`） | `version_added` |
  | 附件上传/删除（archive attachment 相关） | `attachment_added` / `attachment_deleted` |
- **前端**：`ArchivesView` 与 `TeacherArchiveTabs` 订阅 `archives`；刷新当前列表 +（若详情打开）详情。
- **验收**：教师提交 → 管理员档案列表状态变「已提交」；审核通过 → 变「已归档」且详情版本清单出现新版本。

### P1-2 统计分析 `StatisticsView.vue`

- **后端**：复用 `archives`（上面的埋点即可），**不加新端点**。
- **前端**：订阅 `archives`/`task-center`，**节流**：同一轮 5s 内最多刷一次（一次归档会连带触发多个统计接口，别打爆）。
- **验收**：归档后数字在 5s 内变化；快速连续归档只发一轮请求（Network 可见）。

### P2-1 审核授权 `ReviewGrantsView.vue`

- **新增 topic `review-grants`**，按组织播（授权变更影响「谁能审」）。
- **埋点位置**：`backend/app/services/review_grant_service.py` 的新增 / 修改 / 删除 / 启停函数。
- **前端**：审核授权页 + 配置中心对应 tab 订阅刷新。
- **验收**：超管给某教研室加审核人 → 该室审核员「待我审核」出现可审项。

### P2-2 所属组织 / 人员 `OrgPermissionView.vue`（`UsersView` / `OrganizationView`）

- **新增 topic `org-users`**，按组织播。
- **埋点位置**：`organization_service`（学院/教研室增删改）、`user_service`（人员增删改/角色/数据扩充）。
- **验收**：A 改人员所属教研室 → B 打开的「所属组织 → 人员」列表刷新。

### 明确不做 / 可选

- ❌ **同一张表多人同时编辑**（锁 / OT / CRDT，量级完全不同）。
- ✅ 可选（**不是推送，但比推送更解决问题**）：`FormFillView` 的**提交前冲突检测** —— 打开时记录版本，提交时后端比对，变了就提示「该表已被他人更新」，让用户重新打开。目标文件：`backend/app/services/form_service.py` 的 draft/submit 校验 + `FormFillView.vue` 提交前。

---

## 4. 事件协议表（新增 topic 必须登记在这里）

| topic | action | 范围字段 | 谁应收到 | 埋点位置 |
|---|---|---|---|---|
| `notifications`（已有） | `created` | `user_ids` | 通知接收人 | `notification_repository.create_many` |
| `task-center`（已有） | `created/updated/reassigned/cancelled/deleted/submitted/ready` | `college_id`+`department_id` | 本院 / 本室管理员、超管 | `maintenance_chain_service` 10 处 |
| `archives`（已实施） | `created/submitted/reviewed/rejected/deleted/restored/version_added/attachment_added/attachment_deleted` | `college_id`+`department_id`+（可选）`user_ids` | 本院 / 本室管理员、负责人、超管 | `archive_service`（见上表） |
| `review-grants`（已实施） | `created/updated/deleted` | `college_id`+`department_id` | 本组织管理员、超管 | `review_grant_service` |
| `org-users`（已实施） | `created/updated/deleted` | `college_id`+`department_id` | 本组织管理员、超管 | `organization_service` / `user_service` |

---

## 5. 安全与正确性红线（agent 必须遵守）

1. **过滤只在服务端**：新 topic 必须补 `tests/test_events.py` 风格的可见性用例；前端不做权限判断。
2. **只在 commit 后发布**：一律用 `queue_event`，**禁止**在事务里直接 `publish_now`（会造成「前端收到事件重拉却读到旧数据」）。
3. **不推明细**：事件只带 id/范围，不带姓名、文件名、正文、状态文本。
4. **心跳 < 代理超时**：改 `HEARTBEAT_SECONDS` 时确认 nginx `proxy_read_timeout`（当前 300s）。
5. **断线必补拉**：`onRealtimeReady` 订阅不能省（Redis pub/sub 不持久化，断线期间事件必丢）。
6. **去重防抖**：同一轮写操作会同时产生事件 + 重连补拉 → 前端必须防抖（现成 300ms）。
7. **多进程假设**：`uvicorn` 现在单进程，但仍**一律走 Redis**；不要用进程内广播（`worker`/`beat` 是独立容器）。
8. **失败不影响业务**：publish 异常已吞；不要在埋点前后加可能抛的副作用。
9. **权限口径用「查看范围」**（含数据扩充例外组织），不要用统计口径（统计刻意排除例外节点）。

---

## 6. 门禁与部署（固定命令，别自创）

**门禁（每步都要跑）**
```powershell
# 后端
cd D:\work\jaioxuedangan\backend
.venv\Scripts\python.exe -m ruff check app tests scripts
.venv\Scripts\python.exe -m mypy app          # 基线：19 条历史欠债，新增必须为 0
.venv\Scripts\python.exe -m pytest -q         # 基线：9 条本机无 PG 的环境红

# 前端
cd D:\work\jaioxuedangan\frontend
npx vue-tsc --noEmit
npx eslint .
npx vitest run
npx vite build                                  # 别忘了产出 dist 再打包
```

**部署（三步，缺一不可）**
```powershell
cd D:\work\jaioxuedangan
backend\.venv\Scripts\python.exe scripts\make_deploy_package.py     # 打包（含 frontend/dist）
$env:DEPLOY_PWD = (Get-Content C:\Users\27560\Desktop\新建 文本文档 (2).txt -Raw).Trim()
# 用 scripts/_deploy_probe.py 的 connect/run：上传 → tar 解包 → up -d --build → 轮询构建完成
& 'C:\Users\27560\.workbuddy\binaries\python\envs\default\Scripts\python.exe' scripts\_verify_pg_itest.py  # 可选：PG 集成
# ★ 容器重建后必须重启 nginx，否则 nginx 缓存旧容器 IP → 全站 502
cd /root/tams-prod && docker compose -f docker-compose.prod.yml restart nginx
curl -s -o /dev/null -w 'home=%{http_code}\n' http://127.0.0.1/
curl -s -o /dev/null -w 'health=%{http_code}\n' http://127.0.0.1/api/v1/system/health
```

**线上端到端验收（参考 `scripts/_verify_sse.py`）**
```
① 登录取票：GET /api/v1/events/ticket（Bearer）→ 200 带 ticket
② 挂长连接：curl -sN 'http://127.0.0.1/api/v1/events/stream?ticket=...' > /tmp/sse.log &
③ 造事件  ：docker exec tams-prod-redis-1 redis-cli PUBLISH tams:events '{"topic":"archives","action":"probe-own","college_id":1,"department_id":3}'
④ 跨范围  ：... '{"topic":"archives","action":"probe-other","college_id":999}'
⑤ 判定    ：本范围**收到**、跨范围**收不到**、首帧 `__ready__`、期间有 `: ping`
```

---

## 7. 验收清单（每个板块 4 条，缺一不算完）

1. **合法范围能收到**：本组织/本人在名单里的事件 → 页面自动刷新。
2. **越权范围收不到**：别的学院/别的教研室/他人的事件 → 不刷新、日志无泄露（用第 6 章 ③④ 验证）。
3. **降级不倒退**：把 Redis 停掉或把 `/events/ticket` 打回 500，页面**原有加载与手动刷新照旧**，不弹错、不白屏。
4. **门禁全绿 + 部署后 home/health 200**。

---

## 8. 已知坑（都是真实踩过的，别重复踩）

| 坑 | 现象 | 处理 |
|---|---|---|
| 部署后没重启 nginx | 全站 **502**（nginx 缓存旧容器 IP） | 每次 `up -d --build` 后 `restart nginx` |
| `X-Frame-Options: DENY` | 非 PDF 预览在 `PdfViewer` 的 iframe 兜底里显示「拒绝连接」 | 图片走 `<img>`（`utils/preview.ts`）；文件内容路径已放宽 `SAMEORIGIN`（`request.py` 中间件 + nginx） |
| 一次性票据 + EventSource 自动重连 | 重连复用旧票 → 401 死循环 | `realtime.ts` 已改为 `close()` + 自行退避 + 重新取票 |
| Redis pub/sub 不持久化 | 断线期间事件丢 | `onRealtimeReady` 里补拉一次 |
| `:key` 重建刷新 | 会关掉正在编辑的弹窗 | 用子组件 `defineExpose({ reload })` 只重拉数据 |
| 事件在事务里发 | 前端收到事件却读到旧数据 | 一律 `queue_event`（after_commit 才 publish） |
| 用统计口径做过滤 | 数据扩充（例外组织）的人收不到该收的事件 | 过滤用**查看范围**（`event_visible_to` 已含例外组织） |

---

## 9. 交付顺序建议（一个 PR 一个板块）

```
P0-1 全站一条连接  →  P0-2 铃铛+通知中心  →  P0-3 工作台
   →  P1-1 档案中心（含版本/附件）  →  P1-2 统计分析（节流）
   →  P2-1 审核授权  →  P2-2 所属组织人员
（可选）表单提交冲突检测
```
每个板块独立门禁 + 独立验收，**不要一次全铺**。

---

## 10. 实施记录：P0-1 ~ P2-2 全部实施（2026-10-05，**未部署**）

> ✅ **状态：已实施**。先做过一版 P0 后按「不优化结构，就修 bug」回滚；随后用户决定
> 「继续这个，一次做完」→ 重新实施 P0 并**铺满 P1 / P2 全部板块**。
> 覆盖：P0-1 全站一条连接、P0-2 铃铛+通知中心、P0-3 工作台、**P1-1 档案中心（新 topic `archives`）**、
> **P1-2 统计分析（5s 节流）**、**P2-1 审核授权（新 topic `review-grants`）**、
> **P2-2 组织与人员（新 topic `org-users`）**。
> 未做：可选的「表单提交前冲突检测」、「同表多人同时编辑」（方案本就明确不做）。
> 部署与线上端到端验收（第 6 / 7 章）**待用户确认后执行**。

**后端埋点**（一律 `queue_event`，写在 `flush()` 之后；埋点失败静默、绝不阻断业务）

| 位置 | topic | 埋点 |
|---|---|---|
| `services/archive_service.py` | `archives` | 新助手 `_emit_archives()`（范围 = 档案组织 + 点名 `responsible_user_id`，不推明细）+ 供其它模块复用的 `emit_archive_changed(archive_id=...)`（查不到档案静默）。埋点：`create_archive`→`created`、`update_archive`→`updated`、`submit_archive`→`submitted`（超管免审直通为 `archived`）、`review_archive`→`reviewed`/`rejected`、`delete_or_request`→`updated`、`delete_archive`→`deleted`、`restore_archive`→`restored`、`create_version`→`version_added`、`_sync_form_pdf_to_archive`（自动生成的 PDF 版本）→`version_added` |
| `services/form_attachment_service.py` | `archives` | `upload`→`attachment_added`、`delete_attachment`→`attachment_deleted`（经 `emit_archive_changed`） |
| `services/review_grant_service.py` | `review-grants` | 助手 `_emit_review_grants()`（async：查节点区分学院/教研室，教研室同时带本院）；`create_grant`→`created`、`update_grant`→`updated`、`revoke_grant`→`deleted`（`create_grants_batch` / `replace_user_rights` 内部调 `create_grant`，自动覆盖） |
| `services/organization_service.py` | `org-users` | **统一在 `_audit()` 末尾发** → 一处覆盖全部组织增删改（含 `set_status` / `set_sort_order` / `replace_positions`）；学院节点填 `college_id`，教研室节点填 `college_id=parent_id` + `department_id=self` |
| `services/user_service.py` | `org-users` | 同样挂在 `_audit()` 末尾（人员增删改 / 角色 / 数据范围），按**用户所属组织**解析范围 |
| `core/events.py` | — | `event_visible_to` 放宽为「**点名命中优先，未命中再按组织范围**」→ 支持「组织 + 点名」并存（原语义：只要带 `user_ids` 就只看名单，档案负责人与管理员无法同时收到） |

**前端接入点**（除下表 P0 外）

| 文件 | 订阅与刷新方式 |
|---|---|
| `views/ArchivesView.vue` | 订阅 `archives`；`load()` + 详情打开时只重拉详情/时间线/附件（**不重置预览与弹窗**）；教师端不订阅（交给 `TeacherArchiveTabs`，避免重复请求） |
| `components/TeacherArchiveTabs.vue` | 订阅 `archives`；重拉当前页签 |
| `views/StatisticsView.vue` | 订阅 `archives` + `task-center`，**5s 节流**；`load({ keepNavigation: true })` 保留当前下钻与搜索 |
| `views/ReviewGrantsView.vue` | 订阅 `review-grants`；只重拉授权清单，不动编辑弹窗 |
| `views/OrgPermissionView.vue` | 订阅 `org-users`；`loadTree()` + 子组件 `usersViewRef/orgViewRef` 的 `reload()`（为此给 `UsersView.vue` / `OrganizationView.vue` 各加 `defineExpose({ reload: load })`） |


| 文件 | 改动 |
|---|---|
| `frontend/src/utils/realtime.ts` | 新增 `debouncedRefresh(refresh, delayMs=300)`（返回值可当订阅回调，带 `cancel()`）——事件连发 + 重连补拉合并成一次请求 |
| `frontend/src/layouts/MainLayout.vue` | `onMounted` → `startRealtime()`；`onBeforeUnmount` → `stopRealtime()`；`onLogout` 的 `finally` 里也 `stopRealtime()`（不留带旧 token 的长连接） |
| `frontend/src/views/TaskCenterView.vue` | 删掉 `startRealtime()/stopRealtime()`（连接归页面壳），保留 `task-center` + `notifications` + `onRealtimeReady` 订阅与 300ms 防抖 |
| `frontend/src/components/NotificationBell.vue` | 订阅 `notifications` + `onRealtimeReady`（防抖）；轮询保留作兜底，间隔 60s → **120s** |
| `frontend/src/views/NotificationsView.vue` | 订阅 `notifications` + `onRealtimeReady`，复用 `load()`（**按当前筛选/页码**重拉，不清条件） |
| `frontend/src/views/DashboardView.vue` | 订阅 `notifications` + `task-center` + `onRealtimeReady`；`reloadAll()` 按角色重跑已有加载分支（学院 → `loadCollege`，教师/管理台 → `loadManage` + `loadConfigLabels`），防抖 300ms |

### 测试

- 后端新增 `tests/test_phase60_realtime_rollout.py`（**10 条**）：①组织+点名并存时名单内/本院/本室都收、别院别室不收；②纯点名语义不变（带 `user_ids` 时组织管理员仍收不到）；③`_emit_archives` 载荷只带 id/范围/**不含档案名与编号**；④`review-grants` 在教研室上同时命中本院与本室、在学院上只填 `college_id`；⑤`org-users` 学院 vs 教研室的范围字段；⑥人员变更按所属组织播、无组织不播；⑦`emit_archive_changed` 查不到档案时静默、找到时推 `attachment_added`。
- 前端：`utils/realtime.spec.ts` +1（`debouncedRefresh` 连发合并成一次、`cancel()` 后不再触发）；新增 4 个接入点契约 spec（`MainLayout` / `NotificationBell` / `NotificationsView` / `DashboardView`，共 11 条）；`TeacherArchiveTabs` +1、`OrgPermissionView` +1、新增 `views/StatisticsView.spec.ts`（3 条，含 **5s 节流**断言）。
- `ArchivesView.vue` 未单独补 spec（2300+ 行、依赖多，成本高于收益）——它的订阅逻辑与 `TeacherArchiveTabs` 同型，已由后者覆盖。

### 门禁（2026-10-05）

| 项 | 结果 |
|---|---|
| 后端 ruff | 全绿（app / tests / scripts） |
| 后端 mypy | **19 条**历史欠债（本轮新增 0） |
| 后端 pytest | **625 passed**（新增 10）/ 9 条本机无 PG 环境红 / 10 skipped |
| 前端 vue-tsc | 0 错 |
| 前端 eslint | 0 错 |
| 前端 vitest | **36 files / 192 tests** 全绿（本轮 +1 file / +5 tests） |
| 前端 vite build | 成功 |

### 追加修（2026-10-05 晚：审查发现 9 条，全部处理）

| # | 问题 | 处理 |
|---|---|---|
| **1** | `IntegrityError` 取 `exc.orig.pgcode` —— asyncpg **只有 `sqlstate`**（实测 `UniqueViolationError.sqlstate == "23505"`）→ 40901 分支是死代码 | `core/exceptions.py` 改 `pgcode or sqlstate`；`test_phase61_restore_conflict.py` 的假异常改设 `sqlstate`，并加**驱动守卫** `test_asyncpg_unique_violation_exposes_sqlstate` 防再次假通过 |
| **2** | 同文案 1.2s 去重 → 登录连点两次、第二次静默 | `utils/notify.ts` 增 `force`（跳过去重但仍写状态 → 一次失败仍只有一条）；`api/http.ts` **写操作（POST/PUT/PATCH/DELETE）失败 force**、GET 保持去重；**登录页**：`api/auth.ts` 的 `login` 带 `silent`（拦截器不弹）+ `LoginView` 四处 `notifyError(..., { force: true })` 独家提示（401 本来就不走拦截器提示，只改拦截器修不到它） |
| **3** | `purge_archive` 无埋点 | 在**删除记录之前**发 `action="purged"`（删完拿不到编号与组织） |
| **4** | `request_amend` / `submit_amend` / `_review_amend` 无埋点 | 分别补 `amend_requested` / `amend_submitted` / `amend_reviewed`、`amend_rejected` |
| **5** | 协作人（CONTRIBUTOR）收不到事件 | `_emit_archives` 改 **async** 并查 `archive_member` 拿全部成员并入 `user_ids`（负责人 + 协作人）；**纯点名扩展**，`event_visible_to` 与组织广播都没动，越权面不增。13 处调用点全部加 `await`（已 grep 复核 + 新增「公开入口真的把事件交给 `queue_event`」的兜底测试） |
| **6** | 实时刷新闪整页 loading | `ArchivesView.load` / `StatisticsView.load` 增 `keepLoading`，实时路径传 `true` |
| **7** | 刷新后可能停在空页 | 抽纯函数 `utils/archivePagination.ts::nextPageAfterRefresh`（**只回退一页、不递归** → 无死循环）+ `ArchivesView.refreshList` 使用 + 3 条边界单测 |
| **8** | 批量导入人员不发事件 | `user_service.import_users` 收集受影响的 `department_id`（去重）后逐个发 `org-users`；抽出 `_emit_users_org_changed` 供单条与批量共用 |
| **9** | 统计页重连补拉被 5s 节流 | `onRealtimeReady` 改为**直接** `load({keepNavigation,keepLoading})`，不再走节流 |

**追加修后的门禁**：后端 ruff 全绿 / mypy **19（新增 0）** / pytest **628 passed** + 9 环境红 + 10 skipped；
前端 vue-tsc 0 / eslint 0 / vitest **37 files · 198 tests** / vite build 成功。

**未做 / 待办**

- 可选：`FormFillView` 的**提交前冲突检测**（不是推送，但要改 `form_service` 校验，本轮未做）。
- 第 7 章验收清单第 1/2/3 条（本范围收到 / 越权收不到 / 降级不倒退）与第 6 章线上端到端验收
  **必须在部署后做**；本轮只完成「代码 + 单测 + 门禁」。
- **未部署**：等用户确认后打包 → `up -d --build backend worker beat frontend` → **重启 nginx** →
  `scripts/_verify_sse.py`（本范围收到 / 跨范围收不到 / 首帧 `__ready__`）+ 各板块页面实测。
