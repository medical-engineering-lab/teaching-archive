<script setup lang="ts">
/**
 * 项目中心 →「当期档案」：**当前学年全部档案的进展**（2026-11-20 用户裁决 · Phase 233）。
 *
 * 用户原话：
 *
 * > 保留催办，教研室主任和院系管理员、超级管理员在项目中心中-当期档案中应该看到
 * > 所有当期档案的进展，不同管理员看到的范围不一样。
 *
 * 三条口径：
 *
 * 1. **范围由后端定**：本组件**不传 `department_id` / `college_id`** —— `GET /archives`
 *    已按 `data_scope` 收口（教研室主任 = 本室、院系管理员 = 本院、超管 = 全部）。
 *    前端再筛一遍只会筛错（比如教研室主任被筛成"全院"，或者超管被筛成空）。
 * 2. **当期 = 当前学年**：判据只有 `academic_year.is_current`（`useCurrentAcademicYear`），
 *    与档案中心列表的默认口径同源，不按自然年猜。
 * 3. **催办**落在**任务项**上（`POST /notifications/remind`，后端按天去重）：
 *    只对「有 `task_item_id`、已分配、未归档」的档案给按钮 —— 没负责人的档案催不到人。
 *
 * 为什么单独成组件而不塞进 `TaskCenterView`：那个文件已经 2000+ 行，
 * 这块有独立的数据聚合（分页拉全量 + 按教研室分组 + 完成率），单独放才改得动。
 *
 * ## Phase 242（2026-12-01 用户需求）：按教师看进展
 *
 * 用户原话：
 *
 * > 在教研室主任账号下项目中心-当期档案中添加以下功能实现查看不同教师档案进展
 *
 * 截图最初给了四个筛选字段，同日用户裁决**去掉「档案类型」「来源」**，只剩
 * **负责人 + 状态**（当期档案全是 `PROJECT` + `source='manual'`，那两项零区分度）。实现要点：
 *
 * 1. 筛选在**前端**做（全量已在内存），统计卡 / 完成率 / 催办数会一起变 —— 口径
 *    见 `utils/currentYearFilter.ts` 顶部注释；
 * 2. 额外给了**分组维度切换**（按教研室 / 按负责人）：「不同教师档案进展」逐位筛选
 *    只能一次看一个人，按负责人分组才能一屏看到全室每位老师的完成率；
 * 3. 数据范围仍由后端 `data_scope` 定，本组件只做减法 —— **不许**把
 *    `department_id` / `college_id` 塞进 `searchArchives({...})`（Phase 233 的断言）。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { ArrowRight } from '@element-plus/icons-vue'

import ArchiveCompactRow from '@/components/ArchiveCompactRow.vue'
import UserSelect from '@/components/UserSelect.vue'
import { remindArchives, searchArchives, type ArchiveRow } from '@/api/archives'
import {
  archiveStatusTag,
  archiveStatusTagEffect,
  archiveStatusText,
  isVoidStatus,
} from '@/utils/archiveStatus'
import {
  CURRENT_YEAR_STATUS_OPTIONS,
  emptyCurrentYearFilters,
  filterCurrentYearRows,
  hasActiveFilter,
  type CurrentYearFilters,
  type CurrentYearGroupBy,
} from '@/utils/currentYearFilter'
import CurrentYearDeptStatsTable from '@/components/CurrentYearDeptStatsTable.vue'
import TablePager from '@/components/TablePager.vue'
import { useAuthStore } from '@/stores/auth'
import { clampPage, slicePage, useTablePageSize } from '@/utils/tablePager'
import { useCurrentAcademicYear } from '@/composables/useCurrentAcademicYear'
import { notifyError } from '@/utils/notify'

const authStore = useAuthStore()
const { load: loadYears, startYear, text: yearText, loaded: yearsLoaded } = useCurrentAcademicYear()

const rows = ref<ArchiveRow[]>([])
const loading = ref(false)
/** 顶部「催办未完成」的提交中状态（2026-12-01 起催办只剩这一个入口，所以只要一个布尔）。 */
const remindingAll = ref(false)

/**
 * 筛选条件（Phase 242）：四个字段互相独立、可叠加，空值 = 不限。
 *
 * `resetFilters()` 要给整块**新对象**而不是逐个清字段 —— `filters` 是 `ref` 包的对象，
 * 逐个改也能触发，但整体替换更不容易漏字段（下次加字段时不用再来改一次重置逻辑）。
 */
const filters = ref<CurrentYearFilters>(emptyCurrentYearFilters())

/** 分组维度：默认按教研室（Phase 233 原口径），可切到按负责人看「每位老师的进展」。 */
const groupBy = ref<CurrentYearGroupBy>('department')

const filterActive = computed(() => hasActiveFilter(filters.value))

/**
 * 筛选后的行：统计卡、分组、催办按钮**全部**基于它。
 *
 * 这就是「筛完看进度」的关键 —— 如果只在模板里 `v-if` 过滤行而统计仍读 `rows`，
 * 用户选了某位老师会看到「应报 324」却只有 5 条明细，一眼就是 bug。
 */
const filteredRows = computed(() => filterCurrentYearRows(rows.value, filters.value))

function resetFilters(): void {
  filters.value = emptyCurrentYearFilters()
}

/**
 * 负责人下拉的候选范围：**只影响候选人列表**，不影响查询（范围仍由后端 `data_scope` 定）。
 * 教研室主任只搜本室、学院管理员搜本院、超管全量 —— 与 `ArchivesView` 同一套传参口径。
 */
/** 教研室维度表只对「学院 / 超管」有意义（教研室自己看到的就是本室一行）。 */
const showDeptStats = computed(
  () => authStore.profile.isSuper || authStore.dataScope === 'COLLEGE',
)

const userScopeDepartmentId = computed<number | null>(() => authStore.profile.departmentId ?? null)
const userScopeCollegeId = computed<number | null>(() =>
  authStore.profile.departmentId ? null : (authStore.profile.collegeId ?? null),
)

/** 分页拉全量（后端 `page_size` 上限 100，统计全量必须翻页）。 */
const PAGE_SIZE = 100
const MAX_PAGES = 40

async function fetchAll(year: number): Promise<ArchiveRow[]> {
  const all: ArchiveRow[] = []
  for (let page = 1; page <= MAX_PAGES; page += 1) {
    const data = await searchArchives({
      year,
      page,
      page_size: PAGE_SIZE,
      sort_by: 'id',
      sort_order: 'asc',
    })
    all.push(...data.items)
    if (data.items.length === 0 || all.length >= data.total) break
  }
  return all
}

async function load(): Promise<void> {
  loading.value = true
  try {
    if (!yearsLoaded.value) await loadYears()
    rows.value = await fetchAll(startYear.value)
  } catch (err) {
    rows.value = []
    notifyError(err instanceof Error ? err.message : '加载当期档案失败')
  } finally {
    loading.value = false
  }
}

onMounted(load)


/** 范围文案：说清「你看到的是谁的数据」，免得三个角色互相以为看到的是同一份。 */
const scopeText = computed(() => {
  if (authStore.profile.isSuper) return '全校所有档案'
  const scope = authStore.dataScope
  if (scope === 'COLLEGE') return '本院所有档案'
  if (scope === 'DEPARTMENT') return '本教研室档案'
  return '本人负责的档案'
})

const canRemind = computed(() => authStore.hasPermission('task:manage'))

interface Bucket {
  key: string
  name: string
  rows: ArchiveRow[]
  archived: number
  submitted: number
  draft: number
  unassigned: number
  voided: number
}

function emptyBucket(key: string, name: string): Bucket {
  return { key, name, rows: [], archived: 0, submitted: 0, draft: 0, unassigned: 0, voided: 0 }
}

/** 状态归并（与档案中心同口径：draft 草稿 / submitted 审核中 / archived 已归档 / void 已撤销）。 */
function addToBucket(bucket: Bucket, row: ArchiveRow): void {
  bucket.rows.push(row)
  if (row.status === 'archived') bucket.archived += 1
  else if (row.status === 'submitted') bucket.submitted += 1
  else if (row.status === 'void') bucket.voided += 1
  else bucket.draft += 1
  if (row.assign_status === 'unassigned') bucket.unassigned += 1
}

/**
 * 分组键。
 *
 * `key` 带维度前缀（`dept:` / `resp:`）—— 切换分组维度时若 key 撞车（比如教研室 3 与
 * 用户 3 都叫 `3`），`collapsed` 里残留的旧 key 会误命中新分组，折叠状态就乱了。
 */
function groupKeyOf(row: ArchiveRow, by: CurrentYearGroupBy): { key: string; name: string } {
  if (by === 'responsible') {
    if (!row.responsible_user_id) return { key: 'resp:__none__', name: '未指定负责人' }
    return {
      key: `resp:${row.responsible_user_id}`,
      name: row.responsible_name ?? `用户 ${row.responsible_user_id}`,
    }
  }
  const unassigned = row.assign_status === 'unassigned'
  return {
    key: unassigned ? 'dept:__unassigned__' : `dept:${row.department_id ?? '__none__'}`,
    name: unassigned ? '未分配（院系公共池）' : (row.department_name ?? '未归属教研室'),
  }
}

function groupRows(list: readonly ArchiveRow[], by: CurrentYearGroupBy): Bucket[] {
  const map = new Map<string, Bucket>()
  for (const row of list) {
    const { key, name } = groupKeyOf(row, by)
    const bucket = map.get(key) ?? emptyBucket(key, name)
    addToBucket(bucket, row)
    map.set(key, bucket)
  }
  return [...map.values()]
}

/**
 * 「未分配（院系公共池）」不进这一页的列表（2026-12-03 用户口径「未分配去掉」）。
 *
 * 院系负责人看这一页是为了盯各教研室的进度；公共池里那些还没认领的档案在档案中心处理，
 * 摆在这里只会让每个教研室分组下面多一坨"没人管"的明细。统计卡里的「未分配」数字保留
 * （它仍然回答"还有多少没分下去"），只是这里不再列明细。
 */
const listedRows = computed(() =>
  filteredRows.value.filter((row) => row.assign_status !== 'unassigned'),
)

/** 按教研室（默认）/ 按负责人分组；无负责人的各自单独一桶。 */
const groups = computed<Bucket[]>(() =>
  groupRows(listedRows.value, groupBy.value).sort(
    (a, b) => pendingOf(b) - pendingOf(a) || b.rows.length - a.rows.length || a.name.localeCompare(b.name),
  ),
)

/**
 * 分组的展开状态：**默认全部收起**（2026-12-03 用户口径「默认为收起不打开」）。
 *
 * 之前是"有未完成的默认展开、100% 的收起"—— 院系负责人一进来就看到一堆明细，
 * 现在反过来：只留一组行标题 + 进度，点哪个展开哪个。
 */
/**
 * 组内明细**分页**（2026-12-03 用户口径「档案列表做一个分页，默认 20 条」）。
 *
 * 一个教研室 80 条，展开就是 80 行往下滚 —— 按 `TablePager` 的通用口径每页 20 条
 * （跟随全站「N 条/页」设置），每组**各记各的页码**：展开 A 组翻到第 2 页，再展开 B 组仍从第 1 页开始。
 */
const { pageSize } = useTablePageSize()
const groupPages = ref<Record<string, number>>({})

function pageOfGroup(group: Bucket): number {
  return clampPage(groupPages.value[group.key] ?? 1, group.rows.length, pageSize.value)
}

function setPageOfGroup(group: Bucket, page: number): void {
  groupPages.value = { ...groupPages.value, [group.key]: page }
}

/** 当前页要渲染的行（先排序再切片，"未完成在前"跨页也成立）。 */
function pagedRows(group: Bucket): ArchiveRow[] {
  return slicePage(sortedRows(group), pageOfGroup(group), pageSize.value)
}

const expandedKeys = ref<string[]>([])

function isExpanded(group: Bucket): boolean {
  return expandedKeys.value.includes(group.key)
}

function toggleGroup(group: Bucket): void {
  expandedKeys.value = isExpanded(group)
    ? expandedKeys.value.filter((key) => key !== group.key)
    : [...expandedKeys.value, group.key]
}

/** 未完成（草稿 / 审核中）—— 组标题的「进度」与默认展开都看它。 */
function pendingOf(bucket: Bucket): number {
  return bucket.draft + bucket.submitted
}

/** 组内明细排序：**未完成的排前面**（要处理的事先出现），已归档/已撤销沉底。 */
const STATUS_ORDER: Record<string, number> = { draft: 0, submitted: 1, archived: 2, void: 3 }

function sortedRows(bucket: Bucket): ArchiveRow[] {
  return [...bucket.rows].sort((a, b) => {
    const diff = (STATUS_ORDER[a.status] ?? 9) - (STATUS_ORDER[b.status] ?? 9)
    return diff !== 0 ? diff : a.id - b.id
  })
}

const totals = computed<Bucket>(() => {
  const bucket = emptyBucket('__all__', '全部')
  for (const row of filteredRows.value) addToBucket(bucket, row)
  return bucket
})

/**
 * 换数据（筛选 / 刷新）后清空展开态：分组 key 会变，残留的旧 key 会误命中新分组。
 *
 * 2026-12-03 起默认就是"全部收起"，所以这里**只清空**、不再按完成率自动折。
 */
watch(listedRows, () => {
  expandedKeys.value = []
})

/** 全部可催办的档案（顶部按钮用）—— 跟着筛选走，别催到范围外的人。 */
const remindableRows = computed(() => filteredRows.value.filter((row) => remindable(row)))

function rateOf(done: number, total: number): number {
  if (total <= 0) return 0
  return Math.round((done / total) * 100)
}

/** 完成率 = 已归档 / 应报（草稿 + 审核中 + 已归档，不含已撤销）。 */
function doneRate(bucket: Bucket): number {
  return rateOf(bucket.archived, bucket.archived + bucket.submitted + bucket.draft)
}

function typeLabelOf(row: ArchiveRow): string {
  return row.archive_type === 'PROJECT' ? '项目档案' : '维护档案'
}

function metaOf(row: ArchiveRow): string[] {
  // 列表接口不下发 `deadline`（那是 `ArchiveDetail` 的字段），这里不硬凑；
  // 学年写在页头与组标题上，逐条重复只是噪音。
  const items = [`负责人：${row.responsible_name ?? '未分配'}`]
  if (row.assign_status === 'unassigned') items.push('待教研室认领')
  return items
}

/** 能不能催：已分配（有负责人）、还是草稿（没提交）。 */
function remindable(row: ArchiveRow): boolean {
  return (
    canRemind.value &&
    row.status === 'draft' &&
    row.assign_status !== 'unassigned' &&
    Boolean(row.responsible_user_id)
  )
}

/**
 * 催办：传**档案 id**，服务端按负责人合并成「你有 N 项还没交」一人一条。
 *
 * 2026-12-01 用户裁决（截图圈了分组标题与每行的「催办」）：
 *
 * > 去掉催办功能，上面已经有了
 *
 * 于是**只剩顶部「催办未完成（N）」这一个入口**。不只是嫌重复 —— 服务端是按**负责人合并**
 * 发通知的，分组级/行级的按钮其实催不出更细的粒度，只会让人以为「只催了这一组/这一条」。
 * 唯一入口也让「催谁」跟当前筛选绑在一起（`remindableRows` 基于 `filteredRows`）。
 *
 * 不走 `POST /notifications/remind`：那条路按任务项，而台账档案的 `task_item_id` 多为空，
 * 整批会 404（实测 326 份里 0 份有 item id）。
 */
async function remindAll(): Promise<void> {
  const ids = [...new Set(remindableRows.value.map((row) => row.id))]
  if (ids.length === 0) {
    ElMessage.warning('没有可催办的档案（未分配或已提交）')
    return
  }
  remindingAll.value = true
  try {
    const result = await remindArchives(ids, null)
    if (result.notified > 0) {
      ElMessage.success(`已发送催办通知（${result.notified} 位老师，${ids.length} 份档案）`)
    } else {
      ElMessage.success('今天已催办过，通知不会重复发送')
    }
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '催办失败')
  } finally {
    remindingAll.value = false
  }
}
</script>

<template>
  <div v-loading="loading" class="current-year">
    <div class="current-year-head">
      <div class="current-year-title">
        当期档案
        <span class="current-year-year">{{ yearText }} 学年</span>
        <span class="current-year-scope">范围：{{ scopeText }}</span>
        <span v-if="filterActive" class="current-year-scope current-year-filtered">
          已筛 {{ filteredRows.length }} / {{ rows.length }} 条
        </span>
      </div>
      <div class="current-year-actions">
        <!-- 催办的**唯一**入口（2026-12-01 用户裁决：分组与行内的「催办」都去掉） -->
        <el-button
          v-if="canRemind && remindableRows.length > 0"
          size="small"
          type="primary"
          plain
          :loading="remindingAll"
          @click="remindAll"
        >
          催办未完成（{{ remindableRows.length }}）
        </el-button>
        <el-button size="small" @click="load">刷新</el-button>
      </div>
    </div>

    <!--
      Phase 242：筛选只剩两个字段 —— **负责人 + 状态**（同日用户裁决去掉「档案类型」「来源」：
      当期档案全是 `PROJECT` + `source='manual'`，筛了也筛不出差别）。
      负责人下拉的候选人范围跟着本账号走（本室 / 本院 / 全校），但**查询范围不变**
      —— 那是后端的 `data_scope`，前端只做减法。
    -->
    <div class="current-year-filters">
      <div class="filter-item">
        <span class="filter-label">负责人</span>
        <UserSelect
          v-model="filters.responsibleUserId"
          :college-id="userScopeCollegeId"
          :department-id="userScopeDepartmentId"
          placeholder="搜索姓名/工号"
          clearable
          class="filter-control"
        />
      </div>
      <div class="filter-item">
        <span class="filter-label">状态</span>
        <el-select v-model="filters.status" class="filter-control" placeholder="全部">
          <el-option label="全部" value="" />
          <el-option
            v-for="item in CURRENT_YEAR_STATUS_OPTIONS"
            :key="item.value"
            :label="item.label"
            :value="item.value"
          />
        </el-select>
      </div>
      <div class="filter-item filter-item-actions">
        <!-- 逐位筛只能一次看一个人；按负责人分组才能一屏看到全室每位老师的完成率 -->
        <el-radio-group v-model="groupBy" size="small">
          <el-radio-button value="department">按教研室</el-radio-button>
          <el-radio-button value="responsible">按负责人</el-radio-button>
        </el-radio-group>
        <el-button v-if="filterActive" link type="primary" size="small" @click="resetFilters">
          清空筛选
        </el-button>
      </div>
    </div>

    <!-- 汇总：应报 / 已归档 / 审核中 / 待填报 / 未分配 + 完成率 -->
    <div class="current-year-stats">
      <div class="stat-cell">
        <div class="stat-label">应报</div>
        <div class="stat-value">{{ totals.archived + totals.submitted + totals.draft }}</div>
      </div>
      <div class="stat-cell">
        <div class="stat-label">已归档</div>
        <div class="stat-value is-done">{{ totals.archived }}</div>
      </div>
      <div class="stat-cell">
        <div class="stat-label">审核中</div>
        <div class="stat-value is-review">{{ totals.submitted }}</div>
      </div>
      <div class="stat-cell">
        <div class="stat-label">待填报</div>
        <div class="stat-value is-todo">{{ totals.draft }}</div>
      </div>
      <div class="stat-cell">
        <div class="stat-label">未分配</div>
        <div class="stat-value">{{ totals.unassigned }}</div>
      </div>
      <div class="stat-cell stat-cell-rate">
        <div class="stat-label">完成率</div>
        <el-progress
          :percentage="doneRate(totals)"
          :stroke-width="10"
          :status="doneRate(totals) === 100 ? 'success' : undefined"
        />
      </div>
    </div>

    <!-- Phase 271：本院及下级教研室的进展总览（与「统计分析 → 教研室维度」同一个接口） -->
    <CurrentYearDeptStatsTable v-if="showDeptStats" :year="startYear" />

    <el-empty
      v-if="!loading && rows.length === 0"
      description="当前学年还没有档案（先在档案中心发布学年档案任务，或等学院下发）"
      :image-size="60"
    />
    <!-- 有数据但被筛空了：别让人以为「这个学年没档案」，给一键回到全量 -->
    <el-empty
      v-else-if="!loading && filteredRows.length === 0"
      description="没有符合筛选条件的档案"
      :image-size="60"
    >
      <el-button size="small" @click="resetFilters">清空筛选</el-button>
    </el-empty>

    <section v-for="group in groups" :key="group.key" class="current-year-group">
      <div class="current-year-group-head" @click="toggleGroup(group)">
        <el-icon class="current-year-group-arrow" :class="{ 'is-open': isExpanded(group) }">
          <ArrowRight />
        </el-icon>
        <span class="current-year-group-name">{{ group.name }}</span>
        <span class="current-year-group-meta">
          已归档 {{ group.archived }}/{{ group.archived + group.submitted + group.draft }}
          · 完成率 {{ doneRate(group) }}%
          <template v-if="pendingOf(group)">· 待处理 {{ pendingOf(group) }}</template>
          <template v-if="group.unassigned">· 未分配 {{ group.unassigned }}</template>
        </span>
      </div>
      <div v-if="isExpanded(group)" class="current-year-rows">
        <!-- 行内不再有「催办」（2026-12-01 用户裁决）：催办只在顶部一次催当前筛选内的全部 -->
        <ArchiveCompactRow
          v-for="row in pagedRows(group)"
          :key="row.id"
          :type-label="typeLabelOf(row)"
          :type-tag="row.archive_type === 'PROJECT' ? 'primary' : 'success'"
          :name="row.name"
          :status-text="archiveStatusText(row.status)"
          :status-tag="archiveStatusTag(row.status)"
          :status-effect="archiveStatusTagEffect(row.status)"
          :status-struck="isVoidStatus(row.status)"
          :meta-items="metaOf(row)"
          :clickable="false"
        />
        <TablePager
          :page="pageOfGroup(group)"
          :total="group.rows.length"
          @update:page="setPageOfGroup(group, $event)"
        />
      </div>
    </section>
  </div>
</template>

<style scoped>
.current-year {
  min-height: 240px;
}

.current-year-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}

.current-year-title {
  font-size: 15px;
  font-weight: 600;
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.current-year-year {
  font-size: 13px;
  font-weight: 400;
  color: var(--el-text-color-regular);
}

.current-year-scope {
  font-size: 12px;
  font-weight: 400;
  color: var(--el-text-color-secondary);
}

.current-year-filtered {
  color: var(--el-color-primary);
}

/* Phase 242：筛选条 —— label 在左、控件在右，与档案中心那套视觉一致 */
.current-year-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 24px;
  padding: 10px 14px;
  margin-bottom: 12px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
}

.filter-item {
  display: flex;
  align-items: center;
  gap: 8px;
}

.filter-label {
  font-size: 13px;
  color: var(--el-text-color-regular);
  white-space: nowrap;
}

.filter-control {
  width: 170px;
}

/* 分组维度切换 + 清空筛选贴到右端，不跟四个筛选项抢中间的空间 */
.filter-item-actions {
  margin-left: auto;
  gap: 12px;
}

.current-year-stats {
  display: grid;
  grid-template-columns: repeat(5, minmax(80px, 1fr)) minmax(180px, 1.4fr);
  gap: 10px;
  padding: 12px 14px;
  margin-bottom: 16px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  background: var(--el-fill-color-lighter);
}

.stat-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  margin-bottom: 4px;
}

.stat-value {
  font-size: 20px;
  font-weight: 600;
  line-height: 1.2;
}

.stat-value.is-done {
  color: var(--el-color-success);
}

.stat-value.is-review {
  color: var(--el-color-warning);
}

.stat-value.is-todo {
  color: var(--el-color-danger);
}

.stat-cell-rate {
  display: flex;
  flex-direction: column;
  justify-content: center;
}

.current-year-group {
  margin-bottom: 14px;
}

.current-year-group-head {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 4px;
  border-bottom: 1px solid var(--el-border-color-lighter);
  cursor: pointer;
  user-select: none;
}

.current-year-group-head:hover {
  background: var(--el-fill-color-light);
}

.current-year-group-arrow {
  transition: transform 0.2s;
  color: var(--el-text-color-secondary);
}

.current-year-group-arrow.is-open {
  transform: rotate(90deg);
}

.current-year-group-name {
  font-size: 14px;
  font-weight: 600;
}

.current-year-group-meta {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  flex: 1;
}

.current-year-rows {
  padding-top: 4px;
}
</style>
