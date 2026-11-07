/**
 * 实时查询缓存与失效（Phase 161）。
 *
 * ```text
 * 问题（真实故障）
 *   每个页面自己 onRealtime(topic, () => { refresh(); })：
 *   · 一轮写操作 = 一个 topic 事件 + 一次重连补拉 → 同一页连打两三遍接口；
 *   · 页面只订阅自己记得的那几个 topic（task-center 少订 archives / review-grants），
 *     别人改了东西，这页一直显示旧数据；
 *   · 「先 await 首屏、后注册订阅」—— 启动那一小段时间里到的事件直接丢；
 *   · 切页签 / 从 keep-alive 回来只重算红点、不重拉数据 → 点开还是旧的。
 *
 * 解决：把「这份数据依赖于哪些主题」登记成 query，订阅、标脏、去重、TTL 都在这里做。
 *
 *   const q = useRealtimeQuery('task-center:review', {
 *     topics: ['task-center', 'notifications', 'archives', 'review-grants'],
 *     load: () => fetchMyTasks(),
 *     apply: (payload) => { rows.value = payload.rows },
 *   })
 *   await q.ensureFresh()   // 脏了 / 超 TTL / 没加载过 → 才发请求
 *
 * 六大语义（与交办单一一对应）：
 *
 * 1. **一个主题全局只订一次**：`topicSubs` 里记着 off；同一 topic 的第 N 个 query 不再订阅。
 *    订阅在**注册时**就建立（不是挂载后才建），所以「先注册 query、再发首屏请求」，
 *    启动窗口里的事件不会丢。
 * 2. **不在当前页签只标脏**：事件到达 → `dirty = true`。只有 `active` 的 query 才立刻刷新；
 *    非 active 的等 `ensureFresh()`（切页签 / onActivated 时调）再拉。
 * 3. **TTL 30 秒**：`isStale()` = 距上次加载超过 TTL。切回来不到 30 秒直接用缓存（不转圈）。
 * 4. **只认最后一次响应**：每个 query 自带 `seq`，慢的老请求回来一律丢弃（不覆盖新数据）。
 * 5. **后台刷新保留旧数据**：`data` 只在成功时整体替换，失败不动；`loading` 只在**首次**
 *    （还没有任何数据）时为真，后台刷新走 `refreshing`，页面据此决定要不要盖遮罩。
 * 6. **同一轮写操作合并**：事件 + 重连补拉 + 多个主题 → 250ms 内合并成一轮 flush，
 *    同一个 query 在本轮只发一次请求（在飞时再调 `refresh()` 复用同一个 Promise）。
 *
 * 为什么是模块单例而不是 Pinia store：本仓的页面级 spec 大多**不装 pinia**
 * （`mount(Component)` 直接挂）。用 Pinia 会让 6 个页面、十几个用例全得补 pinia 夹具，
 * 而这里需要的只是「跨组件共享一份注册表」——模块作用域就够了（等价全局单例）。
 */

import { ref, type Ref } from 'vue'

import { onRealtime, onRealtimeReady } from '@/utils/realtime'

/** 默认新鲜期：30 秒内切回来不重拉（与工作台 Phase 159 的口径一致）。 */
export const DEFAULT_TTL_MS = 30_000
/** 事件合并窗口：一轮写操作会同时产生 topic 事件与重连补拉。 */
export const DEFAULT_FLUSH_DELAY_MS = 250

let flushDelayMs = DEFAULT_FLUSH_DELAY_MS

export interface RealtimeQueryOptions<T> {
  /** 这份数据依赖哪些实时主题（缺一个就会出现「别人改了我不变」）。 */
  topics: readonly string[]
  /** 取数：**只发请求、不改页面状态**（改状态放 `apply`，才能被 `seq` 保护）。 */
  load: () => Promise<T>
  /** 结果落地（仅在「这是最后一次请求」时调用）。 */
  apply?: (data: T) => void
  /** 失败回调（页面自己决定弹不弹错）。 */
  onError?: (err: unknown) => void
  /** 覆盖默认 TTL。 */
  ttlMs?: number
}

export interface RealtimeQueryHandle<T> {
  readonly key: string
  readonly topics: readonly string[]
  /** 最近一次成功加载的结果（失败不改）。 */
  readonly data: Ref<T | null>
  /** **首次**加载中（还没有任何数据）→ 页面用它盖整块遮罩。 */
  readonly loading: Ref<boolean>
  /** 后台刷新中（已有旧数据）→ 页面保留内容、最多转个小圈。 */
  readonly refreshing: Ref<boolean>
  readonly ready: Ref<boolean>
  /** 事件到达但还没刷新过。 */
  readonly dirty: Ref<boolean>
  readonly errorText: Ref<string>
  /** 上次成功加载的时间戳（ms）；从未加载过是 0。 */
  lastLoadedAt: () => number
  /** 脏了 / 没加载过 / 超过 TTL。 */
  isStale: (now?: number) => boolean
  markStale: () => void
  /** 外部已经加载过（例如工作台自己的首屏）→ 记账，不要重复拉。 */
  markFresh: () => void
  refresh: (opts?: { background?: boolean; force?: boolean }) => Promise<void>
  ensureFresh: () => Promise<void>
  /** 组件在屏（keep-alive 激活 / 页签选中）。 */
  activate: () => void
  deactivate: () => void
  /** 组件卸载：从注册表摘掉并释放主题订阅（幂等）。 */
  dispose: () => void
}

/** 所有 query 的注册表（按 key 去重：同一 key 复用同一份数据）。 */
const registry = new Map<string, RealtimeQuery<unknown>>()
let keySeq = 0

/**
 * 给「同一组件可能被多次挂载」的场景生成唯一 key（列表页 / 面板）。
 *
 * 为什么需要：注册表按 key 去重，而组件里 `load` / `apply` 闭包捕获的是**这一次挂载**的
 * ref。若两次挂载共用同一个 key，第二次会拿到第一次的闭包 —— 数据写进了已经卸载的
 * 组件（测试里表现为「列表一直是旧的 / 断言拿到上一次的数」）。
 * 单例页面（`MainLayout` 那层）不需要它；页面级 / 组件级 query 一律用它。
 */
export function uniqueQueryKey(base: string): string {
  keySeq += 1
  return `${base}#${keySeq}`
}

/** 已订阅的主题 → 反订阅函数（**全局每个 topic 只有一条**）。 */
const topicSubs = new Map<string, () => void>()
/** 通道就绪（含重连）兜底：只订一次。 */
let readyOff: (() => void) | null = null
/** 首次 ready 只记录不补拉：首屏请求已经在飞，补拉只会重复打一轮。 */
let hasSeenReady = false
let flushTimer: ReturnType<typeof setTimeout> | null = null

class RealtimeQuery<T> implements RealtimeQueryHandle<T> {
  readonly data: Ref<T | null> = ref<T | null>(null) as Ref<T | null>
  readonly loading = ref(false)
  readonly refreshing = ref(false)
  readonly ready = ref(false)
  readonly dirty = ref(true)
  readonly errorText = ref('')

  private seq = 0
  /**
   * 「标脏次数」计数器 —— 用来判断**请求在飞期间**有没有新事件到达。
   *
   * 场景（真实故障，Phase 161 修）：首屏 `load()` 还没回来时到了事件 →
   * 若成功回调里无脑 `dirty = false`，这条事件就被吞了，页面停在旧数据上。
   * 所以 `refresh()` 开始时拍一张快照，成功时发现计数器变了 ⇒ 这批数据**可能已经过期**，
   * 保留 `dirty` 并再排一轮合并刷新。
   */
  private staleSeq = 0
  private loadedAt = 0
  private active = false
  private disposed = false
  private pending: Promise<void> | null = null
  private readonly ttlMs: number

  constructor(
    readonly key: string,
    private readonly options: RealtimeQueryOptions<T>,
  ) {
    this.ttlMs = options.ttlMs ?? DEFAULT_TTL_MS
  }

  get topics(): readonly string[] {
    return this.options.topics
  }

  get isActive(): boolean {
    return this.active && !this.disposed
  }

  get isDirty(): boolean {
    return this.dirty.value
  }

  hasTopic(topic: string): boolean {
    return this.options.topics.includes(topic)
  }

  lastLoadedAt(): number {
    return this.loadedAt
  }

  isStale(now: number = Date.now()): boolean {
    if (!this.ready.value) return true
    return now - this.loadedAt >= this.ttlMs
  }

  markStale(): void {
    this.dirty.value = true
    this.staleSeq += 1
  }

  markFresh(): void {
    this.ready.value = true
    this.dirty.value = false
    this.loadedAt = Date.now()
  }

  /**
   * 发一次请求。
   *
   * `force`：参数变了（筛选 / 翻页 / 切学年）必须重拉 —— 此时哪怕上一笔还在飞也要发新的；
   * 不带 `force` 时若已有在飞请求，**复用同一个 Promise**（一次点击不会打两次接口）。
   */
  async refresh(opts: { background?: boolean; force?: boolean } = {}): Promise<void> {
    if (this.disposed) return
    if (this.pending && !opts.force) return this.pending

    // `force` 时 seq 也照样递增 —— 在飞那笔回来的响应会因序号不匹配被丢弃
    const seq = (this.seq += 1)
    // 拍下"标脏次数"：请求在飞期间若又有事件到达，这批结果不能算最新
    const staleAtStart = this.staleSeq
    if (!this.ready.value) this.loading.value = true
    else if (opts.background !== false) this.refreshing.value = true

    const task = (async () => {
      try {
        const result = await this.options.load()
        // 慢的老请求回来 / 已被新请求取代 / 组件已卸载 → 一律丢弃
        if (seq !== this.seq || this.disposed) return
        this.options.apply?.(result)
        this.data.value = result
        this.ready.value = true
        this.loadedAt = Date.now()
        this.errorText.value = ''
        if (this.staleSeq === staleAtStart) {
          this.dirty.value = false
        } else {
          // 取数期间又来了事件 → 结果可能已经过期：保留脏标记，再排一轮
          this.dirty.value = true
          if (this.active) scheduleFlush()
        }
      } catch (err) {
        if (seq !== this.seq || this.disposed) return
        this.errorText.value = err instanceof Error ? err.message : '刷新失败'
        this.options.onError?.(err)
      } finally {
        if (seq === this.seq) {
          this.loading.value = false
          this.refreshing.value = false
        }
      }
    })()

    // `force` 时上一笔仍在飞：记账换成新的那笔（旧的回来会被 seq 丢掉）
    this.pending = task
    try {
      await task
    } finally {
      if (this.pending === task) this.pending = null
    }
  }

  async ensureFresh(): Promise<void> {
    if (this.disposed) return
    if (this.dirty.value || this.isStale()) {
      await this.refresh({ background: this.ready.value })
    }
  }

  activate(): void {
    this.active = true
  }

  deactivate(): void {
    this.active = false
  }

  dispose(): void {
    if (this.disposed) return
    this.disposed = true
    this.active = false
    // 作废在飞请求：卸载后回来的响应不再写任何 ref
    this.seq += 1
    if (registry.get(this.key) === (this as unknown as RealtimeQuery<unknown>)) {
      registry.delete(this.key)
    }
    for (const topic of this.options.topics) releaseTopicIfUnused(topic)
  }
}

/* --------------------------------------------------------------------------- *
 * 注册 / 订阅 / 失效
 * --------------------------------------------------------------------------- */

function ensureReadySubscribed(): void {
  if (readyOff) return
  readyOff = onRealtimeReady(() => {
    // 首次连上不算“重连”：首屏请求已经在飞，补拉会导致同一页两轮请求。
    const first = !hasSeenReady
    hasSeenReady = true
    invalidateAll({ skipRecent: first })
  })
}

function ensureTopicSubscribed(topic: string): void {
  if (topicSubs.has(topic)) {
    ensureReadySubscribed()
    return
  }
  ensureReadySubscribed()
  topicSubs.set(
    topic,
    onRealtime(topic, () => markTopicStale(topic)),
  )
}

function releaseTopicIfUnused(topic: string): void {
  for (const query of registry.values()) {
    if (query.hasTopic(topic)) return
  }
  const off = topicSubs.get(topic)
  if (off) {
    off()
    topicSubs.delete(topic)
  }
}

function scheduleFlush(): void {
  if (flushTimer) return
  flushTimer = setTimeout(() => {
    flushTimer = null
    flushActive()
  }, flushDelayMs)
}

/** 只刷「在屏」的脏 query：不在当前页签的等切过去再拉（省请求、也不闪别人的空态）。 */
function flushActive(): void {
  for (const query of registry.values()) {
    if (query.isActive && query.isDirty) void query.refresh({ background: true })
  }
}

/** 某个主题有事件 → 所有依赖它的 query 标脏；在屏的合并成一轮刷新。 */
export function markTopicStale(topic: string): void {
  let needFlush = false
  for (const query of registry.values()) {
    if (!query.hasTopic(topic)) continue
    query.markStale()
    if (query.isActive) needFlush = true
  }
  if (needFlush) scheduleFlush()
}

/**
 * 全部标脏（重连补拉 / 手工「刷新全部」）。
 *
 * `skipRecent`：首次连接 `__ready__` 时用 —— 刚加载完（<1s）或正在飞的 query
 * 不要因为“通道刚连上”再打一轮；它们的数据已经是新的。重连时不传，照常补拉。
 */
export function invalidateAll(opts: { skipRecent?: boolean } = {}): void {
  const now = Date.now()
  let needFlush = false
  for (const query of registry.values()) {
    if (opts.skipRecent) {
      if (query.loading.value || query.refreshing.value) continue
      const last = query.lastLoadedAt()
      if (last > 0 && now - last < 1000) continue
    }
    query.markStale()
    if (query.isActive) needFlush = true
  }
  if (needFlush) scheduleFlush()
}

/**
 * 注册（或复用）一个实时 query。
 *
 * 注意：**注册即订阅** —— 主题订阅在这里建立，早于页面的首个请求，
 * 所以「页面还没加载完就来的事件」不会丢（只会把 query 标脏）。
 */
export function defineRealtimeQuery<T>(
  key: string,
  options: RealtimeQueryOptions<T>,
): RealtimeQueryHandle<T> {
  const existing = registry.get(key)
  if (existing) {
    for (const topic of existing.topics) ensureTopicSubscribed(topic)
    return existing as unknown as RealtimeQueryHandle<T>
  }
  const query = new RealtimeQuery<T>(key, options)
  registry.set(key, query as unknown as RealtimeQuery<unknown>)
  for (const topic of options.topics) ensureTopicSubscribed(topic)
  return query
}

/** 注册并立刻标记为「在屏」（页面 setup 里直接用这个）。 */
export function useRealtimeQuery<T>(
  key: string,
  options: RealtimeQueryOptions<T>,
): RealtimeQueryHandle<T> {
  const query = defineRealtimeQuery(key, options)
  query.activate()
  return query
}

/**
 * 只需要「按主题触发一个动作」的场景（子面板 `reload()`、抽屉 `refresh()`）——
 * 语义与 query 完全一致（主题 → 标脏 → 在屏才刷 → TTL），只是不持有数据。
 */
export function defineRealtimeAction(
  key: string,
  options: { topics: readonly string[]; run: () => void | Promise<void>; ttlMs?: number },
): RealtimeQueryHandle<void> {
  return defineRealtimeQuery<void>(key, {
    topics: options.topics,
    ttlMs: options.ttlMs,
    load: async () => {
      await options.run()
    },
  })
}

/**
 * 全局绑定器：**只挂一次**（`MainLayout` 的 `onMounted`）。
 *
 * 幂等：订阅本身在注册时已经建好，这里做的是「确保就绪兜底已挂 + 给已注册的 query
 * 补一遍主题订阅」（例如 MainLayout 之前某个页面先注册了）。重复调用无副作用。
 */
export function bindRealtimeQueries(): void {
  ensureReadySubscribed()
  for (const query of registry.values()) {
    for (const topic of query.topics) ensureTopicSubscribed(topic)
  }
}

/** 仅供测试：清空注册表 / 订阅 / 合并定时器（不改变已挂载组件的行为）。 */
export function resetRealtimeQueries(): void {
  for (const query of [...registry.values()]) query.dispose()
  registry.clear()
  for (const off of [...topicSubs.values()]) off()
  topicSubs.clear()
  if (readyOff) {
    readyOff()
    readyOff = null
  }
  hasSeenReady = false
  if (flushTimer) {
    clearTimeout(flushTimer)
    flushTimer = null
  }
}

/** 仅供测试：合并窗口调成 0（避免用例等 250ms）。 */
export function setRealtimeFlushDelayForTest(ms: number): void {
  flushDelayMs = ms
}

/** 仅供测试：当前已订阅的主题（断言「一个主题只有一条订阅」）。 */
export function subscribedRealtimeTopics(): string[] {
  return [...topicSubs.keys()].sort()
}

export const __resetRealtimeQueriesForTest = resetRealtimeQueries
