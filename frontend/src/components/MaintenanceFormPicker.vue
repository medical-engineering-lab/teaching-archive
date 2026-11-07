<script setup lang="ts">
/**
 * 维护档案「三栏选表器」（Phase 175）。
 *
 * ```text
 * ┌──────────────┬──────────────────────┬──────────────────┐
 * │ 主题         │ 当前主题的表格        │ 已选清单          │
 * │ S1 基本建设  │ S1-1 发展史           │ S1-2             │
 * │ S2 师资队伍  │ S1-2 学院历届负责人   │ S3-1             │
 * └──────────────┴──────────────────────┴──────────────────┘
 * ```
 *
 * 为什么抽成组件：管理端「维护档案配置」与自维护「我维护的档案」要的是**同一套选择器**
 * （主题导航 / 四态徽标 / 全局搜索 / 全选只选可选行 / 跨主题保留已选）。各写一份的话，
 * 「维护中能不能选」「切主题要不要清空」这类口径迟早一处改一处不改。
 *
 * **边界（有意为之）**：本组件只管「选哪些表」，不碰学年 / 学期 / 截止 / 说明 / 提交 ——
 * 那些是父组件的业务参数，而且两个父组件的配置对象不同：
 * - 管理端：配置对象 = 上方选中的**教师**（配下级），并要求逐表提交；
 * - 自维护：配置对象 = **当前登录人**（只配自己），一次 `form_ids` 提交。
 *
 * 状态快照由后端 `GET /maintenance/assignments/config-options` 一次下发（约 80+ 张表），
 * 前端**不做**判重推导 —— 只渲染 `status` / `can_select` / `blocked_reason`。
 */
import { computed, ref, watch } from 'vue'
import {
  fetchMaintenanceConfigOptions,
  type MaintenanceConfigOption,
  type MaintenanceConfigOptions,
  type MaintenanceConfigStatus,
} from '@/api/maintenance'

const props = withDefaults(
  defineProps<{
    /** 已选表的 `form_id`（v-model）。 */
    modelValue: number[]
    /** 配置对象：管理端 = 选中的教师；自维护 = 当前登录人。为空则不拉快照。 */
    teacherId: number | null
    year: number
    term: number
    /** 学院端按教研室筛选；教研室端 / 自维护恒为 null。 */
    targetDepartmentId?: number | null
    /** 中栏表格高度（默认 430，与配置器原样一致）。 */
    tableHeight?: number
  }>(),
  { targetDepartmentId: null, tableHeight: 430 },
)

const emit = defineEmits<{
  'update:modelValue': [value: number[]]
  /** 选中解析结果（含编号 / 表名 / 主题），供父级拼接预览与提交标签。 */
  change: [payload: { ids: number[]; forms: MaintenanceConfigOption[] }]
}>()

const UNCLASSIFIED = '__unclassified__'

const configLoading = ref(false)
const configError = ref('')
const configOptions = ref<MaintenanceConfigOptions | null>(null)
/** 当前主题（左栏高亮；搜索时中栏改为跨主题结果，左栏仅作定位）。 */
const currentTheme = ref<string>('')
const keyword = ref('')

/** 配置器里的一张表属于哪个主题（后端未归类时 `theme_code` 为 null）。 */
function themeKeyOf(option: MaintenanceConfigOption): string {
  return option.theme_code || UNCLASSIFIED
}

const allForms = computed<MaintenanceConfigOption[]>(() => configOptions.value?.forms ?? [])
const themes = computed(() => configOptions.value?.themes ?? [])

const selectedIdSet = computed(() => new Set(props.modelValue))
const selectedForms = computed(() =>
  allForms.value.filter((form) => selectedIdSet.value.has(form.form_id)),
)

const searchKeyword = computed(() => keyword.value.trim().toLowerCase())
const searchResults = computed(() => {
  const kw = searchKeyword.value
  if (!kw) return []
  return allForms.value.filter((form) =>
    [form.display_no, form.form_name, form.theme_code ?? '', form.theme_name ?? '']
      .join(' ')
      .toLowerCase()
      .includes(kw),
  )
})

/** 中栏数据源：有搜索词 = 跨主题结果；否则 = 当前主题。 */
const visibleForms = computed<MaintenanceConfigOption[]>(() => {
  if (searchKeyword.value) return searchResults.value
  return allForms.value.filter((form) => themeKeyOf(form) === currentTheme.value)
})

const selectableVisibleForms = computed(() => visibleForms.value.filter((form) => form.can_select))
const allVisibleSelected = computed(
  () =>
    selectableVisibleForms.value.length > 0 &&
    selectableVisibleForms.value.every((form) => selectedIdSet.value.has(form.form_id)),
)
const someVisibleSelected = computed(() =>
  selectableVisibleForms.value.some((form) => selectedIdSet.value.has(form.form_id)),
)

function themeLabel(code: string): string {
  const theme = themes.value.find((item) => item.theme_code === code)
  const name = theme?.theme_name ?? ''
  if (code === UNCLASSIFIED) return name ? `未归类 ${name}` : '未归类'
  return name ? `${code} ${name}` : code
}

function themeSelectedCount(code: string): number {
  return selectedForms.value.filter((form) => themeKeyOf(form) === code).length
}

/**
 * 状态徽标（Phase 172 收口，Phase 175 随组件一起搬过来）。
 *
 * 后端六态**继续保留**（它承载判重逻辑），但用户看到的是**操作状态**：
 * 「上一轮已归档 / 已作废」与「从未配置」对用户是同一件事 —— 现在可以配。
 * 于是三态合并成「可配置」，界面只剩四种：可配置 / 维护中 / 待归档 / 不可配置。
 */
const CONFIG_STATUS_LABELS: Record<MaintenanceConfigStatus, string> = {
  UNCONFIGURED: '可配置',
  IN_PROGRESS: '维护中',
  FINALIZED_NOT_ARCHIVED: '待归档',
  ARCHIVED: '可配置',
  VOID: '可配置',
  BLOCKED_DATA: '不可配置',
}

type ConfigStatusTag = 'primary' | 'success' | 'info' | 'warning' | 'danger'

const CONFIG_STATUS_TAGS: Record<MaintenanceConfigStatus, ConfigStatusTag> = {
  UNCONFIGURED: 'success',
  IN_PROGRESS: 'warning',
  FINALIZED_NOT_ARCHIVED: 'primary',
  ARCHIVED: 'success',
  VOID: 'success',
  BLOCKED_DATA: 'danger',
}

function configStatusLabel(status: MaintenanceConfigStatus): string {
  return CONFIG_STATUS_LABELS[status] ?? status
}

function configStatusTag(status: MaintenanceConfigStatus): ConfigStatusTag {
  return CONFIG_STATUS_TAGS[status] ?? 'info'
}

/**
 * 说明列：后端给了 `blocked_reason` 就原样透出（那是最具体的可执行信息）；否则：
 * - 可配置（含上一轮已结束）→ `—`，不再解释「上一轮怎么结束的」；
 * - 待归档 → 一句话说明「归档后才能开新周期」。
 */
function rowHint(option: MaintenanceConfigOption): string {
  if (option.blocked_reason) return option.blocked_reason
  if (option.status === 'FINALIZED_NOT_ARCHIVED') return '已提交，归档后可配置新周期'
  return '—'
}

function formRowClass({ row }: { row: MaintenanceConfigOption }): string {
  return row.can_select ? '' : 'cfg-row--disabled'
}

/**
 * 唯一的「写回」出口：`update:modelValue` 给 v-model，`change` 给父级做预览 / 提交。
 *
 * 两个事件必须在同一次调用里发 —— 父级拿到的 ids 与 forms 永远是同一份快照，
 * 不会出现「张数是 3、清单里只有 2 条」这种先提交后渲染的错位。
 */
function commit(ids: number[]): void {
  const unique = [...new Set(ids)]
  const pool = new Map(allForms.value.map((form) => [form.form_id, form]))
  const forms = unique
    .map((id) => pool.get(id))
    .filter((form): form is MaintenanceConfigOption => form !== undefined)
  emit('update:modelValue', unique)
  emit('change', { ids: unique, forms })
}

function selectTheme(code: string): void {
  currentTheme.value = code
  // 点主题 = 退出搜索（搜索是跨主题的，但用户点左栏显然想看该主题）
  keyword.value = ''
}

/** 勾 / 取消单张表（只有 `can_select` 的行会走到这里）。 */
function toggleForm(option: MaintenanceConfigOption, checked: boolean): void {
  if (!option.can_select) return
  const next = new Set(props.modelValue)
  if (checked) next.add(option.form_id)
  else next.delete(option.form_id)
  commit([...next])
}

/** 全选 / 取消全选当前中栏：**只动可选行**，置灰行永不进已选。 */
function toggleVisible(checked: boolean): void {
  const next = new Set(props.modelValue)
  for (const form of selectableVisibleForms.value) {
    if (checked) next.add(form.form_id)
    else next.delete(form.form_id)
  }
  commit([...next])
}

function removeSelected(formId: number): void {
  commit(props.modelValue.filter((id) => id !== formId))
}

function clearSelected(): void {
  commit([])
}

/** 请求序号：切学年 / 学期时可能有多个请求在途，只认最后一次。 */
let requestSeq = 0

/** 拉取状态快照（后端按 `maintenance_dedupe` 一次性算好六态）。 */
async function load(): Promise<void> {
  const teacherId = props.teacherId
  const seq = ++requestSeq
  if (!teacherId) {
    configOptions.value = null
    currentTheme.value = ''
    return
  }
  configLoading.value = true
  configError.value = ''
  try {
    const data = await fetchMaintenanceConfigOptions({
      teacher_id: teacherId,
      year: props.year,
      term: props.term,
      target_department_id: props.targetDepartmentId ?? null,
    })
    if (seq !== requestSeq) return
    configOptions.value = data
    // 首次进入：定位到第一个「还有可选表」的主题；全被占用则退到第一个主题
    const firstOpen = data.themes.find((theme) => theme.total > theme.blocked)
    currentTheme.value = (firstOpen ?? data.themes[0])?.theme_code ?? ''
    // 防御：快照变化后已选里若出现不可选 / 已不存在的表，移出（换学期 / 换教师时会发生）
    const allowed = new Set(
      data.forms.filter((form) => form.can_select).map((form) => form.form_id),
    )
    const kept = props.modelValue.filter((id) => allowed.has(id))
    if (kept.length !== props.modelValue.length) commit(kept)
  } catch (err) {
    if (seq !== requestSeq) return
    configOptions.value = null
    currentTheme.value = ''
    configError.value = err instanceof Error ? err.message : '加载配置状态失败'
  } finally {
    if (seq === requestSeq) configLoading.value = false
  }
}

/**
 * 配置对象 / 学年 / 学期 / 教研室任一变化都要重拉快照：
 * 判重是「教师 × 表 × 学年 × 学期」四元组，换了哪一个，状态都可能翻面。
 */
watch(
  () => [props.teacherId, props.year, props.term, props.targetDepartmentId] as const,
  () => void load(),
  { immediate: true },
)

/** 父级重开弹窗 / 提交失败后手动重试。 */
defineExpose({ reload: load, clearSelected })
</script>

<template>
  <div class="form-picker">
    <div class="cfg-toolbar">
      <el-input
        v-model="keyword"
        class="cfg-search"
        clearable
        placeholder="搜索表名 / 编号（跨主题）"
      />
      <span class="muted">勾选后到右侧核对</span>
    </div>

    <div v-loading="configLoading" class="cfg-body">
      <div v-if="configError" class="cfg-error">
        <span>{{ configError }}</span>
        <el-button link type="primary" @click="load">重试</el-button>
      </div>

      <div v-else class="cfg-columns">
        <!-- 左：主题导航 -->
        <aside class="cfg-themes">
          <div class="cfg-col-title">主题</div>
          <button
            v-for="theme in themes"
            :key="theme.theme_code"
            type="button"
            class="cfg-theme"
            :class="{ 'cfg-theme--current': !searchKeyword && currentTheme === theme.theme_code }"
            @click="selectTheme(theme.theme_code)"
          >
            <span class="cfg-theme__code">
              {{ theme.theme_code === UNCLASSIFIED ? '—' : theme.theme_code }}
            </span>
            <span class="cfg-theme__name" :title="theme.theme_name">{{ theme.theme_name }}</span>
            <span class="cfg-theme__count">
              可选 {{ theme.total - theme.blocked }}/{{ theme.total }}
            </span>
            <span v-if="themeSelectedCount(theme.theme_code)" class="cfg-theme__sel">
              已选 {{ themeSelectedCount(theme.theme_code) }}
            </span>
          </button>
          <p v-if="!themes.length" class="muted cfg-empty">暂无可用主题</p>
        </aside>

        <!-- 中：当前主题 / 搜索结果 -->
        <section class="cfg-forms">
          <div class="cfg-col-title">
            <span>{{ searchKeyword ? `搜索结果（${visibleForms.length}）` : themeLabel(currentTheme) }}</span>
          </div>
          <el-table
            :data="visibleForms"
            size="small"
            :height="tableHeight"
            row-key="form_id"
            :row-class-name="formRowClass"
          >
            <el-table-column width="46">
              <template #header>
                <el-checkbox
                  :model-value="allVisibleSelected"
                  :indeterminate="someVisibleSelected && !allVisibleSelected"
                  :disabled="!selectableVisibleForms.length"
                  @change="toggleVisible(!!$event)"
                />
              </template>
              <template #default="{ row }">
                <el-checkbox
                  :model-value="selectedIdSet.has(row.form_id)"
                  :disabled="!row.can_select"
                  @change="toggleForm(row, !!$event)"
                />
              </template>
            </el-table-column>
            <el-table-column prop="display_no" label="编号" width="82" />
            <el-table-column prop="form_name" label="表格" min-width="150" show-overflow-tooltip />
            <el-table-column v-if="searchKeyword" label="主题" width="110">
              <template #default="{ row }">{{ row.theme_name || '未归类' }}</template>
            </el-table-column>
            <el-table-column label="状态" width="92">
              <template #default="{ row }">
                <el-tag size="small" effect="plain" :type="configStatusTag(row.status)">
                  {{ configStatusLabel(row.status) }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="说明" min-width="180">
              <template #default="{ row }">
                <span :class="{ muted: !row.blocked_reason }">{{ rowHint(row) }}</span>
              </template>
            </el-table-column>
            <template #empty>该主题下没有表格</template>
          </el-table>
        </section>

        <!-- 右：已选清单（跨主题保留） -->
        <aside class="cfg-selected">
          <div class="cfg-col-title">
            <span>已选 {{ selectedForms.length }} 张</span>
            <el-button v-if="selectedForms.length" link type="danger" size="small" @click="clearSelected">
              清空
            </el-button>
          </div>
          <div class="cfg-selected__list">
            <div v-for="form in selectedForms" :key="form.form_id" class="cfg-chip">
              <div class="cfg-chip__text">
                <span class="cfg-chip__no">{{ form.display_no }}</span>
                <span class="cfg-chip__name" :title="form.form_name">{{ form.form_name }}</span>
                <span class="cfg-chip__theme">{{ form.theme_name || '未归类' }}</span>
              </div>
              <el-button link type="danger" size="small" @click="removeSelected(form.form_id)">
                移除
              </el-button>
            </div>
            <p v-if="!selectedForms.length" class="muted cfg-empty">还没有勾选表格</p>
          </div>
        </aside>
      </div>
    </div>
  </div>
</template>

<style scoped>
.cfg-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-bottom: 10px;
}

.cfg-search {
  width: 260px;
}

.cfg-body {
  min-height: 320px;
}

.cfg-error {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px;
  border-radius: 6px;
  background: var(--el-color-danger-light-9);
  color: var(--el-color-danger);
  font-size: 13px;
}

.cfg-columns {
  display: grid;
  grid-template-columns: 196px minmax(0, 1fr) 262px;
  gap: 12px;
  align-items: stretch;
}

.cfg-col-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}

.cfg-col-title .muted {
  font-weight: 400;
}

/* 左栏：主题导航 */
.cfg-themes {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 462px;
  overflow-y: auto;
  padding-right: 2px;
}

.cfg-theme {
  display: grid;
  grid-template-columns: 34px minmax(0, 1fr) auto;
  align-items: center;
  gap: 6px;
  padding: 7px 8px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: var(--el-text-color-regular);
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}

.cfg-theme:hover {
  background: var(--el-fill-color-light);
}

.cfg-theme--current {
  border-color: var(--el-color-primary-light-5);
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
  font-weight: 600;
}

.cfg-theme__code {
  font-variant-numeric: tabular-nums;
  color: var(--el-text-color-secondary);
}

.cfg-theme--current .cfg-theme__code {
  color: var(--el-color-primary);
}

.cfg-theme__name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.cfg-theme__count {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.cfg-theme__sel {
  grid-column: 2 / 4;
  font-size: 11px;
  font-weight: 400;
  color: var(--el-color-success);
}

/* 中栏：表列表 */
.cfg-forms {
  min-width: 0;
}

.cfg-forms :deep(.el-table .cfg-row--disabled td) {
  opacity: 0.62;
}

/* 右栏：已选清单 */
.cfg-selected {
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding-left: 12px;
  border-left: 1px solid var(--el-border-color-lighter);
}

.cfg-selected__list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 440px;
  overflow-y: auto;
}

.cfg-chip {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 6px;
  padding: 7px 8px;
  border-radius: 6px;
  background: var(--el-fill-color-light);
}

.cfg-chip__text {
  display: flex;
  flex-direction: column;
  min-width: 0;
  line-height: 1.35;
}

.cfg-chip__no {
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  color: var(--el-color-primary);
}

.cfg-chip__name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  color: var(--el-text-color-primary);
}

.cfg-chip__theme {
  font-size: 11px;
  color: var(--el-text-color-secondary);
}

.cfg-empty {
  margin: 16px 0;
  text-align: center;
  font-size: 12px;
}

.muted {
  color: var(--el-text-color-secondary);
}
</style>
