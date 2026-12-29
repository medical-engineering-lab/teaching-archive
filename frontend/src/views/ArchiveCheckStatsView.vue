<script setup lang="ts">
/**
 * 档案检查 · 评级统计（Phase 346）。
 *
 * 用户原话：「并对打分结果进行统计，评价结果为：完整规范A，较完整B，不完整C，无D」。
 *
 * 页面分三层，从粗到细：
 * 1. **总览卡**：总数 / 已评 / 未评 / A / B / C / D + A 档占比（"完整规范率"）；
 * 2. **按档案类型**：院系档案 vs 教研室档案，各自四档分布；
 * 3. **按归属明细**：院系一行 + 各教研室各一行，带 A 档占比进度条。
 *
 * 口径提醒：分母是**未删除且未作废**的档案（作废档案不是"该做没做"，
 * 算进去会把完整规范率压低），与后端 `archive_check_service.statistics` 同源。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { listAcademicYears, type AcademicYear } from '@/api/admin'
import {
  CHECK_LEVELS,
  fetchCheckStatistics,
  type ArchiveCheckStatistics,
  type CheckLevelCount,
  type DepartmentCheckRow,
} from '@/api/archiveCheck'
import { notifyError } from '@/utils/notify'
import { usePagedRows } from '@/composables/usePagedRows'
import { filterRowsByKeyword, useClientTableSort } from '@/composables/useTableSort'
import TablePager from '@/components/TablePager.vue'

const route = useRoute()

const years = ref<AcademicYear[]>([])
const year = ref<number | null>(null)
const scopeKind = ref<'' | 'college' | 'department'>('')
const loading = ref(false)
const stat = ref<ArchiveCheckStatistics | null>(null)

const overall = computed<CheckLevelCount>(
  () =>
    stat.value?.overall ?? {
      total: 0,
      checked: 0,
      unchecked: 0,
      A: 0,
      B: 0,
      C: 0,
      D: 0,
      a_rate: 0,
    },
)

const SCOPE_LABELS: Record<string, string> = { college: '院系档案', department: '教研室档案' }

/** 按类型的两行（后端顺序固定：院系在前）。 */
const scopeRows = computed(() => {
  const list = stat.value?.by_scope ?? []
  return [
    { kind: 'college', label: SCOPE_LABELS.college, data: list[0] },
    { kind: 'department', label: SCOPE_LABELS.department, data: list[1] },
  ]
})

const departmentRows = computed<DepartmentCheckRow[]>(() => stat.value?.by_department ?? [])

/** Phase 348：两张评级统计表全量排序后再分页切片；归属表另加关键字筛选。 */
const { onSortChange: onScopeSortChange, sortedRows: sortedScopeRows } =
  useClientTableSort(scopeRows)
const { pageRows: scopePageRows, page: scopePage } = usePagedRows(() => sortedScopeRows.value)
const { onSortChange: onDeptSortChange, sortedRows: sortedDepartmentRows } =
  useClientTableSort<DepartmentCheckRow>(departmentRows)
const deptKeyword = ref('')
const filteredDepartmentRows = computed(() =>
  filterRowsByKeyword(sortedDepartmentRows.value, deptKeyword.value, ['department_name']),
)
const { pageRows: departmentPageRows, page: departmentPage } = usePagedRows(
  () => filteredDepartmentRows.value,
)

async function load(): Promise<void> {
  loading.value = true
  try {
    stat.value = await fetchCheckStatistics({ year: year.value, scope_kind: scopeKind.value })
  } catch (err) {
    stat.value = null
    notifyError(err instanceof Error ? err.message : '加载统计失败')
  } finally {
    loading.value = false
  }
}

function countOf(row: CheckLevelCount | undefined, level: 'A' | 'B' | 'C' | 'D'): number {
  return row ? row[level] : 0
}

watch([year, scopeKind], () => {
  void load()
})

onMounted(async () => {
  try {
    years.value = await listAcademicYears()
    const queryYear = Number(route.query.year)
    const current = years.value.find((item) => item.status === 1)
    year.value =
      Number.isFinite(queryYear) && queryYear > 0
        ? queryYear
        : current?.start_year ?? years.value[0]?.start_year ?? null
  } catch {
    years.value = []
  }
  await load()
})
</script>

<template>
  <div class="tams-page">
    <el-card shadow="never" class="tams-card" v-loading="loading">
      <template #header>
        <div class="stat-head">
          <span>档案检查 · 评级统计</span>
          <span class="stat-hint">A 完整规范 / B 较完整 / C 不完整 / D 无</span>
        </div>
      </template>

      <div class="stat-filters">
        <el-select v-model="year" clearable placeholder="全部学年" style="width: 170px">
          <el-option
            v-for="item in years"
            :key="`y-${item.id}`"
            :value="item.start_year"
            :label="`${item.start_year}-${item.end_year} 学年`"
          />
        </el-select>
        <el-radio-group v-model="scopeKind" size="small">
          <el-radio-button value="">全部档案</el-radio-button>
          <el-radio-button value="college">院系档案</el-radio-button>
          <el-radio-button value="department">教研室档案</el-radio-button>
        </el-radio-group>
        <el-button @click="load">刷新</el-button>
      </div>

      <!-- 总览 -->
      <div class="stat-cards">
        <div class="stat-card">
          <div class="stat-card-label">档案总数</div>
          <div class="stat-card-value">{{ overall.total }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-card-label">已评 / 未评</div>
          <div class="stat-card-value">
            {{ overall.checked }}
            <span class="stat-card-sub">/ {{ overall.unchecked }}</span>
          </div>
        </div>
        <div v-for="item in CHECK_LEVELS" :key="`card-${item.level}`" class="stat-card">
          <div class="stat-card-label">
            <span class="stat-dot" :style="{ background: item.color }" />
            {{ item.level }} {{ item.label }}
          </div>
          <div class="stat-card-value" :style="{ color: item.color }">{{ countOf(overall, item.level) }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-card-label">完整规范率（A / 总数）</div>
          <div class="stat-card-value">{{ overall.a_rate }}%</div>
        </div>
      </div>

      <!-- 按档案类型 -->
      <div class="stat-section-title">按档案类型</div>
      <el-table :data="scopePageRows" size="small" border @sort-change="onScopeSortChange">
        <el-table-column prop="label" label="类型" width="140" sortable="custom" />
        <el-table-column prop="data.total" label="总数" width="90" sortable="custom" />
        <el-table-column prop="data.checked" label="已评" width="90" sortable="custom" />
        <el-table-column prop="data.unchecked" label="未评" width="90" sortable="custom" />
        <el-table-column
          v-for="item in CHECK_LEVELS"
          :key="`sc-${item.level}`"
          :label="`${item.level} ${item.label}`"
          width="120"
        >
          <template #default="{ row }">{{ countOf(row.data, item.level) }}</template>
        </el-table-column>
        <el-table-column label="完整规范率" min-width="160">
          <template #default="{ row }">
            <div class="rate-cell">
              <el-progress
                :percentage="row.data?.a_rate ?? 0"
                :stroke-width="10"
                :show-text="false"
                style="flex: 1"
              />
              <span class="rate-text">{{ row.data?.a_rate ?? 0 }}%</span>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <TablePager v-model:page="scopePage" :total="scopeRows.length" />

      <!-- 按归属 -->
      <div class="stat-section-title">按归属（院系 + 各教研室）</div>
      <div class="dept-filter-bar">
        <el-input
          v-model="deptKeyword"
          clearable
          size="small"
          placeholder="搜索归属部门"
          style="width: 220px"
        />
      </div>
      <el-table :data="departmentPageRows" size="small" border @sort-change="onDeptSortChange">
        <el-table-column
          prop="department_name"
          label="归属部门"
          min-width="200"
          show-overflow-tooltip
          sortable="custom"
        >
          <template #default="{ row }">
            {{ row.department_name }}
            <el-tag v-if="row.scope_kind === 'college'" size="small" type="info" style="margin-left: 6px">
              院系
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="total" label="总数" width="80" sortable="custom" />
        <el-table-column prop="checked" label="已评" width="80" sortable="custom" />
        <el-table-column prop="unchecked" label="未评" width="80" sortable="custom" />
        <el-table-column
          v-for="item in CHECK_LEVELS"
          :key="`dp-${item.level}`"
          :label="item.level"
          width="70"
        >
          <template #default="{ row }">
            <span :style="{ color: row[item.level] ? item.color : 'inherit' }">{{ row[item.level] }}</span>
          </template>
        </el-table-column>
        <el-table-column label="完整规范率" min-width="160">
          <template #default="{ row }">
            <div class="rate-cell">
              <el-progress
                :percentage="row.a_rate ?? 0"
                :stroke-width="10"
                :show-text="false"
                style="flex: 1"
              />
              <span class="rate-text">{{ row.a_rate ?? 0 }}%</span>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <TablePager v-model:page="departmentPage" :total="filteredDepartmentRows.length" />

      <el-empty v-if="!loading && departmentRows.length === 0" description="该范围内还没有可统计的档案" />
    </el-card>
  </div>
</template>

<style scoped>
.stat-head {
  display: flex;
  align-items: baseline;
  gap: 12px;
}

.stat-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.stat-filters {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}

.stat-cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 12px;
  margin-bottom: 18px;
}

.stat-card {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  padding: 12px 14px;
  background: var(--el-fill-color-blank);
}

.stat-card-label {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.stat-card-value {
  margin-top: 6px;
  font-size: 24px;
  font-weight: 600;
  line-height: 1.2;
}

.stat-card-sub {
  font-size: 13px;
  font-weight: 400;
  color: var(--el-text-color-secondary);
}

.stat-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  display: inline-block;
}

.stat-section-title {
  margin: 18px 0 8px;
  font-size: 14px;
  font-weight: 600;
}

.dept-filter-bar {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 8px;
}

.rate-cell {
  display: flex;
  align-items: center;
  gap: 8px;
}

.rate-text {
  width: 44px;
  text-align: right;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
</style>
