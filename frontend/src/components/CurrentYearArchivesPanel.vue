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
 */
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { ArrowRight } from '@element-plus/icons-vue'

import ArchiveCompactRow from '@/components/ArchiveCompactRow.vue'
import { remindArchives, searchArchives, type ArchiveRow } from '@/api/archives'
import { archiveStatusTag, archiveStatusText } from '@/utils/archiveStatus'
import { useAuthStore } from '@/stores/auth'
import { useCurrentAcademicYear } from '@/composables/useCurrentAcademicYear'
import { notifyError } from '@/utils/notify'

const authStore = useAuthStore()
const { load: loadYears, startYear, text: yearText, loaded: yearsLoaded } = useCurrentAcademicYear()

const rows = ref<ArchiveRow[]>([])
const loading = ref(false)
const remindingIds = ref<number[]>([])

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

/** 按教研室分组；未分配（院系公共池）与无教研室的归到「未分配」。 */
const groups = computed<Bucket[]>(() => {
  const map = new Map<string, Bucket>()
  for (const row of rows.value) {
    const unassigned = row.assign_status === 'unassigned'
    const key = unassigned ? '__unassigned__' : String(row.department_id ?? '__none__')
    const name = unassigned ? '未分配（院系公共池）' : (row.department_name ?? '未归属教研室')
    const bucket = map.get(key) ?? emptyBucket(key, name)
    addToBucket(bucket, row)
    map.set(key, bucket)
  }
  return [...map.values()].sort(
    (a, b) => pendingOf(b) - pendingOf(a) || b.rows.length - a.rows.length || a.name.localeCompare(b.name),
  )
})

/** 分组的展开状态：**有未完成的默认展开**，100% 的那几组默认收起（325 条全铺开没法看）。 */
const collapsed = ref<string[]>([])

function isExpanded(group: Bucket): boolean {
  return !collapsed.value.includes(group.key)
}

function toggleGroup(group: Bucket): void {
  collapsed.value = isExpanded(group)
    ? [...collapsed.value, group.key]
    : collapsed.value.filter((key) => key !== group.key)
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
  for (const row of rows.value) addToBucket(bucket, row)
  return bucket
})

/**
 * 数据到位后把「全部已归档」的组默认收起。
 *
 * 325 条全铺开时，完成率一眼可见反而没人看得见 —— 收起 100% 的组，
 * 留下的就是「还没干完的」。
 */
watch(groups, (list) => {
  collapsed.value = list.filter((group) => pendingOf(group) === 0).map((group) => group.key)
})

/** 全部可催办的档案（顶部按钮用）。 */
const remindableRows = computed(() => rows.value.filter((row) => remindable(row)))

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
 * 催办（Phase 233）：传**档案 id**，服务端按负责人合并成「你有 N 项还没交」一人一条。
 *
 * 不走 `POST /notifications/remind`：那条路按任务项，而台账档案的 `task_item_id` 多为空，
 * 整批会 404（实测 2026 学年 326 份里 0 份有 item id）。
 */
async function remind(archiveIds: number[]): Promise<void> {
  const ids = [...new Set(archiveIds)]
  if (ids.length === 0) {
    ElMessage.warning('没有可催办的档案（未分配或已提交）')
    return
  }
  remindingIds.value = [...remindingIds.value, ...ids]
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
    remindingIds.value = remindingIds.value.filter((id) => !ids.includes(id))
  }
}

async function remindRow(row: ArchiveRow): Promise<void> {
  await remind([row.id])
}

async function remindGroup(bucket: Bucket): Promise<void> {
  await remind(bucket.rows.filter((row) => remindable(row)).map((row) => row.id))
}

function groupRemindableCount(bucket: Bucket): number {
  return bucket.rows.filter((row) => remindable(row)).length
}

function isReminding(row: ArchiveRow): boolean {
  return remindingIds.value.includes(row.id)
}
</script>

<template>
  <div v-loading="loading" class="current-year">
    <div class="current-year-head">
      <div class="current-year-title">
        当期档案
        <span class="current-year-year">{{ yearText }} 学年</span>
        <span class="current-year-scope">范围：{{ scopeText }}</span>
      </div>
      <div class="current-year-actions">
        <el-button
          v-if="canRemind && remindableRows.length > 0"
          size="small"
          type="primary"
          plain
          @click="remind(remindableRows.map((row) => row.id))"
        >
          催办未完成（{{ remindableRows.length }}）
        </el-button>
        <el-button size="small" @click="load">刷新</el-button>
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

    <el-empty
      v-if="!loading && rows.length === 0"
      description="当前学年还没有档案（先在档案中心发布学年档案任务，或等学院下发）"
      :image-size="60"
    />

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
        <el-button
          v-if="canRemind && groupRemindableCount(group) > 0"
          link
          type="primary"
          size="small"
          @click.stop="remindGroup(group)"
        >
          催办未完成（{{ groupRemindableCount(group) }}）
        </el-button>
      </div>
      <div v-if="isExpanded(group)" class="current-year-rows">
        <ArchiveCompactRow
          v-for="row in sortedRows(group)"
          :key="row.id"
          :type-label="typeLabelOf(row)"
          :type-tag="row.archive_type === 'PROJECT' ? 'primary' : 'success'"
          :name="row.name"
          :status-text="archiveStatusText(row.status)"
          :status-tag="archiveStatusTag(row.status)"
          :meta-items="metaOf(row)"
          :clickable="false"
        >
          <template v-if="remindable(row)" #actions>
            <el-button
              link
              type="primary"
              size="small"
              :loading="isReminding(row)"
              @click="remindRow(row)"
            >
              催办
            </el-button>
          </template>
        </ArchiveCompactRow>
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
