<script setup lang="ts">
/**
 * 「本院及下级教研室」进展表（Phase 271）。
 *
 * 用户原话（截图是统计分析里的教研室维度表）：
 *
 * > 将这个表格加到项目管理-当期档案教研室列表上方
 *
 * ```text
 * 为什么值当：当期档案下面那串折叠组只有「已归档 / 完成率 / 待处理」三个数，
 *            院系负责人没法一眼看出哪个教研室的「审核中 / 已退回 / 逾期」多。
 * 口径      与统计分析页**同一个接口**（`GET /statistics/departments`，按 data_scope 收口），
 *            所以这表的数字和「统计分析 → 教研室维度」逐字一致，不会各算各的。
 * 交互      这里**不做下钻**（那是统计分析页的活儿）—— 只做总览。
 * ```
 */
import { computed, onMounted, ref, watch } from 'vue'

import { fetchStatisticsDepartments, type DimensionStatRow } from '@/api/business'
import { notifyError } from '@/utils/notify'
import { usePagedRows } from '@/composables/usePagedRows'
import { filterRowsByKeyword, useClientTableSort } from '@/composables/useTableSort'
import TablePager from '@/components/TablePager.vue'

const props = defineProps<{
  /** 当前学年（起止年，如 2027 = 2027-2028）。null 时由后端按 is_current 兜底。 */
  year?: number | null
}>()

const rows = ref<DimensionStatRow[]>([])
const loading = ref(false)
/** Phase 348：全量排序 + 名称搜索后再分页切片。 */
const { onSortChange, sortedRows } = useClientTableSort<DimensionStatRow>(rows)
const keyword = ref('')
const filteredRows = computed(() => filterRowsByKeyword(sortedRows.value, keyword.value, ['name']))
const { page, pageRows } = usePagedRows(() => filteredRows.value)

function clampPercent(value: number | null | undefined): number {
  const numeric = Number(value ?? 0)
  if (!Number.isFinite(numeric)) return 0
  return Math.min(100, Math.max(0, Math.round(numeric)))
}

/** 完成率配色：<30% 红、<60% 橙、其余绿（与统计分析页同一套观感）。 */
function rateColor(percent: number): string {
  if (percent < 30) return 'var(--el-color-danger)'
  if (percent < 60) return 'var(--el-color-warning)'
  return 'var(--el-color-success)'
}

async function load(): Promise<void> {
  loading.value = true
  try {
    const data = await fetchStatisticsDepartments(props.year ?? undefined)
    rows.value = data.rows ?? []
  } catch (err) {
    rows.value = []
    notifyError(err instanceof Error ? err.message : '加载教研室进展失败')
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  void load()
})

watch(
  () => props.year,
  () => {
    void load()
  },
)
</script>

<template>
  <el-card v-loading="loading" shadow="never" class="dept-stats-card">
    <template #header>
      <div class="dept-stats-head">
        <span class="dept-stats-title">本院及下级教研室</span>
        <span class="dept-stats-hint">教研室维度</span>
        <el-input
          v-model="keyword"
          clearable
          size="small"
          placeholder="搜索名称"
          style="margin-left: auto; width: 180px"
        />
      </div>
    </template>
    <el-table
      :data="pageRows"
      border
      size="small"
      class="dept-stats-table"
      @sort-change="onSortChange"
    >
      <el-table-column prop="name" label="名称" min-width="180" show-overflow-tooltip sortable="custom">
        <template #default="{ row }">{{ row.name ?? '未分配' }}</template>
      </el-table-column>
      <el-table-column prop="archive_count" label="档案数" width="90" align="center" sortable="custom" />
      <el-table-column prop="required_count" label="应提交" width="90" align="center" sortable="custom" />
      <el-table-column prop="pending_count" label="待提交" width="90" align="center" sortable="custom" />
      <el-table-column prop="reviewing_count" label="审核中" width="90" align="center" sortable="custom" />
      <el-table-column prop="rejected_count" label="已退回" width="90" align="center" sortable="custom" />
      <el-table-column prop="completed_count" label="已归档" width="90" align="center" sortable="custom" />
      <el-table-column prop="overdue_count" label="逾期" width="80" align="center" sortable="custom" />
      <el-table-column prop="completion_rate" label="完成率" width="200" sortable="custom">
        <template #default="{ row }">
          <el-progress
            :percentage="clampPercent(row.completion_rate)"
            :stroke-width="12"
            :color="rateColor(clampPercent(row.completion_rate))"
          />
        </template>
      </el-table-column>
      <template #empty>
        <el-empty description="本学年暂无数据" :image-size="60" />
      </template>
    </el-table>
    <TablePager v-model:page="page" :total="filteredRows.length" />
  </el-card>
</template>

<style scoped>
.dept-stats-card {
  margin-bottom: 12px;
}

.dept-stats-head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.dept-stats-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}

.dept-stats-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.dept-stats-table {
  width: 100%;
}
</style>
