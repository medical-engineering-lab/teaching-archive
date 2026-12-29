<script setup lang="ts">
/**
 * 档案检查（Phase 327 建立，Phase 346 升级为「打分 + 统计」）。
 *
 * 用户原话（截图：统计分析 → 本院及下级教研室 / 缺失清单）：
 *
 * > 在这个栏目下面增加一个档案检查，具体功能就是查看院系，教研室的档案内容，记得分页
 *
 * Phase 346（2026-12-09）用户再加需求：
 *
 * > 增加一类用户，名称为档案检查，具体的职责是审查院系和教研室档案打分，
 * > 并对打分结果进行统计，评价结果为：完整规范A，较完整B，不完整C，无D
 *
 * ```text
 * 定位：检查视角 —— 翻看院系档案 / 教研室档案的内容，给 A/B/C/D 定级，汇总出统计。
 *       不复用档案中心，是因为那边是"管理视角"（批量分配/删除/导入），检查时容易误操作。
 * 分页：服务端分页（默认 20 / 可切 50 / 100），筛完不会只看到前 100 条。
 * 评级筛选走 `check_level` 服务端参数 —— 不能用前端过滤：一页 20 条里筛完只剩 3 条时，
 *       分页总数和翻页都会失真，检查员永远翻不完。
 * ```
 */
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useRouter } from 'vue-router'

import { listAcademicYears, type AcademicYear } from '@/api/admin'
import { searchArchives, type ArchiveRow } from '@/api/archives'
import {
  CHECK_LEVELS,
  checkLevelMeta,
  deleteCheckScore,
  listCheckScores,
  saveCheckScore,
  type ArchiveCheckScore,
  type CheckLevel,
} from '@/api/archiveCheck'
import ArchiveContentViewer from '@/components/ArchiveContentViewer.vue'
import TablePager from '@/components/TablePager.vue'
import { useTablePageSize } from '@/utils/tablePager'
import { useServerTableSort } from '@/composables/useTableSort'
import { archiveStatusTag, archiveStatusTagEffect, isVoidStatus } from '@/utils/archiveStatus'
import { notifyError } from '@/utils/notify'
import { useAuthStore } from '@/stores/auth'

const authStore = useAuthStore()
const router = useRouter()

const { pageSize } = useTablePageSize()

/**
 * Phase 346：能力位决定按钮显隐。
 *
 * 教研室主任也能进本页（Phase 327 起就是只读查看），但他们**没有** `archive:check`
 * —— 按钮不隐藏的话，点下去必然 403「无权限执行该操作」，比不显示更糟。
 * 同理没统计权限时「评级统计」和「评级」列也不该出现（本地 Map 会是空的，
 * 整列都显示「未评」，反而误导）。
 */
const canCheck = computed(
  () => authStore.profile.isSuper || authStore.hasPermission('archive:check'),
)
const canStat = computed(
  () => authStore.profile.isSuper || authStore.hasPermission('archive:check:statistics'),
)

const ARCHIVE_STATUS_LABELS: Record<string, string> = {
  draft: '草稿',
  submitted: '待审核',
  reviewing: '审核中',
  archived: '已归档',
  rejected: '已退回',
  void: '已作废',
}

/**
 * Phase 339 → **Phase 340 全站统一**：状态配色不再在本页自己配，一律走
 * `utils/archiveStatus.ts`（`archiveStatusTag` / `archiveStatusTagEffect` / `isVoidStatus`）。
 *
 * 本页只保留两处**有意不同**：
 * 1. **文案更细**：`submitted` 叫「待审核」、`void` 叫「已作废」（检查场景的读法，共享文案是
 *    「审核中 / 已撤销」）；
 * 2. **`rejected` 兜底红色**：Phase 200 §2A 起「退回」不算档案状态，共享映射故意不给它配色
 *    （`phase166` 有反向断言）；但历史库仍有该值，检查页要能认出来，故仅在此兜一层 `danger`。
 */
type CheckTagType = 'primary' | 'success' | 'info' | 'warning' | 'danger'

function statusTagType(status: string | null | undefined): CheckTagType {
  if (status === 'rejected') return 'danger'
  return archiveStatusTag(status) as CheckTagType
}

const years = ref<AcademicYear[]>([])
/**
 * Phase 332（2026-12-05 用户口径）：「教研室主任账号只显示教研室档案相关内容，
 * 全部档案、院系档案这些都去掉」——教研室主任固定看**本教研室档案**，不给范围切换。
 *
 * 档案检查角色（ARCHIVE_INSPECTOR）的数据范围是 COLLEGE，不属于这里，正常显示三档。
 */
const isDeptScoped = computed(
  () => !authStore.profile.isSuper && authStore.dataScope === 'DEPARTMENT',
)

// Phase 328（用户口径）：管端默认看**院系档案**；教研室主任固定教研室档案
const scopeKind = ref<'' | 'college' | 'department'>(isDeptScoped.value ? 'department' : 'college')
const year = ref<number | null>(null)
const status = ref<string>('')
/** Phase 346：按检查评级筛 —— 空=全部，unrated=只看未评，A/B/C/D=只看该等级 */
const checkLevel = ref<'' | 'unrated' | CheckLevel>('')
const keyword = ref('')

const rows = ref<ArchiveRow[]>([])
const total = ref(0)
const page = ref(1)
const loading = ref(false)
/**
 * Phase 348：列头排序走服务端（本页是服务端分页，只排当前页会失真）。
 * 默认保持原先的「按档案名称升序」（T01 → T85）。
 */
const { sortBy, sortOrder, onSortChange, resetSort } = useServerTableSort('name', 'asc')

/** archive_id → 检查结论。列表渲染直接查这张表，避免逐行请求。 */
const scoreMap = ref<Map<number, ArchiveCheckScore>>(new Map())

// Phase 329：点「查看内容」只弹**只读内容预览**（没有页签、没有提交/上传/删除）
const viewerVisible = ref(false)
const viewerArchiveId = ref<number | null>(null)
const viewerArchiveName = ref<string | null>(null)

/**
 * Phase 347（2026-12-09 用户口径）：「把查看和打分合并，看完就可以打分，去掉填入分数的功能」。
 *
 * 打分入口**不再有独立按钮/弹窗** —— 评价栏常驻在「查看内容」弹窗底部，
 * 翻完材料直接点 A/B/C/D 保存。原来的 0-100 分数字段整体删除（等级就是结论）。
 */
const scoreSubmitting = ref(false)

/** 当前打开的这份档案已有结论（没评过为 null，评价栏显示为未选中）。 */
const viewerScore = computed(() =>
  viewerArchiveId.value ? scoreMap.value.get(viewerArchiveId.value) ?? null : null,
)

async function loadScores(): Promise<void> {
  try {
    const list = await listCheckScores(year.value)
    const map = new Map<number, ArchiveCheckScore>()
    for (const item of list) map.set(item.archive_id, item)
    scoreMap.value = map
  } catch {
    // 没有统计权限时列表照常能用，评级列显示「未评」即可 —— 不打断翻档案
    scoreMap.value = new Map()
  }
}

async function load(): Promise<void> {
  loading.value = true
  try {
    const data = await searchArchives({
      page: page.value,
      page_size: pageSize.value,
      year: year.value ?? undefined,
      status: status.value || undefined,
      keyword: keyword.value.trim() || undefined,
      // 后端：college = 院系档案（department_id == college_id）/ department = 教研室档案
      scope_kind: scopeKind.value || undefined,
      check_level: checkLevel.value || undefined,
      // Phase 328 → Phase 348：默认按 `name` 升序（T01 → T85）；
      // 用户点列头后改为服务端 `sort_by` / `sort_order`（白名单见 archive_repository.SORTABLE_COLUMNS）。
      sort_by: sortBy.value,
      sort_order: sortOrder.value,
    })
    rows.value = data.items ?? []
    total.value = data.total ?? 0
  } catch (err) {
    rows.value = []
    total.value = 0
    notifyError(err instanceof Error ? err.message : '加载档案失败')
  } finally {
    loading.value = false
  }
}

function onSearch(): void {
  page.value = 1
  void load()
}

function resetFilters(): void {
  scopeKind.value = isDeptScoped.value ? 'department' : 'college'
  year.value = null
  status.value = ''
  checkLevel.value = ''
  keyword.value = ''
  resetSort()
  onSearch()
}

function openDetail(row: ArchiveRow): void {
  viewerArchiveId.value = row.id
  viewerArchiveName.value = `${row.name}（${row.archive_no}）`
  viewerVisible.value = true
}

async function onScoreSaved(payload: { level: string; comment: string | null }): Promise<void> {
  const archiveId = viewerArchiveId.value
  if (!archiveId) return
  scoreSubmitting.value = true
  try {
    const saved = await saveCheckScore(archiveId, {
      level: payload.level as CheckLevel,
      comment: payload.comment,
    })
    scoreMap.value.set(saved.archive_id, saved)
    // Map 是同一个对象，Vue 对 Map 的 set 能追踪；这里再赋一次新引用是为了
    // 让模板里 `scoreMap.get(...)` 在个别旧版响应式实现下也必定重算。
    scoreMap.value = new Map(scoreMap.value)
    ElMessage.success(`已评级：${saved.level} ${saved.level_label}`)
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '保存评级失败')
  } finally {
    scoreSubmitting.value = false
  }
}

async function onRevokeScore(): Promise<void> {
  const archiveId = viewerArchiveId.value
  if (!archiveId) return
  scoreSubmitting.value = true
  try {
    await deleteCheckScore(archiveId)
    scoreMap.value.delete(archiveId)
    scoreMap.value = new Map(scoreMap.value)
    ElMessage.success('已撤销评级，回到「未评」')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '撤销失败')
  } finally {
    scoreSubmitting.value = false
  }
}

function goStatistics(): void {
  void router.push({ path: '/archive-check/stats', query: year.value ? { year: year.value } : {} })
}

watch(pageSize, () => {
  page.value = 1
  void load()
})

watch(page, () => {
  void load()
})

watch([sortBy, sortOrder], () => {
  page.value = 1
  void load()
})

watch(year, () => {
  void loadScores()
})

onMounted(async () => {
  try {
    years.value = await listAcademicYears()
    const current = years.value.find((item) => item.status === 1)
    year.value = current?.start_year ?? years.value[0]?.start_year ?? null
  } catch {
    years.value = []
  }
  await Promise.all([load(), loadScores()])
})
</script>

<template>
  <div class="tams-page">
    <el-card shadow="never" class="tams-card">
      <template #header>
        <div class="check-head">
          <span>档案检查</span>
          <span class="check-hint">
            {{
              isDeptScoped
                ? '查看本教研室档案并打分（A 完整规范 / B 较完整 / C 不完整 / D 无）'
                : '查看院系档案与教研室档案并打分（A 完整规范 / B 较完整 / C 不完整 / D 无）'
            }}
          </span>
          <el-button
            v-if="canStat"
            class="check-stat-btn"
            size="small"
            @click="goStatistics"
          >
            评级统计
          </el-button>
        </div>
      </template>

      <div class="check-filters">
        <!-- Phase 332：教研室主任只做本室检查，范围固定「教研室档案」，不给切换 -->
        <el-tag v-if="isDeptScoped" size="small" type="info" effect="plain">教研室档案（本室）</el-tag>
        <el-radio-group v-else v-model="scopeKind" size="small" @change="onSearch">
          <el-radio-button value="">全部档案</el-radio-button>
          <el-radio-button value="college">院系档案</el-radio-button>
          <el-radio-button value="department">教研室档案</el-radio-button>
        </el-radio-group>
        <el-select v-model="year" clearable placeholder="全部学年" style="width: 160px" @change="onSearch">
          <el-option
            v-for="item in years"
            :key="`y-${item.id}`"
            :value="item.start_year"
            :label="`${item.start_year}-${item.end_year} 学年`"
          />
        </el-select>
        <el-select v-model="status" clearable placeholder="全部状态" style="width: 140px" @change="onSearch">
          <el-option value="draft" label="草稿" />
          <el-option value="submitted" label="待审核" />
          <el-option value="reviewing" label="审核中" />
          <el-option value="archived" label="已归档" />
        </el-select>
        <!-- Phase 346：评级筛选（服务端）—— 检查员最常用的是「只看未评」 -->
        <el-select
          v-model="checkLevel"
          clearable
          placeholder="全部评级"
          style="width: 150px"
          @change="onSearch"
        >
          <el-option value="unrated" label="未评" />
          <el-option
            v-for="item in CHECK_LEVELS"
            :key="`lvl-${item.level}`"
            :value="item.level"
            :label="`${item.level} ${item.label}`"
          />
        </el-select>
        <el-input
          v-model="keyword"
          clearable
          placeholder="档案名称或编号"
          style="width: 240px"
          @keyup.enter="onSearch"
        />
        <el-button type="primary" @click="onSearch">查询</el-button>
        <el-button @click="resetFilters">重置</el-button>
        <span class="check-count">共 {{ total }} 份</span>
      </div>

      <el-table
        v-loading="loading"
        :data="rows"
        size="small"
        border
        :default-sort="{ prop: 'name', order: 'ascending' }"
        @sort-change="onSortChange"
      >
        <!-- Phase 331（用户口径）：列宽按内容调开 + `show-overflow-tooltip`，任何一格都不折行 -->
        <!-- Phase 348：列头排序走服务端白名单（`prop` 与 SORTABLE_COLUMNS 一致） -->
        <el-table-column prop="name" label="档案名称" min-width="280" show-overflow-tooltip sortable="custom">
          <template #default="{ row }">{{ row.name }}</template>
        </el-table-column>
        <el-table-column label="栏目" width="240" show-overflow-tooltip>
          <template #default="{ row }">{{ row.category_code ?? '—' }} {{ row.category_name ?? '' }}</template>
        </el-table-column>
        <el-table-column prop="department_name" label="归属" width="200" show-overflow-tooltip sortable="custom">
          <template #default="{ row }">
            {{ row.department_name ?? '—' }}
            <el-tag v-if="row.department_id === row.college_id" size="small" type="info" style="margin-left: 6px">
              院系
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="responsible_name" label="负责人" width="120" show-overflow-tooltip sortable="custom">
          <template #default="{ row }">{{ row.responsible_name ?? '—' }}</template>
        </el-table-column>
        <el-table-column prop="status" label="状态" width="100" sortable="custom">
          <template #default="{ row }">
            <!-- Phase 339（用户口径「状态用不同颜色显示」）：此前所有状态都是 el-tag 默认的
                 primary 蓝，草稿和已归档长得一模一样。现在按状态取色（见 statusTagType） -->
            <el-tag
              size="small"
              :type="statusTagType(row.status)"
              :effect="archiveStatusTagEffect(row.status)"
              :class="{ 'check-status-void': isVoidStatus(row.status) }"
            >
              {{ ARCHIVE_STATUS_LABELS[row.status] ?? row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <!-- Phase 346：检查评级（没打分/没统计权限的主体看不到这一列） -->
        <el-table-column
          v-if="canCheck || canStat"
          prop="check_level"
          label="评级"
          width="150"
          show-overflow-tooltip
          sortable="custom"
        >
          <template #default="{ row }">
            <template v-if="checkLevelMeta(scoreMap.get(row.id)?.level)">
              <el-tag
                size="small"
                :type="checkLevelMeta(scoreMap.get(row.id)?.level)!.tag"
                effect="light"
              >
                {{ scoreMap.get(row.id)!.level }} {{ scoreMap.get(row.id)!.level_label }}
              </el-tag>
            </template>
            <span v-else class="check-unrated">未评</span>
          </template>
        </el-table-column>
        <!-- Phase 347：打分并入「查看内容」弹窗，这里不再有独立「打分」按钮 -->
        <el-table-column label="操作" width="110" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openDetail(row)">查看内容</el-button>
          </template>
        </el-table-column>
      </el-table>

      <TablePager v-model:page="page" :total="total" />
    </el-card>

    <!-- Phase 347：评价栏就在这个弹窗底部，看完直接定级（没有第二入口） -->
    <ArchiveContentViewer
      v-model:visible="viewerVisible"
      :archive-id="viewerArchiveId"
      :archive-name="viewerArchiveName"
      :can-score="canCheck"
      :score="viewerScore"
      :score-saving="scoreSubmitting"
      @score="onScoreSaved"
      @revoke="onRevokeScore"
    />

  </div>
</template>

<style scoped>
.check-head {
  display: flex;
  align-items: baseline;
  gap: 12px;
}

.check-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.check-stat-btn {
  margin-left: auto;
}

.check-filters {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.check-count {
  margin-left: auto;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

/* Phase 339：已作废 = 灰底白框 + 删除线（与「草稿」的浅灰实心区分开） */
.check-status-void {
  text-decoration: line-through;
  opacity: 0.72;
}


.check-unrated {
  font-size: 12px;
  color: var(--el-text-color-placeholder);
}
</style>
