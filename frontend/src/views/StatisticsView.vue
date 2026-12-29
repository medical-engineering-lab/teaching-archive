<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { EChartsOption } from 'echarts'
import RoleTag from '@/components/RoleTag.vue'
/**
 * Phase 159：**ECharts 按需加载**。
 *
 * ```text
 * 改动前：`import EChart from '@/components/EChart.vue'` 静态引入，
 *        EChart 里 `import * as echarts from 'echarts'` ⇒ echarts 全量进
 *        StatisticsView 的 chunk，单块约 1MB（gzip 348KB）。
 * 改动后：`defineAsyncComponent` ⇒ 图表代码被切成独立 chunk，
 *        进到统计页、且页面里**真的出现图表**时才下载（首屏只拉表格与筛选）。
 * ```
 * `import type { EChartsOption }` 是**纯类型**，编译后消失，不引入运行时。
 * 千万不要改成运行时 import —— 那会把 echarts 又拽回这个 chunk。
 */
const EChart = defineAsyncComponent(() => import('@/components/EChart.vue'))
import {
  fetchStatisticsColleges,
  fetchStatisticsDepartments,
  fetchStatisticsMissing,
  fetchStatisticsOverview,
  fetchStatisticsTrends,
  type DimensionStatRow,
  type MissingRow,
  type StatisticsOverview,
  type TrendPoint,
} from '@/api/business'
import {
  fetchMaintenanceOverview,
  fetchMaintenanceTeachers,
  type MaintenanceTeacherRow,
} from '@/api/maintenance'
import { itemSourceLabel } from '@/utils/maintenanceStatus'
import { maintenanceStatusLabel, maintenanceStatusTag } from '@/utils/maintenanceStatus'
import { useAuthStore } from '@/stores/auth'
import { notifyError } from '@/utils/notify'
import TablePager from '@/components/TablePager.vue'
import { useTablePageSize } from '@/utils/tablePager'
import { usePagedRows } from '@/composables/usePagedRows'
import { useClientTableSort, useServerTableSort } from '@/composables/useTableSort'
import { debouncedRefresh, onRealtime, onRealtimeReady } from '@/utils/realtime'

/**
 * Phase 57：统计分析板块重做（见 `docs/phase57-statistics-rework.md`）。
 *
 * 数据范围由后端强制（超管=全校 / 学院=本院及下辖教研室 / 教研=本室），
 * 前端只按角色切换主表结构，不再二次过滤数字：
 * - 超管：主表 = 学院维度，点行下钻教研室 → 教师明细；
 * - 学院：主表 = 教研室维度，点行下钻教师明细；
 * - 教研：主表 = 本室教师明细（不做维度表）。
 * 空数据一律 `el-empty`，无权限的块整块不渲染。
 */

type ScopeKind = 'all' | 'college' | 'department' | 'self'
type Level = 'college' | 'department' | 'teacher'
type TagKind = 'primary' | 'success' | 'info' | 'warning' | 'danger'

const authStore = useAuthStore()

const scopeKind = computed<ScopeKind>(() => {
  if (authStore.profile.isSuper || authStore.dataScope === 'ALL') return 'all'
  if (authStore.dataScope === 'COLLEGE') return 'college'
  if (authStore.dataScope === 'DEPARTMENT') return 'department'
  return 'self'
})

const scopeLabel = computed(() => {
  if (scopeKind.value === 'all') return '全校'
  if (scopeKind.value === 'college') return '本院及下辖教研室'
  if (scopeKind.value === 'department') return '本教研室'
  return '本人'
})

function baseLevel(kind: ScopeKind): Level {
  if (kind === 'college') return 'department'
  if (kind === 'department') return 'teacher'
  return 'college'
}

const loading = ref(false)
const loadError = ref('')
const year = ref<number | null>(null)
const overview = ref<StatisticsOverview | null>(null)
const trendPoints = ref<TrendPoint[]>([])
const missingRows = ref<MissingRow[]>([])
const missingTotal = ref(0)
/** Phase 348：缺失明细表全量排序 + 客户端分页（与维度表同一套口径）。 */
const { onSortChange: onMissingSortChange, sortedRows: sortedMissingRows } =
  useClientTableSort<MissingRow>(missingRows)
const { page: missingPage, pageRows: missingPageRows } = usePagedRows(
  () => sortedMissingRows.value,
)
const sourceRows = ref<{ key: string; label: string; value: number }[]>([])

const level = ref<Level>(baseLevel(scopeKind.value))
const collegeFilter = ref<number | null>(null)
const collegeLabel = ref('')
const deptFilter = ref<number | null>(
  scopeKind.value === 'department' ? authStore.profile.departmentId : null,
)
const deptLabel = ref('')
const dimRows = ref<DimensionStatRow[]>([])
/** 2026-12-22：维度表补客户端分页。 */
/** Phase 348：教师明细是服务端分页 → 列头排序走后端白名单；其余维度表是全量 → 前端全量排序。 */
const { onSortChange: onDimSortChange, sortedRows: sortedDimRows } = useClientTableSort(dimRows)
const { page: dimPage, pageRows: dimPageRows } = usePagedRows(() => sortedDimRows.value)
const teacherRows = ref<MaintenanceTeacherRow[]>([])
const teacherTotal = ref(0)
const teacherPage = ref(1)
const teacherKeyword = ref('')
const { sortBy: teacherSortBy, sortOrder: teacherSortOrder, onSortChange: onTeacherSortChange } =
  useServerTableSort('user_id', 'asc')
watch([teacherSortBy, teacherSortOrder], () => {
  teacherPage.value = 1
  void loadTeachers()
})
// Phase 343：每页条数读全站共享那份（默认 20，可切 20/50/100）
const { pageSize } = useTablePageSize()

const yearOptions = computed(() => {
  const set = new Set<number>(trendPoints.value.map((point) => point.year))
  if (year.value !== null) set.add(year.value)
  return [...set].sort((a, b) => b - a)
})

/**
 * 五张核心卡（Phase 248 定口径 / **Phase 250 改默认范围**）。
 *
 * ```text
 * Phase 248：四张卡是「所选学年」，只有「档案总数」是历年累计 —— 用户看到 163 > 77 以为算错，
 *            当时只补了口径说明（档案总数副信息写「全部学年累计」）。
 * Phase 250（2026-12-02 用户裁决）：
 *   > 教研室主任看到的应该是当期的教案而不是全部，可以做一个选项查看历年的教案，
 *   > 但是当前只能看本年的档案
 *   所以「档案总数」**改为所选学年**（默认当前学年 = 77），
 *   历年规模单独挪到最后一张「历年累计」卡（想看往年就切上面的学年下拉 / 看这张）。
 * ```
 *
 * 一句话：**默认只看当期，历年是另一个入口**，不再把累计混在"总数"里。
 */
const metricCards = computed(() => {
  const data = overview.value
  const span = year.value ? `${year.value}-${year.value + 1} 学年` : '当前学年'
  return [
    {
      label: '档案总数',
      value: data ? String(data.year_archives) : '—',
      hint: span,
    },
    { label: '应提交', value: data ? String(data.required_count) : '—', hint: span },
    { label: '已归档', value: data ? String(data.completed_count) : '—', hint: span },
    {
      label: '完成率',
      value: data ? `${data.completion_rate.toFixed(1)}%` : '—',
      hint: '已归档 / 应提交',
    },
    {
      // 历年规模仍要能看到（往年留档 86 条不能凭空消失），但它是**另一张卡**，不冒充"总数"
      label: '历年累计',
      value: data ? String(data.total_archives) : '—',
      hint: '含往年留档',
    },
  ]
})

const statusChips = computed<{ label: string; value: number; kind: TagKind }[]>(() => {
  const data = overview.value
  return [
    { label: '待处理', value: data?.pending_count ?? 0, kind: 'info' },
    { label: '审核中', value: data?.reviewing_count ?? 0, kind: 'primary' },
    { label: '已退回', value: data?.rejected_count ?? 0, kind: 'danger' },
    { label: '逾期', value: data?.overdue_count ?? 0, kind: 'warning' },
  ]
})

const tableTitle = computed(() => {
  if (level.value === 'college') return '学院维度'
  if (level.value === 'department') return '教研室维度'
  return '教师明细'
})

const breadcrumbs = computed<{ label: string; level: Level }[]>(() => {
  const items: { label: string; level: Level }[] = [
    { label: scopeLabel.value, level: baseLevel(scopeKind.value) },
  ]
  if (scopeKind.value === 'all' && level.value !== 'college') {
    items.push({ label: collegeLabel.value || '学院', level: 'department' })
  }
  if (level.value === 'teacher' && scopeKind.value !== 'department') {
    items.push({ label: deptLabel.value || '教研室', level: 'teacher' })
  }
  return items
})

function clampPercent(value: number | null | undefined): number {
  const num = Number(value ?? 0)
  if (!Number.isFinite(num)) return 0
  return Math.max(0, Math.min(100, Math.round(num)))
}

function rateColor(value: number): string {
  if (value < 60) return '#f56c6c'
  if (value < 90) return '#e6a23c'
  return '#67c23a'
}

async function loadTeachers(): Promise<void> {
  const result = await fetchMaintenanceTeachers({
    year: year.value,
    college_id: collegeFilter.value,
    department_id: deptFilter.value,
    keyword: teacherKeyword.value.trim() || null,
    page: teacherPage.value,
    page_size: pageSize.value,
    sort_by: teacherSortBy.value,
    sort_order: teacherSortOrder.value,
  })
  teacherRows.value = result.items
  teacherTotal.value = result.total
}

async function loadMainTable(): Promise<void> {
  if (level.value === 'teacher') {
    await loadTeachers()
    return
  }
  const data =
    level.value === 'college'
      ? await fetchStatisticsColleges(year.value ?? undefined)
      : await fetchStatisticsDepartments(year.value ?? undefined, collegeFilter.value)
  dimRows.value = data.rows
}

function resetNavigation(): void {
  level.value = baseLevel(scopeKind.value)
  collegeFilter.value = null
  collegeLabel.value = ''
  deptFilter.value = scopeKind.value === 'department' ? authStore.profile.departmentId : null
  deptLabel.value = ''
  teacherKeyword.value = ''
  teacherPage.value = 1
}

async function load(options?: { keepNavigation?: boolean; keepLoading?: boolean }): Promise<void> {
  if (scopeKind.value === 'self') return
  // 实时刷新传 keepLoading：不闪整页加载遮罩（用户可能正在看表/下钻）
  if (!options?.keepLoading) loading.value = true
  loadError.value = ''
  // 实时刷新要保留用户的下钻路径与搜索条件，只重拉数字
  if (!options?.keepNavigation) resetNavigation()
  try {
    const overviewData = await fetchStatisticsOverview(year.value ?? undefined)
    overview.value = overviewData
    if (overviewData.year !== null) year.value = overviewData.year

    const [trend, missing, maintenance] = await Promise.all([
      fetchStatisticsTrends(),
      fetchStatisticsMissing({ year: year.value ?? undefined, limit: 200 }),
      fetchMaintenanceOverview(),
    ])
    trendPoints.value = trend.points
    missingRows.value = missing.rows
    missingTotal.value = missing.total
    sourceRows.value = Object.entries(maintenance.sources ?? {}).map(([key, value]) => ({
      key,
      label: itemSourceLabel(key),
      value: Number(value ?? 0),
    }))

    await loadMainTable()
  } catch (err) {
    loadError.value = err instanceof Error ? err.message : '加载统计数据失败'
    notifyError(loadError.value)
  } finally {
    loading.value = false
  }
}

function onDimensionRowClick(row: DimensionStatRow): void {
  if (row.key_id === null) return
  if (level.value === 'college') {
    collegeFilter.value = row.key_id
    collegeLabel.value = row.name ?? `#${row.key_id}`
    deptFilter.value = null
    deptLabel.value = ''
    level.value = 'department'
  } else if (level.value === 'department') {
    deptFilter.value = row.key_id
    deptLabel.value = row.name ?? `#${row.key_id}`
    level.value = 'teacher'
  } else {
    return
  }
  teacherKeyword.value = ''
  teacherPage.value = 1
  void loadMainTable()
}

function goLevel(target: Level): void {
  if (target === level.value) return
  if (target === 'college') {
    collegeFilter.value = null
    collegeLabel.value = ''
    deptFilter.value = null
    deptLabel.value = ''
  } else if (target === 'department') {
    deptFilter.value = null
    deptLabel.value = ''
  }
  level.value = target
  teacherPage.value = 1
  void loadMainTable()
}

function onTeacherSearch(): void {
  teacherPage.value = 1
  void loadTeachers()
}

function onTeacherPageChange(page: number): void {
  teacherPage.value = page
  void loadTeachers()
}

const trendOption = computed<EChartsOption>(() => {
  const points = trendPoints.value.slice(-6)
  return {
    tooltip: { trigger: 'axis' },
    legend: { data: ['已归档', '应提交'], top: 0 },
    grid: { left: 48, right: 24, top: 36, bottom: 28 },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: points.map((point) => point.label ?? `${point.year}`),
    },
    yAxis: { type: 'value', minInterval: 1 },
    series: [
      {
        name: '已归档',
        type: 'line',
        smooth: true,
        symbolSize: 7,
        data: points.map((point) => point.completed_count),
        itemStyle: { color: '#67c23a' },
        areaStyle: { opacity: 0.1 },
      },
      {
        name: '应提交',
        type: 'line',
        smooth: true,
        symbolSize: 6,
        data: points.map((point) => point.required_count),
        itemStyle: { color: '#409eff' },
      },
    ],
  }
})

const sourceOption = computed<EChartsOption>(() => {
  const rows = [...sourceRows.value].sort((a, b) => a.value - b.value)
  return {
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    grid: { left: 96, right: 48, top: 12, bottom: 12 },
    xAxis: { type: 'value', minInterval: 1 },
    yAxis: { type: 'category', data: rows.map((row) => row.label) },
    series: [
      {
        type: 'bar',
        barMaxWidth: 18,
        data: rows.map((row) => row.value),
        itemStyle: { color: '#409eff' },
        label: { show: true, position: 'right' },
      },
    ],
  }
})

/**
 * Phase 60 / P1-2：统计分析实时刷新。
 *
 * 复用 `archives`（档案变更）与 `task-center`（维护项变更）两个已埋主题，**不加新端点**；
 * 一次归档会连带触发 4~5 个统计接口，所以这里用 **5s 节流**（同一轮连续变更只刷最后一次），
 * 且保留用户当前的下钻与搜索状态。
 */
const scheduleReload = debouncedRefresh(() => {
  void load({ keepNavigation: true, keepLoading: true })
}, 5000)

let offArchives: (() => void) | null = null
let offTaskCenter: (() => void) | null = null
let offReady: (() => void) | null = null

onMounted(() => {
  void load()
  offArchives = onRealtime('archives', scheduleReload)
  offTaskCenter = onRealtime('task-center', scheduleReload)
  // 重连补拉**不节流**：否则断线期间的变化要再等 5s 才补上
  offReady = onRealtimeReady(() => {
    void load({ keepNavigation: true, keepLoading: true })
  })
})

onBeforeUnmount(() => {
  offArchives?.()
  offTaskCenter?.()
  offReady?.()
  scheduleReload.cancel()
})
</script>

<template>
  <div class="tams-page">
    <el-alert
      v-if="loadError"
      :title="loadError"
      type="error"
      show-icon
      :closable="false"
      class="block-gap"
    />

    <el-card v-if="scopeKind === 'self'" shadow="never" class="tams-card">
      <el-empty description="当前账号没有统计分析权限" />
    </el-card>

    <template v-else>
      <el-card shadow="never" class="tams-card">
        <div class="filter-bar">
          <div class="filter-left">
            <span class="filter-label">学年</span>
            <el-select
              v-model="year"
              placeholder="当前学年"
              style="width: 160px"
              :disabled="loading || !yearOptions.length"
              @change="load()"
            >
              <el-option
                v-for="option in yearOptions"
                :key="option"
                :label="`${option}-${option + 1} 学年`"
                :value="option"
              />
            </el-select>
            <el-tag type="info" effect="plain">数据范围：{{ scopeLabel }}</el-tag>
          </div>
          <el-button type="primary" :loading="loading" @click="load()">刷新</el-button>
        </div>
      </el-card>

      <el-card v-loading="loading" shadow="never" class="tams-card block-gap">
        <el-row :gutter="12">
          <el-col
            v-for="card in metricCards"
            :key="card.label"
            :xs="12"
            :sm="8"
            :md="8"
            :lg="4"
            :xl="4"
          >
            <el-card shadow="never" class="metric-card">
              <div class="metric-label">{{ card.label }}</div>
              <div class="metric-value">{{ card.value }}</div>
              <div class="metric-hint">{{ card.hint }}</div>
            </el-card>
          </el-col>
        </el-row>
        <div class="status-row">
          <div v-for="chip in statusChips" :key="chip.label" class="status-item">
            <span class="status-dot" :class="`dot-${chip.kind}`" />
            <span class="status-label">{{ chip.label }}</span>
            <span class="status-value">{{ chip.value }}</span>
          </div>
        </div>
      </el-card>

      <el-card v-loading="loading" shadow="never" class="tams-card block-gap">
        <template #header>近 6 学年归档趋势</template>
        <EChart v-if="trendPoints.length" :option="trendOption" height="280px" />
        <el-empty v-else description="暂无学年趋势数据" />
      </el-card>

      <el-card v-loading="loading" shadow="never" class="tams-card block-gap">
        <template #header>
          <div class="card-head">
            <div class="crumbs">
              <template v-for="(crumb, index) in breadcrumbs" :key="`${crumb.level}-${index}`">
                <span v-if="index > 0" class="crumb-sep">/</span>
                <el-button
                  link
                  type="primary"
                  size="small"
                  :disabled="index === breadcrumbs.length - 1"
                  @click="goLevel(crumb.level)"
                >
                  {{ crumb.label }}
                </el-button>
              </template>
              <span class="crumb-tail">{{ tableTitle }}</span>
              <span v-if="level !== 'teacher' && dimRows.length" class="crumb-hint">
                点击行下钻
              </span>
            </div>
            <div v-if="level === 'teacher'" class="teacher-tools">
              <el-input
                v-model="teacherKeyword"
                placeholder="教师姓名"
                clearable
                style="width: 150px"
                @keyup.enter="onTeacherSearch"
              />
              <el-button @click="onTeacherSearch">查询</el-button>
            </div>
          </div>
        </template>

        <el-table
          v-if="level !== 'teacher'"
          :data="dimPageRows"
          border
          size="small"
          class="table-scroll"
          @row-click="onDimensionRowClick"
          @sort-change="onDimSortChange"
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
            <el-empty description="本学年暂无数据" />
          </template>
        </el-table>
        <TablePager v-if="level !== 'teacher'" v-model:page="dimPage" :total="dimRows.length" />

        <template v-else>
          <el-table
            :data="teacherRows"
            border
            size="small"
            class="table-scroll"
            @sort-change="onTeacherSortChange"
          >
            <el-table-column prop="user_name" label="教师" min-width="140" show-overflow-tooltip sortable="custom" />
            <el-table-column
              prop="department_name"
              label="教研室"
              min-width="140"
              show-overflow-tooltip
              sortable="custom"
            />
            <el-table-column prop="items_total" label="维护项" width="90" align="center" sortable="custom" />
            <el-table-column prop="done" label="已完成" width="90" align="center" sortable="custom" />
            <el-table-column prop="reviewing" label="审核中" width="90" align="center" sortable="custom" />
            <el-table-column prop="archived" label="已归档" width="90" align="center" sortable="custom" />
            <el-table-column label="完成率" width="200">
              <template #default="{ row }">
                <el-progress
                  :percentage="clampPercent(row.completion_rate * 100)"
                  :stroke-width="12"
                  :color="rateColor(clampPercent(row.completion_rate * 100))"
                />
              </template>
            </el-table-column>
            <template #empty>
              <el-empty description="本学年暂无教师维护数据" />
            </template>
          </el-table>
          <TablePager
            v-model:page="teacherPage"
            :total="teacherTotal"
            @update:page="onTeacherPageChange"
            @update:page-size="loadTeachers"
          />
        </template>
      </el-card>

      <el-card v-loading="loading" shadow="never" class="tams-card block-gap">
        <template #header>缺失清单（{{ missingTotal }} 项）</template>
        <el-table
          v-if="missingRows.length"
          :data="missingPageRows"
          border
          size="small"
          max-height="360"
          class="table-scroll"
          @sort-change="onMissingSortChange"
        >
          <el-table-column prop="title" label="档案 / 任务项" min-width="200" show-overflow-tooltip sortable="custom" />
          <el-table-column prop="responsible_name" label="负责人" width="150" sortable="custom">
            <template #default="{ row }">
              <span class="person-cell">
                {{ row.responsible_name ?? '—' }}
                <RoleTag :role="row.responsible_role" />
              </span>
            </template>
          </el-table-column>
          <el-table-column prop="college_name" label="学院" width="130" show-overflow-tooltip sortable="custom" />
          <el-table-column prop="department_name" label="教研室" width="130" show-overflow-tooltip sortable="custom" />
          <el-table-column prop="category_name" label="栏目" width="150" show-overflow-tooltip sortable="custom" />
          <el-table-column prop="deadline" label="截止" width="110" sortable="custom">
            <template #default="{ row }">{{ row.deadline ?? '—' }}</template>
          </el-table-column>
          <el-table-column prop="overdue_days" label="逾期天数" width="100" align="center" sortable="custom" />
          <el-table-column label="状态" width="100">
            <template #default="{ row }">
              <el-tag size="small" :type="maintenanceStatusTag(row.status)">
                {{ maintenanceStatusLabel(row.status) }}
              </el-tag>
            </template>
          </el-table-column>
        </el-table>
        <TablePager v-if="missingRows.length" v-model:page="missingPage" :total="missingRows.length" />
        <el-empty v-else description="本学年没有缺失档案" />
      </el-card>

      <el-card v-if="sourceRows.length" shadow="never" class="tams-card block-gap">
        <template #header>维护项来源分布</template>
        <EChart :option="sourceOption" :height="`${Math.max(sourceRows.length * 44, 140)}px`" />
      </el-card>
    </template>
  </div>
</template>

<style scoped>
.filter-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.filter-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.filter-label {
  font-size: 13px;
  color: #606266;
}

.block-gap {
  margin-top: 12px;
}

.metric-card {
  margin-bottom: 12px;
}

.metric-label {
  font-size: 13px;
  color: #909399;
}

.metric-value {
  margin-top: 6px;
  font-size: 22px;
  font-weight: 600;
  color: #303133;
}

/* 副信息：说明这张卡算的是哪一段（历年累计 / 哪个学年），一行灰字 */
.metric-hint {
  margin-top: 4px;
  /* 两行高度固定：文案长的卡换行也不会把整排卡片撑得高低不齐 */
  min-height: 32px;
  font-size: 12px;
  line-height: 1.35;
  color: #a8abb2;
  word-break: break-all;
}

.status-row {
  display: flex;
  flex-wrap: wrap;
  gap: 20px;
  margin-top: 4px;
}

.status-item {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: #606266;
}

.status-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  display: inline-block;
}

.dot-info {
  background: #909399;
}

.dot-primary {
  background: #409eff;
}

.dot-danger {
  background: #f56c6c;
}

.dot-warning {
  background: #e6a23c;
}

.status-value {
  font-weight: 600;
  color: #303133;
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.crumbs {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 2px;
}

.crumb-sep {
  color: #c0c4cc;
  margin: 0 2px;
}

.crumb-tail {
  margin-left: 8px;
  font-size: 13px;
  color: #909399;
}

.crumb-hint {
  margin-left: 8px;
  font-size: 12px;
  color: #c0c4cc;
}

.teacher-tools {
  display: flex;
  align-items: center;
  gap: 8px;
}

.table-scroll {
  width: 100%;
}

.person-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}
</style>
