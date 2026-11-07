<script setup lang="ts">
/**
 * 未读通知迷你卡（Phase 159）。
 *
 * ```text
 * 只列未读，最多 5 条；右上「全部已读」。
 * 行：类型 tag + 正文一行 + 时间。点条目：先标已读，再按 ref_type 跳转。
 * 空 → 一行灰字（「没有未读通知」），不放大插画。
 * ```
 *
 * ⚠️ 跳转只认 `ref_type === 'archive'`（与 Phase 157/158 的铃铛、通知页同一口径）：
 * 其它类型的路由没确认过，硬猜只会跳到 404 或空列表。
 */
import type { NotificationRow } from '@/api/notifications'
import { NOTIFICATION_LEVEL_TAGS, NOTIFICATION_TYPE_LABELS } from '@/api/notifications'

withDefaults(
  defineProps<{
    items: NotificationRow[]
    /** 未读总数（可能 > items.length，因为只显示 5 条） */
    total?: number
    loading?: boolean
    marking?: boolean
  }>(),
  { total: 0, loading: false, marking: false },
)

const emit = defineEmits<{
  (e: 'read', item: NotificationRow): void
  (e: 'read-all'): void
  (e: 'navigate', to: string): void
}>()

/** `MM-DD HH:mm`（年内通知不需要年份；与铃铛、通知页同一写法）。 */
function shortTime(value: string | null): string {
  if (!value) return ''
  const s = String(value)
  return `${s.slice(5, 10)} ${s.slice(11, 16)}`
}

/** 只有 archive 有确定路由（`ArchivesView` 支持 `?archive_id=` 直开详情）。 */
function targetOf(item: NotificationRow): string | null {
  if (item.ref_type === 'archive' && item.ref_id !== null) {
    return `/archives?archive_id=${item.ref_id}`
  }
  return null
}

function onClick(item: NotificationRow): void {
  emit('read', item)
  const target = targetOf(item)
  if (target) emit('navigate', target)
}
</script>

<template>
  <div class="notification-mini">
    <div class="panel-head">
      <span class="panel-title">未读通知</span>
      <div class="panel-tools">
        <span v-if="total" class="panel-count">{{ total }} 条</span>
        <button
          v-if="total"
          type="button"
          class="link-btn"
          :disabled="marking"
          @click="emit('read-all')"
        >
          {{ marking ? '处理中…' : '全部已读' }}
        </button>
      </div>
    </div>

    <div v-if="loading" class="skeleton-rows">
      <div v-for="i in 3" :key="i" class="skeleton-row">
        <span class="skeleton-block" style="width: 34%" />
        <span class="skeleton-block" style="width: 20%" />
      </div>
    </div>

    <div v-else-if="!items.length" class="empty-line">没有未读通知</div>

    <ul v-else class="notice-list">
      <li v-for="item in items" :key="item.id" class="notice-row" @click="onClick(item)">
        <el-tag size="small" :type="NOTIFICATION_LEVEL_TAGS[item.level] ?? 'info'" effect="light">
          {{ NOTIFICATION_TYPE_LABELS[item.type] ?? item.type }}
        </el-tag>
        <span class="notice-text" :title="item.message">
          {{ item.title || item.message }}
        </span>
        <span class="notice-time">{{ shortTime(item.created_at) }}</span>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.notification-mini {
  height: 100%;
}

.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 28px;
}

.panel-title {
  font-size: 14px;
  font-weight: 600;
  color: #303133;
}

.panel-tools {
  display: flex;
  align-items: center;
  gap: 10px;
}

.panel-count {
  font-size: 12px;
  color: #b1b3b8;
}

.link-btn {
  padding: 0;
  border: none;
  background: none;
  font-size: 13px;
  color: var(--el-color-primary, #409eff);
  cursor: pointer;
}

.link-btn:disabled {
  color: #c0c4cc;
  cursor: default;
}

.empty-line {
  display: flex;
  align-items: center;
  height: 40px;
  font-size: 13px;
  color: #909399;
}

.notice-list {
  list-style: none;
  margin: 0;
  padding: 0;
}

.notice-row {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 40px;
  padding: 0 4px;
  border-radius: 6px;
  border-bottom: 1px solid #f2f3f5;
  cursor: pointer;
  transition: background-color 100ms ease;
}

.notice-row:last-child {
  border-bottom: none;
}

.notice-row:hover {
  background: #fafcff;
}

.notice-text {
  flex: 1;
  min-width: 0;
  font-size: 13px;
  color: #303133;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.notice-time {
  flex-shrink: 0;
  font-size: 12px;
  color: #b1b3b8;
  font-variant-numeric: tabular-nums;
}

.skeleton-rows {
  padding-top: 2px;
}

.skeleton-row {
  display: flex;
  align-items: center;
  gap: 12px;
  height: 40px;
  border-bottom: 1px solid #f2f3f5;
}

.skeleton-block {
  display: block;
  height: 10px;
  border-radius: 4px;
  background: linear-gradient(90deg, #f2f3f5 25%, #e9ebef 37%, #f2f3f5 63%);
  background-size: 400% 100%;
  animation: skeleton-shimmer 1.4s ease infinite;
}

@keyframes skeleton-shimmer {
  0% {
    background-position: 100% 50%;
  }
  100% {
    background-position: 0 50%;
  }
}

@media (prefers-reduced-motion: reduce) {
  .skeleton-block {
    animation: none;
  }
}
</style>
