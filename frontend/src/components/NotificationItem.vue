<script setup lang="ts">
/**
 * 单条通知（Phase 157）。
 *
 * 铃铛 popover / 教师抽屉 / 通知中心三处**共用这一份**渲染，不再各写一遍列表模板
 * （Phase 157 之前三处各抄一段，`maintenance_auto_submitted` 在通知中心就没跟进补映射）。
 *
 * 展示口径（三处一致）：
 * - 未读：左侧红点 + 标题加粗；已读：无圆点、标题常规字重；
 * - 类型：`NOTIFICATION_TYPE_LABELS` 的中文名（**未知类型才回落原文**，
 *   正常情况下列表里不应再出现 snake_case）；
 * - 正文最多两行截断（`-webkit-line-clamp`），不撑高列表。
 *
 * 点击只 `emit('read', item)` —— 标记已读 / 跳转由父级决定（三处的副作用不同：
 * 铃铛要减角标、通知中心要弹提示、还要按 `ref_type` 跳档案）。
 */
import { computed } from 'vue'
import {
  NOTIFICATION_LEVEL_TAGS,
  NOTIFICATION_TYPE_LABELS,
  type NotificationRow,
} from '@/api/notifications'

const props = defineProps<{ item: NotificationRow }>()
const emit = defineEmits<{ (e: 'read', item: NotificationRow): void }>()

const typeLabel = computed(() => NOTIFICATION_TYPE_LABELS[props.item.type] ?? props.item.type)
const levelTag = computed(() => NOTIFICATION_LEVEL_TAGS[props.item.level] ?? 'info')
/** `2026-10-18T09:30:00` → `10-18 09:30`（列表里不该出现完整年份，太长）。 */
const timeLabel = computed(() => {
  const raw = props.item.created_at ? String(props.item.created_at) : ''
  if (!raw) return ''
  return raw.length >= 16 ? raw.slice(5, 16).replace('T', ' ') : raw
})

function onClick(): void {
  emit('read', props.item)
}
</script>

<template>
  <div :class="['notification-item', { unread: !item.is_read }]" @click="onClick">
    <span v-if="!item.is_read" class="notification-dot" title="未读" />
    <div class="notification-body">
      <div class="notification-top">
        <el-tag size="small" :type="levelTag">{{ typeLabel }}</el-tag>
        <span class="notification-title">{{ item.title }}</span>
        <span class="notification-time">{{ timeLabel }}</span>
      </div>
      <div v-if="item.message" class="notification-message">{{ item.message }}</div>
    </div>
  </div>
</template>

<style scoped>
.notification-item {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 8px 4px;
  border-bottom: 1px dashed var(--el-border-color-lighter);
  cursor: pointer;
}

.notification-item:last-child {
  border-bottom: none;
}

.notification-item:hover {
  background: var(--el-fill-color-lighter);
}

/* 未读圆点：占位固定，已读行不至于左右抖动 */
.notification-dot {
  flex: none;
  width: 8px;
  height: 8px;
  margin-top: 7px;
  border-radius: 50%;
  background: var(--el-color-danger);
}

.notification-body {
  flex: 1;
  min-width: 0;
}

.notification-top {
  display: flex;
  align-items: center;
  gap: 8px;
}

.notification-title {
  flex: 1;
  min-width: 0;
  font-size: 13px;
  color: var(--el-text-color-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.notification-item.unread .notification-title {
  font-weight: 600;
}

.notification-time {
  flex: none;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

/* 正文两行截断 */
.notification-message {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  margin-top: 4px;
  overflow: hidden;
  font-size: 12px;
  line-height: 1.5;
  color: var(--el-text-color-regular);
}
</style>
