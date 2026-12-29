<script setup lang="ts">
import { computed } from 'vue'

import { stripLedgerPrefix } from '@/utils/archiveName'

/**
 * Phase 152（2026-10-17 用户裁决）：**档案列表统一卡片行**。
 *
 * 四个页面（维护档案配置 / 我维护的档案 / 教师端档案 / 管理端档案中心）共用本组件，
 * 保证「类型 + 名称 + 状态」与「负责人 · 截止 · 学年」两行结构、间距、hover 一致。
 *
 * ```text
 * [复选框?] [类型标签] 名称                              [状态]
 *           负责人 · 截止 · 学年/学期
 *                                          [卡片操作区]
 * ```
 *
 * 操作分类（方案 §1）：
 * - **配置类**（改派 / 催办 / 修改配置 / 撤销 / 删除记录）→ `actions` 插槽，留在卡片；
 * - **档案类**（内容 / 材料 / 附件 / 历史 / 下载 / 删除档案 / 作废整档）→ 点卡片进详情；
 * - **批量类** → 列表顶部批量操作栏（本组件只提供 `leading` 复选框）。
 *
 * 交互铁律（方案 §2）：
 * - 点卡片空白区 → `open`；
 * - 点复选框 / 操作按钮 → 不外溢（`stopPropagation`），**不打开详情**；
 * - 禁用按钮本身不派发 click（原生 disabled），故同样不会打开详情；
 * - 可点击卡片支持 `Enter` / `Space` 打开详情。
 */
/**
 * 标签配色：项目内的状态映射有两种签名 —— `maintenanceStatusTag` 返回 `TagType`、
 * `archiveStatusTag` 返回 `string`，故这里收成 `string`（与 `el-tag` 的 `type` 同宽）。
 */
type RowTagType = string

const props = withDefaults(
  defineProps<{
    /** 类型标签文案（维护档案 / 项目档案）；为空则不渲染标签。 */
    typeLabel?: string
    /** 类型标签配色（维护=success、项目=primary）。 */
    typeTag?: RowTagType
    /** 名称（档案名 / 编号+表名）。 */
    name?: string
    /** 状态文案；为空则不渲染状态标签。 */
    statusText?: string
    /** 状态配色。 */
    statusTag?: RowTagType
    /**
     * 状态标签底色（Phase 340）。
     *
     * `light`（默认，实心浅色）/ `plain`（白底描边）。「已撤销」传 `plain` ——
     * 它与「草稿」同为 `info`，只靠颜色分不开，再叠 `statusStruck` 才一眼可辨。
     */
    statusEffect?: 'light' | 'plain'
    /** 状态标签加删除线（已撤销）。 */
    statusStruck?: boolean
    /** 第二行信息项（每项一个 span，中间由 CSS 补 `·` 分隔）。 */
    metaItems?: string[]
    /** 是否渲染复选框（批量选择）。 */
    selectable?: boolean
    /** 复选框是否选中。 */
    selected?: boolean
    /** 是否渲染左侧区（含自定义 `leading` 插槽）。 */
    showLeading?: boolean
    /** 是否可点击打开详情（坏行 / 只读行传 false）。 */
    clickable?: boolean
  }>(),
  {
    typeLabel: '',
    typeTag: 'success',
    name: '',
    statusText: '',
    statusTag: 'info',
    statusEffect: 'light',
    statusStruck: false,
    metaItems: () => [],
    selectable: false,
    selected: false,
    showLeading: false,
    clickable: true,
  },
)

const emit = defineEmits<{
  /** 点击卡片空白区（或 Enter / Space）。 */
  open: []
  /** 复选框切换（携带新的选中态）。 */
  select: [value: boolean]
  /** 操作区里带 `data-action` 的按钮被点击（宿主可统一分发）。 */
  action: [key: string]
}>()

/**
 * 展示用名称：去掉自动生成的「台账-」前缀（2026-11-19 用户反馈）。
 * 四个页面共用本组件，所以在组件内统一清洗一次，宿主不用各自处理；
 * 只影响渲染，`props.name` 与后端数据保持原样。
 */
const displayName = computed(() => stripLedgerPrefix(props.name))

function onOpen(): void {
  if (!props.clickable) return
  emit('open')
}

function onKeydown(event: KeyboardEvent): void {
  if (!props.clickable) return
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    emit('open')
  }
}

/**
 * 操作区点击：**只**止冒泡 + 回抛 `data-action`，不执行任何业务。
 * 禁用按钮不派发 click（原生行为）→ 天然不会打开详情。
 */
function onActionsClick(event: MouseEvent): void {
  event.stopPropagation()
  const target = event.target as HTMLElement | null
  const holder = target?.closest?.('[data-action]') as HTMLElement | null
  const key = holder?.dataset.action
  if (key) emit('action', key)
}

function onCheckboxChange(value: unknown): void {
  emit('select', Boolean(value))
}
</script>

<template>
  <div
    class="archive-row"
    :class="{ 'is-clickable': clickable, 'is-selected': selected }"
    :role="clickable ? 'button' : undefined"
    :tabindex="clickable ? 0 : undefined"
    :aria-disabled="clickable ? undefined : 'true'"
    @click="onOpen"
    @keydown="onKeydown"
  >
    <div
      v-if="showLeading || selectable || $slots.leading"
      class="archive-row__leading"
      @click.stop
      @keydown.stop
    >
      <slot name="leading">
        <el-checkbox
          v-if="selectable"
          :model-value="selected"
          :aria-label="`选择 ${displayName}`"
          @change="onCheckboxChange"
        />
      </slot>
    </div>

    <div class="archive-row__body">
      <div class="archive-row__title">
        <el-tag v-if="typeLabel" size="small" effect="plain" :type="typeTag">{{ typeLabel }}</el-tag>
        <span class="archive-row__name" :title="displayName">{{ displayName }}</span>
        <slot name="detailExtra" />
      </div>
      <div v-if="metaItems.length || $slots.meta" class="archive-row__meta">
        <span v-for="(item, index) in metaItems" :key="index">{{ item }}</span>
        <slot name="meta" />
      </div>
    </div>

    <div class="archive-row__side">
      <el-tag
        v-if="statusText"
        size="small"
        :type="statusTag"
        :effect="statusEffect"
        :class="{ 'archive-row__status--void': statusStruck }"
      >{{ statusText }}</el-tag>
      <div
        v-if="$slots.actions"
        class="archive-row__actions"
        @click="onActionsClick"
        @keydown.stop
      >
        <slot name="actions" />
      </div>
    </div>
  </div>
</template>

<style scoped>
.archive-row {
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 68px;
  padding: 12px 16px;
  background: var(--el-fill-color-blank);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  transition:
    background-color 0.15s,
    border-color 0.15s;
}

.archive-row.is-clickable {
  cursor: pointer;
}

.archive-row.is-clickable:hover {
  background: var(--el-fill-color-light);
  border-color: var(--el-border-color-light);
}

.archive-row.is-clickable:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: 1px;
}

.archive-row.is-selected {
  background: var(--el-color-primary-light-9);
  border-color: var(--el-color-primary-light-7);
}

.archive-row__leading {
  display: flex;
  flex: none;
  align-items: center;
}

.archive-row__body {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.archive-row__title {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.archive-row__name {
  overflow: hidden;
  font-size: 14px;
  font-weight: 500;
  color: var(--el-text-color-primary);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.archive-row__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

/* 第二行各项之间的 `·`（第一项不加） */
.archive-row__meta > span + span::before {
  content: '·';
  margin-right: 10px;
  color: var(--el-text-color-placeholder);
}

.archive-row__side {
  display: flex;
  flex: none;
  flex-direction: column;
  align-items: flex-end;
  gap: 6px;
}

.archive-row__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 4px 12px;
}

.archive-row__actions :deep(.el-button) {
  margin-left: 0;
}

.archive-row__actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

/* Phase 340：「已撤销」= 白底描边 + 删除线，与「草稿」的浅灰实心分开 */
.archive-row__status--void {
  text-decoration: line-through;
  opacity: 0.72;
}
</style>
