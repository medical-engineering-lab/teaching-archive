<script setup lang="ts">
/**
 * 通知中心（Phase 16.6 提醒/催办）。
 *
 * 站内通知是个人资源（后端强制 `user_id = 当前用户`），无需权限码；
 * 未读优先、再按时间倒序；支持类型/已读筛选、单条已读与全部已读。
 *
 * Phase 60（P0-2）：订阅 `notifications` 主题做实时刷新 —— 收到即按**当前筛选与页码**重拉
 * （`load()` 复用，筛选条件不被重置）；重连后靠 `onRealtimeReady` 补拉一次。
 *
 * Phase 157（`docs/phase157-notification-and-dot.md`）：
 * - 列表换成**全站共用**的 `NotificationList`（与铃铛 / 教师抽屉同一份渲染，
 *   未读圆点、类型标签、两行截断口径三处一致）；
 * - 类型筛选是**前端过滤**（后端列表接口只提供已读过滤）—— 既然要过滤，就
 *   **一次拉全**再筛再分页（`fetchAllPages`），不再「只筛当前页」那种假筛选；
 *   个人通知量可控，且筛选后分页器数字才和实际行数对得上；
 * - 顺手删掉「状态」下拉里重复的 `placeholder="全部"`；
 * - 点通知：先标已读，`ref_type === 'archive'` 时跳 `/archives?archive_id=…`（其余只标已读）。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
  NOTIFICATION_TYPE_LABELS,
  type NotificationRow,
  type NotificationType,
} from '@/api/notifications'
import { notifyError } from '@/utils/notify'
import { fetchAllPages } from '@/utils/fetchAllPages'
import { debouncedRefresh, onRealtime, onRealtimeReady } from '@/utils/realtime'
import NotificationList from '@/components/NotificationList.vue'

const router = useRouter()

const loading = ref(false)
/** 已读筛选走后端（`is_read`），类型筛选走前端 —— 两种筛选的数据源分开存。 */
const rows = ref<NotificationRow[]>([])
const page = ref(1)
const pageSize = 20
const isRead = ref<boolean | undefined>(undefined)
const type = ref<NotificationType | undefined>(undefined)

const TYPE_OPTIONS = Object.entries(NOTIFICATION_TYPE_LABELS).map(([value, label]) => ({
  value,
  label,
}))

/** 类型筛选后的全量行（分页作用于它）。 */
const filteredRows = computed(() =>
  type.value ? rows.value.filter((item) => item.type === type.value) : rows.value,
)
const total = computed(() => filteredRows.value.length)
const pageRows = computed(() =>
  filteredRows.value.slice((page.value - 1) * pageSize, page.value * pageSize),
)

const summary = computed(() =>
  type.value
    ? `仅显示「${NOTIFICATION_TYPE_LABELS[type.value]}」，共 ${total.value} 条（已拉取全部通知后筛选）`
    : '',
)

async function load(): Promise<void> {
  loading.value = true
  try {
    // Phase 157：拉**全部**（按总页数补齐），类型筛选才不是「只筛当前页」
    rows.value = await fetchAllPages((targetPage, targetSize) =>
      listNotifications({ is_read: isRead.value, page: targetPage, page_size: targetSize }),
    )
    const maxPage = Math.max(1, Math.ceil(filteredRows.value.length / pageSize))
    if (page.value > maxPage) page.value = maxPage
  } catch (err) {
    rows.value = []
    notifyError(err instanceof Error ? err.message : '加载通知失败')
  } finally {
    loading.value = false
  }
}

function onFilterChange(): void {
  page.value = 1
  void load()
}

/** 切换已读筛选 → 重新请求（后端支持）；切换类型 → 前端筛，回到第一页即可。 */
watch(type, () => {
  page.value = 1
})

/** `archive` 类通知有确定路由；其余类型本轮只标已读（不硬猜路由）。 */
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
      ElMessage.success('已标记为已读')
    } catch (err) {
      notifyError(err instanceof Error ? err.message : '标记已读失败')
      return
    }
  }
  const target = routeForNotification(item)
  if (target) await router.push(target)
}

async function onReadAll(): Promise<void> {
  try {
    const updated = await markAllNotificationsRead()
    ElMessage.success(updated ? `已标记 ${updated} 条为已读` : '没有未读通知')
    await load()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '操作失败')
  }
}

/** 实时事件 + 重连补拉可能连发 → 合并成一次重拉。 */
const scheduleRefresh = debouncedRefresh(() => {
  void load()
})

let offTopic: (() => void) | null = null
let offReady: (() => void) | null = null

onMounted(() => {
  void load()
  offTopic = onRealtime('notifications', scheduleRefresh)
  offReady = onRealtimeReady(scheduleRefresh)
})

onBeforeUnmount(() => {
  offTopic?.()
  offReady?.()
  scheduleRefresh.cancel()
})
</script>

<template>
  <div class="tams-page">
    <el-card shadow="never" class="tams-card">
      <template #header>
        <div class="header-row">
          <span>我的通知</span>
          <el-button type="primary" plain size="small" @click="onReadAll">全部已读</el-button>
        </div>
      </template>

      <el-form :inline="true" @submit.prevent="load">
        <el-form-item label="状态">
          <el-select
            v-model="isRead"
            clearable
            placeholder="全部"
            style="width: 130px"
            @change="onFilterChange"
          >
            <el-option label="未读" :value="false" />
            <el-option label="已读" :value="true" />
          </el-select>
        </el-form-item>
        <el-form-item label="类型">
          <!-- Phase 157：这里原有一个重复的 placeholder="全部"，已删（只剩一个） -->
          <el-select v-model="type" clearable placeholder="全部" style="width: 160px">
            <el-option
              v-for="opt in TYPE_OPTIONS"
              :key="opt.value"
              :label="opt.label"
              :value="opt.value"
            />
          </el-select>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="load">查询</el-button>
        </el-form-item>
        <el-form-item v-if="summary">
          <span class="hint">{{ summary }}</span>
        </el-form-item>
      </el-form>

      <NotificationList
        :items="pageRows"
        :loading="loading"
        empty-text="暂无通知"
        @read="onRead"
      />

      <el-pagination
        v-model:current-page="page"
        class="pager"
        :total="total"
        :page-size="pageSize"
        layout="total, prev, pager, next"
      />
    </el-card>
  </div>
</template>

<style scoped>
.header-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.pager {
  margin-top: 12px;
}
</style>
