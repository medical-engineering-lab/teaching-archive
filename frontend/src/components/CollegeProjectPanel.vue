<script setup lang="ts">
/**
 * 学院「项目档案」工作台（Phase 55；**Phase 79 界面整改**）。
 *
 * ```text
 * 项目进度   本院项目一览：负责人 / 成员·已备齐·已归档 / 状态 / 截止 / 撤销
 * 项目下发   学院 → 教研室（**弹窗**）：项目名 / 学年学期 / 下发教研室（可多选、可空）
 *            / 截止日期（可空，按学年周期） / 说明 / 是否由教研室主任任负责人
 * ```
 *
 * Phase 79 界面整改（`docs/phase79-dialog-modal-and-college-project-ui.md` §3）：
 * - **去掉「项目下发 / 项目进度」子页签** —— 页面常规直接渲染**项目进度**列表；
 * - 「项目下发」表单整块搬进 `AppFormDialog`，由进度卡片右上角 **「+ 项目下发」** 按钮打开；
 * - 发布成功 → **关闭弹窗 + 刷新进度**（不再自动跳转页签）；
 * - 弹窗点遮罩 / 按 ESC 不关（靠 `AppFormDialog` 固定属性），避免填一半丢数据。
 *
 * 边界：学院**只下发与看进度** —— 指定负责人、选表格、逐表逐人、加协作人
 * 全部由教研室在「项目中心 → 项目配置」完成（`ProjectConfigPanel`）。
 * 后端 `POST /maintenance/projects` 的下发通道（`department_ids` / `use_director`）既有且保留。
 *
 * Phase 180（`docs/phase180-project-lists-to-cards.md`）：项目进度**表格 → 卡片**，
 * 复用档案列表的统一卡片行 `ArchiveCompactRow`（只换展示形态，判据与按钮一字未改）。
 * 本页卡片**不可点击** —— 改前表格也没有行点击，不要顺手加「点卡片看详情」。
 */
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  cancelProject,
  createProject,
  deleteProjectRecord,
  listProjects,
  type ProjectRow,
} from '@/api/maintenance'
import { listForms, type FormDef } from '@/api/forms'
import { listRooms, type OrgNode } from '@/api/organization'
import { themeNoOf } from '@/utils/naturalSort'
import { termLabel } from '@/utils/maintenanceStatus'
import { isProjectEditable, projectStatusMeta } from '@/utils/projectStatus'
import { useAuthStore } from '@/stores/auth'
import { notifyError } from '@/utils/notify'
import { promptArchiveRevokeReason } from '@/utils/archiveRevoke'
import AppFormDialog from '@/components/AppFormDialog.vue'
import ArchiveCompactRow from '@/components/ArchiveCompactRow.vue'
import { maxArchiveIdOf } from '@/utils/newBadge'

const authStore = useAuthStore()
const props = withDefaults(defineProps<{ reviewArchiveIds?: number[] }>(), {
  reviewArchiveIds: () => [],
})
const emit = defineEmits<{
  (e: 'go-review'): void
  /**
   * Phase 158：本页可见性上报 —— 父级（`TaskCenterView`）据此决定「项目档案」主 tab
   * 的小圆点亮不亮（**进本页 = 已看到 = 灭灯**）。
   *
   * `maxArchiveId`：本院项目进度里最大的档案 id（判「新项目」）；
   * `pendingConfigIds`：仍待配置的档案 id 集合（判「新进入待配置」）。
   */
  (e: 'dot-state', payload: { maxArchiveId: number; pendingConfigIds: number[] }): void
}>()
const reviewArchiveIdSet = computed(() => new Set(props.reviewArchiveIds.map(Number)))
const canDispatch = computed(() => authStore.hasPermission('maintenance:project:dispatch'))

/** Phase 79：项目下发表单从独立页签改到弹窗，用该开关控制显隐。 */
const dispatchVisible = ref(false)
const rooms = ref<OrgNode[]>([])
const submitting = ref(false)

/** 完成形式：在线填表（**必选一张表**）/ 仅附件（不选表）。 */
const mode = ref<'form' | 'attach'>('form')
const forms = ref<FormDef[]>([])
const theme = ref('')
/**
 * Phase 80（用户口径）：**一个项目档案只能配置一张表格** —— 表格由多选改**单选**。
 * 载荷仍发**长度 1 的数组**（`form_ids` 的前后端契约不变）。
 */
const selectedFormId = ref<number | null>(null)
/** Phase 80：在线填表未选表 → 发布按钮置灰（前端拦截；后端另有 400 兜底）。 */
const dispatchBlocked = computed(() => mode.value === 'form' && selectedFormId.value === null)
const UNCLASSIFIED = '__unclassified__'

/** 主题下拉（S1/S2 …，未归类最后）。 */
const topicOptions = computed(() => {
  const seen = new Map<string, string>()
  for (const item of forms.value) {
    const code = item.theme_code || UNCLASSIFIED
    if (seen.has(code)) continue
    const topic = (item.topics ?? [])[0]
    seen.set(
      code,
      item.theme_code ? (topic?.name ? `${item.theme_code} ${topic.name}` : item.theme_code) : '未归类',
    )
  }
  return [...seen.entries()]
    .map(([code, label]) => ({ code, label }))
    .sort((a, b) => {
      if (a.code === UNCLASSIFIED) return 1
      if (b.code === UNCLASSIFIED) return -1
      return themeNoOf(a.code) - themeNoOf(b.code)
    })
})

const themeForms = computed(() =>
  forms.value.filter((item) => (item.theme_code || UNCLASSIFIED) === theme.value),
)

function onThemeChange(): void {
  const valid = new Set(themeForms.value.map((f) => f.id))
  // Phase 80：单值 —— 换主题后原来那张表可能不在新主题下，失效即清空。
  if (selectedFormId.value !== null && !valid.has(selectedFormId.value)) {
    selectedFormId.value = null
  }
}

/** Phase 80：切到「仅附件」时清掉已选表格（仅附件不允许选表）。 */
function onModeChange(): void {
  if (mode.value === 'attach') selectedFormId.value = null
}

/** 下发表单：只做「项目 + 下发对象」，表格与人留给教研室配置。 */
const form = ref({
  title: '',
  year: new Date().getFullYear(),
  term: 0,
  department_ids: [] as number[],
  use_director: false,
  deadline: null as string | null,
  description: '',
})

/** 项目进度列表。 */
const projects = ref<ProjectRow[]>([])
const loading = ref(false)
const keyword = ref('')

async function loadForms(): Promise<void> {
  try {
    forms.value = (await listForms()).filter((f) => f.status === 1)
  } catch {
    forms.value = []
  }
}

async function loadRooms(): Promise<void> {
  const collegeId = authStore.profile.collegeId
  if (!collegeId) {
    rooms.value = []
    return
  }
  try {
    rooms.value = await listRooms(collegeId)
  } catch {
    rooms.value = []
  }
}

async function loadProgress(): Promise<void> {
  loading.value = true
  try {
    const result = await listProjects({
      keyword: keyword.value.trim() || undefined,
      page: 1,
      page_size: 100,
    })
    projects.value = result.items
  } catch (err) {
    projects.value = []
    notifyError(err instanceof Error ? err.message : '加载项目进度失败')
  } finally {
    loading.value = false
    // Phase 158：每次刷新都上报（父级据此维护「新增」记录；首次上报即基线）
    emitDotState()
  }
}

/**
 * Phase 158：把本院项目进度的摘要交给父级。
 *
 * 本组件没有子页签、整页可见即「看得到」，所以**这里直接上报当前状态**，
 * 由父级负责「进本页就灭灯」的记账（见 `TaskCenterView.onDotState`）。
 */
function emitDotState(): void {
  const ids = projects.value.map((row) => row.archive_id)
  emit('dot-state', {
    maxArchiveId: maxArchiveIdOf(ids),
    pendingConfigIds: projects.value
      .filter((row) => row.project_status === 'pending_config')
      .map((row) => row.archive_id),
  })
}

function statusMeta(row: ProjectRow) {
  return projectStatusMeta(row)
}

function progressText(row: ProjectRow): string {
  return `成员 ${row.member_count} · 已备齐 ${row.ready_count} · 已归档 ${row.done_count}`
}

/**
 * Phase 180：卡片上的一行元信息（**只做拼串**，口径与改前的表格列一一对应）。
 *
 * 用 `ArchiveCompactRow` 而不是新建卡片组件 —— 档案中心 / 维护档案 / 教师端四个页面
 * 已经用它，项目列表跟它们长一个样；点击、hover、操作区防外溢都由它统一兜住。
 * 项目进度**不可点击**（改前表格也没有行点击），所以模板里要显式 `:clickable="false"`
 * —— 该 prop 默认 true，漏传会凭空多出「点卡片」交互。
 */
function cardMeta(row: ProjectRow): string[] {
  return [
    termLabel(row.year, row.term ?? 0),
    `截止：${row.deadline ?? '—'}`,
    `负责人：${row.owner_name ?? '待配置'}`,
    progressText(row),
  ]
}

/** Phase 79：打开下发表单弹窗。 */
function openDispatch(): void {
  dispatchVisible.value = true
}

async function onDeleteRecord(row: ProjectRow): Promise<void> {
  if (row.can_delete_record !== true) return
  const confirmed = await ElMessageBox.confirm(
    `删除项目档案“${row.title}”后，档案、材料、文件与配置将永久删除，无法恢复。确认删除记录？`,
    '删除记录',
    {
      type: 'warning',
      confirmButtonText: '确认删除',
      cancelButtonText: '取消',
    },
  ).catch(() => null)
  if (!confirmed) return
  try {
    await deleteProjectRecord(row.archive_id)
    ElMessage.success('项目记录已删除')
    reload()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '删除记录失败')
  }
}

async function submitDispatch(): Promise<void> {
  if (!form.value.title.trim()) {
    ElMessage.warning('请填写项目名称')
    return
  }
  const isForm = mode.value === 'form'
  // 2026-10-05（需求）：主题**两种模式都必选**（仅附件也要定主题，档案才有栏目）。
  if (!theme.value) {
    ElMessage.warning('请先选择主题')
    return
  }
  if (isForm && form.value.department_ids.length === 0) {
    ElMessage.warning('在线填表模式需要选择下发教研室')
    return
  }
  // Phase 80：在线填表**必选一张表**（后端对 `FORM_ONLY` + 空 `form_ids` 另有 400 兜底）。
  if (isForm && selectedFormId.value === null) {
    ElMessage.warning('请选择一张表格')
    return
  }
  // 2026-10-05（需求）：不强求负责人 —— 只勾表、不开主任也能下发，
  // 负责人与协作人由教研室在「项目配置」里指定。
  if (form.value.use_director && form.value.department_ids.length === 0) {
    ElMessage.warning('勾选「教研室主任为负责人」前，请先选择下发教研室')
    return
  }
  const firstForm = forms.value.find((f) => f.id === selectedFormId.value)
  const themeForm = forms.value.find((f) => f.theme_code === theme.value)
  submitting.value = true
  try {
    await createProject({
      title: form.value.title.trim(),
      year: form.value.year,
      term: form.value.term,
      college_id: authStore.profile.collegeId ?? null,
      department_ids: form.value.department_ids,
      // 负责人/协作人由教研室在「项目配置」配；
      // 勾选「教研室主任为负责人」时由各室主任直接任负责人。
      use_director: form.value.use_director,
      archive_mode: isForm ? 'FORM_ONLY' : 'ATTACHMENT_ONLY',
      // Phase 80：单选 → 仍发**长度 1 的数组**（后端契约不变）。
      form_ids: isForm && selectedFormId.value !== null ? [selectedFormId.value] : [],
      category_id: firstForm?.category_id ?? themeForm?.category_id ?? undefined,
      deadline: form.value.deadline || null,
      description: form.value.description.trim() || null,
    })
    // Phase 79：发布成功 → 关闭弹窗 + 刷新进度（不再自动跳转页签）。
    ElMessage.success('发布成功，已刷新进度')
    form.value.title = ''
    form.value.description = ''
    form.value.deadline = null
    theme.value = ''
    selectedFormId.value = null
    dispatchVisible.value = false
    await loadProgress()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '项目下发失败')
  } finally {
    submitting.value = false
  }
}

async function onCancel(row: ProjectRow): Promise<void> {
  const reason = await promptArchiveRevokeReason(
    '撤销项目档案',
    '撤销后项目「' + row.title + '」会变为只读的“已撤销”，记录与审计保留。请填写撤销原因：',
  )
  if (!reason) return
  try {
    await cancelProject(row.archive_id, reason)
    ElMessage.success('项目档案已撤销')
    await loadProgress()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '撤销失败')
  }
}

/**
 * 实时刷新入口（Phase 59）：项目中心收到实时事件时调它重拉「项目进度」。
 * 只重拉数据、不重建组件，因此不会关掉正在打开的弹窗。
 */
function reload(): void {
  void loadProgress()
}

onMounted(() => {
  void loadRooms()
  void loadForms()
  void loadProgress()
})
/** 供项目中心（Phase 59 实时刷新）调用：只重拉数据、不重建组件。 */
defineExpose({ reload, emitDotState })
</script>

<template>
  <div class="college-project">
    <!-- ------------------------------------------------------------ 项目进度 -->
    <el-card shadow="never" class="tams-card">
      <template #header>
        <div class="list-head">
          <span>项目进度（本院）</span>
          <div class="list-tools">
            <el-button type="primary" :disabled="!canDispatch" @click="openDispatch">
              + 项目下发
            </el-button>
            <el-input
              v-model="keyword"
              class="kw"
              clearable
              placeholder="项目名关键字"
              @keyup.enter="loadProgress"
            />
            <el-button @click="loadProgress">刷新</el-button>
          </div>
        </div>
      </template>
      <!--
        Phase 180：表格 → 紧凑卡片（与档案中心 / 维护档案同一套 `ArchiveCompactRow`）。
        只换展示形态：操作按钮的判据、顺序、点击结果与改前的操作列**逐字一致**。
      -->
      <div v-loading="loading" class="card-list">
        <ArchiveCompactRow
          v-for="row in projects"
          :key="row.archive_id"
          :name="row.title"
          :status-text="statusMeta(row).label"
          :status-tag="statusMeta(row).tag"
          :meta-items="cardMeta(row)"
          :clickable="false"
        >
          <template #actions>
            <el-button
              v-if="row.can_delete_record === true"
              link
              size="small"
              type="danger"
              @click.stop="onDeleteRecord(row)"
            >
              删除记录
            </el-button>
            <el-button
              v-if="isProjectEditable(row)"
              link
              size="small"
              type="danger"
              @click="onCancel(row)"
            >
              撤销
            </el-button>
            
            <el-button
              v-else-if="
                row.project_status === 'submitted' &&
                reviewArchiveIdSet.has(Number(row.archive_id))
              "
              link
              size="small"
              type="primary"
              @click="emit('go-review')"
            >
              去审核
            </el-button>
            <el-tag v-else-if="row.project_status === 'submitted'" size="small" type="warning">
              待审核
            </el-tag>
          </template>
        </ArchiveCompactRow>
        <p v-if="!loading && !projects.length" class="empty-hint">暂无项目</p>
      </div>
    </el-card>

    <!-- ------------------------------------------------------------ 项目下发（弹窗） -->
    <AppFormDialog v-model="dispatchVisible" title="项目下发" width="760px">
      <el-alert
        type="info"
        :closable="false"
        show-icon
        class="mb8"
        title="学院只负责下发：选教研室 → 发布 → 看进度。在线填表需选**一张**表格（负责人自动取各室主任）；逐表逐人、协作人由教研室在「项目中心 → 项目配置」完成。"
      />
      <!-- Phase 69：字段级锁定的**事前提示**（学院填了什么，就锁什么） -->
      <el-alert
        type="warning"
        :closable="false"
        show-icon
        class="mb8"
        title="已填写内容将对教研室锁定（主题、表格、模式、截止日期、负责人）；未填写的内容由教研室补充。"
      />
      <el-form label-width="130px" class="dispatch-form">
        <el-form-item label="项目名" required>
          <el-input
            v-model="form.title"
            maxlength="200"
            placeholder="例如：2026-2027 学年课程建设档案"
          />
        </el-form-item>
        <el-form-item label="学年 / 学期">
          <el-input-number v-model="form.year" :min="2000" :max="2100" />
          <el-select v-model="form.term" class="term-select">
            <el-option label="全学年" :value="0" />
            <el-option label="第一学期" :value="1" />
            <el-option label="第二学期" :value="2" />
          </el-select>
        </el-form-item>
        <el-form-item label="下发教研室">
          <el-select
            v-model="form.department_ids"
            multiple
            filterable
            collapse-tags
            collapse-tags-tooltip
            placeholder="可多选；不选 = 只建项目不下发"
            class="wide"
          >
            <el-option v-for="r in rooms" :key="r.id" :label="r.name" :value="r.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="完成形式">
          <el-radio-group v-model="mode" @change="onModeChange">
            <el-radio value="form">在线填表</el-radio>
            <el-radio value="attach">仅文件</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="主题">
          <el-select
            v-model="theme"
            placeholder="先选主题（S1 / S2 …）"
            class="wide"
            @change="onThemeChange"
          >
            <el-option v-for="t in topicOptions" :key="t.code" :label="t.label" :value="t.code" />
          </el-select>
        </el-form-item>
        <template v-if="mode === 'form'">
          <!-- Phase 80：一个项目只能配一张表 → 勾选（多选）改**单选下拉**（可搜索） -->
          <el-form-item label="表格（必选一张）">
            <el-select
              v-model="selectedFormId"
              filterable
              :disabled="!theme || !themeForms.length"
              placeholder="先选主题，再选该主题下的一张表格"
              class="wide"
            >
              <el-option
                v-for="f in themeForms"
                :key="f.id"
                :label="`${f.display_no ?? f.form_no} ${f.name}`"
                :value="f.id"
              />
            </el-select>
            <div v-if="!theme" class="hint">请先选择主题，再选该主题下的一张表格。</div>
            <div v-else-if="!themeForms.length" class="hint">该主题下没有可用表格。</div>
          </el-form-item>
        </template>
        <el-form-item label="教研室主任为负责人">
          <el-switch v-model="form.use_director" />
          <span class="hint">
            开启 = 由所选教研室的主任（即**教研室管理员**）任项目负责人（不强求）；
            关闭 = 项目先落「待配置」，负责人与协作人由教研室在「项目配置」里指定。
          </span>
        </el-form-item>
        <el-form-item label="截止日期">
          <el-date-picker
            v-model="form.deadline"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="可留空：按学年周期取结束日期"
          />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="form.description" type="textarea" :rows="3" maxlength="2000" />
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="dispatch-footer">
          <span class="hint">发布成功后自动关闭并刷新项目进度。</span>
          <div>
            <el-button @click="dispatchVisible = false">取消</el-button>
            <el-button
              type="primary"
              :loading="submitting"
              :disabled="!canDispatch || dispatchBlocked"
              @click="submitDispatch"
            >
              发布项目
            </el-button>
          </div>
        </div>
      </template>
    </AppFormDialog>
  </div>
</template>

<style scoped>
.dispatch-form {
  max-width: 760px;
}

.wide {
  width: 100%;
}

.term-select {
  width: 120px;
  margin-left: 8px;
}

.list-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.list-tools {
  display: flex;
  gap: 8px;
}

.kw {
  width: 200px;
}

/* Phase 180：卡片列表容器（与「我维护的档案」同一套间距 / 空态文案样式） */
.card-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.empty-hint {
  margin: 24px 0;
  text-align: center;
  font-size: 13px;
  color: var(--el-text-color-placeholder);
}

.dispatch-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.hint {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
</style>
