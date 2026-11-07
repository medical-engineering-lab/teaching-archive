# Phase 184 认证续期：Access Token 到期不再把人踢下线

> 状态：**已实施（前端-only，本轮未部署）**（2026-10-22）
> 范围：**只改前端登录态生命周期**，后端一行未动、无数据库迁移。
> 结论先说：问题不在服务器，而在「令牌过期之后前端做了什么」。

---

## 0. 为什么改

| 现象 | 根因 |
|---|---|
| 用着用着（约 30 分钟后）突然回登录页 | Access Token `ACCESS_TOKEN_EXPIRE = 1800`（`backend/app/core/config.py`），前端**没有主动续期**，只会在 401 时清令牌回登录页 |
| 一开两个标签页就互相踢 | 两个标签页各自拿同一张 Refresh Cookie 去 `/auth/refresh`，而该接口**每次刷新都轮换 Cookie**（`set_auth_cookies` 重写 `refresh_secret`）——先刷的那边把 Cookie 换掉，另一边拿旧值必然 401 |
| 被踢之后后台还在刷 401 | 通知铃铛 120s 轮询 + SSE 退避重连（1/2/4…30s）都还在带死令牌请求 |
| 只是点进登录页，别的标签页也掉了 | 早先进入 `/login` 会调后端 `/auth/logout`，而它**撤销的是共享的 Refresh Cookie** |

一句话：**不是令牌太短，是过期之后没有「续」这一层**。

> 明确不做：**不把 Token 延长到 24 小时**。那是把问题藏起来——Cookie 轮换冲突、轮询刷 401、误退出踢人这些真问题一个都没解决，只是发生得更晚。

---

## 1. 目标行为（用户能看到的部分）

```text
① 开着页面不用管：距过期 60 秒内自动换新令牌，用户无感
② 恰好跨过过期点：请求先 401 → 自动刷新 → 原请求重放一次 → 用户看到的是正常数据
③ 多个标签页：一个页面刷新，其余页面直接接收新令牌，不再各自请求 /auth/refresh
④ 真的失效（Refresh Cookie 也过期/被撤销）：所有标签页一起回登录页，
   只提示一次中文「登录状态已失效，请重新登录」，并且立刻停止 SSE 与轮询
⑤ 主动退出 / 改密：广播给所有标签页一起退出
⑥ 打开登录页：只清本页，不撤销后端会话（不再误伤其他标签页）
```

---

## 2. 核心机制

### 2.1 先记下「什么时候过期」

`frontend/src/utils/token.ts`

```ts
const EXPIRES_KEY = 'tams.access_token_expires_at'
export const TOKEN_EXPIRY_LEEWAY_MS = 60_000

setAccessToken(token, expiresIn?)   // expiresAt = Date.now() + expires_in*1000 - 60000
getAccessTokenExpiresAt()           // 已扣提前量的绝对时刻；未知 → null
isAccessTokenExpiringSoon()         // 有令牌 && 过期时刻已知 && now >= expiresAt
```

三处细节：

1. **提前量一次性扣在写入时**，之后所有判断只是「now 与 expiresAt 比大小」，不在调用点到处减 60。
2. **过期时刻放 `sessionStorage`**（与令牌同生命周期）：关标签页就该失效，不能留在 `localStorage`。
3. **不传 `expires_in` 就不记过期时间**，`isAccessTokenExpiringSoon()` 恒 `false` —— 老调用点与单测的行为完全不变，此时只走 401 兜底。
4. **没有令牌时返回 `false`**：否则登录页会先打一次注定失败的 `/auth/refresh`。

### 2.2 请求前主动续期（把「先红一下」变没）

`frontend/src/api/http.ts` 请求拦截器：

```ts
if (token && tokenRefresher && !isAuthEndpoint(url) && isAccessTokenExpiringSoon()) {
  try { await tokenRefresher({ force: false }) } catch { /* 交给 401 分支 */ }
}
const usable = getAccessToken()   // 刷新后重新取，不要用闭包里那个旧变量
if (usable) config.headers.Authorization = `Bearer ${usable}`
```

续期失败**不阻塞请求**：网络抖动很常见，让它带着旧令牌发出去，由 401 分支统一收口。

### 2.3 401 → 刷新一次 → 重放一次（有上限）

```ts
if (status === 401 || isAuthError(code)) {
  if (isAuthEndpoint(url)) return Promise.reject(error)        // ① 认证端点不兜底
  if (tokenRefresher && config && config._retryAfterRefresh !== true) {
    config._retryAfterRefresh = true                            // ② 只重放一次
    const token = await tokenRefresher({ force: true })
    if (token) return http.request(config)
  }
  clearAccessToken()                                            // ③ 真·结束
  error.message = AUTH_EXPIRED_MESSAGE
  unauthorizedHandler?.()
  return Promise.reject(error)
}
```

- `_retryAfterRefresh` 是**重放闸门**：刷新后仍 401 就到此为止，不会打成本地死循环。
- `AUTH_EXPIRED_MESSAGE = '登录状态已失效，请重新登录'` —— 页面 `catch` 里 `err.message` 不再冒出 `Request failed with status code 401`。
- `AUTH_ENDPOINTS = ['/auth/login','/auth/refresh','/auth/logout']`：这三个端点自己的 401 交给调用方，**不参与刷新-重放**，否则恢复流程会把自己打断（刷新失败 → 又触发刷新）。

### 2.4 页面内单飞：并发 401 只刷一次

`frontend/src/api/authSession.ts`

```ts
let inflight: Promise<string | null> | null = null

export function refreshAccessTokenSingleFlight(): Promise<string | null> {
  if (inflight) return inflight
  inflight = (async () => { ... })()   // finally 里置 null
  return inflight
}
```

失败返回 `null` 而**不抛**：调用方（两个拦截器 + store）只需要知道「有没有拿到新令牌」，抛异常会让每个调用点都写一遍 `try/catch`。

### 2.5 多标签页串行刷新：Web Locks + localStorage 降级

Refresh Cookie 是**轮换**的，两个标签页同时刷新必然有一边拿旧 Cookie 得 401 —— 所以刷新必须**串行**：

```ts
withRefreshLock(task):
  navigator.locks?.request('tams:auth:refresh', task)   // 首选：跨标签页文件锁
  ?? withLocalStorageLock(task)                        // 降级：localStorage 租约锁
```

localStorage 租约锁的约定：

| 项 | 值 |
|---|---|
| key | `tams.auth.refresh.lock` |
| 值 | `{ owner, expiresAt }`（owner 每次尝试随机生成） |
| 持锁 TTL | 15s（持锁页崩溃不回释放，靠到期抢占） |
| 最长等待 | 12s（**等不到也放行**：宁可多刷一次，也不能让页面永远拿不到令牌） |
| 抢锁 | 写入后**回读**，只有读回自己的 owner 才算抢到 |

拿到锁之后**再看一眼令牌**：

```ts
const current = getAccessToken()
if (current && current !== seen && !isAccessTokenExpiringSoon()) return current   // 别人刚刷完，直接用
```

`seen` 是进锁前读到的值 —— 用它区分「令牌真的换了」与「还是原来那张」。

### 2.6 标签页之间同步：`BroadcastChannel('tams-auth')`

三条消息，各自只有一种处理方式：

| 消息 | 发送时机 | 收到方做什么 |
|---|---|---|
| `token-refreshed {token, expiresIn}` | 本页刷新成功 | **只落令牌**（`applyAccessToken`），**不再请求 `/auth/refresh`** |
| `session-ended` | 本页被动失效（Refresh 也过期/被撤销） | 清本地会话 → 跳登录页 → 提示「登录状态已失效」 |
| `logout` | 本页主动退出 / 改密 | 清本地会话 → 跳登录页，**不提示失效** |

两条硬约定：

1. **收到广播绝不回广播** —— 否则两个标签页会乒乓。
2. **广播只在频道已建立时发**（频道由 `installAuthSession()` 在 `main.ts` 建一次）：单测里不会凭空创建 `BroadcastChannel` 把进程挂住。

### 2.7 进入登录页 = 只清本页

`main.ts`：

```ts
if (onLoginRoute) {
  authStore.reset()          // 只清 sessionStorage + 内存
  expiredNoticeShown = false
}
```

`reset()` **不调后端 `/auth/logout`、也不广播**。早先进 `/login` 会真撤销共享的 Refresh Cookie —— 相当于「进一次登录页就把其他标签页全踢下线」。
真正要撤销会话的地方只有两处：用户点「退出」（`authStore.logout()`）和改密（`changePassword()`）。

### 2.8 会话结束后闭嘴：SSE 与轮询

```text
utils/sessionEvents.ts   SESSION_ENDED_EVENT = 'tams:auth:session-ended'   ← 零依赖常量
        ↑ dispatch（authSession.endSessionLocal）
        ├── utils/realtime.ts            → sessionEnded=true + stopRealtime()，退避重连不再排期
        ├── components/NotificationBell.vue → 停 120s 轮询 + 取消挂起的防抖刷新
        └── main.ts                      → forceRelogin({notify})
```

为什么用 **DOM 事件**而不是直接 import 会话协调器：`realtime → authSession → api/auth → http` 会成环，也会让 `realtime.spec` 被迫 mock 一长串模块。所以常量单列在 `utils/sessionEvents.ts`（无任何依赖），两边各取所需。

`realtime.ts` 里另有两道闸门：

```ts
async function connect() {
  if (!running || sessionEnded) return
  const { ticket } = await fetchRealtimeTicket()
  if (!running || sessionEnded) return      // 取票期间会话可能已经结束
}
function scheduleRetry() { if (!running || sessionEnded) return }
```

第二道很重要：取票本身走 axios，401 会在**取票返回之前**触发失效广播 —— 只判一次 `running` 会漏掉这个窗口。

---

## 3. 实现落点

| 文件 | 变更 |
|---|---|
| `frontend/src/utils/token.ts` | 新增 `tams.access_token_expires_at`、`TOKEN_EXPIRY_LEEWAY_MS=60_000`、`getAccessTokenExpiresAt()`、`isAccessTokenExpiringSoon()`；`setAccessToken(token, expiresIn?)` |
| `frontend/src/utils/sessionEvents.ts` | **新增**（零依赖）：`SESSION_ENDED_EVENT` |
| `frontend/src/api/authSession.ts` | **新增**：单飞刷新、取可用令牌、跨标签锁、`BroadcastChannel` 收发、`endSession*`、`installAuthSession` |
| `frontend/src/api/http.ts` | 请求前主动续期、401 单次刷新+重放、`AUTH_ENDPOINTS` 例外、`setTokenRefresher()` 注入、`AUTH_EXPIRED_MESSAGE` |
| `frontend/src/stores/auth.ts` | `setToken(value, expiresIn?)`、`applyAccessToken()`（跨标签用）、`refresh()` 走单飞、`logout()`/`changePassword()` 广播、`reset()` 只清本地 |
| `frontend/src/main.ts` | 注入 `setTokenRefresher`、`installAuthSession`、`onUnauthorized → endSession('expired')`、`forceRelogin()`（提示去重、不再调后端 logout） |
| `frontend/src/utils/realtime.ts` | 会话失效闸门 + 监听 `SESSION_ENDED_EVENT` |
| `frontend/src/components/NotificationBell.vue` | 会话失效停轮询；`refresh()` 前置 `sessionEnded` 早退 |

**注入而不是 import（避免成环）**：

```text
http.ts  ──setTokenRefresher(ensureFreshAccessToken)──  main.ts  ──import──  authSession.ts
    ↑                                                                          │
    └──────────────────────  authSession → api/auth → http  ←──────────────────┘
```

`http.ts` 只持有函数引用，不 import 会话协调器；没注入时退化成「401 直接结束会话」的老行为。

---

## 4. 为什么不改后端

后端已经具备续期所需的全部能力，缺的只是前端的调度：

| 后端现状 | 是否够用 |
|---|---|
| `POST /auth/refresh` 返回 `{access_token, expires_in}` | ✅ 前端要靠 `expires_in` 算绝对时刻 |
| 该接口同时**轮换** Refresh Cookie | ✅ 安全上正确，问题在前端并发，用跨标签锁解决 |
| `REFRESH_TOKEN_EXPIRE = 1209600`（14 天） | ✅ 正常使用不会撞到 |
| `POST /auth/logout` 撤销 Refresh 令牌 | ✅ 保留给「主动退出 / 改密」 |
| 无数据库迁移需求 | ✅ 令牌是签发的，不落表结构 |

---

## 5. 测试

| 文件 | 用例数 | 覆盖 |
|---|---|---|
| `frontend/src/utils/token.spec.ts` | **新增 7** | 60s 提前量、`sessionStorage` 存储、缺 `expires_in` 不主动刷、窗口边界、无令牌不判「该刷新」、`clearAccessToken` 双清 |
| `frontend/src/api/authSession.spec.ts` | **新增 15** | 并发只刷一次、刷新写过期时刻、失败返回 `null` 且状态不卡死、`token-refreshed` 广播、主动刷/窗口刷/强制刷/无令牌、收广播只落令牌不请求、`session-ended`/`logout` 的 reason、本页退出广播、**收到广播不回广播**、`markSessionActive` 复位 |
| `frontend/src/api/http.spec.ts` | **+5** | 请求前主动续期并用新令牌发出、401 刷新后重放（断言两次 Authorization 从 old→new）、重放仍 401 只刷一次且提示中文、认证端点不参与、续期失败不阻塞请求 |
| `frontend/src/utils/realtime.spec.ts` | **+2** | 会话失效断开连接且 60s 内不再取票、取票阶段就 401 时不排重试 |
| `frontend/src/components/NotificationBell.spec.ts` | **+1** | 失效后推进 240s 不再拉未读；实时事件 / 重连补拉也不再拉 |
| `frontend/src/stores/auth.spec.ts` | 沿用 5 | 既有登录/引导/退出/改密/权限用例全绿 |

`BroadcastChannel` 在 jsdom 里不一定存在，且真建频道会跨用例串消息 —— `authSession.spec.ts` 用**假频道**：既能断言「广播了什么」，也能断言「收广播时不再请求后端」。

---

## 6. 门禁（本轮实测）

| 门禁 | 结果 |
|---|---|
| `vue-tsc --noEmit` | exit 0 |
| `eslint`（改动 15 个文件） | exit 0 |
| `vitest`（定向 6 个文件） | 53 passed |
| `vitest`（全量 122 文件） | **1450 passed / 2 failed** —— 仅 `phase151MaintenanceCardLayout` + `phase153ListPagingAndStatus` 两处对 `MaintenanceConfigPanel.vue` 的**源码文本断言**，属存量红，与本次改动无关（该文件本轮未触碰） |
| `vite build` | exit 0 · **16.97s**（首次执行被 SIGTERM 打断，重试即过） |

---

## 7. 部署与回归要点

- **只发前端**（`frontend/dist`），后端与数据库都不动。
- 用户已有会话不受影响：`sessionStorage` 里没有 `tams.access_token_expires_at` 的旧标签页，**第一次 `/auth/refresh` 就会补上**（`bootstrap()` 走的就是这条路）。
- 浏览器兼容：`BroadcastChannel` / `navigator.locks` 缺失时**功能降级但不报错**（广播静默跳过、锁退到 localStorage 租约锁）。IE 不支持 EventSource，那本来就不在支持范围。
- 回归三件事（手工）：
  1. 登录后开两个标签页，任一页点「退出」→ 两页都回登录页；
  2. 一个标签页放 31 分钟不动后点任意菜单 → **不回登录页**，数据正常；
  3. 两个标签页同时操作 → 控制台里 `/auth/refresh` 不出现「两个同时 401」的连环。
- 回归红线：**进 `/login` 不能把别的标签页踢下线**（这是本 Phase 修的根因之一）。

---

## 8. 已知边界（刻意留的）

| 边界 | 说明 |
|---|---|
| 跨标签「令牌已刷新」不重拉 `/auth/me` | 同一账号的档案/权限不会因为刷新令牌而变；真变了由下一次 403 或页面刷新暴露，不值得为此加一次请求 |
| 别的标签页刷新成功不把本页从登录页拉回来 | 已经是「用户显式退出/失效」的状态，自动跳回会让人莫名其妙；重新登录即可 |
| 没有做「刷新失败重试 N 次」 | Refresh 失败的原因只有两种：Cookie 真的失效、网络抖动。后者下一次请求自然复活（令牌还在），前者重试多少次都没用 |
| 未做「多设备会话列表/踢人」 | 属于账号安全功能，与本 Phase 的「续期」无关，另立需求 |
