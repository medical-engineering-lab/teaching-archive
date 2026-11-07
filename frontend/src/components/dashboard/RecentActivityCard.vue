<script setup lang="ts">
/**
 * 最近动态（Phase 159：四张「最近 XX」卡合并成一张 Tab 卡）。
 *
 * ```text
 * 原来：最近提交 / 最近归档 / 最近待审 / 最近下发 各占一张卡
 *       ⇒ 4 张卡里可能 3 张是「暂无记录」，页面看着很空、还很占高度。
 * 现在：一张卡 + 页签切换，每 Tab 最多 5 条、行高 40px 等高。
 * ```
 *
 * 每个 Tab 的数据由父级准备好（`groups`），本组件只负责切换与渲染 ——
 * 「哪个角色有哪几个 Tab」是业务口径，不该写死在展示组件里。
 */
import { computed, ref, watch } from 'vue'

export interface ActivityItem {
  key: string
  title: string
  meta?: string
  time?: string | null
  /** 状态文案（可选，渲染成小 tag） */
  status?: string
  statusType?: 'primary' | 'success' | 'warning' | 'danger' | 'info'
}

export interface ActivityGroup {
  key: string
  label: string
  items: ActivityItem[]
  emptyText?: string
  /** 空态 CTA（可选） */
  action?: string
  to?: string
}

const props = withDefaults(
  defineProps<{
    groups: ActivityGroup[]
    loading?: boolean
  }>(),
  { loading: false },
)

const emit = defineEmits<{ (e: 'navigate', to: string): void }>()

const active = ref(props.groups[0]?.key ?? '')

/**
 * Tab 数量由角色决定（教师 2 个、教研 3 个、学院 2 个）——
 * 角色切换时 `groups` 会变，当前选中项可能已不存在 → 回落到第一个。
 */
watch(
  () => props.groups.map((g) => g.key).join(','),
  () => {
    if (!props.groups.some((g) => g.key === active.value)) {
      active.value = props.groups[0]?.key ?? ''
    }
  },
)

const current = computed(() => props.groups.find((g) => g.key === active.value) ?? null)
const rows = computed(() => (current.value?.items ?? []).slice(0, 5))

function timeLabel(value: string | null | undefined): string {
  if (!value) return ''
  const s = String(value)
  return `${s.slice(5, 10)} ${s.slice(11, 16)}`
}
</script>

<template>
  <div class="recent-activity">
    <div class="panel-head">
      <span class="panel-title">最近动态</span>
      <div class="tab-strip">
        <button
          v-for="group in groups"
          :key="group.key"
          type="button"
          class="tab-chip"
          :class="{ active: group.key === active }"
          @click="active = group.key"
        >
          {{ group.label }}
        </button>
      </div>
    </div>

    <div v-if="loading" class="skeleton-rows">
      <div v-for="i in 3" :key="i" class="skeleton-row">
        <span class="skeleton-block" style="width: 40%" />
        <span class="skeleton-block" style="width: 16%" />
      </div>
    </div>

    <div v-else-if="!rows.length" class="empty-line">
      <span>{{ current?.emptyText ?? '暂无记录' }}</span>
      <button
        v-if="current?.action && current?.to"
        type="button"
        class="empty-cta"
        @click="emit('navigate', current.to)"
      >
        {{ current.action }}
      </button>
    </div>

    <ul v-else class="activity-list">
      <li v-for="row in rows" :key="row.key" class="activity-row">
        <span class="activity-title" :title="row.title">{{ row.title }}</span>
        <el-tag
          v-if="row.status"
          size="small"
          :type="row.statusType ?? 'info'"
          effect="light"
        >
          {{ row.status }}
        </el-tag>
        <span class="activity-meta" :title="row.meta">{{ row.meta }}</span>
        <span class="activity-time">{{ timeLabel(row.time) }}</span>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.recent-activity {
  height: 100%;
}

.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  height: 28px;
}

.panel-title {
  font-size: 14px;
  font-weight: 600;
  color: #303133;
  flex-shrink: 0;
}

/* Tab 用轻量 chip，不用 el-tabs —— el-tabs 自带 40px 头部，这里只要 24px */
.tab-strip {
  display: flex;
  align-items: center;
  gap: 4px;
}

.tab-chip {
  height: 24px;
  padding: 0 10px;
  border: none;
  border-radius: 12px;
  background: transparent;
  font-size: 12px;
  color: #606266;
  cursor: pointer;
  transition:
    background-color 100ms ease,
    color 100ms ease;
}

.tab-chip:hover {
  background: #f5f7fa;
}

.tab-chip.active {
  background: #ecf5ff;
  color: var(--el-color-primary, #409eff);
}

.empty-line {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 40px;
  font-size: 13px;
  color: #909399;
}

.empty-cta {
  padding: 0;
  border: none;
  background: none;
  font-size: 13px;
  color: var(--el-color-primary, #409eff);
  cursor: pointer;
}

.activity-list {
  list-style: none;
  margin: 0;
  padding: 0;
}

.activity-row {
  display: flex;
  align-items: center;
  gap: 10px;
  height: 40px;
  padding: 0 4px;
  border-bottom: 1px solid #f2f3f5;
}

.activity-row:last-child {
  border-bottom: none;
}

.activity-title {
  flex: 1;
  min-width: 0;
  font-size: 13px;
  color: #303133;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.activity-meta {
  flex-shrink: 0;
  max-width: 34%;
  font-size: 12px;
  color: #909399;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.activity-time {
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
