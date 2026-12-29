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
  purgeForm,
  replaceFormFields,
  updateForm,
  type FormDef,
  type FormDetail,
  type FormFieldDef,
} from '@/api/forms'
import {
  fetchCategoryTree,
  updateCategory,
  deleteCategory,
  type CategoryNode,
  type EntryMode,
  downloadCategoryTemplate,
} from '@/api/business'
import { saveBlob } from '@/utils/download'
import { natCompare, themeNoOf } from '@/utils/naturalSort'
import { clampPage, slicePage } from '@/utils/tablePager'
import { useAuthStore } from '@/stores/auth'
import AcademicYearsView from '@/views/AcademicYearsView.vue'
import RolesView from '@/views/RolesView.vue'
import ReviewGrantsView from '@/views/ReviewGrantsView.vue'
import { notifyError } from '@/utils/notify'
import { setCategoryStatus } from '@/api/admin'
import AppFormDialog from '@/components/AppFormDialog.vue'
import TablePager from '@/components/TablePager.vue'
import FormRenderer from '@/components/FormRenderer.vue'
import { usePagedRows } from '@/composables/usePagedRows'
import { orderFromElement, type SortChangeEvent } from '@/composables/useTableSort'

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
/** 删条目看 `archive_category:delete`（院系管理员也有）。 */
const canUpdateCategory = computed(() => authStore.hasPermission('archive_category:update'))

const canDeleteCategory = computed(() => authStore.hasPermission('archive_category:delete'))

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
function formMatchesKeyword(form: FormDef, kw: string): boolean {
  return [form.display_no ?? '', form.theme_code ?? '', form.form_no, form.name]
    .join(' ')
    .toLowerCase()
    .includes(kw)
}

const filteredForms = computed<FormDef[]>(() => {
  const kw = keyword.value.trim().toLowerCase()
  if (!kw) return forms.value
  return forms.value.filter((form) => formMatchesKeyword(form, kw))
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

async function loadLeafCategories(force = false): Promise<void> {
  // Phase 291：`force=true` 用于"刚把条目从文件上传改成填表"之后——栏目树是缓存的，
  // 不强制重拉的话组里那张新表会被 `entryMode === 'UPLOAD'` 的分支跳过，看着像没建成。
  if (!force && leafCategories.value.length > 0) return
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
      /** Phase 293：栏目自身启停（停用 = 不再出现在目录/学年任务，档案还在） */
      status: number
    }
  >()

  // 先预填全部叶栏目（保证每条都出现，哪怕 0 张表）
  // Phase 293：**停用的条目默认不列**（与停用的表同一开关「含已停用」）
  for (const cat of leafCategories.value) {
    if (!showInactive.value && Number(cat.status ?? 1) === 0) continue
    groups.set(cat.code, {
      code: cat.code,
      title: `${cat.code} ${cat.name}`,
      forms: [],
      catId: cat.id,
      // 2026-11-19：栏目填报类型 —— 决定这个条目该传 word 还是在线填表
      entryMode: cat.entry_mode ?? 'FORM',
      needsEvidence: Boolean(cat.needs_evidence),
      hasTemplate: Boolean(cat.has_template),
      status: Number(cat.status ?? 1),
    })
  }

  // 再把表塞进对应栏目。
  //
  // Phase 283（2026-12-03 用户反馈「表格配置里看不到」）：原来搜索只过滤"表"，
  // 81 个栏目组**照样全列**——搜 `S4-1` 得到 80 个空组 + 1 个有表组，用户根本找不到。
  // 现在：
  //   · 搜到**栏目编号/名称**（如 `T23`）→ 这一组挂上它的**全部**表（搜的是栏目，不是表名）；
  //   · 否则按表命中过滤；搜完只保留"命中的栏目"和"有命中表的栏目"。
  const kw = keyword.value.trim().toLowerCase()
  const matchedGroupCodes = new Set<string>()
  if (kw) {
    for (const group of groups.values()) {
      if (
        group.code.toLowerCase().includes(kw) ||
        group.title.toLowerCase().includes(kw)
      ) {
        matchedGroupCodes.add(group.code)
      }
    }
  }

  const candidates = kw ? forms.value : filteredForms.value
  for (const form of candidates) {
    const catId = form.category_id
    const cat = leafCategories.value.find((c) => c.id === catId)
    if (cat) {
      const group = groups.get(cat.code)!
      // 2026-11-19（Phase 223）：**文件上传类不列在线表格**。
      // 用户裁定「文件上传 = 老师传 word」，条目下面还挂一张表（历史演示表）会让人以为类型错了；
      // 这类条目只留 word 模板入口。表本身在库里保留（多为停用的历史演示表），不删数据。
      if (group.entryMode === 'UPLOAD') continue
      // 有关键词时：栏目整体命中 → 全挂；否则只挂命中的表
      if (kw && !matchedGroupCodes.has(cat.code) && !formMatchesKeyword(form, kw)) continue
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
          status: 1,
        }
        groups.set('__unclassified__', un)
      }
      if (kw && !formMatchesKeyword(form, kw)) continue
      un!.forms.push(form)
    }
  }

  const sorted = [...groups.values()].sort((a, b) => {
    if (a.code === '__unclassified__') return 1
    if (b.code === '__unclassified__') return -1
    return natCompare(a.code, b.code)
  })
  if (!kw) return sorted
  // 搜索时只留"命中栏目"与"有命中表的栏目"，避免 80 个空组把结果埋掉
  return sorted.filter((group) => group.forms.length > 0 || matchedGroupCodes.has(group.code))
})

/**
 * Phase 48：折叠展开状态 —— **一个主题一个折叠区**，不把所有主题所有表一次铺开。
/**
 * 2026-11-18：81 个叶栏目全列出后，**默认只展开有表格的栏目**——
 * 空栏目占位但不展开，不然一进来就是 81 个折叠区的长列表，找不到重点。
 * 搜索命中时展开所有命中的栏目；「展开全部」按钮仍然能一把拉开 81 个。
 */
/**
 * 栏目组分页（Phase 289，2026-12-03 用户口径「做分页每页默认显示10条」）。
 *
 * 81 个档案条目 = 81 个折叠区，一屏滚不到头。这里按**栏目组**分页，默认 **10 组/页**
 * （全站表格口径是 20，所以走 `TablePager` 的受控模式，不污染别处的「N 条/页」记忆）。
 */
/**
 * Phase 299（2026-12-03 用户口径）：条目的「编辑 / 停用 / 删除」从每组标题移到**工具栏**，
 * 作用对象由组标题上的**单选框**决定（一次只能选一条）。
 */
const selectedGroupCode = ref('')

const selectedGroup = computed(() => {
  if (!selectedGroupCode.value) return null
  return formGroups.value.find((group) => group.code === selectedGroupCode.value) ?? null
})

function selectGroup(code: string): void {
  // 再点一次取消选择（单选框的常规手感）
  selectedGroupCode.value = selectedGroupCode.value === code ? '' : code
}

const groupPage = ref(1)
const groupPageSize = ref(10)
const GROUP_PAGE_SIZES = [10, 20, 50] as const

const pagedGroups = computed(() =>
  slicePage(formGroups.value, groupPage.value, groupPageSize.value),
)

/** Phase 348：分组内表格列头排序（每个分组各自全量排序，不受其它分组影响）。 */
const formSortProp = ref<string | null>(null)
const formSortOrder = ref<'asc' | 'desc'>('asc')
function onFormSortChange({ prop, order }: SortChangeEvent): void {
  const normalized = orderFromElement(order)
  formSortProp.value = normalized ? prop : null
  if (normalized) formSortOrder.value = normalized
}
function sortedFormsOf(group: { forms: FormDef[] }): FormDef[] {
  if (!formSortProp.value) return group.forms
  const key = formSortProp.value
  const dir = formSortOrder.value === 'asc' ? 1 : -1
  const get = (row: FormDef): unknown => {
    if (key === 'display_no') return row.display_no
    if (key === 'name') return row.name
    if (key === 'form_type') return formTypeLabel(row.form_type)
    if (key === 'topic') return topicLabelOf(row)
    return (row as unknown as Record<string, unknown>)[key]
  }
  return [...group.forms].sort((a, b) => {
    const av = get(a)
    const bv = get(b)
    if (typeof av === 'number' && typeof bv === 'number') return (av - bv) * dir
    return String(av ?? '').localeCompare(String(bv ?? ''), 'zh-Hans-CN', { numeric: true }) * dir
  })
}

// 换关键词 / 收起已停用 / 组数变化 → 页码夹回范围内
watch(
  () => [formGroups.value.length, keyword.value, showInactive.value],
  () => {
    groupPage.value = clampPage(groupPage.value, formGroups.value.length, groupPageSize.value)
  },
)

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


/**
 * 空条目的提示文案（Phase 336）：
 * 文件上传类**有模板**才说"下载 word 模板"，没有模板（如新建的 T34）就直说"直接上传文档"，
 * 否则页面上写着"下载模板"、按钮却不存在。
 */
function groupEmptyHint(group: { entryMode: string | null; hasTemplate: boolean }): string {
  if (group.entryMode !== 'UPLOAD') return '暂无表格'
  return group.hasTemplate
    ? '该条目按「文件上传」维护：下载 word 模板 → 老师填写 → 上传归档'
    : '该条目按「文件上传」维护：老师直接上传文档即可'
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
const { page: previewFieldPage, pageRows: previewFieldPageRows } = usePagedRows(
  () => previewDetail.value?.fields ?? [],
)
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
  /** Phase 291：这次建的表挂到哪个条目（0 = 未归类） */
  categoryId: 0,
  /** 该条目原来是「文件上传」→ 建完表要顺手改成「填表」 */
  upgradeCategoryFromUpload: false,
})

function openCreateForm(): void {
  formDialogMode.value = 'create'
  formDialog.id = 0
  formDialog.display_no = ''
  formDialog.name = ''
  formDialog.form_type = 'repeating'
  formDialog.categoryId = 0
  formDialog.upgradeCategoryFromUpload = false
  formDialogVisible.value = true
}

/**
 * Phase 291（2026-12-03 用户口径「表格51这种怎么增删改查？」）：
 * 「文件上传」类条目原来**没有建表入口** —— 组标题上只有「下载 word 模板」。
 * 这里给每个条目加「+ 新增表格」：建表时挂到该栏目，并把填报类型从 UPLOAD 改成 FORM
 * （不改的话那张表不会被渲染，用户会以为没建成）。
 */
function openCreateFormFor(group: { catId: number | null; code: string; title: string; entryMode: string | null }): void {
  openCreateForm()
  formDialog.categoryId = group.catId ?? 0
  formDialog.upgradeCategoryFromUpload = group.entryMode === 'UPLOAD'
  // 表号预填「条目编号-1」：T51 → T51-1（纯数字/带字母都能被后端解析）
  formDialog.display_no = group.code ? `${group.code}-1` : ''
  formDialog.name = ''
}

function openEditForm(row: FormDef): void {
  formDialogMode.value = 'edit'
  formDialog.id = row.id
  formDialog.display_no = row.display_no ?? row.form_no
  formDialog.name = row.name
  formDialog.form_type = row.form_type
  formDialogVisible.value = true
}

/**
 * 把「表号 + 表名」粘错的常见情形就地拆开（Phase 281 / 288）。
 *
 * 两种粘贴习惯都会出现：
 * - 整串粘进**表号**：`S2-3 师资队伍` → 表号 S2-3、表名 师资队伍；
 * - 整串粘进**表名**：`14-3 青年教师岗位培训情况` → 表号 14-3、表名 青年教师岗位培训情况
 *   （用户 2026-12-03 就这么填的：表号停在上一张的 `14-2`，表名里塞了 `14-3 …`，一存就撞号）。
 */
function normalizeFormNoAndName(): void {
  const noPattern = /^([A-Za-z]*\d+(?:-\d+)?)\s+(\S.*)$/
  const displayNo = formDialog.display_no.trim()
  const name = formDialog.name.trim()

  const inName = name.match(noPattern)
  if (inName && (!displayNo || displayNo === inName[1])) {
    formDialog.display_no = inName[1]
    formDialog.name = inName[2].trim()
  }

  const inNo = formDialog.display_no.trim().match(noPattern)
  if (inNo) {
    formDialog.display_no = inNo[1]
    if (!formDialog.name.trim()) formDialog.name = inNo[2].trim()
  }

  // 表名开头重复了一遍表号（`14-3 14-3 xxx` 之类）→ 去掉前缀
  const finalNo = formDialog.display_no.trim()
  const finalName = formDialog.name.trim()
  if (finalNo && finalName.startsWith(finalNo)) {
    formDialog.name = finalName.slice(finalNo.length).trim()
  }
}

async function saveFormDialog(): Promise<void> {
  normalizeFormNoAndName()
  const displayNo = formDialog.display_no.trim()
  const name = formDialog.name.trim()
  if (!displayNo || !name) {
    ElMessage.warning('表号与表名都不能为空')
    return
  }
  formDialogSaving.value = true
  try {
    if (formDialogMode.value === 'create') {
      const created = await createForm({
        display_no: displayNo,
        name,
        form_type: formDialog.form_type,
        category_id: formDialog.categoryId || undefined,
      })
      if (formDialog.upgradeCategoryFromUpload && formDialog.categoryId) {
        // 建完表但这个条目还是「文件上传」→ 表不会被渲染，顺手切成填表
        await updateCategory(formDialog.categoryId, { entry_mode: 'FORM' })
        ElMessage.info('已把该条目的填报类型改为「填表」')
        await loadLeafCategories(true)
      }
      void created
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
/**
 * 物理删除（Phase 290）：和「停用」的区别 —— 停用只是从目录里收起来，历史档案照旧可读；
 * 删除是真删（表 + 版本 + 字段）。被引用过就删不掉，后端会回 409。
 */
/**
 * 删除整个「档案条目」（Phase 292，2026-12-03 用户反馈「没找到删除」）。
 *
 * 之前只有「表格行」能删，条目本身（尤其文件上传类、或不再用的 T30/T51）在界面上删不掉。
 * 后端 `DELETE /archive-categories/{id}` 是软删，且**被档案/任务/子栏目引用时直接 409**。
 */
/** 停用 / 启用条目（Phase 293）：停用后条目不再出现在目录与学年任务，**档案一条不动**。 */
async function onToggleGroupStatus(group: { catId: number | null; title: string; status: number }): Promise<void> {
  if (!group.catId) return
  const nextStatus = group.status === 1 ? 0 : 1
  try {
    await ElMessageBox.confirm(
      nextStatus === 0
        ? `停用档案条目「${group.title}」？停用后它不再出现在表格配置与学年任务里，「已有档案与材料不受影响」，随时可以启用回来。`
        : `启用档案条目「${group.title}」？`,
      nextStatus === 0 ? '停用条目' : '启用条目',
      { type: 'warning', confirmButtonText: nextStatus === 0 ? '停用' : '启用', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    await setCategoryStatus(group.catId, nextStatus)
    ElMessage.success(nextStatus === 0 ? '条目已停用' : '条目已启用')
    await loadLeafCategories(true)
    await loadForms()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '操作失败')
  }
}

/* ---------------------------------------------------------------- 条目（名称 / 填报类型） */

/**
 * Phase 295（2026-12-03 用户口径「现在需要修改表格类型和名称」）：
 * 之前条目只能停用/删除，改不了**名称**与**填报类型**（填表 / 文件上传）。
 * 现在组标题「编辑条目」→ 改完立刻生效（填报类型会决定这个条目在学年任务里铺的是表还是上传口）。
 */
const groupDialogVisible = ref(false)
const groupDialogSaving = ref(false)
const groupDialog = reactive({
  catId: 0,
  code: '',
  name: '',
  entryMode: 'FORM' as EntryMode,
  forms: 0,
})

function openEditGroup(group: { catId: number | null; code: string; title: string; entryMode: EntryMode | null; forms: { length: number } }): void {
  if (!group.catId) return
  groupDialog.catId = group.catId
  groupDialog.code = group.code
  groupDialog.name = group.title.replace(/^[A-Za-z0-9-]+\s*/, '').trim()
  groupDialog.entryMode = (group.entryMode ?? 'FORM') as EntryMode
  groupDialog.forms = group.forms.length
  groupDialogVisible.value = true
}

async function saveEditGroup(): Promise<void> {
  if (!groupDialog.name.trim()) {
    ElMessage.warning('条目名称不能为空')
    return
  }
  if (groupDialog.entryMode === 'FORM' && groupDialog.forms === 0) {
    ElMessage.warning('改成「填表」前请先给这个条目建一张表（组标题的「+ 新增表格」）')
    return
  }
  groupDialogSaving.value = true
  try {
    await updateCategory(groupDialog.catId, {
      name: groupDialog.name.trim(),
      entry_mode: groupDialog.entryMode,
    })
    ElMessage.success('条目已更新')
    groupDialogVisible.value = false
    await loadLeafCategories(true)
    await loadForms()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '保存失败')
  } finally {
    groupDialogSaving.value = false
  }
}

async function onDeleteGroup(group: { catId: number | null; code: string; title: string; forms: { length: number } }): Promise<void> {
  if (!group.catId) return
  try {
    await ElMessageBox.confirm(
      `删除档案条目「${group.title}」？删除后该条目不再出现在表格配置与学年任务里，` +
        '已有档案与材料不受影响。',
      '删除条目',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    await deleteCategory(group.catId)
    ElMessage.success('条目已删除')
    selectedGroupCode.value = '' // 选中的那条没了，清掉选择
    await loadLeafCategories(true)
    await loadForms()
  } catch (err) {
    // Phase 293（用户截图里那条红提示）：被档案/任务引用的条目后端会 409。
    // 「不想再用」应当**停用**（档案一条不动），而不是硬删数据。
    const message = err instanceof Error ? err.message : '删除失败'
    if (message.includes('引用')) {
      try {
        await ElMessageBox.confirm(
          `${message}。要在保留档案的前提下把它从目录里收起来吗？` +
            '停用后不再出现在表格配置与学年任务，随时可以启用回来。',
          '改为停用',
          { type: 'info', confirmButtonText: '停用条目', cancelButtonText: '取消' },
        )
      } catch {
        return
      }
      try {
        await setCategoryStatus(group.catId, 0)
        ElMessage.success('条目已停用（档案保留）')
        await loadLeafCategories(true)
        await loadForms()
      } catch (e) {
        notifyError(e instanceof Error ? e.message : '停用失败')
      }
      return
    }
    notifyError(message)
  }
}

/* ---------------------------------------------------------------- 字段（表结构） */

/**
 * Phase 294（2026-12-03 用户口径「如何修改表格，如表39」）：
 * 之前这里只能改**表号 / 表名 / 类型**，改不了"表格里有哪些列"。现在补上：
 * 行内「字段」→ 逐列改名称/类型/必填、增删列 → 保存。
 * ⚠️ 保存不是就地改，后端会**生成新版本**（`version_no+1`），旧数据完全不受影响。
 */
const fieldsDialogVisible = ref(false)
const fieldsSaving = ref(false)
const fieldsTarget = ref<FormDef | null>(null)
const fieldRows = ref<{ key: string; label: string; field_type: string; required: boolean }[]>([])
const { page: fieldRowsPage, pageRows: fieldPageRows } = usePagedRows(fieldRows)

const FIELD_TYPE_OPTIONS = [
  { value: 'text', label: '单行文本' },
  { value: 'textarea', label: '多行文本' },
  { value: 'number', label: '数字' },
  { value: 'date', label: '日期' },
  { value: 'select', label: '下拉选择' },
  { value: 'attachment', label: '附件' },
  { value: 'table', label: '明细表' },
] as const

async function openFieldsDialog(row: FormDef): Promise<void> {
  fieldsTarget.value = row
  fieldRows.value = []
  fieldsDialogVisible.value = true
  try {
    const detail = await fetchFormDetail(row.id)
    fieldRows.value = (detail.fields ?? []).map((field) => ({
      key: field.key,
      label: field.label,
      field_type: field.field_type,
      required: Boolean(field.required),
    }))
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '字段加载失败')
  }
}

function addFieldRow(): void {
  fieldRows.value.push({ key: '', label: '', field_type: 'text', required: false })
}

function removeFieldRow(index: number): void {
  fieldRows.value.splice(index, 1)
}

async function saveFieldsDialog(): Promise<void> {
  if (!fieldsTarget.value) return
  const rows = fieldRows.value.filter((row) => row.label.trim())
  if (!rows.length) {
    ElMessage.warning('至少要有一列（列名不能为空）')
    return
  }
  fieldsSaving.value = true
  try {
    const detail = await replaceFormFields(
      fieldsTarget.value.id,
      rows.map((row) => ({
        key: row.key || undefined,
        label: row.label.trim(),
        field_type: row.field_type,
        required: row.required,
      })),
    )
    ElMessage.success(`字段已保存，生成新版本 v${detail.version?.version_no ?? ''}`)
    fieldsDialogVisible.value = false
    await loadForms()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '保存字段失败')
  } finally {
    fieldsSaving.value = false
  }
}

async function onPurge(row: FormDef): Promise<void> {
  const label = `${row.display_no ?? row.form_no} ${row.name}`
  try {
    await ElMessageBox.confirm(
      `永久删除表格「${label}」？表、全部版本与字段都会被删掉，「不可恢复」。` +
        '如果这张表已经被档案用过，系统会拒绝并提示改用「停用」。',
      '删除表格',
      {
        type: 'error',
        confirmButtonText: '永久删除',
        cancelButtonText: '取消',
        confirmButtonClass: 'el-button--danger',
      },
    )
  } catch {
    return
  }
  try {
    await purgeForm(row.id)
    ElMessage.success('表格已删除')
    await loadForms()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '删除失败')
  }
}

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
            <!-- Phase 299（用户口径）：条目的编辑/停用/删除搬到工具栏，作用在"单选框选中的那一条"上 -->
            <template v-if="canUpdateCategory">
              <el-button
                size="small"
                plain
                :disabled="!selectedGroup"
                @click="selectedGroup && openEditGroup(selectedGroup)"
              >
                编辑条目
              </el-button>
              <el-button
                size="small"
                plain
                :disabled="!selectedGroup"
                @click="selectedGroup && onToggleGroupStatus(selectedGroup)"
              >
                {{ selectedGroup?.status === 0 ? '启用条目' : '停用条目' }}
              </el-button>
              <el-button
                size="small"
                plain
                type="danger"
                :disabled="!selectedGroup || !canDeleteCategory"
                @click="selectedGroup && onDeleteGroup(selectedGroup)"
              >
                删除条目
              </el-button>
            </template>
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
          </div>
          <!--
            2026-11-18：**一个叶栏目一个折叠区**（T01 发展史 ▼ → 该栏目的表 …），
            81 个档案条目全部列出，没有表格的也占位（「暂无表格」），一目了然。
          -->
          <el-collapse v-model="expandedGroups" class="form-collapse">
            <el-collapse-item v-for="group in pagedGroups" :key="group.code" :name="group.code">
              <template #title>
                <!-- Phase 299：先选条目，再在工具栏上编辑/停用/删除 -->
                <el-radio
                  v-if="canUpdateCategory && group.catId"
                  :model-value="selectedGroupCode"
                  :value="group.code"
                  class="group-select"
                  size="small"
                  @click.stop
                  @change="selectGroup(group.code)"
                >
                  <span />
                </el-radio>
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
                <el-tag v-if="group.status === 0" size="small" type="info" effect="plain" class="entry-mode-tag">
                  已停用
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
                <!-- Phase 291：每个条目都能直接建表（文件上传类也能，建完自动改成「填表」） -->
                <el-button
                  v-if="canManageForms && group.catId"
                  link
                  type="primary"
                  size="small"
                  class="entry-mode-tag"
                  @click.stop="openCreateFormFor(group)"
                >
                  + 新增表格
                </el-button>
              </template>
              <el-table
                v-if="group.forms.length"
                v-loading="loading"
                :data="sortedFormsOf(group)"
                size="small"
                border
                @sort-change="onFormSortChange"
              >
                <!-- 主编号是后端给的 display_no（S1-1）；旧 form_no 只作内部兼容 -->
                <el-table-column prop="display_no" label="表号" width="110" sortable="custom" />
                <el-table-column prop="name" label="表名" width="300" show-overflow-tooltip sortable="custom">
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
                <el-table-column prop="topic" label="主题" width="160" sortable="custom">
                  <template #default="{ row }">{{ topicLabelOf(row) }}</template>
                </el-table-column>
                <el-table-column prop="form_type" label="类型" width="140" sortable="custom">
                  <template #default="{ row }">{{ formTypeLabel(row.form_type) }}</template>
                </el-table-column>
                <!-- Phase 300（用户口径）：表名列收窄到 300，剩余宽度交给这列吸收，别让表格中途断掉 -->
                <el-table-column min-width="1" />
                <el-table-column label="操作" :width="canManageForms ? 246 : 120" fixed="right">
                  <template #default="{ row }">
                    <el-button link type="primary" @click="openPreview(row)">预览</el-button>
                    <template v-if="canManageForms">
                      <el-button link type="primary" @click="openEditForm(row)">编辑</el-button>
                      <!-- Phase 294：改表结构（列）；保存会生成一个新版本 -->
                      <el-button link type="primary" @click="openFieldsDialog(row)">字段</el-button>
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
                      <!-- Phase 290：真删（仅未被引用的表）；被引用时后端 409，提示改用「停用」 -->
                      <el-button link type="danger" @click="onPurge(row)">删除</el-button>
                    </template>
                  </template>
                </el-table-column>
              </el-table>
              <!-- 2026-11-18：叶栏目没有表格时也占位，让用户知道这条档案条目存在 -->
              <el-empty
                v-else
                :description="groupEmptyHint(group)"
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
          <TablePager
            :page="groupPage"
            :total="formGroups.length"
            :page-size="groupPageSize"
            :options="GROUP_PAGE_SIZES"
            @update:page="groupPage = $event"
            @update:page-size="groupPageSize = $event"
          />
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
                <el-table :data="previewFieldPageRows" size="small" border max-height="320">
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
                <TablePager
                  v-model:page="previewFieldPage"
                  :total="previewDetail.fields.length"
                />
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

          <!-- Phase 295：改条目名称 / 填报类型 -->
          <AppFormDialog v-model="groupDialogVisible" title="编辑条目" width="520px">
            <el-form label-width="96px">
              <el-form-item label="条目编号">
                <span>{{ groupDialog.code }}</span>
              </el-form-item>
              <el-form-item label="条目名称" required>
                <el-input v-model="groupDialog.name" maxlength="100" show-word-limit />
              </el-form-item>
              <el-form-item label="填报类型">
                <el-radio-group v-model="groupDialog.entryMode">
                  <el-radio value="FORM">填表</el-radio>
                  <el-radio value="UPLOAD">文件上传</el-radio>
                  <el-radio value="AUTO">自动计算</el-radio>
                </el-radio-group>
                <p class="hint" style="margin: 4px 0 0">
                  填表 = 老师在线填；文件上传 = 下载 word 模板填好再传；自动计算 = 由其它表汇总。
                </p>
              </el-form-item>
            </el-form>
            <template #footer>
              <el-button @click="groupDialogVisible = false">取消</el-button>
              <el-button type="primary" :loading="groupDialogSaving" @click="saveEditGroup">
                保存
              </el-button>
            </template>
          </AppFormDialog>

          <!-- Phase 294：改表结构（列） -->
          <AppFormDialog
            v-model="fieldsDialogVisible"
            :title="`修改字段 · ${fieldsTarget?.display_no ?? ''} ${fieldsTarget?.name ?? ''}`"
            width="760px"
          >
            <el-alert
              type="info"
              :closable="false"
              show-icon
              class="mb8"
              title="保存会生成一个新版本：已填写的历史数据不受影响，之后的填报按新结构来。"
            />
            <el-table :data="fieldPageRows" size="small" border empty-text="还没有字段，点下面添加">
              <el-table-column label="列名" min-width="200">
                <template #default="{ row }">
                  <el-input v-model="row.label" placeholder="如 姓名 / 日期 / 内容" maxlength="100" />
                </template>
              </el-table-column>
              <el-table-column label="类型" width="150">
                <template #default="{ row }">
                  <el-select v-model="row.field_type" style="width: 100%">
                    <el-option
                      v-for="option in FIELD_TYPE_OPTIONS"
                      :key="option.value"
                      :label="option.label"
                      :value="option.value"
                    />
                  </el-select>
                </template>
              </el-table-column>
              <el-table-column label="必填" width="80" align="center">
                <template #default="{ row }">
                  <el-checkbox v-model="row.required" />
                </template>
              </el-table-column>
              <el-table-column label="操作" width="80" align="center">
                <template #default="{ row }">
                  <el-button link type="danger" @click="removeFieldRow(fieldRows.indexOf(row))">
                    删除
                  </el-button>
                </template>
              </el-table-column>
            </el-table>
            <TablePager v-model:page="fieldRowsPage" :total="fieldRows.length" />
            <el-button class="mt8" plain @click="addFieldRow">+ 添加一列</el-button>
            <template #footer>
              <el-button @click="fieldsDialogVisible = false">取消</el-button>
              <el-button type="primary" :loading="fieldsSaving" @click="saveFieldsDialog">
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
/* Phase 299：组标题上的"选中"单选框 */
.group-select {
  margin-right: 8px;
  height: auto;
}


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
