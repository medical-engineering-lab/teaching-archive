<script setup lang="ts">
/**
 * Phase 178：档案类型三段筛选 —— `全部 (12) | 维护档案 (9) | 项目档案 (3)`。
 *
 * ```text
 * 教师端「我的档案」        三个页签共用这一个筛选（页签先分桶，再按类型筛）
 * 管理端「我维护的档案」    取代原先那个没有 placeholder、显示「请选择」的 el-select
 * ```
 *
 * 边界（`docs/phase178-archive-type-filter.md` §3.2）：
 * - **只负责 UI**：不请求接口、不查询、不分页、不分组 —— 一律由调用方做；
 * - `counts` 可省：不传时**不渲染括号**（不是渲染 `(0)` / `(undefined)`）；
 * - 用原生 `<button role="tab">` 而不是 `el-select`：三段总览本身就是筛选的可见入口，
 *   藏进下拉就又回到「请选择」那种弱入口；
 * - 判定口径不在这里 —— `archive_type === 'PROJECT'` 才算项目，其余一律个人，
 *   唯一真源是 `utils/archiveType.ts`。
 */
import {
  ARCHIVE_TYPE_OPTIONS,
  type ArchiveTypeCounts,
  type ArchiveTypeValue,
} from '@/utils/archiveType'

const props = defineProps<{
  modelValue: ArchiveTypeValue
  counts?: ArchiveTypeCounts
}>()

const emit = defineEmits<{
  'update:modelValue': [value: ArchiveTypeValue]
}>()

/** 没传 `counts` 时返回 `null` → 模板整块不渲染（连括号都不出现）。 */
function countOf(value: ArchiveTypeValue): number | null {
  if (!props.counts) return null
  return props.counts[value]
}
</script>

<template>
  <div class="archive-type-filter" role="tablist" aria-label="档案类型">
    <button
      v-for="option in ARCHIVE_TYPE_OPTIONS"
      :key="option.value"
      type="button"
      role="tab"
      class="archive-type-filter__item"
      :class="{ 'is-active': option.value === modelValue }"
      :aria-selected="option.value === modelValue"
      :data-type="option.value"
      @click="emit('update:modelValue', option.value)"
    >
      <span class="archive-type-filter__label">{{ option.label }}</span>
      <span v-if="countOf(option.value) !== null" class="archive-type-filter__count">
        ({{ countOf(option.value) }})
      </span>
    </button>
  </div>
</template>

<style scoped>
.archive-type-filter {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  gap: 2px;
  padding: 2px;
  border-radius: 6px;
  background: var(--el-fill-color-light);
}

.archive-type-filter__item {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 5px 12px;
  border: none;
  border-radius: 4px;
  background: transparent;
  font-size: 13px;
  line-height: 1.4;
  color: var(--el-text-color-regular);
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 0.15s, color 0.15s;
}

.archive-type-filter__item:hover {
  color: var(--el-color-primary);
}

.archive-type-filter__item.is-active {
  background: var(--el-bg-color);
  color: var(--el-color-primary);
  font-weight: 600;
  box-shadow: 0 1px 2px rgb(0 0 0 / 8%);
}

.archive-type-filter__count {
  font-weight: 400;
  font-variant-numeric: tabular-nums;
  color: var(--el-text-color-secondary);
}

.archive-type-filter__item.is-active .archive-type-filter__count {
  color: inherit;
}
</style>
