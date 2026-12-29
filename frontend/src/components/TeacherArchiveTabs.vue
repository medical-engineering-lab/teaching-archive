<script setup lang="ts">
/**
 * 教师版「我的档案」（Phase 29 建立四页签 / **Phase 244 按用户裁决合并重设计**）。
 *
 * 用户原话（附管理端「维护档案」面板截图：四张状态卡 + 学年下拉 + 一个列表）：
 *
 * > 按照这个模式重新设计教师-档案中心去掉多余的功能
 *
 * 随后确认两条口径：
 *
 * 1. **四个页签全合成一个「我的档案」**（台账档案与维护材料混在一个列表里，靠类型标签区分）；
 * 2. **去掉「手动上传」按钮**（Phase 240 起材料只能由系统按任务铺开，教师自己建档案会造假数据）。
 *
 * ```text
 * 我的档案
 *   ├─ 状态卡   应报 / 待填报 / 审核中 / 已归档（可点击 → 列表只剩这一类）
 *   ├─ 学年下拉 只在已加载数据里筛，不发请求
 *   └─ 列表     按学年分组；点行 → 档案详情「材料清单」
 * ```
 *
 * ## 为什么合并得掉
 *
 * 原先是四个页签、两套数据源：
 * - `档案填报`：`archive.responsible_user_id = 我` 的项目档案；
 * - `维护档案 / 已提交 / 已归档`：`maintenance_item.user_id = 我` 的材料。
 *
 * 后端「分配必须同步三处」（Phase 227）保证**档案与材料 1:1**（实测 2027 学年每位教师
 * 两侧条数完全相等），所以两者不是两批业务，而是同一批事的两种视角；后三个页签更是
 * 同一份材料列表按状态切了三刀 —— 用状态卡替代表达更直接，也不会出现「页签 3 条、
 * 卡片说 5 条」这种对不上。
 *
 * 合并方式：**以档案为骨架**（保留「档案名 / 编号」这个教师认得出的粒度），按
 * `archive_id` 挂上对应材料（拿截止时间、材料状态）；材料里有、档案列表里没有的
 * （维护档案 = `MAINTENANCE` 类型，不在 `archive_type='PROJECT'` 的查询里）单独成行。
 *
 * 状态桶判定走 `utils/maintenanceStatus.resolveArchiveStatBucket` —— 与管理端
 * 「维护档案」面板**同一份口径**，两端数字才能对得上。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { QuestionFilled } from '@element-plus/icons-vue'

import { revokeArchive, searchArchives, type ArchiveRow } from '@/api/archives'
import { ensureArchiveForItem, listMyMaintenanceItems, type MaintenanceItem } from '@/api/maintenance'
import { type ArchiveStatBucket } from '@/utils/maintenanceStatus'
import { buildMyArchiveRows, type MyArchiveRow } from '@/utils/myArchives'
import { downloadArchiveBundleToFile } from '@/utils/archiveDownload'
import { promptArchiveRevokeReason } from '@/utils/archiveRevoke'
import { fetchAllPages } from '@/utils/fetchAllPages'
import TablePager from '@/components/TablePager.vue'
import { clampPage, slicePage, useTablePageSize } from '@/utils/tablePager'
import { resolveCurrentAcademicYear } from '@/utils/currentAcademicYear'
import { notifyError } from '@/utils/notify'
import { DEFAULT_TTL_MS, defineRealtimeQuery, uniqueQueryKey } from '@/utils/realtimeQueries'
import { useAuthStore } from '@/stores/auth'
import ArchiveCompactRow from '@/components/ArchiveCompactRow.vue'
import RoleTag from '@/components/RoleTag.vue'
import type { ArchiveTabKey } from '@/utils/archiveActions'

const authStore = useAuthStore()

const emit = defineEmits<{
  /**
   * Phase 244 起**不再派发**：教师端没有「手动上传」按钮了（材料由系统按任务铺开）。
   * 声明保留是因为父级 `ArchivesView` 还挂着 `@open-upload`，删了要连父级与
   * `?manual=1` 深链一起改 —— 那属于另一件事。
   */
  'open-upload': []
  /** 点行 → 父级打开**唯一一份**档案详情抽屉（不在本组件复制第二套材料 UI）。 */
  'open-archive-tab': [archiveId: number, tab: ArchiveTabKey]
}>()

const archives = ref<ArchiveRow[]>([])
const items = ref<MaintenanceItem[]>([])

/**
 * 两条数据源都走查询层（Phase 161 的订阅 / 标脏 / TTL 统一在这里）——
 * **不要**改成裸 `await fetch`：别人改了档案，这个页面要自己变。
 */
const archivesQuery = defineRealtimeQuery<ArchiveRow[]>(
  uniqueQueryKey('archives:teacher-my-archives'),
  {
    topics: ['archives'],
    ttlMs: DEFAULT_TTL_MS,
    load: () =>
      fetchAllPages((page, pageSize) =>
        searchArchives({
          responsible_user_id: authStore.profile.id ?? undefined,
          archive_type: 'PROJECT',
          page,
          page_size: pageSize,
        }),
      ),
    apply: (rows) => {
      archives.value = rows
    },
    onError: (err) => {
      archives.value = []
      notifyError(err instanceof Error ? err.message : '加载我的档案失败')
    },
  },
)

const itemsQuery = defineRealtimeQuery<MaintenanceItem[]>(
  uniqueQueryKey('maintenance:teacher-my-items'),
  {
    topics: ['archives', 'maintenance'],
    ttlMs: DEFAULT_TTL_MS,
    load: () => fetchAllPages((page, pageSize) => listMyMaintenanceItems({ page, page_size: pageSize })),
    apply: (rows) => {
      items.value = rows
    },
    onError: () => {
      items.value = []
    },
  },
)

/** 首次加载才转圈；后台刷新保留旧数据（查询层的既有语义）。 */
const loading = computed(() => archivesQuery.loading.value || itemsQuery.loading.value)

/** 筛选：学年（只筛已加载数据）+ 状态卡。 */
const yearFilter = ref<number | null>(null)
const statFilter = ref<'all' | ArchiveStatBucket>('all')

/**
 * 分页（Phase 255）：**与项目中心「维护档案」同一套**（同一个 `TablePager` + 同一份每页条数）。
 *
 * 教师名下跨学年能到几十条，一屏全铺开既看不到边界、也和项目中心那张面板长得不一样。
 * 口径：先按状态/学年筛 → 再排序 → 再切片分页 → 最后按学年分组，所以一页里可能只有一两个学年组。
 *
 * Phase 343：分页器统一成 `TablePager`，每页条数读全站共享那份（默认 20，可切 20/50/100）。
 */
const { pageSize } = useTablePageSize()
const page = ref(1)

/**
 * 合并视图 + 状态桶**不在本组件里算**（Phase 245）：工作台要显示同一批数字，
 * 两处各写一套必然漂 —— 口径统一收在 `utils/myArchives.ts`。
 */
const mergedRows = computed<MyArchiveRow[]>(() =>
  buildMyArchiveRows(archives.value, items.value),
)

const yearOptions = computed(() => {
  const years = new Set<number>()
  for (const row of mergedRows.value) years.add(row.year)
  return [...years].sort((a, b) => b - a)
})

/** 只受学年筛选影响的行 —— 状态卡的计数从它统计，所以换学年四个数字一起变。 */
const yearScopedRows = computed(() =>
  mergedRows.value.filter(
    (row) => yearFilter.value === null || row.year === yearFilter.value,
  ),
)

interface StatCard {
  key: 'all' | ArchiveStatBucket
  label: string
  count: number
  tone: 'plain' | 'todo' | 'review' | 'done'
}

const statCards = computed<StatCard[]>(() => {
  const rows = yearScopedRows.value
  const countOf = (bucket: ArchiveStatBucket) => rows.filter((r) => r.bucket === bucket).length
  const todo = countOf('todo')
  const reviewing = countOf('reviewing')
  const archived = countOf('archived')
  return [
    // 应报 = 待填报 + 审核中 + 已归档（作废不计入）
    { key: 'all', label: '应报', count: todo + reviewing + archived, tone: 'plain' },
    { key: 'todo', label: '待填报', count: todo, tone: 'todo' },
    { key: 'reviewing', label: '审核中', count: reviewing, tone: 'review' },
    { key: 'archived', label: '已归档', count: archived, tone: 'done' },
  ]
})

const BUCKET_ORDER: Record<ArchiveStatBucket, number> = {
  todo: 0,
  reviewing: 1,
  archived: 2,
  cancelled: 3,
}

const visibleRows = computed(() =>
  yearScopedRows.value
    .filter((row) => statFilter.value === 'all' || row.bucket === statFilter.value)
    .sort((a, b) => {
      const rank = BUCKET_ORDER[a.bucket] - BUCKET_ORDER[b.bucket]
      return rank !== 0 ? rank : (b.archiveId ?? 0) - (a.archiveId ?? 0)
    }),
)

/** 当前页要渲染的行（分页在分组之前）。 */
const pageRows = computed(() => slicePage(visibleRows.value, page.value, pageSize.value))

/** 页码越界兜底：筛选/刷新之后总数变小，停在旧页会空白。 */
watch(visibleRows, (rows) => {
  page.value = clampPage(page.value, rows.length, pageSize.value)
})

const yearGroups = computed(() => {
  const map = new Map<number, MyArchiveRow[]>()
  for (const row of pageRows.value) {
    const list = map.get(row.year) ?? []
    list.push(row)
    map.set(row.year, list)
  }
  return [...map.entries()]
    .map(([year, rows]) => ({ year, rows }))
    .sort((a, b) => b.year - a.year)
})

/** 学年分组默认全展开（截图里就是展开的），折叠状态记在本地。 */
const collapsedYears = ref<number[]>([])

function isExpanded(year: number): boolean {
  return !collapsedYears.value.includes(year)
}

function toggleYear(year: number): void {
  collapsedYears.value = isExpanded(year)
    ? [...collapsedYears.value, year]
    : collapsedYears.value.filter((value) => value !== year)
}

function selectStat(key: 'all' | ArchiveStatBucket): void {
  statFilter.value = key
  // 换桶后总数变了，停在旧页码会看到"空页"
  page.value = 1
}

watch(yearFilter, () => {
  page.value = 1
})

async function reload(): Promise<void> {
  await Promise.all([
    archivesQuery.refresh({ force: true }),
    itemsQuery.refresh({ force: true }),
  ])
}

/** 点行 → 档案详情「材料清单」；没有档案的维护材料先补建一份。 */
async function openRow(row: MyArchiveRow): Promise<void> {
  if (row.archiveId !== null) {
    emit('open-archive-tab', row.archiveId, 'content')
    return
  }
  if (row.itemId === null) return
  try {
    const result = await ensureArchiveForItem(row.itemId)
    if (result.archive_id !== null) {
      emit('open-archive-tab', result.archive_id, 'content')
      return
    }
    notifyError('该材料还没有生成档案')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '生成档案失败')
  }
}

/**
 * 整档下载：能力位由后端给，前端不自己判状态。
 *
 * Phase 244 保留：合并页签时**不能**把「已归档 → 下载」这条能力弄丢 ——
 * 归档件是教师交付学年的最终凭证，只留在详情抽屉里要多点两次。
 */
async function onDownload(row: MyArchiveRow): Promise<void> {
  if (row.archiveId === null) return
  if (!row.canDownload) {
    ElMessage.warning(row.downloadBlockedReason ?? '暂不可下载该档案')
    return
  }
  await downloadArchiveBundleToFile(row.archiveId, `archive-${row.archiveId}`)
}

/**
 * 撤销档案（教师主动撤回自己报错的档案）。
 *
 * Phase 244 保留：与管理端「维护档案」的「撤销」同一个工具函数，文案不漂。
 * 撤销后档案变只读「已撤销」，材料与审计保留 —— 所以必须问原因。
 */
async function onRevoke(row: MyArchiveRow): Promise<void> {
  if (row.archiveId === null || !row.canRevoke) return
  const reason = await promptArchiveRevokeReason(
    '撤销档案',
    '撤销档案「' + row.name + '」后，档案将变为只读的“已撤销”，关联材料与审计保留。请填写撤销原因：',
  )
  if (!reason) return
  try {
    await revokeArchive(row.archiveId, reason)
    ElMessage.success('档案已撤销')
    await reload()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '撤销失败')
  }
}

/**
 * 深链 `?tab=` → 状态卡。
 *
 * 兼容旧的四个页签名（`assigned` / `pending` / `submitted` / `archived`）：
 * 书签与通知里还有这些值，认不出来就会「点了没反应」。
 */
function setTab(tab: string): void {
  const map: Record<string, 'all' | ArchiveStatBucket> = {
    assigned: 'all',
    all: 'all',
    pending: 'todo',
    todo: 'todo',
    submitted: 'reviewing',
    reviewing: 'reviewing',
    archived: 'archived',
  }
  const next = map[tab]
  if (next) {
    statFilter.value = next
    page.value = 1
  }
}

/** 保留旧句柄：父级在实时事件 / keep-alive 回来时会调。 */
function refreshDot(): void {
  /* Phase 244 起没有页签红点，保留空实现避免父级调用报错 */
}

async function refreshIfStale(): Promise<void> {
  if (archivesQuery.isStale() || itemsQuery.isStale()) await reload()
}

/**
 * 首屏把学年默认收成**当前学年**（Phase 259，用户口径「默认只显示当前年度的，可以通过右上角切换」）：
 *
 * - 默认 `yearFilter = 当前学年`（`academic_year.is_current` → 9 月兜底，与档案中心/统计页同一个 util）；
 * - 右上角下拉清空 = 全部学年，选往年 = 只看那一年 —— 「切换」这条路原样保留；
 * - 只在首屏定一次：用户在会话里切过学年就不再覆盖（`yearFilter !== null` 时不动）。
 */
onMounted(async () => {
  archivesQuery.activate()
  itemsQuery.activate()
  void reload()
  const current = await resolveCurrentAcademicYear()
  if (yearFilter.value === null) yearFilter.value = current
})

onBeforeUnmount(() => {
  archivesQuery.dispose()
  itemsQuery.dispose()
})

defineExpose({ reload, setTab, refreshDot, refreshIfStale })
</script>

<template>
  <div class="my-archives">
    <div class="panel-head">
      <h3 class="panel-title">
        <span>我的档案</span>
        <el-tooltip
          content="你要填报的全部档案。点上面的状态卡可只看那一类；点任意一行进入材料清单开始填报。"
          placement="top"
          effect="dark"
        >
          <el-icon class="help-icon"><QuestionFilled /></el-icon>
        </el-tooltip>
      </h3>
      <div class="list-tools">
        <el-select v-model="yearFilter" clearable placeholder="全部学年" class="filter-select">
          <el-option
            v-for="year in yearOptions"
            :key="year"
            :label="`${year}-${year + 1} 学年`"
            :value="year"
          />
        </el-select>
        <el-button @click="reload">刷新</el-button>
      </div>
    </div>

    <!-- 状态卡：与「维护档案」「当期档案」同一套视觉（.stat-cell） -->
    <div class="stat-bar" role="tablist" aria-label="按状态筛选">
      <button
        v-for="card in statCards"
        :key="card.key"
        type="button"
        role="tab"
        :aria-selected="statFilter === card.key"
        class="stat-cell"
        :class="[`is-${card.tone}`, { 'is-active': statFilter === card.key }]"
        @click="selectStat(card.key)"
      >
        <span class="stat-label">{{ card.label }}</span>
        <span class="stat-value">{{ card.count }}</span>
      </button>
    </div>

    <el-card shadow="never" class="tams-card">
      <div v-loading="loading" class="card-list">
        <section v-for="group in yearGroups" :key="group.year" class="year-group">
          <button type="button" class="year-group__title" @click="toggleYear(group.year)">
            <span class="chevron" :class="{ 'is-open': isExpanded(group.year) }">▸</span>
            <span>{{ group.year }}-{{ group.year + 1 }} 学年</span>
            <span class="year-group__count">{{ group.rows.length }}</span>
          </button>
          <template v-if="isExpanded(group.year)">
            <ArchiveCompactRow
              v-for="row in group.rows"
              :key="row.key"
              :type-label="row.typeLabel"
              :type-tag="row.typeTag"
              :name="row.name"
              :status-text="row.statusText"
              :status-tag="row.statusTag"
              :meta-items="row.meta"
              :clickable="true"
              @open="openRow(row)"
            >
              <template #meta>
                <span v-if="row.initiatorName" class="initiator">
                  立项人：{{ row.initiatorName }}
                  <RoleTag :role="row.initiatorRole" />
                </span>
              </template>
              <template #detailExtra>
                <el-tag v-if="row.overdue" type="danger" size="small" effect="plain">逾期</el-tag>
                <el-tag v-else-if="row.dueSoon" type="warning" size="small" effect="plain">
                  即将到期
                </el-tag>
              </template>
              <template #actions>
                <el-button
                  v-if="row.canRevoke"
                  link
                  size="small"
                  type="danger"
                  data-action="revoke"
                  @click.stop="onRevoke(row)"
                >
                  撤销档案
                </el-button>
                <el-button
                  v-if="row.canDownload"
                  link
                  size="small"
                  type="primary"
                  data-action="download"
                  :title="row.downloadBlockedReason ?? undefined"
                  @click.stop="onDownload(row)"
                >
                  下载
                </el-button>
              </template>
            </ArchiveCompactRow>
          </template>
        </section>

        <p v-if="!loading && !visibleRows.length" class="empty-hint">
          {{ statFilter === 'all' ? '当前没有要填报的档案' : '这一类暂时没有档案' }}
        </p>
      </div>

      <TablePager v-model:page="page" :total="visibleRows.length" />
    </el-card>
  </div>
</template>

<style scoped>
/* Phase 255：整体向「项目中心 → 维护档案」那一版看齐（间距 16 / 标题 16px / 卡片左上对齐） */
.my-archives {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.panel-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.panel-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}

.help-icon {
  color: var(--el-text-color-secondary);
  cursor: help;
}

.list-tools {
  display: flex;
  align-items: center;
  gap: 8px;
}

.filter-select {
  width: 150px;
}

/* 状态卡：对齐「维护档案 / 当期档案」的 .stat-cell */
.stat-bar {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.stat-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  padding: 10px 14px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  background: var(--el-fill-color-lighter);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s, background-color 0.15s;
}

.stat-cell:hover {
  border-color: var(--el-color-primary-light-5);
}

.stat-cell.is-active {
  border-color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
}

.stat-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.stat-value {
  font-size: 20px;
  font-weight: 600;
  line-height: 1.2;
}

.stat-cell.is-todo .stat-value {
  color: var(--el-color-danger);
}

.stat-cell.is-review .stat-value {
  color: var(--el-color-warning);
}

.stat-cell.is-done .stat-value {
  color: var(--el-color-success);
}

.card-list {
  min-height: 120px;
}

.year-group {
  margin-bottom: 12px;
}

.year-group__title {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 8px 4px;
  border: none;
  border-bottom: 1px solid var(--el-border-color-lighter);
  background: transparent;
  font-size: 14px;
  font-weight: 600;
  text-align: left;
  cursor: pointer;
}

.year-group__count {
  font-size: 12px;
  font-weight: 400;
  color: var(--el-text-color-secondary);
}

.chevron {
  display: inline-block;
  color: var(--el-text-color-secondary);
  transition: transform 0.2s;
}

.chevron.is-open {
  transform: rotate(90deg);
}

.initiator {
  color: var(--el-text-color-secondary);
}

/* 分页与「维护档案」一致：卡片右下角，超过一页才出现 */
.empty-hint {
  padding: 24px 0;
  color: var(--el-text-color-secondary);
  text-align: center;
}
</style>
