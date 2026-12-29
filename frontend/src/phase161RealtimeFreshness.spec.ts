/**
 * Phase 161（P1）：**统一查询失效层**（`utils/realtimeQueries.ts`）。
 *
 * 真实故障（四个，都是用户报过的）：
 * 1. 一轮写操作 = topic 事件 + 重连补拉 + 多个主题 → 同一页连打两三遍接口；
 * 2. 页面只订阅自己记得的主题（`task-center` 少订 `archives` / `review-grants`）→
 *    别人改了东西，这页一直旧；
 * 3. 「先 await 首屏、后注册订阅」→ 启动那一小段的事件全丢；
 * 4. 切页签 / 从 keep-alive 回来只重算红点、不重拉 → 点开还是旧的。
 *
 * 本文件按四条语义逐条钉：
 * - 注册即订阅（早于首个请求）· 一个主题**全局一条**订阅；
 * - 事件 → 标脏 → **在屏的**合并成一轮刷新（250ms 窗口，可用测试钩子调到 0）；
 * - TTL 内 `ensureFresh()` 不发请求（keep-alive 回来不闪空态）；
 * - 只认最后一次响应 · 失败不覆盖旧数据 · `dispose()` 之后彻底安静。
 *
 * 说明：模块单例用 `resetRealtimeQueries()` 在每个用例前清空（key 用 `uniqueQueryKey`
 * 生成，避免不同用例撞 key 复用上一个用例的闭包）。
 */
import { readFileSync } from 'node:fs'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'

/**
 * 可控的实时通道替身：记下每个 `onRealtime` 订阅（**按次数**，用于断言「一个主题只有一条」），
 * 并提供 `emit(topic)` 手动触发。
 */
const rt = vi.hoisted(() => ({
  subs: [] as Array<{ topic: string; handler: (event: unknown) => void }>,
  ready: [] as Array<() => void>,
}))

vi.mock('@/utils/realtime', () => ({
  onRealtime: (topic: string, handler: (event: unknown) => void) => {
    const entry = { topic, handler }
    rt.subs.push(entry)
    return () => {
      const index = rt.subs.indexOf(entry)
      if (index >= 0) rt.subs.splice(index, 1)
    }
  },
  onRealtimeReady: (handler: () => void) => {
    rt.ready.push(handler)
    return () => {
      const index = rt.ready.indexOf(handler)
      if (index >= 0) rt.ready.splice(index, 1)
    }
  },
  debouncedRefresh: (fn: () => void) => Object.assign(fn, { cancel: () => {} }),
  startRealtime: () => undefined,
  stopRealtime: () => undefined,
}))

import {
  DEFAULT_TTL_MS,
  bindRealtimeQueries,
  defineRealtimeAction,
  defineRealtimeQuery,
  invalidateAll,
  resetRealtimeQueries,
  setRealtimeFlushDelayForTest,
  subscribedRealtimeTopics,
  uniqueQueryKey,
  useRealtimeQuery,
} from '@/utils/realtimeQueries'

/* --------------------------------------------------------------- 工具 */

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8')
}

function stripComments(text: string): string {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
    .replace(/<!--[\s\S]*?-->/g, '')
}

/** 手动触发某主题的事件（等价 SSE 推来一帧）。 */
function emit(topic: string): void {
  for (const sub of [...rt.subs]) {
    if (sub.topic === topic) sub.handler({ topic, action: 'updated' })
  }
}

/** 等合并窗口跑完（测试里窗口是 0ms，但仍需让出宏任务）。 */
async function flushWindow(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 0))
  await flushPromises()
  await new Promise((resolve) => setTimeout(resolve, 0))
  await flushPromises()
}

/** 手动控制的 Promise（测竞态）。 */
function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

beforeEach(() => {
  setRealtimeFlushDelayForTest(0)
  resetRealtimeQueries()
  rt.subs.length = 0
  rt.ready.length = 0
})

/* --------------------------------------------------------------- 1) 订阅 */

describe('Phase 161 §1：注册即订阅，一个主题全局一条', () => {
  it('`defineRealtimeQuery` 一注册就订阅（不依赖 mounted、也不等首屏请求）', () => {
    expect(rt.subs).toHaveLength(0)
    defineRealtimeQuery(uniqueQueryKey('t1'), {
      topics: ['archives'],
      load: async () => 1,
    })
    // 关键：此刻还没发过任何请求，订阅已经在了 —— 启动窗口里的事件不会丢
    expect(subscribedRealtimeTopics()).toEqual(['archives'])
    expect(rt.subs.filter((sub) => sub.topic === 'archives')).toHaveLength(1)
  })

  it('两个依赖同一主题的 query 只产生**一条**订阅', async () => {
    const loadA = vi.fn(async () => 'a')
    const loadB = vi.fn(async () => 'b')
    const a = useRealtimeQuery(uniqueQueryKey('t2a'), {
      topics: ['archives', 'review-grants'],
      load: loadA,
    })
    const b = useRealtimeQuery(uniqueQueryKey('t2b'), {
      topics: ['archives'],
      load: loadB,
    })
    await flushPromises()

    expect(rt.subs.filter((sub) => sub.topic === 'archives')).toHaveLength(1)
    expect(subscribedRealtimeTopics()).toEqual(['archives', 'review-grants'])

    // 一条订阅同时喂给两个 query
    emit('archives')
    await flushWindow()
    expect(loadA).toHaveBeenCalledTimes(1)
    expect(loadB).toHaveBeenCalledTimes(1)
    a.dispose()
    b.dispose()
  })

  it('没人再依赖某主题时才退订（dispose 幂等）', () => {
    const a = defineRealtimeQuery(uniqueQueryKey('t3a'), { topics: ['archives'], load: async () => 1 })
    const b = defineRealtimeQuery(uniqueQueryKey('t3b'), { topics: ['archives'], load: async () => 2 })
    a.dispose()
    expect(subscribedRealtimeTopics()).toEqual(['archives'])
    a.dispose() // 幂等：再调不影响 b
    expect(subscribedRealtimeTopics()).toEqual(['archives'])
    b.dispose()
    expect(subscribedRealtimeTopics()).toEqual([])
  })

  it('`bindRealtimeQueries()` 幂等：重复绑定不会多出订阅', () => {
    defineRealtimeQuery(uniqueQueryKey('t4'), { topics: ['task-center'], load: async () => 1 })
    bindRealtimeQueries()
    bindRealtimeQueries()
    expect(rt.subs.filter((sub) => sub.topic === 'task-center')).toHaveLength(1)
    expect(rt.ready).toHaveLength(1)
  })
})

/* --------------------------------------------------------------- 2) 合并刷新 */

describe('Phase 161 §2：事件 → 标脏 → 在屏合并刷新', () => {
  it('一轮写操作多个事件只打一次接口', async () => {
    const load = vi.fn(async () => 'v1')
    const query = useRealtimeQuery(uniqueQueryKey('t5'), {
      topics: ['archives', 'review-grants', 'notifications'],
      load,
    })
    await query.ensureFresh()
    expect(load).toHaveBeenCalledTimes(1)

    emit('archives')
    emit('review-grants')
    emit('notifications')
    await flushWindow()

    // 合并窗口 → 只多打一轮
    expect(load).toHaveBeenCalledTimes(2)
    expect(query.dirty.value).toBe(false)
  })

  it('不在屏（deactivate）只标脏，`ensureFresh()` 才拉', async () => {
    const load = vi.fn(async () => 'v1')
    const query = useRealtimeQuery(uniqueQueryKey('t6'), { topics: ['archives'], load })
    await query.ensureFresh()

    query.deactivate()
    emit('archives')
    await flushWindow()
    expect(load).toHaveBeenCalledTimes(1) // 没在屏 → 不打请求
    expect(query.dirty.value).toBe(true) // 但记住「脏了」

    // 切回该页签（TaskCenterView 的 refreshTab → activateTab + ensureFresh）
    query.activate()
    await query.ensureFresh()
    expect(load).toHaveBeenCalledTimes(2)
  })

  it('在飞时再来事件复用同一个 Promise，不叠加请求', async () => {
    const gate = deferred<string>()
    const load = vi.fn(() => gate.promise)
    const query = useRealtimeQuery(uniqueQueryKey('t7'), { topics: ['archives'], load })

    const first = query.refresh()
    const second = query.refresh()
    expect(load).toHaveBeenCalledTimes(1)

    gate.resolve('v1')
    await Promise.all([first, second])
    expect(query.data.value).toBe('v1')
  })

  it('首次 ready 不重复拉；第二次（重连）才补拉', async () => {
    const load = vi.fn(async () => 'v1')
    const query = useRealtimeQuery(uniqueQueryKey('t8'), { topics: ['archives'], load })
    await query.ensureFresh()
    expect(load).toHaveBeenCalledTimes(1)

    // 首次连上：首屏请求已经完成 → 不应再打一轮（250ms 合并窗口也不该排）
    for (const handler of [...rt.ready]) handler()
    await flushWindow()
    expect(load).toHaveBeenCalledTimes(1)

    // 第二次 ready = 重连：断线期间丢了什么不知道 → 必须补一次
    for (const handler of [...rt.ready]) handler()
    await flushWindow()
    expect(load).toHaveBeenCalledTimes(2)
  })

  it('`invalidateAll()` 给「手工刷新全部」留了同一入口', async () => {
    const load = vi.fn(async () => 'v1')
    const query = useRealtimeQuery(uniqueQueryKey('t9'), { topics: [], load })
    await query.ensureFresh()
    invalidateAll()
    await flushWindow()
    expect(load).toHaveBeenCalledTimes(2)
  })

  it('**请求在飞期间**到达的事件不会被吞（结果算过期 → 自动再拉一轮）', async () => {
    // 真实故障：首屏 `load()` 还没回来时到了事件，成功回调里无脑 `dirty=false`
    // 会把它吞掉 —— 页面开着不动，别人归档了档案，工作台一直不更新。
    const stale = deferred<string>()
    const fresh = deferred<string>()
    const queue = [stale, fresh]
    const load = vi.fn(() => queue.shift()!.promise)

    const query = useRealtimeQuery<string>(uniqueQueryKey('t19'), {
      topics: ['archives'],
      load,
    })
    const inFlight = query.refresh()

    emit('archives') // 取数还没回来，事件先到
    stale.resolve('过期数据')
    await inFlight

    // 结果虽然写上了屏，但**标记为脏**：这批数据可能已经过期
    expect(query.data.value).toBe('过期数据')
    expect(query.dirty.value).toBe(true)

    fresh.resolve('新鲜数据')
    await flushWindow()

    expect(load).toHaveBeenCalledTimes(2) // 合并窗口后自己补了一轮
    expect(query.data.value).toBe('新鲜数据')
    expect(query.dirty.value).toBe(false)
  })
})

/* --------------------------------------------------------------- 3) TTL */

describe('Phase 161 §3：TTL 30 秒（keep-alive 回来不闪空态）', () => {
  it('默认 TTL 是 30 秒', () => {
    expect(DEFAULT_TTL_MS).toBe(30_000)
  })

  it('刚加载过 → 不脏、不超时 → `ensureFresh()` 不发请求', async () => {
    const load = vi.fn(async () => 'v1')
    const query = useRealtimeQuery(uniqueQueryKey('t10'), { topics: ['archives'], load })
    await query.ensureFresh()
    expect(query.isStale()).toBe(false)

    // 等价「点进详情又退回」：keep-alive 激活
    await query.ensureFresh()
    await query.ensureFresh()
    expect(load).toHaveBeenCalledTimes(1)
  })

  it('`isStale(now)` 按 TTL 判定（不依赖真实时钟）', async () => {
    const query = useRealtimeQuery(uniqueQueryKey('t11'), { topics: [], load: async () => 1 })
    // 从没加载过 → 一定算过期
    expect(query.isStale()).toBe(true)
    await query.ensureFresh()

    const base = query.lastLoadedAt()
    expect(query.isStale(base + 29_000)).toBe(false)
    expect(query.isStale(base + 31_000)).toBe(true)
  })

  it('超过 TTL → 重拉（且是**后台**刷新：保留旧数据、不盖遮罩）', async () => {
    const load = vi.fn(async () => 'v1')
    const query = useRealtimeQuery(uniqueQueryKey('t12'), {
      topics: [],
      ttlMs: 0,
      load,
    })
    await query.ensureFresh()
    expect(query.data.value).toBe('v1')
    expect(query.loading.value).toBe(false)

    await query.ensureFresh()
    expect(load).toHaveBeenCalledTimes(2)
    // 后台刷新期间 data 一直是旧值（页面不闪空态）
    expect(query.data.value).toBe('v1')
  })

  it('首屏用 `loading`，后续刷新用 `refreshing`（页面据此决定盖不盖遮罩）', async () => {
    const first = deferred<string>()
    const second = deferred<string>()
    const queue = [first, second]
    const query = useRealtimeQuery<string>(uniqueQueryKey('t13'), {
      topics: [],
      load: () => queue.shift()!.promise,
    })

    const p1 = query.refresh()
    expect(query.loading.value).toBe(true)
    expect(query.refreshing.value).toBe(false)
    first.resolve('v1')
    await p1
    expect(query.loading.value).toBe(false)

    // 第二次：已有数据 → 走 refreshing（页面保留内容，不盖整块遮罩）
    const p2 = query.refresh({ background: true })
    expect(query.refreshing.value).toBe(true)
    expect(query.loading.value).toBe(false)
    second.resolve('v2')
    await p2
    expect(query.data.value).toBe('v2')
  })
})

/* --------------------------------------------------------------- 4) 竞态 / 失败 / 卸载 */

describe('Phase 161 §4：只认最后一次 · 失败不覆盖 · dispose 后安静', () => {
  it('`force` 时慢的老响应被丢弃，不覆盖新数据', async () => {
    const old = deferred<string>()
    const fresh = deferred<string>()
    const queue = [old, fresh]
    const query = defineRealtimeQuery<string>(uniqueQueryKey('t14'), {
      topics: [],
      load: () => queue.shift()!.promise,
    })

    const p1 = query.refresh()
    const p2 = query.refresh({ force: true })

    // 老请求先回来（真实场景：翻页后上一页的响应迟到）
    old.resolve('旧页')
    await flushPromises()
    expect(query.data.value).toBe(null)

    fresh.resolve('新页')
    await Promise.all([p1, p2])
    expect(query.data.value).toBe('新页')
  })

  it('失败：保留旧数据 + 透出原文 + 调 onError', async () => {
    let shouldFail = false
    const onError = vi.fn()
    const query = useRealtimeQuery<string>(uniqueQueryKey('t15'), {
      topics: ['archives'],
      load: async () => {
        if (shouldFail) throw new Error('后端说：档案已被删除')
        return 'v1'
      },
      onError,
    })
    await query.ensureFresh()
    expect(query.data.value).toBe('v1')

    shouldFail = true
    await query.refresh()

    expect(query.data.value).toBe('v1') // 失败不动数据（页面不空白）
    expect(query.errorText.value).toBe('后端说：档案已被删除')
    expect(onError).toHaveBeenCalledTimes(1)
  })

  it('成功一次后 `errorText` 清空（重试成功要能自愈）', async () => {
    let shouldFail = true
    const query = useRealtimeQuery<string>(uniqueQueryKey('t16'), {
      topics: [],
      load: async () => {
        if (shouldFail) throw new Error('boom')
        return 'ok'
      },
    })
    await query.refresh()
    expect(query.errorText.value).toBe('boom')

    shouldFail = false
    await query.refresh()
    expect(query.errorText.value).toBe('')
    expect(query.data.value).toBe('ok')
  })

  it('`dispose()` 之后：事件不刷、在飞响应不写状态', async () => {
    const gate = deferred<string>()
    const load = vi.fn(() => gate.promise)
    const query = useRealtimeQuery(uniqueQueryKey('t17'), { topics: ['archives'], load })
    const pending = query.refresh()
    expect(load).toHaveBeenCalledTimes(1)

    query.dispose()
    gate.resolve('迟到')
    await pending
    expect(query.data.value).toBe(null) // 卸载后回来的响应不再写 ref
    expect(subscribedRealtimeTopics()).toEqual([])
  })

  it('`defineRealtimeAction` 语义与 query 一致（只跑动作、不持数据）', async () => {
    const run = vi.fn()
    const action = useRealtimeQuery(uniqueQueryKey('t18'), {
      topics: ['archives'],
      load: async () => {
        run()
      },
    })
    await action.ensureFresh()
    expect(run).toHaveBeenCalledTimes(1)

    emit('archives')
    await flushWindow()
    expect(run).toHaveBeenCalledTimes(2)

    const plain = defineRealtimeAction(uniqueQueryKey('t18b'), {
      topics: ['review-grants'],
      run: () => run(),
    })
    plain.activate()
    await plain.ensureFresh()
    expect(run).toHaveBeenCalledTimes(3)
  })
})

/* --------------------------------------------------------------- 5) 迁移范围（源码守卫） */

describe('Phase 161 §5：页面不再各自订阅（迁移范围守卫）', () => {
  const migrated: Record<string, string> = {
    'views/TaskCenterView.vue': source('./views/TaskCenterView.vue'),
    'views/ArchivesView.vue': source('./views/ArchivesView.vue'),
    'views/DashboardView.vue': source('./views/DashboardView.vue'),
    'views/FormFillView.vue': source('./views/FormFillView.vue'),
    'components/TeacherArchiveTabs.vue': source('./components/TeacherArchiveTabs.vue'),
  }

  it('迁移过的页面全部改走查询层，不再直接 `onRealtime`', () => {
    for (const [name, raw] of Object.entries(migrated)) {
      const text = stripComments(raw)
      expect(text, name).toContain("from '@/utils/realtimeQueries'")
      expect(text, name).not.toMatch(/from '@\/utils\/realtime'/)
      expect(text, name).not.toContain('onRealtime(')
      expect(text, name).not.toContain('debouncedRefresh(')
    }
  })

  it('`task-center` 页签补齐了 `archives` / `review-grants` 主题（别人改了这页也变）', () => {
    const text = stripComments(migrated['views/TaskCenterView.vue'])
    expect(text).toMatch(/REALTIME_TOPICS = \[[^\]]*'archives'[^\]]*\]/)
    expect(text).toMatch(/REALTIME_TOPICS = \[[^\]]*'review-grants'[^\]]*\]/)
    expect(text).toMatch(/REALTIME_TOPICS = \[[^\]]*'task-center'[^\]]*\]/)
  })

  it('keep-alive 页面都有 `onActivated`（切回来按 TTL 判断要不要重拉）', () => {
    for (const name of [
      'views/TaskCenterView.vue',
      'views/ArchivesView.vue',
      'views/DashboardView.vue',
    ]) {
      expect(stripComments(migrated[name]), name).toContain('onActivated(')
    }
  })

  it('深链（同路由只变 query）有 `watch` 跟上', () => {
    expect(stripComments(migrated['views/TaskCenterView.vue'])).toMatch(
      /watch\(\s*\(\) => route\.query\.tab/,
    )
    const archives = stripComments(migrated['views/ArchivesView.vue'])
    // 从填报页回来时 archive_id 不变、只有 path 变 —— 依赖里必须有 path
    expect(archives).toMatch(
      /watch\(\s*\(\) => \[route\.path, route\.query\.archive_id, route\.query\.tab\]/,
    )
    expect(archives).toContain("if (path !== '/archives') return")
  })

  it('冷启动 `?tab=` 也生效；管理端激活走 TTL 而不是每次强拉', () => {
    const archives = stripComments(migrated['views/ArchivesView.vue'])
    expect(archives).toContain('async function applyInitialRouteTab')
    expect(archives).toMatch(/ADMIN_TAB_STATUS\[tab\]/)
    expect(archives).toMatch(/teacherTabsRef\.value\?\.setTab\(tab\)/)
    expect(archives).toMatch(/onMounted[\s\S]{0,1600}?applyInitialRouteTab\(queryTab\)/)
    expect(archives).toMatch(/refreshOnActivate[\s\S]{0,700}?listQuery\.ensureFresh\(\)/)
    expect(archives).toMatch(/refreshOnActivate[\s\S]{0,900}?detailAction\.ensureFresh\(\)/)
  })

  it('教师页 keep-alive 回来时，两条数据源都按 TTL 补', () => {
    const teacher = stripComments(migrated['components/TeacherArchiveTabs.vue'])
    // Phase 244：四页签合并后只剩两条数据源（档案 + 材料），审核人文案随 `fetchMyReviewers` 下线
    expect(teacher).toMatch(/refreshIfStale[\s\S]{0,400}?archivesQuery\.isStale\(\)/)
    expect(teacher).toMatch(/refreshIfStale[\s\S]{0,400}?itemsQuery\.isStale\(\)/)
  })

  it('`MainLayout` 里挂了全局绑定（只一次）', () => {
    const layout = stripComments(source('./layouts/MainLayout.vue'))
    expect(layout).toContain('bindRealtimeQueries()')
  })
})
