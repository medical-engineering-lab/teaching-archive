# Phase 59：实时更新（先只做「项目中心」）

> 需求：系统要「实时更新、同步数据」。按用户拍板，**第一轮只做项目中心**，
> 其它页面行为完全不变。门禁全绿后与在途修复**一起部署**。

## 1. 为什么是「推信号 + 重拉」，不是「推数据」

系统有 超管 / 学院 / 教研 / 教师 四级数据范围，还有「数据扩充」例外节点。
如果把档案、待办明细直接推给客户端，等于**在推送通道里再实现一遍 RBAC**，
几乎必然越权。所以：

- 服务端**只推「谁相关的什么东西变了」**（topic + entity + 组织范围/收件人）；
- 前端收到后按自己的权限调**已有 REST 接口**重拉；
- 权限判定复用现成那套，推送通道不复制业务逻辑。

## 2. 技术选型

| 方案 | 结论 |
|---|---|
| **SSE + Redis pub/sub** | ✅ 采用：单向够用、nginx 已 `proxy_buffering off`、无需改协议/端口 |
| WebSocket | ❌ 需要双向能力才值得，本项目暂无 |
| 继续轮询 | 兜底存在（各页面进入即加载、手动刷新照旧），不依赖它做实时 |

`EventSource` 不能带 `Authorization` 头，Access Token 也不能进 query string（会进访问日志），
因此采用**一次性票据**：

```text
GET /api/v1/events/ticket        （Bearer 鉴权）→ 60s 有效的随机票，存 Redis，用后即焚
GET /api/v1/events/stream?ticket=  （EventSource）→ 核销票据 → 建立 SSE
```

## 3. 实现要点

- `app/core/events.py`
  - `queue_event(session, ...)`：事件先挂 `session.info`，**SQLAlchemy `after_commit` 才 publish**
    （回滚自动丢弃）—— 杜绝「前端收到事件立刻重拉却读到旧数据」的竞态。
  - 发布用**同步 Redis 客户端**（sub-ms、与事件循环无关，Celery 任务里也能发）；
    失败只记日志，**绝不影响业务事务**。
  - `event_visible_to(principal, event)`：**纯函数**、可单测，落在服务端做过滤：
    超管全收；点名到人的事件只有本人在名单里才收；组织事件按 本院/本室/数据扩充组织 命中；
    教师（SELF）只收点名到自己的。
  - `event_stream(principal)`：订阅 Redis → 过滤 → 推 SSE；每 20s 发心跳（nginx 读超时 300s）。
- `app/api/v1/endpoints/events.py`：票据 + SSE 端点。长连接**不持有数据库会话**
  （核销票据后用短会话加载主体、立即关闭），避免把连接池拖死。
- 埋点（只推项目中心会关心的变更）：
  - `notification_repository.create_many` → `notifications` 主题（点名到人）；
  - 维护链路 `create_assignments` / `create_college_direct` / `update_assignment` /
    `reassign_assignment` / `cancel_assignment` / `delete_assignment_record` /
    `submit_item` / `mark_member_ready` / `cancel_self_assignment` /
    `delete_self_assignment_record` → `task-center` 主题（按组织范围）。

## 4. 前端（只有项目中心）

- `utils/realtime.ts`：取票 → `EventSource` → 断线**指数退避**（1s→30s）重连；
  票据一次性，所以**每次重连都重新取票**（浏览器的自动重连会复用旧票 → 必须自己控）。
- `views/TaskCenterView.vue`：进页面 `startRealtime()`，离开 `stopRealtime()`；
  订阅 `task-center` + `notifications` + `onRealtimeReady`（重连后补拉一次，
  因为 Redis pub/sub 不持久化、断线期间事件必丢），**300ms 防抖**后刷新**当前页签**。
- 刷新方式：四个子面板 `defineExpose({ reload })`，父组件调方法重拉数据 —— **不重建组件**，
  所以不会关掉正在编辑的弹窗。
- 降级：连不上就静默跳过，各页面原有的「进入即加载 / 手动刷新」不受影响。

## 5. 验收与门禁

- 后端：`tests/test_events.py` 13 条 —— 可见性过滤（本院/本室/点名/超管/数据扩充）、
  载荷 roundtrip、SSE 帧、票据需登录、无效票据 401、有效票据建流。
- 前端：`utils/realtime.spec.ts` 5 条 —— 建连、topic 分发 + `__ready__`、坏帧不断流、
  无 token 不连、断线退避重连并重新取票。
- 线上联调：SSE 连上应立刻收到 `__ready__`；用 `redis-cli PUBLISH` 造一条
  `college_id=本院` 的事件应收到，`college_id=别的学院` 的事件**不应**收到。
- 门禁：后端 ruff 全绿 / pytest 607 passed / mypy 19 条历史欠债；
  前端 vue-tsc 0 / eslint 0 / vitest 168 passed / build 成功。

## 6. 明确不做（本轮）

- 其它页面（通知铃铛、工作台、档案中心、统计）不接实时 —— 保持原轮询/手动刷新。
- 同一张表的多人协同编辑（需要锁/OT/CRDT，量级完全不同）。
- 事件持久化与「事件回放」：断线期间靠重连后补拉一次兜底。
