<script setup lang="ts">
/**
 * 「待我处理」行动区（Phase 159 工作台核心区）。
 *
 * ```text
 * 最多 5 条，每行 40px：
 *   [标题 ...... ] [状态 tag] [截止] [按钮]
 * 空时**一行灰字 + 文字 CTA**，不用 el-empty 大插画（那东西占 3 行高度、还没信息）。
 * ```
 *
 * 为什么行内带按钮而不是「整块可点」：这 5 条对应的是**同一个页面的不同入口**
 * （待维护 → 去填报、待审核 → 去审核、待配置 → 去配置），动作比位置更重要。
 */

export interface ActionRow {
  /** 唯一键（跨类型不冲突，调用方拼前缀） */
  key: string
  /** 主标题：档案名 / 项目名 / 表单名 */
  title: string
  /** 副信息：表号 · 学年学期 · 类型等，一行省略 */
  meta?: string
  /** 状态文案（已渲染成 tag，颜色由调用方给 `type`） */
  status?: string
  statusType?: 'primary' | 'success' | 'warning' | 'danger' | 'info'
  /** 截止日期；逾期由调用方在 meta 里说明，这里只展示 */
  deadline?: string | null
  /** 是否逾期（截止日期标红） */
  overdue?: boolean
  /** 行内动作按钮文案（「去填报」「去审核」「去配置」）；不传则不给按钮 */
  action?: string
  /** 跳转目标（路由 path + query） */
  to?: string
}

withDefaults(
  defineProps<{
    title: string
    rows: ActionRow[]
    /** 空态一行字 */
    emptyText?: string
    /** 空态右侧的文字 CTA（点击跳 `emptyTo`） */
    emptyAction?: string
    emptyTo?: string
    /** 是否还在加载（渲染 3 行骨架） */
    loading?: boolean
  }>(),
  { emptyText: '暂无待处理事项', emptyAction: '', emptyTo: '', loading: false },
)

const emit = defineEmits<{ (e: 'navigate', to: string): void }>()

function go(to: string | undefined): void {
  if (!to) return
  emit('navigate', to)
}
</script>

<template>
  <div class="action-queue">
    <div class="panel-head">
      <span class="panel-title">{{ title }}</span>
      <span v-if="rows.length" class="panel-count">{{ rows.length }} 项</span>
    </div>

    <!-- 加载中：3 行等高骨架，高度与真实列表一致（不跳） -->
    <div v-if="loading" class="skeleton-rows">
      <div v-for="i in 3" :key="i" class="skeleton-row">
        <span class="skeleton-block" style="width: 46%" />
        <span class="skeleton-block" style="width: 18%" />
      </div>
    </div>

    <div v-else-if="!rows.length" class="empty-line">
      <span>{{ emptyText }}</span>
      <button v-if="emptyAction" type="button" class="empty-cta" @click="go(emptyTo)">
        {{ emptyAction }}
      </button>
    </div>

    <ul v-else class="action-list">
      <li v-for="row in rows" :key="row.key" class="action-row" @click="go(row.to)">
        <div class="action-main">
          <span class="action-title" :title="row.title">{{ row.title }}</span>
          <span v-if="row.meta" class="action-meta" :title="row.meta">{{ row.meta }}</span>
        </div>
        <div class="action-side">
          <el-tag v-if="row.status" size="small" :type="row.statusType ?? 'info'" effect="light">
            {{ row.status }}
          </el-tag>
          <span v-if="row.deadline" class="action-deadline" :class="{ overdue: row.overdue }">
            {{ row.deadline }}
          </span>
          <button v-if="row.action" type="button" class="row-action" @click.stop="go(row.to)">
            {{ row.action }}
          </button>
        </div>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.action-queue {
  height: 100%;
}

/* 标题行固定 28px（Phase 143 起沿用：有无右上角内容都不改高度） */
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

.panel-count {
  font-size: 12px;
  color: #b1b3b8;
}

.empty-line {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 40px;
  font-size: 13px;
  color: #909399;
}

.empty-cta,
.row-action {
  padding: 0;
  border: none;
  background: none;
  font-size: 13px;
  color: var(--el-color-primary, #409eff);
  cursor: pointer;
}

.empty-cta:hover,
.row-action:hover {
  color: var(--el-color-primary-light-3, #79bbff);
}

.action-list {
  list-style: none;
  margin: 0;
  padding: 0;
}

/* 行高 40px —— 5 条 = 200px，与右侧通知卡 5 条等高 */
.action-row {
  display: flex;
  align-items: center;
  gap: 12px;
  height: 40px;
  padding: 0 4px;
  border-radius: 6px;
  border-bottom: 1px solid #f2f3f5;
  cursor: pointer;
  transition: background-color 100ms ease;
}

.action-row:last-child {
  border-bottom: none;
}

.action-row:hover {
  background: #fafcff;
}

.action-main {
  flex: 1;
  min-width: 0;
}

.action-title {
  display: block;
  font-size: 13px;
  color: #303133;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.action-meta {
  display: block;
  font-size: 12px;
  line-height: 16px;
  color: #909399;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.action-side {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.action-deadline {
  font-size: 12px;
  color: #909399;
  font-variant-numeric: tabular-nums;
}

.action-deadline.overdue {
  color: #f56c6c;
}

/* ---- 骨架：高度与真实行一致，避免加载完成后列表「长出来」 ---- */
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

/* 尊重系统「减少动态效果」设置 */
@media (prefers-reduced-motion: reduce) {
  .skeleton-block {
    animation: none;
  }
}
</style>
