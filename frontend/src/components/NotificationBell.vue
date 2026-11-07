<script setup lang="ts">
/**
 * 顶栏通知铃铛（Phase 16.6 提醒/催办）。
 *
 * 站内通知是个人资源（后端强制 `user_id = 当前用户`），无需权限码。
 * 未读数每 60 秒轮询一次；下拉**紧凑预览最近 5 条**（未读优先），支持单条/全部已读。
 *
 * Phase 60（P0-2）：改为**实时优先 + 轮询兜底** —— 订阅 `notifications` 主题（点名到人），
 * 收到即刷新未读与列表；轮询放宽到 120s，只在 SSE 不可用时兜底（不依赖它做实时）。
 *
 * Phase 157（`docs/phase157-notification-and-dot.md`）：
 * - 列表模板**抽到 `NotificationList` / `NotificationItem`**，本组件与通知中心共用一份；
 * - 紧凑预览从 20 条收到 **5 条**（「最近 5 条 + 查看全部」，面板不再当小号通知中心用）；
 * - 点通知：先标已读，再看 `ref_type` —— 只有 `archive` 有确定路由，跳档案详情抽屉；
 *   其它类型（`maintenance_item` / `archive_task_item` 等）本轮**只标已读、不硬猜路由**。
 *
 * Phase 158（用户裁决）：**教师抽屉删除**，所有角色统一进 `/notifications` 页面
 * （路由守卫不再把教师重定向回工作台）。理由：抽屉与通知页是同一份列表的两套外壳，
 * 多维护一套只会两套口径各走各的（Phase 157 已经为此吃过苦头）。
 * 铃铛红点仍是**未读数**语义（与「档案新增」小圆点是两回事，不合并）。
 *
 * Phase 184（认证续期）：**会话失效后停止轮询**。
 * 令牌过期之后，这个每 120 秒的 `setInterval` 会一直带着死令牌打 `/notifications/unread-count`，
 * 每次都被后端 401 —— 用户已经在登录页了，后台还在稳定制造错误日志。
 * 现在监听 `tams:auth:session-ended`：停表 + 取消挂起的防抖刷新，不再发任何请求。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Bell } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  fetchUnreadCount,
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
  type NotificationRow,
} from '@/api/notifications'
import { emitNotificationsChanged } from '@/utils/notificationBus'
import { notifyError } from '@/utils/notify'
import { debouncedRefresh, onRealtime, onRealtimeReady } from '@/utils/realtime'
import { SESSION_ENDED_EVENT } from '@/utils/sessionEvents'
import NotificationList from '@/components/NotificationList.vue'

const POLL_INTERVAL_MS = 120_000
/** Phase 157：紧凑预览条数（原 20 条让 popover 变成第二个通知中心）。 */
const RECENT_LIMIT = 5

const router = useRouter()
const unread = ref(0)
const items = ref<NotificationRow[]>([])
const loading = ref(false)
const visible = ref(false)

/**
 * Phase 157：角标 0 一律不显示（`el-badge` 的 `hidden`）。
 *
 * 注意这是**通知未读数**，与页签上的「档案新增」小圆点是两套口径，不要合并成一个数。
 */
const hasUnread = computed(() => unread.value > 0)
const badgeMax = 99

/** Phase 184：会话已结束 → 一切请求都不再发（组件仍挂在登录页前的最后一帧上）。 */
let sessionEnded = false

async function refresh(): Promise<void> {
  if (sessionEnded) return
  try {
    const [count, recent] = await Promise.all([
      fetchUnreadCount(),
      listNotifications({ page: 1, page_size: RECENT_LIMIT }),
    ])
    unread.value = count.unread
    items.value = recent.items
  } catch {
    /* 未登录/网络抖动时静默，不打扰用户 */
  }
}

async function onOpen(): Promise<void> {
  visible.value = true
  await refresh()
}

/**
 * 通知的跳转目标。Phase 157：**只做有把握的一种** ——
 * `archive` → `/archives?archive_id=…`（`ArchivesView` 已有该查询参数支持，直开详情抽屉）。
 * 其余 `ref_type` 返回 `null`（只标已读，不跳），等确认路由后逐个补。
 */
function routeForNotification(item: NotificationRow): string | null {
  if (item.ref_type === 'archive' && item.ref_id !== null) {
    return `/archives?archive_id=${item.ref_id}`
  }
  return null
}

async function onRead(item: NotificationRow): Promise<void> {
  if (!item.is_read) {
    try {
      const updated = await markNotificationRead(item.id)
      item.is_read = updated.is_read
      item.read_at = updated.read_at
      unread.value = Math.max(unread.value - 1, 0)
      // Phase 41：广播给工作台卡片 / 通知中心，三处未读口径保持一致
      emitNotificationsChanged()
    } catch (err) {
      notifyError(err instanceof Error ? err.message : '标记已读失败')
      return
    }
  }
  const target = routeForNotification(item)
  if (!target) return
  visible.value = false
  await router.push(target)
}

async function onReadAll(): Promise<void> {
  loading.value = true
  try {
    // 必须先调后端接口（否则刷新后又变回未读）
    const updated = await markAllNotificationsRead()
    // 本地立即全部置已读 + 角标归零（不依赖重新拉取/刷新页面）
    items.value = items.value.map((n) => ({ ...n, is_read: true }))
    unread.value = 0
    emitNotificationsChanged()
    ElMessage.success(updated ? `已标记 ${updated} 条为已读` : '没有未读通知')
    await refresh()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '操作失败')
  } finally {
    loading.value = false
  }
}

/** 查看全部：**所有角色**都跳同一个通知页（Phase 158：教师抽屉已删除）。 */
function gotoCenter(): void {
  visible.value = false
  void router.push('/notifications')
}

let timer: ReturnType<typeof setInterval> | undefined
let offTopic: (() => void) | null = null
let offReady: (() => void) | null = null

/** 实时事件与「重连补拉」常在同一轮连发 → 合并成一次请求。 */
const scheduleRefresh = debouncedRefresh(() => {
  void refresh()
})

/** Phase 184：轮询的启停做成一对，会话失效只停表、不动模板。 */
function startPolling(): void {
  if (timer) return
  // 轮询保留作兜底（SSE 不可用时未读仍能更新），但间隔放宽
  timer = setInterval(() => void refresh(), POLL_INTERVAL_MS)
}

function stopPolling(): void {
  if (timer) {
    clearInterval(timer)
    timer = undefined
  }
}

/** 会话失效（本页 401 或被其他标签页广播）：停表 + 丢弃尚未触发的防抖刷新。 */
function onSessionEnded(): void {
  sessionEnded = true
  stopPolling()
  scheduleRefresh.cancel()
}

onMounted(() => {
  sessionEnded = false
  void refresh()
  startPolling()
  offTopic = onRealtime('notifications', scheduleRefresh)
  offReady = onRealtimeReady(scheduleRefresh)
  window.addEventListener(SESSION_ENDED_EVENT, onSessionEnded)
})

onBeforeUnmount(() => {
  stopPolling()
  offTopic?.()
  offReady?.()
  scheduleRefresh.cancel()
  window.removeEventListener(SESSION_ENDED_EVENT, onSessionEnded)
})
</script>

<template>
  <el-popover v-model:visible="visible" width="420" trigger="click" @show="onOpen">
    <template #reference>
      <el-badge :value="unread" :max="badgeMax" :hidden="!hasUnread" class="bell-badge">
        <el-button text :icon="Bell" aria-label="通知" />
      </el-badge>
    </template>

    <div class="bell-head">
      <span class="bell-title">通知</span>
      <el-button link type="primary" size="small" :loading="loading" @click="onReadAll">
        全部已读
      </el-button>
    </div>

    <!-- Phase 157：紧凑预览（最近 5 条），限高交给容器 -->
    <div class="bell-list-wrap">
      <NotificationList :items="items" empty-text="暂无通知" @read="onRead" />
    </div>

    <div class="bell-foot">
      <!-- Phase 158：所有角色统一跳 /notifications（教师抽屉已删） -->
      <el-button link type="primary" size="small" @click="gotoCenter">查看全部</el-button>
    </div>
  </el-popover>
</template>

<style scoped>
.bell-badge {
  margin-right: 4px;
}

.bell-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.bell-title {
  font-weight: 600;
  font-size: 14px;
}

/* Phase 157/158：只有 popover 限高（内部滚动）；通知页跟随外层 */
.bell-list-wrap {
  max-height: 420px;
  overflow-y: auto;
}

.bell-foot {
  text-align: center;
  padding-top: 6px;
}
</style>
