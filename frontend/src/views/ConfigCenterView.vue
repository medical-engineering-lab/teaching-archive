<script setup lang="ts">
/**
 * 配置中心（Phase 23 阶段五，整改方案 7.3）。
 * 表格库（85 张表目录 + 主题多对多，阶段六 6.1）/ 学年与周期。
 * 2026-09-30：**「栏目管理」页已删除** —— 栏目（主题）只作为表格库的分类属性，
 * 不再单独维护一棵 85 行的树；下发任务时的绑表选择即完成栏目配置。
 */
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  createForm,
  deactivateForm,
  fetchFormDetail,
  fetchFormEmptyPdf,
  listForms,
  updateForm,
  type FormDef,
  type FormDetail,
  type FormFieldDef,
} from '@/api/forms'
import { fetchCategoryTree, type CategoryNode, type EntryMode, downloadCategoryTemplate } from '@/api/business'
import { saveBlob } from '@/utils/download'
import { natCompare, themeNoOf } from '@/utils/naturalSort'
import { useAuthStore } from '@/stores/auth'
import AcademicYearsView from '@/views/AcademicYearsView.vue'
import RolesView from '@/views/RolesView.vue'
import ReviewGrantsView from '@/views/ReviewGrantsView.vue'
import { notifyError } from '@/utils/notify'
import AppFormDialog from '@/components/AppFormDialog.vue'
import FormRenderer from '@/components/FormRenderer.vue'

const authStore = useAuthStore()
const route = useRoute()
const canForms = computed(() => authStore.hasPermission('form:view'))
const canRoles = computed(() => authStore.hasPermission('role:view'))
const canGrants = computed(() => authStore.hasPermission('review:grant:view'))
const canYears = computed(() => authStore.hasPermission('form:view'))
/**
 * 2026-11-18「表格配置」：表目录行的增删改权限（`form:manage`）。
 * 只有学院管理员与超管有；教研室管理员仍只有 `form:view`，看到的是同一张表但改不了。
 */
const canManageForms = computed(() => authStore.hasPermission('form:manage'))

const FORM_TYPE_LABELS: Record<string, string> = {
  doc: '文字/制度',
  repeating: '重复表',
  rich: '富文本',
  semester_table: '学期业务表',
  matrix: '统计/矩阵',
  composite: '综合表',
}

const FIELD_TYPE_LABELS: Record<string, string> = {
  text: '文本',
  textarea: '多行文本',
  date: '日期',
  number: '数字',
  select: '下拉选择',
  radio: '单选',
  checkbox: '多选',
  attachment: '附件',
  table: '表格',
  matrix: '矩阵',
}

const CONFIG_TABS = new Set(['forms', 'roles', 'grants', 'years'])
function tabFromRoute(): string {
  return typeof route.query.tab === 'string' && CONFIG_TABS.has(route.query.tab)
    ? route.query.tab
    : 'forms'
}

const activeTab = ref(tabFromRoute())
watch(
  () => route.query.tab,
  () => {
    activeTab.value = tabFromRoute()
  },
)
const forms = ref<FormDef[]>([])

const loading = ref(false)
const keyword = ref('')
/** 2026-11-18：默认不显示已停用（软删）的表；勾上才看得到并可重新启用。 */
const showInactive = ref(false)

/**
 * Phase 42：本地过滤 —— 支持 **主题编号 `S1`**、**表格编号 `S1-1`**、表名、旧 `form_no`。
 * （后端关键词只覆盖表号/表名，`display_no` 是新生成的，必须在前端一起匹配。）
 */
const filteredForms = computed<FormDef[]>(() => {
  const kw = keyword.value.trim().toLowerCase()
  if (!kw) return forms.value
  return forms.value.filter((form) =>
    [form.display_no ?? '', form.theme_code ?? '', form.form_no, form.name]
      .join(' ')
      .toLowerCase()
      .includes(kw),
  )
})

/**
 * 主题展示名：`S1 基本建设`。
 *
 * 2026-11-19 用户裁定：「主题按照之前分类做就可以，不要每项单独设置」——
 * 主题由**表所在栏目的顶层分类**自动带出（后端 `topics_of_forms` 推导），
 * 前端只负责显示，不再有勾选入口。
 */
function topicLabelOf(form: FormDef): string {
  const topic = (form.topics ?? [])[0]
  return topic ? `${topic.code} ${topic.name}` : '—'
}

/**
 * Phase 42/48：**按主题分组**——一个主题只出现一次，下面挂它所有的表
 * （`theme_code` 由迁移 0038 按一级主题名称回填，同名主题共用编号）。
 * 分组顺序：主题编号数字序（S1 → S2 → … → S10），「未归类」永远最后。
 */
/**
 * 2026-11-18：表格配置按**81 个叶栏目**（level=2）展示，不再按主题（level=1）分组。
 * 叶栏目就是「档案条目」（T01 发展史、T02 学院历届负责人 …），每条挂 0–N 张表。
 */
const leafCategories = ref<CategoryNode[]>([])

async function loadLeafCategories(): Promise<void> {
  if (leafCategories.value.length > 0) return
  try {
    const tree = await fetchCategoryTree()
    const flatten = (nodes: CategoryNode[]): CategoryNode[] => {
      const out: CategoryNode[] = []
      for (const n of nodes ?? []) {
        if (n.level === 2) out.push(n)
        if (n.children?.length) out.push(...flatten(n.children))
      }
      return out
    }
    leafCategories.value = flatten(tree ?? [])
  } catch {
    /* 栏目树加载失败不阻塞页面 */
  }
}

/**
 * 2026-11-18：**按 81 个叶栏目分组**（用户裁决「表格配置中应该显示的所有档案条目」）。
 *
 * 原先按主题（S1–S5）分组，用户看不到每个具体栏目挂了哪些表。
 * 现在以叶栏目（T01 发展史、T02 学院历届负责人 …）为单位，每个栏目一个折叠区：
 * 有表格的列出来，没有表格的也占位（「暂无表格」），这样 81 个条目一目了然。
 *
 * 排序：按栏目 code 自然序（T01 → T02 → … → T85），「未归类」（无 category_id 的表）永远最后。
 */
/**
 * 2026-11-19：栏目填报类型（用户给定清单的口径）——
 * `UPLOAD` 只传 word；`FORM` 在线表格多人填 + 佐证材料；`AUTO` 由其他表汇总。
 *
 * 这里只做**展示**：真正的约束在后端（建档继承 `archive_mode`、上传按栏目白名单收窄），
 * 前端不要另起一套判断，否则两边口径迟早打架。
 */
const ENTRY_MODE_LABELS: Record<EntryMode, string> = {
  UPLOAD: '文件上传',
  FORM: '表格',
  AUTO: '自动计算',
}

function entryModeTagType(mode: EntryMode): 'success' | 'primary' | 'info' {
  if (mode === 'UPLOAD') return 'success'
  if (mode === 'AUTO') return 'info'
  return 'primary'
}

/**
 * 下载该条目的**空白表** word 模板（2026-11-19）。
 *
 * 模板是权威 85 表 docx 的原版式抽取件：文件上传类的老师拿它填好再上传，
 * 表格类也可以下载留档对照。`@click.stop` 由调用处保证 —— 别让点按钮顺带折叠面板。
 */
async function onDownloadTemplate(group: { code: string; title: string }): Promise<void> {
  try {
    const { blob, fileName } = await downloadCategoryTemplate(
      group.code,
      `表${group.code.replace(/^T/, '')}.docx`,
    )
    saveBlob(blob, fileName)
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '模板下载失败')
  }
}

const formGroups = computed(() => {
  const groups = new Map<
    string,
    {
      code: string
      title: string
      forms: FormDef[]
      catId: number | null
      entryMode: EntryMode | null
      needsEvidence: boolean
      hasTemplate: boolean
    }
  >()

  // 先预填全部叶栏目（保证 81 条都出现，哪怕 0 张表）
  for (const cat of leafCategories.value) {
    groups.set(cat.code, {
      code: cat.code,
      title: `${cat.code} ${cat.name}`,
      forms: [],
      catId: cat.id,
      // 2026-11-19：栏目填报类型 —— 决定这个条目该传 word 还是在线填表
      entryMode: cat.entry_mode ?? 'FORM',
      needsEvidence: Boolean(cat.needs_evidence),
      hasTemplate: Boolean(cat.has_template),
    })
  }

  // 再把表塞进对应栏目
  for (const form of filteredForms.value) {
    const catId = form.category_id
    const cat = leafCategories.value.find((c) => c.id === catId)
    if (cat) {
      const group = groups.get(cat.code)!
      // 2026-11-19（Phase 223）：**文件上传类不列在线表格**。
      // 用户裁定「文件上传 = 老师传 word」，条目下面还挂一张表（历史演示表）会让人以为类型错了；
      // 这类条目只留 word 模板入口。表本身在库里保留（多为停用的历史演示表），不删数据。
      if (group.entryMode === 'UPLOAD') continue
      group.forms.push(form)
    } else {
      // 无 category_id 的表（测试数据 / 未配置）落到「未归类」
      let un = groups.get('__unclassified__')
      if (!un) {
        un = {
          code: '__unclassified__',
          title: '未归类',
          forms: [],
          catId: null,
          entryMode: null,
          needsEvidence: false,
          hasTemplate: false,
        }
        groups.set('__unclassified__', un)
      }
      un.forms.push(form)
    }
  }

  return [...groups.values()].sort((a, b) => {
    if (a.code === '__unclassified__') return 1
    if (b.code === '__unclassified__') return -1
    return natCompare(a.code, b.code)
  })
})

/**
 * Phase 48：折叠展开状态 —— **一个主题一个折叠区**，不把所有主题所有表一次铺开。
/**
 * 2026-11-18：81 个叶栏目全列出后，**默认只展开有表格的栏目**——
 * 空栏目占位但不展开，不然一进来就是 81 个折叠区的长列表，找不到重点。
 * 搜索命中时展开所有命中的栏目；「展开全部」按钮仍然能一把拉开 81 个。
 */
const expandedGroups = ref<string[]>([])

watch(
  [formGroups, keyword],
  () => {
    const kw = keyword.value.trim()
    if (kw) {
      // 搜索命中：自动展开对应栏目
      expandedGroups.value = formGroups.value.map((g) => g.code)
      return
    }
    // 默认只展开有表格的栏目
    expandedGroups.value = formGroups.value
      .filter((g) => g.forms.length > 0)
      .map((g) => g.code)
  },
  { immediate: true },
)

function toggleAllGroups(expand: boolean): void {
  expandedGroups.value = expand ? formGroups.value.map((g) => g.code) : []
}

async function loadForms(): Promise<void> {
  if (!canForms.value) return
  loading.value = true
  try {
    // 2026-11-18：表格配置按 81 个叶栏目展示，先确保栏目树已拉
    await loadLeafCategories()
    // Phase 42：一次拉全量，**前端本地过滤**才能支持「S1 / S1-1」这类编号搜索
    // 2026-11-18：默认只拉启用中的表；勾上「含已停用」才把软删的行也带回来
    const rows = await listForms(showInactive.value ? {} : { status: 1 })
    // Phase 48：**自然排序**（主题编号数字序 S1→S2→S10，主题内按 theme_seq 数字序），
    // 杜绝 1、10、2 的字符串序；无主题归属的旧表排最后。
    forms.value = [...rows].sort((a, b) => {
      const ta = themeNoOf(a.theme_code)
      const tb = themeNoOf(b.theme_code)
      if (ta !== tb) return ta - tb
      return (a.theme_seq ?? 0) - (b.theme_seq ?? 0) || natCompare(a.display_no ?? '', b.display_no ?? '')
    })
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '加载表格库失败')
  } finally {
    loading.value = false
  }
}

const previewVisible = ref(false)
const previewLoading = ref(false)
const previewDetail = ref<FormDetail | null>(null)
const previewForm = ref<FormDef | null>(null)
const previewPdfUrl = ref('')
const previewPdfError = ref('')

/**
 * 结构类型的「人话」（Phase 173）：列表里仍用 `formTypeLabel` 的短标签，
 * 预览弹窗顶部要一句能让老师看懂的说明 —— 这里不出现 `repeating`/`composite` 字面量。
 */
const FORM_TYPE_HINTS: Record<string, string> = {
  doc: '整篇文字，一张空白书写框',
  repeating: '表格，可增删多行',
  semester_table: '学期业务表，每学期一份',
  rich: '固定信息 + 大段文字记录',
  matrix: '统计表格，按行列填数',
  composite: '多个区块组合',
}

function formTypeLabel(value: string): string {
  return FORM_TYPE_LABELS[value] ?? value
}

function formTypeHint(value: string): string {
  return FORM_TYPE_HINTS[value] ?? '其它结构'
}

function fieldTypeLabel(value: string): string {
  return FIELD_TYPE_LABELS[value] ?? value
}

/** 弹窗标题 = 表名（用户在表格库里点的就是这个名字）。 */
const previewTitle = computed(
  () => previewDetail.value?.name || previewForm.value?.name || '表格预览',
)

/** 顶部一行：`表 23 · S4 教学建设 · 固定信息 + 大段文字记录`。 */
const previewSubtitle = computed(() => {
  const detail = previewDetail.value
  if (!detail) return ''
  const topics = (detail.topics ?? []).map((topic) => `${topic.code} ${topic.name}`)
  return [
    `表 ${detail.display_no || detail.form_no}`,
    topics.length ? topics.join('、') : '未关联主题',
    formTypeHint(detail.form_type),
  ].join(' · ')
})

/** 「需要填写的内容」里的填写方式：矩阵要报行列数，其余就是控件类型。 */
function fieldShape(field: FormFieldDef): string {
  if (field.field_type === 'matrix') {
    const options = field.options ?? {}
    const rows = Array.isArray(options.rows) ? options.rows.length : 0
    const columns = Array.isArray(options.columns) ? options.columns.length : 0
    return `矩阵（${rows} 行 × ${columns} 列）`
  }
  return fieldTypeLabel(field.field_type)
}

/** 字段的填写提示（`options.ui_hint`）；这是给填写人看的，不是字段标题。 */
function fieldHint(field: FormFieldDef): string {
  const value = (field.options ?? {}).ui_hint
  return typeof value === 'string' ? value.trim() : ''
}

/** 预览用的空内容：表单渲染器只读展示，不需要任何数据。 */
const PREVIEW_CONTENT = null

function releasePreviewPdf(): void {
  if (previewPdfUrl.value) URL.revokeObjectURL(previewPdfUrl.value)
  previewPdfUrl.value = ''
}

function closePreview(): void {
  releasePreviewPdf()
  previewPdfError.value = ''
  previewDetail.value = null
  previewForm.value = null
}

async function openPreview(row: FormDef): Promise<void> {
  previewVisible.value = true
  previewLoading.value = true
  previewForm.value = row
  previewDetail.value = null
  previewPdfError.value = ''
  releasePreviewPdf()
  try {
    previewDetail.value = await fetchFormDetail(row.id)
    const pdf = await fetchFormEmptyPdf(row.id)
    previewPdfUrl.value = URL.createObjectURL(pdf)
  } catch (err) {
    // 没装 LibreOffice / 后端转换失败时不该给红条：下方还有在线表单结构可看
    previewPdfError.value = err instanceof Error ? err.message : '暂时无法生成空白表 PDF'
  } finally {
    previewLoading.value = false
  }
}

onBeforeUnmount(closePreview)

/* ------------------------------------------------------------ 表格配置（2026-11-18） */

/**
 * 表号 / 表名 / 类型三项可改；「删除」是**停用**（软删），历史档案与材料照旧可读。
 *
 * 表号在界面上是一串（`S9-1`），拆成 `theme_code` + `theme_seq` 是后端的事 ——
 * 前端不拼也不猜，填错格式由后端 400 打回来。
 */
const formDialogVisible = ref(false)
const formDialogMode = ref<'create' | 'edit'>('create')
const formDialogSaving = ref(false)
const formDialog = reactive({
  id: 0,
  display_no: '',
  name: '',
  form_type: 'repeating',
})

function openCreateForm(): void {
  formDialogMode.value = 'create'
  formDialog.id = 0
  formDialog.display_no = ''
  formDialog.name = ''
  formDialog.form_type = 'repeating'
  formDialogVisible.value = true
}

function openEditForm(row: FormDef): void {
  formDialogMode.value = 'edit'
  formDialog.id = row.id
  formDialog.display_no = row.display_no ?? row.form_no
  formDialog.name = row.name
  formDialog.form_type = row.form_type
  formDialogVisible.value = true
}

async function saveFormDialog(): Promise<void> {
  const displayNo = formDialog.display_no.trim()
  const name = formDialog.name.trim()
  if (!displayNo || !name) {
    ElMessage.warning('表号与表名都不能为空')
    return
  }
  formDialogSaving.value = true
  try {
    if (formDialogMode.value === 'create') {
      await createForm({ display_no: displayNo, name, form_type: formDialog.form_type })
      ElMessage.success('表格已新增')
    } else {
      await updateForm(formDialog.id, {
        display_no: displayNo,
        name,
        form_type: formDialog.form_type,
      })
      ElMessage.success('表格已更新')
    }
    formDialogVisible.value = false
    await loadForms()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '保存表格失败')
  } finally {
    formDialogSaving.value = false
  }
}

/** 停用（软删）：先确认再做 —— 停用后目录里看不到，但历史档案不受影响。 */
async function onDeactivate(row: FormDef): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `停用后「${row.display_no ?? row.form_no} ${row.name}」不再出现在表格目录里，` +
        '已归档的档案与已填写的材料不受影响。之后可在「含已停用」里重新启用。',
      '停用表格',
      { type: 'warning', confirmButtonText: '停用', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    await deactivateForm(row.id)
    ElMessage.success('表格已停用')
    await loadForms()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '停用表格失败')
  }
}

async function onActivate(row: FormDef): Promise<void> {
  try {
    await updateForm(row.id, { status: 1 })
    ElMessage.success('表格已启用')
    await loadForms()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '启用表格失败')
  }
}

onMounted(() => {
  void loadForms()
})
</script>

<template>
  <div class="tams-page">
    <el-card shadow="never" class="tams-card">
      <template #header>配置中心</template>
      <el-tabs v-model="activeTab">
        <!-- 2026-09-30：角色权限 / 审核授权 由「组织与权限」迁入配置中心 -->
        <el-tab-pane v-if="canRoles" label="角色权限" name="roles">
          <RolesView />
        </el-tab-pane>
        <el-tab-pane v-if="canGrants" label="审核授权" name="grants">
          <ReviewGrantsView />
        </el-tab-pane>

        <!--
          2026-11-18：页签「表格库」→「表格配置」——
          从只读目录改成可维护：表号 / 表名 / 类型可增删改（`form:manage`）。
          教研室管理员只有 `form:view`，看到的是同一张表但没有编辑入口。
        -->
        <el-tab-pane v-if="canForms" label="表格配置" name="forms">
          <div class="forms-toolbar">
            <el-input
              v-model="keyword"
              placeholder="栏目编号 T01 / 表号 S1-1 / 表名"
              clearable
              style="width: 260px"
              @keyup.enter="loadForms"
            />
            <el-button type="primary" @click="loadForms">查询</el-button>
            <el-button plain size="small" @click="toggleAllGroups(true)">展开全部</el-button>
            <el-button plain size="small" @click="toggleAllGroups(false)">收起全部</el-button>
            <el-checkbox
              v-if="canManageForms"
              v-model="showInactive"
              size="small"
              @change="loadForms"
            >
              含已停用
            </el-checkbox>
            <el-button v-if="canManageForms" type="primary" plain @click="openCreateForm">
              新增表格
            </el-button>
            <span class="hint">
              共 {{ forms.length }} 张表 / {{ formGroups.length }} 个档案条目（一个条目一个折叠区）
            </span>
          </div>
          <!--
            2026-11-18：**一个叶栏目一个折叠区**（T01 发展史 ▼ → 该栏目的表 …），
            81 个档案条目全部列出，没有表格的也占位（「暂无表格」），一目了然。
          -->
          <el-collapse v-model="expandedGroups" class="form-collapse">
            <el-collapse-item v-for="group in formGroups" :key="group.code" :name="group.code">
              <template #title>
                <span class="form-group-title">
                  {{ group.title
                  }}<template v-if="group.entryMode !== 'UPLOAD'">
                    （{{ group.forms.length }} 张）</template
                  >
                </span>
                <!--
                  2026-11-19：栏目填报类型标签。用户清单把每个条目定为
                  文件上传 / 表格 / 自动计算，这里让「这条该传 word 还是该填表」在页面上一眼可见。
                -->
                <el-tag
                  v-if="group.entryMode"
                  size="small"
                  :type="entryModeTagType(group.entryMode)"
                  effect="plain"
                  class="entry-mode-tag"
                >
                  {{ ENTRY_MODE_LABELS[group.entryMode] }}
                </el-tag>
                <el-tag
                  v-if="group.needsEvidence"
                  size="small"
                  type="warning"
                  effect="plain"
                  class="entry-mode-tag"
                >
                  需佐证材料
                </el-tag>
                <span
                  v-if="group.entryMode && group.entryMode !== 'UPLOAD' && !group.forms.length"
                  class="entry-mode-hint"
                >
                  尚未配置在线表格，该条目暂时只能传附件
                </span>
                <!-- 2026-11-19：空白表 word 模板（源表原版式），文件上传类靠它下发 -->
                <el-button
                  v-if="group.hasTemplate"
                  link
                  type="primary"
                  size="small"
                  class="entry-mode-tag"
                  @click.stop="onDownloadTemplate(group)"
                >
                  下载 word 模板
                </el-button>
              </template>
              <el-table
                v-if="group.forms.length"
                v-loading="loading"
                :data="group.forms"
                size="small"
                border
              >
                <!-- 主编号是后端给的 display_no（S1-1）；旧 form_no 只作内部兼容 -->
                <el-table-column prop="display_no" label="表号" width="110" />
                <el-table-column label="表名" min-width="240" show-overflow-tooltip>
                  <template #default="{ row }">
                    <span>{{ row.name }}</span>
                    <el-tag
                      v-if="row.status === 0"
                      size="small"
                      type="info"
                      effect="plain"
                      style="margin-left: 8px"
                    >
                      已停用
                    </el-tag>
                  </template>
                </el-table-column>
                <!-- 2026-11-19：主题列 —— 由栏目顶层分类自动带出，不再逐表勾选 -->
                <el-table-column label="主题" width="160">
                  <template #default="{ row }">{{ topicLabelOf(row) }}</template>
                </el-table-column>
                <el-table-column label="类型" width="140">
                  <template #default="{ row }">{{ formTypeLabel(row.form_type) }}</template>
                </el-table-column>
                <el-table-column label="操作" :width="canManageForms ? 190 : 110" fixed="right">
                  <template #default="{ row }">
                    <el-button link type="primary" @click="openPreview(row)">预览</el-button>
                    <template v-if="canManageForms">
                      <el-button link type="primary" @click="openEditForm(row)">编辑</el-button>
                      <el-button
                        v-if="row.status === 1"
                        link
                        type="danger"
                        @click="onDeactivate(row)"
                      >
                        停用
                      </el-button>
                      <el-button v-else link type="primary" @click="onActivate(row)">
                        启用
                      </el-button>
                    </template>
                  </template>
                </el-table-column>
              </el-table>
              <!-- 2026-11-18：叶栏目没有表格时也占位，让用户知道这条档案条目存在 -->
              <el-empty
                v-else
                :description="
                  group.entryMode === 'UPLOAD'
                    ? '该条目按「文件上传」维护：下载 word 模板 → 老师填写 → 上传归档'
                    : '暂无表格'
                "
                :image-size="40"
                style="padding: 8px 0"
              >
                <el-button
                  v-if="group.hasTemplate"
                  type="primary"
                  plain
                  size="small"
                  @click.stop="onDownloadTemplate(group)"
                >
                  下载 word 模板
                </el-button>
              </el-empty>
            </el-collapse-item>
          </el-collapse>
          <el-empty v-if="!formGroups.length" description="没有匹配的表格" :image-size="60" />

          <el-dialog
            v-model="previewVisible"
            class="tams-simsun"
            :title="previewTitle"
            width="900px"
            @closed="closePreview"
          >
            <div v-loading="previewLoading" class="preview-body">
              <template v-if="previewDetail">
                <p class="preview-subtitle">{{ previewSubtitle }}</p>

                <div class="preview-section-head">
                  <div class="preview-section-title">空白表样式</div>
                  <span class="preview-paper-badge">A4 纸</span>
                </div>
                <iframe
                  v-if="previewPdfUrl"
                  :src="previewPdfUrl"
                  class="form-preview-frame"
                  title="空白表 PDF 预览"
                />
                <p v-else class="preview-note">
                  {{ previewPdfError ? '暂时无法生成空白表 PDF，下方可查看在线表单结构。' : '暂无空白表 PDF' }}
                </p>

                <div class="preview-section-title">在线表单</div>
                <div class="preview-form">
                  <FormRenderer
                    :fields="previewDetail.fields"
                    :form-type="previewDetail.form_type"
                    :model-value="PREVIEW_CONTENT"
                    :editable="false"
                    preview
                  />
                </div>

                <div class="preview-section-title">需要填写的内容</div>
                <el-table :data="previewDetail.fields" size="small" border max-height="320">
                  <el-table-column type="index" label="序号" width="64" align="center" />
                  <el-table-column
                    prop="label"
                    label="名称"
                    min-width="170"
                    show-overflow-tooltip
                  />
                  <el-table-column label="填写方式" width="150">
                    <template #default="{ row }">{{ fieldShape(row) }}</template>
                  </el-table-column>
                  <el-table-column label="提示" min-width="240">
                    <template #default="{ row }">
                      <span v-if="fieldHint(row)">{{ fieldHint(row) }}</span>
                      <span v-else class="hint">—</span>
                    </template>
                  </el-table-column>
                </el-table>
                <el-empty
                  v-if="previewDetail.fields.length === 0"
                  description="该表暂无字段定义"
                  :image-size="70"
                />
              </template>
            </div>
            <template #footer>
              <el-button @click="previewVisible = false">关闭</el-button>
            </template>
          </el-dialog>


          <!-- 2026-11-18 表格配置：新增 / 编辑（表号、表名、类型） -->
          <AppFormDialog
            v-model="formDialogVisible"
            :title="formDialogMode === 'create' ? '新增表格' : '编辑表格'"
            width="480px"
          >
            <el-form label-width="72px">
              <el-form-item label="表号" required>
                <el-input
                  v-model="formDialog.display_no"
                  placeholder="如 S9-1 或 T99"
                  maxlength="20"
                />
                <p class="hint" style="margin: 4px 0 0">
                  S9-1 = 主题 S9 的第 1 张；不归属主题的表用 T99 这种形态。
                  表号不能与已有重复。
                </p>
              </el-form-item>
              <el-form-item label="表名" required>
                <el-input v-model="formDialog.name" maxlength="100" show-word-limit />
              </el-form-item>
              <el-form-item label="类型">
                <el-select v-model="formDialog.form_type" style="width: 100%">
                  <el-option
                    v-for="(label, value) in FORM_TYPE_LABELS"
                    :key="value"
                    :label="label"
                    :value="value"
                  />
                </el-select>
                <p class="hint" style="margin: 4px 0 0">
                  {{ formTypeHint(formDialog.form_type) }}。新增的表还没有字段定义，
                  在「预览」里会提示「暂无字段定义」——字段要配模板版本，不在这一页做。
                </p>
              </el-form-item>
            </el-form>
            <template #footer>
              <el-button @click="formDialogVisible = false">取消</el-button>
              <el-button type="primary" :loading="formDialogSaving" @click="saveFormDialog">
                保存
              </el-button>
            </template>
          </AppFormDialog>
        </el-tab-pane>

        <el-tab-pane v-if="canYears" label="学年与周期" name="years">
          <AcademicYearsView />
        </el-tab-pane>
      </el-tabs>
    </el-card>
  </div>
</template>

<style scoped>
/* 2026-11-19：折叠标题里的「填报类型」标签与提示 */
.entry-mode-tag {
  margin-left: 8px;
}

.entry-mode-hint {
  margin-left: 8px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.forms-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.hint {
  color: #909399;
  font-size: 12px;
}

.preview-body {
  min-height: 160px;
}

/* 顶部一行：表号 · 主题 · 结构说明（Phase 173 起不再用 el-descriptions 摊技术字段） */
.preview-subtitle {
  margin: 0 0 4px;
  color: #606266;
  font-size: 13px;
}

.preview-note {
  margin: 0;
  padding: 12px 14px;
  border: 1px dashed #dcdfe6;
  border-radius: 4px;
  color: #909399;
  font-size: 13px;
}

.preview-form {
  padding: 12px 14px;
  border: 1px solid #e4e7ed;
  border-radius: 4px;
}

.preview-section-title {
  margin: 14px 0 8px;
  font-weight: 600;
}

.preview-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.preview-section-head .preview-section-title {
  margin-bottom: 8px;
}

.preview-paper-badge {
  margin-bottom: 8px;
  padding: 2px 8px;
  border: 1px solid #c8d6ee;
  border-radius: 999px;
  background: #f3f7ff;
  color: #46689c;
  font-size: 12px;
  line-height: 20px;
}

.form-preview-frame {
  width: 100%;
  height: 520px;
  border: 1px solid #dcdfe6;
  border-radius: 4px;
  background: #fff;
}
</style>
