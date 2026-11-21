<script setup lang="ts">
/**
 * 学院「项目档案」工作台（Phase 55；**Phase 79 界面整改**）。
 *
 * ```text
 * 项目进度   本院项目一览：负责人 / 成员·已备齐·已归档 / 状态 / 截止 / 撤销
 * 项目下发   学院 → 教研室（**弹窗**）：项目名 / 学年学期 / 下发教研室（可多选、可空）
 *            / 档案类别（可「全部」） / 截止日期（可空，按学年周期） / 说明
 *            / 是否由教研室主任任负责人（**默认开启**）
 * ```
 *
 * 2026-11-19（用户裁决）：「表格」下拉**下线** —— 学院下发时不再挑表，表格一律由教研室在
 * 「项目中心 → 项目配置」里选（模式因此固定为"两可" `FORM_AND_ATTACHMENT`）。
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
import { fetchCategoryTree } from '@/api/business'
import { listRooms, type OrgNode } from '@/api/organization'
import {
  previewAnnualTask,
  publishAnnualTask,
  type AnnualTaskPreview,
} from '@/api/archives'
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

/**
 * 2026-11-19（用户裁决）：**表格下拉下线**，学院下发只定「项目 + 下发对象 + 档案类别」。
 *
 * 连带把「完成形式」单选也一起废掉了：那两项本质上都是在回答"这张表填不填"，
 * 既然表完全由教研室在「项目中心 → 项目配置」里选，模式就不该有第二个来源。
 * 现在下发一律是 `FORM_AND_ATTACHMENT`（两可：教研室可自行选表，也可只传附件）。
 *
 * 为什么不用 `ATTACHMENT_ONLY`：学院下发「仅文件」时模式被锁死，
 * 教研室配置阶段一选表就被 403「档案模式已由学院设置」挡住，项目永远只能传附件。
 * `FORM_AND_ATTACHMENT` 是"两可"，既不堵死附件，也不堵死选表。
 */
/** 档案类别（一级栏目 S1–S9）的 id；**0 = 全部**（不限类别）。 */
const categoryId = ref(0)
/** 9 个一级类别（含名称），供「档案类别」下拉用全称展示。 */
const categoryNodes = ref<{ id: number; code: string; name: string; childIds: number[] }[]>([])

/** 下发表单：只做「项目 + 下发对象」，表格与人留给教研室配置。 */
const form = ref({
  title: '',
  year: new Date().getFullYear(),
  term: 0,
  department_ids: [] as number[],
  /**
   * 2026-11-19（用户裁决）：**默认开启** —— 主任当负责人是常态，让学院少点一下。
   * 没选教研室时该开关无对象可指，提交时按不勾处理（见 `submitDispatch`）。
   */
  use_director: true,
  deadline: null as string | null,
  description: '',
})

/** 项目进度列表。 */
const projects = ref<ProjectRow[]>([])
const loading = ref(false)
const keyword = ref('')

/**
 * 2026-11-19：「档案类别」下拉 = **9 个一级类别的全称**（S1 基本建设 … S9 教师奖惩）。
 *
 * 不再从表格的 `theme_code` 去重反推 —— 那样只能看到"配了在线表格的 5 个主题"，
 * 让人误以为分类只有 5 类。这里直接读栏目树的一级节点，另在模板里补首项「全部」。
 */
async function loadCategories(): Promise<void> {
  try {
    const tree = await fetchCategoryTree()
    categoryNodes.value = tree
      .filter((node) => node.level === 1)
      .map((node) => ({
        id: node.id,
        code: node.code,
        name: node.name,
        childIds: (node.children ?? []).map((child) => child.id),
      }))
      .sort((a, b) => themeNoOf(a.code) - themeNoOf(b.code))
  } catch {
    categoryNodes.value = []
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
  // 类别候选按需拉一次（栏目树很少变；失败就退化成只有「全部」）。
  if (!categoryNodes.value.length) void loadCategories()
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
  // 类别可以留「全部」（不限），所以不强制必选。
  //
  // 2026-11-19：负责人开关改为**默认开启**，所以不能再沿用"勾了主任就必须先选教研室"
  // 那种拦人式校验 —— 否则「不选教研室 = 只建项目不下发」这条既有路径会被默认值堵死。
  // 改成**按语义收敛**：主任挂在教研室上，没选教研室时「主任当负责人」无对象可指，
  // 直接按不勾提交（后端也只认 `use_director && department_ids` 的组合）。
  const useDirector = form.value.use_director && form.value.department_ids.length > 0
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
      use_director: useDirector,
      // 2026-11-19：学院不再选表 —— 模式固定「两可」（教研室可自行选表，也可只传附件）。
      // 注意不能省这个字段：后端缺省按 `FORM_ONLY` 处理，且 `FORM_ONLY` 必须带 form_ids。
      archive_mode: 'FORM_AND_ATTACHMENT',
      // 档案类别：0 = 全部（不传，后端按兜底栏目落档，且不锁类别）。
      topic_id: categoryId.value || undefined,
      deadline: form.value.deadline || null,
      description: form.value.description.trim() || null,
    })
    // Phase 79：发布成功 → 关闭弹窗 + 刷新进度（不再自动跳转页签）。
    ElMessage.success('发布成功，已刷新进度')
    form.value.title = ''
    form.value.description = ''
    form.value.deadline = null
    categoryId.value = 0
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
 * Phase 226（2026-11-19 用户口径，第二轮）：**院系负责人**在这里发布「本学年档案任务」。
 *
 * 与「项目下发」的区别：
 * - 项目下发 = 一个**具体项目**（一份档案 + 若干材料），下发后由教研室配置表格与人；
 * - 学年任务 = 把**整年 81 个档案条目**一次性铺成本院各室的草稿档案，各室主任再逐项分给老师。
 *
 * 放在「项目管理」而不是档案中心，是用户明确的：**发布是院系负责人的动作**，
 * 教研室主任只在档案中心接收与分配。
 */
const annualVisible = ref(false)
const annualLoading = ref(false)
const annualPublishing = ref(false)
const annualYear = ref<number>(new Date().getFullYear())
const annualDeptIds = ref<number[]>([])
/** 院系本身那套（`department_id === college_id`）：与 2026 存量「院系也有 81 项」同形。 */
const annualIncludeCollege = ref(true)
const annualPreview = ref<AnnualTaskPreview | null>(null)

/** 项目下发与学年任务都要求「学院范围」，判据同源。 */
const canPublishAnnualTask = computed(
  () =>
    authStore.hasPermission('archive:create') &&
    (authStore.dataScope === 'COLLEGE' || authStore.profile.isSuper),
)

function openAnnualTask(): void {
  annualVisible.value = true
  annualYear.value = form.value.year || new Date().getFullYear()
  // 默认全选本院教研室 —— 学年任务是「全院一盘棋」，逐室勾选是例外
  annualDeptIds.value = rooms.value.map((item) => item.id)
  annualIncludeCollege.value = true
  void refreshAnnualPreview()
}

async function refreshAnnualPreview(): Promise<void> {
  annualLoading.value = true
  try {
    annualPreview.value = await previewAnnualTask(
      annualYear.value,
      annualDeptIds.value,
      annualIncludeCollege.value,
    )
  } catch (err) {
    annualPreview.value = null
    notifyError(err instanceof Error ? err.message : '盘点失败')
  } finally {
    annualLoading.value = false
  }
}

async function submitAnnualTask(): Promise<void> {
  annualPublishing.value = true
  try {
    const result = await publishAnnualTask(
      annualYear.value,
      annualDeptIds.value,
      annualIncludeCollege.value,
    )
    ElMessage.success(
      result.created
        ? `已发布 ${result.year} 学年档案任务：新建 ${result.created} 项，已有 ${result.skipped} 项`
        : `${result.year} 学年任务已齐全（${result.skipped} 项），无需新建`,
    )
    annualVisible.value = false
    await loadProgress()
    emitDotState()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '发布失败')
  } finally {
    annualPublishing.value = false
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
            <!--
              Phase 226（2026-11-19 用户口径）：**院系负责人**每年在这里发布一学年档案任务
              （把整年 81 个条目铺成各室草稿档案，主任随后在档案中心逐项分配）。
            -->
            <el-button
              v-if="canPublishAnnualTask"
              plain
              type="primary"
              @click="openAnnualTask"
            >
              发布学年档案任务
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
        title="学院只负责下发：选教研室 → 发布 → 看进度。表格由教研室在「项目中心 → 项目配置」里选定；逐表逐人、协作人同样由教研室完成。"
      />
      <!-- Phase 69：字段级锁定的**事前提示**（学院填了什么，就锁什么） -->
      <el-alert
        type="warning"
        :closable="false"
        show-icon
        class="mb8"
        title="已填写内容将对教研室锁定（档案类别、截止日期、负责人）；未填写的内容由教研室补充。"
      />
      <!-- 150px：让「教研室主任为负责人」8 个字一行放得下，不被折成两行 -->
      <el-form label-width="150px" class="dispatch-form">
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
        <!--
          2026-11-19（用户裁决）：这一块原来还有「完成形式」单选（在线填表 / 仅文件）
          和「表格」下拉，两者都已下线 —— 表一律由教研室在「项目配置」选，
          学院下发只需要定"给谁、什么类别、什么时候交"。
        -->
        <el-form-item label="档案类别">
          <el-select v-model="categoryId" class="wide">
            <el-option label="全部" :value="0" />
            <el-option
              v-for="c in categoryNodes"
              :key="c.id"
              :label="`${c.code} ${c.name}`"
              :value="c.id"
            />
          </el-select>
          <div v-if="!categoryNodes.length" class="hint">栏目树加载失败，暂时只能选「全部」。</div>
          <div v-else class="hint">
            选了具体类别 = 学院锁定该类别，教研室只能在其中选表；「全部」= 不限，教研室自由选表。
          </div>
        </el-form-item>
        <el-form-item label="教研室主任为负责人">
          <el-switch v-model="form.use_director" />
          <span class="hint">
            默认开启：由所选教研室的主任（即教研室管理员）任项目负责人；
            关闭 = 项目先落「待配置」，负责人与协作人由教研室在「项目配置」里指定。
            未选择教研室时该开关不生效。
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
              :disabled="!canDispatch"
              @click="submitDispatch"
            >
              发布项目
            </el-button>
          </div>
        </div>
      </template>
    </AppFormDialog>

    <!--
      Phase 226：发布学年档案任务。
      先说清「每个室共 N 项 / 已有 M / 将新建 N-M」再让点确认 —— 幂等由后端保证，
      但院系负责人需要看到这一次点下去到底会动多少数据。
    -->
    <AppFormDialog v-model="annualVisible" title="发布学年档案任务" width="720px">
      <el-form label-width="96px">
        <el-form-item label="学年">
          <el-input-number
            v-model="annualYear"
            :min="2000"
            :max="2100"
            controls-position="right"
            @change="refreshAnnualPreview()"
          />
          <span class="annual-tip">按学年起始年（2026 = 2026-2027 学年）</span>
        </el-form-item>
        <el-form-item label="下发教研室">
          <el-select
            v-model="annualDeptIds"
            multiple
            collapse-tags
            collapse-tags-tooltip
            placeholder="默认本院全部教研室"
            style="width: 100%"
            @change="refreshAnnualPreview()"
          >
            <el-option
              v-for="item in rooms"
              :key="`annual-${item.id}`"
              :label="item.name"
              :value="item.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="院系本身">
          <el-switch v-model="annualIncludeCollege" @change="refreshAnnualPreview()" />
          <span class="annual-tip">额外为院系节点铺一套（负责人 = 发布人）</span>
        </el-form-item>
      </el-form>

      <el-alert
        v-if="annualPreview"
        type="info"
        :closable="false"
        show-icon
        :title="`${annualPreview.year} 学年：共 ${annualPreview.total} 项 · 已有 ${annualPreview.existing} · 本次新建 ${annualPreview.missing}`"
      >
        <p class="annual-tip">
          新建的是**草稿**档案，教研室那套的负责人默认是该室主任，随后由主任在档案中心逐项分给老师；
          已有档案一律跳过，不覆盖已分配的负责人与已填内容。
        </p>
      </el-alert>
      <el-skeleton v-else :rows="3" animated />

      <el-table
        v-if="annualPreview"
        :data="annualPreview.targets"
        size="small"
        class="annual-table"
        max-height="240"
      >
        <el-table-column prop="department_name" label="下发对象" min-width="160">
          <template #default="{ row }">
            {{ row.department_name }}
            <el-tag v-if="row.is_college" size="small" type="info">院系</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="total" label="条目录数" width="90" align="right" />
        <el-table-column prop="existing" label="已有" width="80" align="right" />
        <el-table-column prop="missing" label="将新建" width="90" align="right">
          <template #default="{ row }">
            <b>{{ row.missing }}</b>
          </template>
        </el-table-column>
      </el-table>

      <template #footer>
        <el-button @click="annualVisible = false">取消</el-button>
        <el-button
          type="primary"
          :loading="annualPublishing || annualLoading"
          :disabled="!annualPreview || annualPreview.missing === 0"
          @click="submitAnnualTask()"
        >
          {{ annualPreview && annualPreview.missing === 0 ? '已齐全，无需发布' : '发布任务' }}
        </el-button>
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

/* Phase 226：学年任务弹窗 */
.annual-tip {
  margin-left: 8px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.annual-table {
  margin-top: 10px;
}
</style>
