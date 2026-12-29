<script setup lang="ts">
/**
 * 教研室「项目配置」面板（Phase 34 方案 §5 + Phase 47 逐表逐人）。
 *
 * ```text
 * 项目配置 = 选项目 → 指定负责人 → 选档案模式（在线填表 / 仅附件 / 两者）
 *          → 先选主题再挑表格 → 每张表指定归属人 → 加协作人
 *          → 必填 / 份数 / 截止 → 保存生成维护项
 * ```
 * 幂等：同配置重复保存只覆盖、不新增维护项（后端按「人 + 表」判重）。
 * 边界：本面板**不建项目**（学院下发）、**不下发**（那是学院）。
 */
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import {
  getProjectConfig,
  patchProjectConfig,
  getProjectDetail,
  listProjects,
  listProjectMembers,
  type ArchiveMode,
  type ProjectConfigPatchPayload,
  type ProjectMember,
  type ProjectRow,
} from '@/api/maintenance'
import { listForms, type FormDef } from '@/api/forms'
import { themeNoOf } from '@/utils/naturalSort'
import {
  isFieldEditable,
  fieldHint,
  PROJECT_CONFIG_SOURCE_KEYS,
  type ProjectConfigField,
} from '@/utils/projectCapabilities'
import type { ConfigSource, ProjectCapabilities } from '@/api/maintenance'
import { fetchUsersPage, type UserRow } from '@/api/organization'
import { useAuthStore } from '@/stores/auth'
import UserSelect from '@/components/UserSelect.vue'
import { notifyError } from '@/utils/notify'
import AppFormDialog from '@/components/AppFormDialog.vue'

const props = defineProps<{
  /** 父页「我的项目 → 去配置」直接带过来的项目档案号。 */
  initialArchiveId?: number | null
}>()

/** Phase 50：配置保存成功后通知父页（工作台据此刷新列表并关抽屉）。 */
const emit = defineEmits<{
  configured: []
}>()

const authStore = useAuthStore()

const canConfig = computed(() => authStore.hasPermission('maintenance:project:config'))
// Phase 69：`iAmProjectOwner` / `canChangeOwner` 等拼锁已删除 ——
// 「负责人能不能改派」由后端 `capabilities.can_edit_owner` 逐字段决定
// （学院下发时 `owner_user_id` 来源为 COLLEGE → 位为 false）。
const departmentId = computed<number | null>(() => authStore.profile.departmentId ?? null)

const projects = ref<ProjectRow[]>([])
const selectedArchiveId = ref<number | null>(props.initialArchiveId ?? null)
const members = ref<ProjectMember[]>([])

/**
 * Phase 47：项目负责人（单值）。
 * 学院下发时可能没指定（Phase 44 起学院不再指定）→ 教研室在此**指定/改派**；
 * 已有 OWNER 成员时自动带出，保存时会补写或改派（后端保证全局只有一名 OWNER）。
 */
const ownerId = ref<number | null>(null)

const forms = ref<FormDef[]>([])
const formKeyword = ref('')
const selectedFormIds = ref<number[]>([])
/** Phase 46：选表统一「先选主题，再选表格」；未选主题时表格不可选。 */
const selectedTheme = ref<string>('')
const UNCLASSIFIED = '__unclassified__'

const selectedUserIds = ref<number[]>([])
/** 本室教师候选（「全选本室」按它取全量），负责人/协作人候选另见 members。 */
const roomUserOptions = ref<UserRow[]>([])
const addUserVisible = ref(false)


const submitting = ref(false)
/** 2026-10-05：教研室写给教师的项目说明，保存后随维护项展示。 */
const configRemark = ref('')

/** Phase 47：档案模式三态（在线填表 / 仅附件 / 两者都允许）。 */
const selectedMode = ref<ArchiveMode>('FORM_ONLY')
/** Phase 47：逐表逐人 —— `form_id → 归属人 user_id`。 */
const assigneeOf = ref<Record<number, number | null>>({})

const MODE_OPTIONS: { value: ArchiveMode; label: string }[] = [
  { value: 'FORM_ONLY', label: '只能在线填表' },
  { value: 'ATTACHMENT_ONLY', label: '只能上传附件' },
  { value: 'FORM_AND_ATTACHMENT', label: '填表和附件都允许' },
]

/** 该模式是否允许在线填表（仅附件模式应清空已选表格，否则后端拒绝）。 */
const allowFill = computed(() => selectedMode.value !== 'ATTACHMENT_ONLY')


/** Phase 46：当前主题下的表格；**未选主题时为空**（不再先给全量让用户自己找主题）。 */
const topicOptions = computed(() => {
  const seen = new Map<string, string>()
  for (const item of forms.value) {
    const code = item.theme_code || UNCLASSIFIED
    if (seen.has(code)) continue
    const topic = (item.topics ?? [])[0]
    seen.set(
      code,
      item.theme_code
        ? topic?.name
          ? `${item.theme_code} ${topic.name}`
          : item.theme_code
        : '未归类',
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

function optionLabel(item: FormDef): string {
  return `${item.display_no ?? item.form_no} ${item.name}`
}

/** 学院定的主题：由档案栏目反查该栏目下的表 → 其 `theme_code`。 */
const lockedThemeCode = computed(() => {
  const project = selectedProjects.value
  if (!project) return ''
  if (project.category_id != null) {
    const hit = forms.value.find((f) => f.category_id === project.category_id)
    if (hit) return hit.theme_code || UNCLASSIFIED
  }
  return selectedTheme.value
})

const themeForms = computed(() => {
  const project = selectedProjects.value
  // 表格范围被锁（学院已定表）→ 只列这些表（选择被禁用，保证标签可读）
  if (!canEdit('form_scope')) {
    const ids = new Set(lockedFormIds.value)
    return forms.value.filter((item) => ids.has(item.id))
  }
  // 主题被锁 → 该主题（theme_code）下的全部表可选
  if (!canEdit('category')) {
    const code = lockedThemeCode.value
    if (code) {
      return forms.value.filter((item) => (item.theme_code || UNCLASSIFIED) === code)
    }
    return forms.value.filter((item) => item.category_id === project?.category_id)
  }
  return forms.value.filter(
    (item) => (item.theme_code || UNCLASSIFIED) === selectedTheme.value,
  )
})

const filteredForms = computed(() => {
  const list = themeForms.value
  const kw = formKeyword.value.trim().toLowerCase()
  if (!kw) return list
  return list.filter(
    (f) =>
      String(f.display_no ?? '').toLowerCase().includes(kw) ||
      String(f.form_no ?? '').toLowerCase().includes(kw) ||
      String(f.name ?? '').toLowerCase().includes(kw),
  )
})

/** 换主题 → 丢掉不属于新主题的已勾选表格（同主题内改选不受影响）。 */

function onThemeChange(): void {
  const valid = new Set(themeForms.value.map((f) => f.id))
  selectedFormIds.value = selectedFormIds.value.filter((id) => valid.has(id))
}

const selectedProjects = computed(
  () => projects.value.find((p) => p.archive_id === selectedArchiveId.value) ?? null,
)

const lockedFormIds = computed(() => selectedProjects.value?.form_ids ?? [])

/**
 * Phase 269（2026-12-03 用户报的问题）：选中的项目**已撤销**（`status='void'`）时整块只读。
 *
 * 后端 `configure_project` 已经挡 void（之前漏了，见那边的注释），但界面还让人点保存 →
 * 点完才弹「当前状态（void）不再允许改配置」。这里提前收口：提示 + 禁用保存。
 */
const isSelectedVoid = computed(() => String(selectedProjects.value?.status ?? '') === 'void')
/** 截止日期：自建项目可改，学院下发的锁死。 */
const configDeadline = ref<string>('')

// ---- Phase 69：字段级能力 ----
// 学院和教研室不再共同修改同一个大对象：后端逐字段返回 `capabilities`，
// 前端**只按这些位**决定显隐，不再拼 config_locked / themeLocked / formsLocked / remarkLocked。
const caps = ref<ProjectCapabilities | null>(null)
const configSources = ref<Record<string, ConfigSource>>({})

/** 字段是否可编辑（还要有写权限 `canConfig`）。 */
function canEdit(field: ProjectConfigField): boolean {
  return canConfig.value && isFieldEditable(caps.value, field)
}

/** 字段下方的提示文案；可编辑且无来源时返回 null。 */
function hintOf(field: ProjectConfigField): string | null {
  if (!canConfig.value) return null
  return fieldHint(caps.value, field, configSources.value[PROJECT_CONFIG_SOURCE_KEYS[field]])
}

/** 加载字段级配置（能力 + 来源）；失败时**一律不可编辑**（不放大权限）。 */
async function loadCapabilities(archiveId: number | null): Promise<void> {
  if (!archiveId) {
    caps.value = null
    configSources.value = {}
    return
  }
  try {
    const config = await getProjectConfig(archiveId)
    caps.value = config.capabilities
    configSources.value = config.config_sources ?? {}
  } catch {
    caps.value = null
    configSources.value = {}
  }
}

function syncSelectedForms(): void {
  const project = selectedProjects.value
  configRemark.value = project?.config_remark ?? ''
  configDeadline.value = project?.deadline ?? ''
  const ids =
    project?.selected_form_ids?.length
      ? project.selected_form_ids
      : (project?.form_ids ?? [])
  selectedFormIds.value = ids.length ? [...ids] : []
  let first = forms.value.find((f) => f.id === selectedFormIds.value[0])
  if (!first && project?.category_id != null) {
    first = forms.value.find((f) => f.category_id === project.category_id)
  }
  selectedTheme.value = first?.theme_code || (first ? UNCLASSIFIED : '')
}

function userLabel(id: number): string {
  const room = roomUserOptions.value.find((u) => u.id === id)
  if (room) return room.real_name || room.username
  const member = members.value.find((m) => m.user_id === id)
  return member?.name ?? String(id)
}

/** Phase 47：负责人/协作人候选 = 本室教师 + 现有成员（去重）。 */
const ownerMembers = computed(() =>
  members.value.filter((member) => member.role === 'OWNER'),
)
const collaboratorMembers = computed(() =>
  members.value.filter((member) => member.role !== 'OWNER'),
)

function formLabelOf(formId: number): string {
  const form = forms.value.find((item) => item.id === formId)
  if (!form) return `#${formId}`
  return `${form.display_no ?? form.form_no} ${form.name}`
}

function memberFormLabels(member: ProjectMember): string[] {
  return (member.assigned_scope ?? []).map((item) => formLabelOf(item.form_id))
}

const peopleOptions = computed(() => {
  const map = new Map<number, string>()
  for (const u of roomUserOptions.value) map.set(u.id, u.real_name || u.username)
  for (const m of members.value) {
    if (!map.has(m.user_id)) map.set(m.user_id, m.name || `#${m.user_id}`)
  }
  return [...map.entries()].map(([id, name]) => ({ id, name }))
})

async function loadProjects(): Promise<void> {
  try {
    const result = await listProjects({ page: 1, page_size: 50 })
    projects.value = result.items
    if (!selectedArchiveId.value && projects.value.length) {
      selectedArchiveId.value = projects.value[0].archive_id
    }
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '加载项目失败')
  }
}

async function loadRoomUsers(): Promise<void> {
  try {
    const data = await fetchUsersPage({
      department_id: departmentId.value ?? undefined,
      page: 1,
      page_size: 100,
    })
    roomUserOptions.value = data.items
  } catch {
    roomUserOptions.value = []
  }
}

async function loadMembers(): Promise<void> {
  if (!selectedArchiveId.value) {
    members.value = []
    return
  }
  try {
    members.value = await listProjectMembers(selectedArchiveId.value)
    // Phase 47：已有 OWNER 时带出负责人（未指定负责人时留空，由本次配置指定）
    const currentOwner = members.value.find((m) => m.role === 'OWNER')
    ownerId.value = currentOwner ? currentOwner.user_id : null
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '加载项目成员失败')
    members.value = []
  }
}

async function onSelectProject(id: number | null): Promise<void> {
  selectedArchiveId.value = id
  selectedFormIds.value = []
  selectedTheme.value = ''
  formKeyword.value = ''
  assigneeOf.value = {}
  ownerId.value = null
  // 2026-10-05 修复：档案模式要以**项目明细**为准 —— 只从列表行找，列表里没有这条时
  // 会回落成 FORM_ONLY，把「院系发布的仅附件项目」显示成「只能在线填表」。
  let project = projects.value.find((p) => p.archive_id === id)
  if (id) {
    try {
      const detail = await getProjectDetail(id)
      project = { ...(project ?? {}), ...(detail as unknown as ProjectRow) } as ProjectRow
    } catch {
      /* 取明细失败时退回列表行 */
    }
  }
  configRemark.value = project?.config_remark ?? ''
  selectedMode.value = (project?.archive_mode as ArchiveMode) || 'FORM_ONLY'
  syncSelectedForms()
  await loadMembers()
  await loadCapabilities(id)
}



/** 全选本室教师：下拉是 multiple，直接把候选值整组替换。 */
function selectAllRoomUsers(): void {
  selectedUserIds.value = roomUserOptions.value.map((u) => u.id)
}

function onAddUser(userId: number | undefined): void {
  if (userId === undefined) return
  if (!selectedUserIds.value.includes(userId)) selectedUserIds.value.push(userId)
  addUserVisible.value = false
}

async function submitConfig(): Promise<void> {
  if (!selectedArchiveId.value) {
    ElMessage.warning('请先选择项目')
    return
  }
  // Phase 47：学院下发不再指定负责人 → 教研室在这里指定（后端也强制要求）
  if (!ownerId.value) {
    ElMessage.warning('请先指定项目负责人')
    return
  }
  // 表格范围可编辑时才要求「至少选一张表」（被锁 → 表是学院定的，不用选）
  if (allowFill.value && canEdit('form_scope') && !selectedFormIds.value.length) {
    ElMessage.warning('请先选择主题与表格')
    return
  }
  // Phase 69：只提交**可编辑**的字段 —— 被学院锁定的字段不进载荷，
  // 避免后端 403（也避免把学院设定的值原样回传触发「差异校验」）。
  const payload: ProjectConfigPatchPayload = {}
  if (canEdit('mode')) payload.archive_mode = selectedMode.value
  if (canEdit('owner')) payload.owner_user_id = ownerId.value
  if (canEdit('members')) {
    payload.member_ids = selectedUserIds.value.filter((id) => id !== ownerId.value)
  }
  if (canEdit('form_scope')) {
    payload.form_ids = allowFill.value ? selectedFormIds.value : []
    payload.user_ids = ownerId.value ? [ownerId.value] : []
  }
  if (canEdit('remark')) payload.remark = configRemark.value.trim() || null
  if (canEdit('deadline')) payload.deadline = configDeadline.value || null

  submitting.value = true
  try {
    const result = await patchProjectConfig(selectedArchiveId.value, payload)
    const created = Number(result.item_count ?? 0)
    const skipped = Number(result.skipped_count ?? 0)
    const memberCount = new Set([
      ...(ownerId.value ? [ownerId.value] : []),
      ...selectedUserIds.value,
    ]).size
    ElMessage.success(
      `已为 ${memberCount} 位成员生成维护项` +
        `（新增 ${created} 条${skipped ? `，已有 ${skipped} 条未重复生成` : ''}）`,
    )
    // 保存后刷新一次能力（可能已置 configured / 说明已锁定）
    await loadCapabilities(selectedArchiveId.value)
    selectedFormIds.value = []
    assigneeOf.value = {}
    await loadMembers()
    emit('configured')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '保存配置失败')
  } finally {
    submitting.value = false
  }
}

onMounted(async () => {
  await loadProjects()
  await loadRoomUsers()
  try {
    // Phase 48：主题编号 S{n}（同主题共享）+ 主题内序号，数字序展示
    const rows = (await listForms()).filter((f) => f.status === 1)
    forms.value = rows.sort(
      (a, b) =>
        themeNoOf(a.theme_code) - themeNoOf(b.theme_code) ||
        (a.theme_seq ?? 0) - (b.theme_seq ?? 0),
    )
  } catch {
    forms.value = []
  }
  // 2026-10-05 修复：抽屉带 initialArchiveId 打开时，也要走一遍 onSelectProject，
  // 否则档案模式/说明一直是默认值（把「仅附件」显示成「只能在线填表」）。
  if (selectedArchiveId.value) {
    await onSelectProject(selectedArchiveId.value)
  } else {
    syncSelectedForms()
    await loadMembers()
    await loadCapabilities(null)
  }
})
</script>

<template>
  <div class="project-config">
    <el-alert
      v-if="isSelectedVoid"
      type="warning"
      :closable="false"
      show-icon
      title="该项目已撤销：只能查看，不能再配表 / 配人。需要继续维护请让学院重新下发。"
      class="config-alert"
    />
    <el-alert
      v-else
      type="info"
      :closable="false"
      show-icon
      title="教研室负责把学院下发的项目落到教师：指定负责人 + 选表 + 选协作人 → 生成维护项。"
      class="config-alert"
    />

    <el-form label-width="110px" inline>
      <el-form-item label="项目">
        <el-select
          :model-value="selectedArchiveId"
          placeholder="请选择项目"
          filterable
          clearable
          class="config-project"
          @change="onSelectProject"
        >
          <el-option
            v-for="p in projects"
            :key="p.archive_id"
            :label="`${p.title}（${p.year}-${p.year + 1}）`"
            :value="p.archive_id"
          />
        </el-select>
      </el-form-item>
      <!-- Phase 47：学院下发不再指定负责人（Phase 44）→ 由教研室在这里指定 / 改派 -->
      <el-form-item label="项目负责人">
        <el-select
          v-model="ownerId"
          placeholder="指定本项目负责人（必选）"
          filterable
          clearable
          class="config-project"
          :disabled="!canEdit('owner')"
        >
          <el-option v-for="p in peopleOptions" :key="p.id" :label="p.name" :value="p.id" />
        </el-select>
        <div v-if="hintOf('owner')" class="theme-hint">{{ hintOf('owner') }}</div>
      </el-form-item>
      <!-- Phase 47：档案模式（在线填表 / 仅附件 / 两者都允许） -->
      <el-form-item label="档案模式">
        <el-select
          v-model="selectedMode"
          class="config-project"
          :disabled="!canEdit('mode')"
        >
          <el-option v-for="m in MODE_OPTIONS" :key="m.value" :label="m.label" :value="m.value" />
        </el-select>
        <div v-if="hintOf('mode')" class="theme-hint">{{ hintOf('mode') }}</div>
      </el-form-item>
      <el-form-item label="">
        <el-button :disabled="!canConfig" @click="loadMembers">刷新成员</el-button>
      </el-form-item>
    </el-form>

    <div v-if="selectedArchiveId" class="config-body">
      <el-form label-width="110px">
        <el-form-item label="给教师的说明">
          <el-input
            v-model="configRemark"
            type="textarea"
            :rows="3"
            maxlength="500"
            show-word-limit
            :disabled="!canEdit('remark')"
            placeholder="例如：请按附件模板填写，完成后确认"
            class="config-remark"
          />
          <div v-if="hintOf('remark')" class="theme-hint">
            {{ hintOf('remark') }}
          </div>
        </el-form-item>
      </el-form>

      <el-form label-width="110px" inline>
        <el-form-item label="截止日期">
          <el-date-picker
            v-model="configDeadline"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="可留空：按学年周期取结束日期"
            class="config-project"
            :disabled="!canEdit('deadline')"
          />
        </el-form-item>
        <el-form-item v-if="hintOf('deadline')">
          <div class="theme-hint">{{ hintOf('deadline') }}</div>
        </el-form-item>
      </el-form>

      <el-form v-if="allowFill" label-width="110px" inline>
        <el-form-item label="主题">
          <el-select
            v-model="selectedTheme"
            placeholder="请选择主题"
            filterable
            clearable
            class="theme-select"
            :disabled="!canEdit('category')"
            @change="onThemeChange"
          >
            <el-option
              v-for="t in topicOptions"
              :key="t.code"
              :label="t.label"
              :value="t.code"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="表格">
          <el-select
            v-model="selectedFormIds"
            multiple
            filterable
            collapse-tags
            collapse-tags-tooltip
            placeholder="请选择表格"
            class="form-search"
            :disabled="!canEdit('form_scope') || !selectedTheme"
          >
            <el-option
              v-for="f in filteredForms"
              :key="f.id"
              :label="optionLabel(f)"
              :value="f.id"
            />
          </el-select>
          <div v-if="hintOf('form_scope')" class="theme-hint">
            {{ hintOf('form_scope') }}
          </div>
          <div v-else-if="hintOf('category')" class="theme-hint">
            {{ hintOf('category') }}
          </div>
        </el-form-item>
      </el-form>

      <!-- ---------------------------------------------------------- 教师选择 -->
      <div class="config-section">
        <div class="config-section-head">
          <span>协作人</span>
          <div class="section-tools">
            <el-button link type="primary" :disabled="!roomUserOptions.length" @click="selectAllRoomUsers">
              全选本室（{{ roomUserOptions.length }}）
            </el-button>
            <el-button
              link
              type="primary"
              :disabled="!canEdit('members')"
              @click="addUserVisible = true"
            >
              + 添加教师
            </el-button>
          </div>
        </div>
        <el-select
          v-model="selectedUserIds"
          multiple
          filterable
          collapse-tags
          collapse-tags-tooltip
          placeholder="搜索姓名 / 工号选择教师"
          class="user-multi"
        >
          <el-option
            v-for="u in roomUserOptions"
            :key="u.id"
            :label="u.real_name || u.username"
            :value="u.id"
          />
        </el-select>
        <div v-if="selectedUserIds.length" class="selected-users">
          <el-tag
            v-for="id in selectedUserIds"
            :key="id"
            closable
            type="info"
            @close="selectedUserIds = selectedUserIds.filter((v) => v !== id)"
          >
            {{ userLabel(id) }}
          </el-tag>
        </div>
      </div>

      <!-- ---------------------------------------------------------- 保存配置 -->
      <div class="config-section">
        <el-button
          type="primary"
          :loading="submitting"
          :disabled="!canConfig || isSelectedVoid"
          @click="submitConfig"
        >
          保存配置
        </el-button>
        <span v-if="isSelectedVoid" class="muted-inline">项目已撤销，不能再保存配置</span>
      </div>
    </div>

      <div v-if="collaboratorMembers.length" class="config-members">
        <div class="config-section-head"><span>协作人（{{ collaboratorMembers.length }}）</span></div>
        <el-table :data="collaboratorMembers" border size="small">
          <el-table-column label="成员" min-width="140" show-overflow-tooltip>
            <template #default="{ row }">
              {{ (row as ProjectMember).name ?? (row as ProjectMember).user_id }}
              <el-tag size="small" type="info">协作人</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="表格" min-width="240">
            <template #default="{ row }">
              <el-tag
                v-for="label in memberFormLabels(row as ProjectMember)"
                :key="label"
                size="small"
                effect="plain"
                class="member-form-tag"
              >
                {{ label }}
              </el-tag>
              <span v-if="!memberFormLabels(row as ProjectMember).length">—</span>
            </template>
          </el-table-column>
          <el-table-column label="已确认" width="110" align="center">
            <template #default="{ row }">
              <el-tag
                size="small"
                :type="(row as ProjectMember).status === 'ready' ? 'success' : 'info'"
              >
                {{ (row as ProjectMember).status === 'ready' ? '已确认' : '未确认' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="附件" width="80" align="center">
            <template #default="{ row }">{{ (row as ProjectMember).attachment_count ?? 0 }}</template>
          </el-table-column>
        </el-table>
      </div>

      <div class="config-members">
        <div class="config-section-head"><span>负责人</span></div>
        <el-table :data="ownerMembers" border size="small">
          <el-table-column label="成员" min-width="140" show-overflow-tooltip>
            <template #default="{ row }">
              {{ (row as ProjectMember).name ?? (row as ProjectMember).user_id }}
              <el-tag size="small" type="warning">负责人</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="表格" min-width="240">
            <template #default="{ row }">
              <el-tag
                v-for="label in memberFormLabels(row as ProjectMember)"
                :key="label"
                size="small"
                effect="plain"
                class="member-form-tag"
              >
                {{ label }}
              </el-tag>
              <span v-if="!memberFormLabels(row as ProjectMember).length">—</span>
            </template>
          </el-table-column>
          <el-table-column label="附件" width="80" align="center">
            <template #default="{ row }">{{ (row as ProjectMember).attachment_count ?? 0 }}</template>
          </el-table-column>
        </el-table>
      </div>

    <AppFormDialog v-model="addUserVisible" title="添加教师到本项目" width="50%">
      <UserSelect
        :model-value="null"
        :department-id="departmentId"
        placeholder="搜索姓名 / 工号"
        @update:model-value="onAddUser"
      />
    </AppFormDialog>
  </div>
</template>

<style scoped>
/* Phase 269：保存按钮旁的只读说明 */
.muted-inline {
  margin-left: 8px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.config-alert {
  margin-bottom: 12px;
}

.config-project {
  width: 360px;
}

.config-remark {
  width: min(720px, 70vw);
}

.member-form-tag {
  margin: 2px 4px 2px 0;
}

.config-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.config-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
  font-weight: 600;
}

.section-tools {
  display: flex;
  align-items: center;
  gap: 12px;
  font-weight: 400;
}

.theme-select {
  width: 220px;
}

.form-search {
  width: 220px;
}

.theme-hint {
  padding: 8px 0;
  font-size: 13px;
  color: var(--el-text-color-secondary);
}

.assignee-rows {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 260px;
  overflow-y: auto;
}

.assignee-row {
  display: flex;
  align-items: center;
  gap: 12px;
}

.assignee-form {
  flex: 1;
  min-width: 0;
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.assignee-select {
  width: 170px;
  flex: none;
}

.assignee-copies {
  width: 110px;
  flex: none;
}

.form-chips,
.selected-users {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  max-height: 220px;
  overflow-y: auto;
}

.form-chip-no {
  font-family: monospace;
  color: var(--el-text-color-secondary);
  margin-right: 4px;
}

.config-entry {
  width: 180px;
}

.user-multi {
  width: 100%;
  max-width: 520px;
}
</style>
