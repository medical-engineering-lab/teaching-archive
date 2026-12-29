<script setup lang="ts">
/**
 * 通用表单渲染器（Phase 19）。
 *
 * 按 `archive_form_field` 字段定义动态渲染任意在线表单——**新增一张表 = 配字段，不写死页面**：
 * - 重复表类（`repeating`/`semester_table`）：`content.rows` 动态行表格（新增/删除行）；
 * - 矩阵类（`matrix`）：`content.cells`，键为 `<行>__<列>`（options 提供 columns/rows）；
 * - 其余（doc/rich/composite）：`{key: value}` 逐字段渲染。
 *
 * `editable=false` 时全部只读（任务项 submitted/reviewing/completed 锁定，由后端兜底）。
 * 原则：网页负责好用（如表18-1 学时拆两列），PDF 负责规范（渲染时合并回原版式）。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  computeMatrixCells,
  deleteFieldAttachment,
  downloadFieldAttachment,
  fetchFieldAttachmentBlob,
  matrixCellKey,
  matrixOptions,
  uploadFieldAttachment,
  type FieldAttachmentRef,
  type FormFieldDef,
} from '@/api/forms'
import RichTextField from '@/components/RichTextField.vue'
import TablePager from '@/components/TablePager.vue'
import { clampPage, slicePage, useTablePageSize } from '@/utils/tablePager'
import {
  attachmentRefOf,
  attachmentSizeText,
  contiguousShareGroup,
} from '@/utils/fieldAttachment'
import { usePdfPreview } from '@/composables/usePdfPreview'
import { notifyError } from '@/utils/notify'

const props = defineProps<{
  fields: FormFieldDef[]
  formType: string
  modelValue: Record<string, unknown> | null
  editable: boolean
  /**
   * Phase 241：表单实例 id —— **附件列上传佐证 PDF 必填**。
   * 不传时附件列退化为只读展示（老调用方 / 配置中心预览不受影响）。
   */
  instanceId?: number | null
  /** Phase 173：只读**预览**（配置中心「该表长什么样」）。与 `editable=false` 正交：
   *  后者是"有数据但不能改"，前者是"空表结构长什么样"。 */
  preview?: boolean
}>()

const emit = defineEmits<{ (e: 'update:modelValue', value: Record<string, unknown>): void }>()

const ROW_TABLE_TYPES = ['repeating', 'semester_table']
const isRowTable = computed(() => ROW_TABLE_TYPES.includes(props.formType))
const isPreview = computed(() => props.preview === true)
/** 预览态一律不可编辑；`editable=false` 仍是"已有数据的只读"。 */
const canEdit = computed(() => props.editable && !isPreview.value)

// ------------------------------ 行表格 ---------------------------------- //
type FormRow = Record<string, unknown>
const rows = ref<FormRow[]>([])

function newEmptyRow(): FormRow {
  const row: FormRow = {}
  for (const field of props.fields) row[field.key] = null
  return row
}

function syncRows(): void {
  const current = (props.modelValue?.rows as FormRow[] | undefined) ?? []
  rows.value = current.map((row) => ({ ...newEmptyRow(), ...row }))
}

function emitRows(): void {
  emit('update:modelValue', { rows: withSerials(rows.value) })
}

/**
 * 「序号」列（Phase 230）：`el-table` 本来就有自增行号列，字段配置里再放一个可编辑的
 * 「序号」就是两个序号列并排（截图里两行都填 1，还是错的）。
 *
 * 处理办法：这一列**不进表格**（行号列已经表达它了），但提交时按行号自动写进
 * `content` —— PDF 里「序号」有值，老师也没机会填错。
 */
/**
 * 「序号」这类字段（Phase 230 定案，Phase 253 扩到单行表）。
 *
 * ⚠️ 按 **label** 匹配（不是 key）：表 7 叫 `col1`、表 79-2 也叫 `col1`，key 不统一。
 * 比较时**去掉全部空白**（不是只 trim）—— 源表里「序 号」「序号 」都出现过，
 * 漏一个就会在单行表里又长出一个让人填的输入框。
 */
function isSerialLabel(label: string | null | undefined): boolean {
  return (label ?? '').replace(/\s+/g, '') === '序号'
}

const serialKeys = computed(
  () => new Set(props.fields.filter((f) => isSerialLabel(f.label)).map((f) => f.key)),
)

/** 实际渲染的列（去掉序号那类字段）。 */
const tableColumns = computed(() => props.fields.filter((f) => !serialKeys.value.has(f.key)))

function withSerials(list: FormRow[]): FormRow[] {
  if (serialKeys.value.size === 0) return list
  return list.map((row, index) => {
    const next = { ...row }
    for (const key of serialKeys.value) next[key] = String(index + 1)
    return next
  })
}

/** 预览态给一行空格子：让人看见"这张表有几列、每列填什么"，但不可增删。 */
const displayRows = computed<FormRow[]>(() => {
  if (isPreview.value && rows.value.length === 0) return [newEmptyRow()]
  return rows.value
})

/* ---------------------------------------------------------------------------
 * 重复表分页（Phase 264）：每页 20 行，与全站同一套 `TablePager`。
 *
 * ⚠️ 表格里所有**写操作**（改值 / 传佐证 / 删行）用的都是 `rows` 的**全局下标**，
 * 所以模板里必须 `pageOffset + $index` —— 只写 `$index` 会改到别页的同一位置去。
 * 读取（`:model-value` / 附件单元格）用 `pageRows[$index]` —— 切出来的是**同一批对象**，改值直接生效。
 * ------------------------------------------------------------------------- */
const page = ref(1)
/** 每页条数全站共享（Phase 265：20 / 50 / 100，记在 localStorage）。 */
const { pageSize } = useTablePageSize()
const pageOffset = computed(() => (page.value - 1) * pageSize.value)
const pageRows = computed<FormRow[]>(() =>
  slicePage(displayRows.value, page.value, pageSize.value),
)

// 行数变少（删行 / 换表）后把页码夹回来，别停在空页
watch(
  () => displayRows.value.length,
  (total) => {
    page.value = clampPage(page.value, total, pageSize.value)
  },
)

function addRow(): void {
  rows.value.push(newEmptyRow())
  // 新增的那行在最后一页，直接翻过去（否则用户点了"新增"却看不到）
  page.value = Math.max(1, Math.ceil(rows.value.length / pageSize.value))
  emitRows()
}

function removeRow(index: number): void {
  rows.value.splice(index, 1)
  emitRows()
}

/* ---------------------------------------------------------------------------
 * Phase 241：附件列（`field_type='attachment'`）—— 一格一份 PDF
 * ------------------------------------------------------------------------- */

/** 预览用全局弹窗（挂 `MainLayout`，全站唯一实例）。 */
const pdfPreview = usePdfPreview()
/** 正在上传的格子（`<行>-<字段>`），只用来给那一格转圈，别整表禁用。 */
const uploadingCell = ref<string | null>(null)

/** 取某行某列的附件引用；不是对象（老数据 / 空）就是没有。 */
function attachmentRef(row: FormRow | undefined, field: FormFieldDef): FieldAttachmentRef | null {
  return attachmentRefOf(row, field.key)
}

/** 这一格是不是正在上传（模板里只给那一格转圈）。 */
function isUploading(index: number, fieldKey: string): boolean {
  return uploadingCell.value === `${index}-${fieldKey}`
}

/* ---------------------------------------------------------------------------
 * Phase 353（2026-12-23 用户反馈）：「上传的 PDF 这是一个合集，同一个人连续的
 * 几行都共用一个 PDF 作为佐证」。
 *
 * 口径：上传后自动把这份 PDF 的引用**复制给同一个分组键且连续的行**。分组键
 * 由字段配置 `options.share_group_field` 指定（表 37 = `col7` 听课教师）；没配
 * 的附件列保持 Phase 241 的「一格一份」。替换/删除时**只改引用**，被共享的
 * 附件不软删（删除最后一处引用才调接口）。
 * ------------------------------------------------------------------------- */
const shareGroupKeys = computed<Record<string, string>>(() => {
  const out: Record<string, string> = {}
  for (const field of props.fields) {
    if (field.field_type !== 'attachment') continue
    const key = (field.options ?? {}).share_group_field
    if (typeof key === 'string' && key.trim()) out[field.key] = key.trim()
  }
  return out
})

/** 附件列 `fieldKey` 的连续同组区间（`[start, end]` 全局下标）；未配置分组列 → `null`。 */
function shareGroupOf(
  index: number,
  fieldKey: string,
): { start: number; end: number } | null {
  const groupKey = shareGroupKeys.value[fieldKey]
  if (!groupKey) return null
  return contiguousShareGroup(rows.value, index, groupKey)
}

/** 模板里用来显示「共享 N 行」的角标：以首行为准（同组连续行共用首行那份）。 */
function sharedRowCountOf(index: number, fieldKey: string): number {
  const group = shareGroupOf(index, fieldKey)
  return group ? group.end - group.start + 1 : 1
}

/** 该行是不是共享组里**非首行**的那些行（非首行只读展示首行那份 PDF，不显示删除）。 */
function isSharedFollower(index: number, fieldKey: string): boolean {
  const group = shareGroupOf(index, fieldKey)
  return group !== null && index > group.start
}

/**
 * 选文件（**原生 input**，不走 `el-upload`）——
 * Phase 240 刚把材料清单里的隐藏 `el-upload` 拆掉，这里不再引入第二套上传组件形态。
 */
function pickAttachment(index: number, field: FormFieldDef): void {
  if (!props.instanceId) {
    ElMessage.warning('缺少表单实例，暂时无法上传；请刷新页面后重试')
    return
  }
  const input = document.createElement('input')
  input.type = 'file'
  input.accept = 'application/pdf,.pdf'
  input.onchange = () => {
    const file = input.files?.[0]
    if (file) void uploadAttachment(index, field, file)
  }
  input.click()
}

async function uploadAttachment(
  index: number,
  field: FormFieldDef,
  file: File,
): Promise<void> {
  const instanceId = props.instanceId
  if (!instanceId) return
  if (!file.name.toLowerCase().endsWith('.pdf')) {
    ElMessage.warning('佐证只接受 PDF 文件')
    return
  }
  const cellKey = `${index}-${field.key}`
  const current = attachmentRef(rows.value[index], field)
  uploadingCell.value = cellKey
  try {
    // 已有附件 → 带 `replace_attachment_id`：后端软删旧行，避免反复换文件把存储撑大。
    // 共享场景（Phase 353）**不传**：旧附件可能还被同组别的行引用着，软删会误伤。
    const group = shareGroupOf(index, field.key)
    const isGroup = group !== null && group.end > group.start
    const replaceId = isGroup ? null : (current?.attachment_id ?? null)
    const created = await uploadFieldAttachment(instanceId, field.key, file, replaceId)
    const row = rows.value[index]
    if (row) row[field.key] = created
    if (group) {
      // 同组连续行共用这一份：把同一个 {attachment_id, file_name, file_size} 引用复制过去
      for (let i = group.start; i <= group.end; i += 1) {
        if (i === index) continue
        const other = rows.value[i]
        if (other) other[field.key] = { ...created }
      }
      emitRows()
      ElMessage.success(
        `已上传佐证 PDF，同组 ${group.end - group.start + 1} 行已共用这份合集，记得点「保存」`,
      )
    } else {
      emitRows()
      ElMessage.success('已上传佐证 PDF，记得点「保存」')
    }
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '上传佐证失败')
  } finally {
    uploadingCell.value = null
  }
}

async function removeAttachment(index: number, field: FormFieldDef): Promise<void> {
  const current = attachmentRef(rows.value[index], field)
  if (!current) return
  try {
    // Phase 353：共享组里删一个 = 清掉**整组**的引用；附件行只在最后没人引用时才软删
    const group = shareGroupOf(index, field.key)
    const cleared = group
      ? Array.from({ length: group.end - group.start + 1 }, (_, k) => group.start + k)
      : [index]
    // 判断「删完这批引用后，是否还有别的行（组外）引用同一个附件」
    const sharedElsewhere = rows.value.some((row, i) => {
      if (cleared.includes(i)) return false
      const ref = attachmentRefOf(row, field.key)
      return ref !== null && ref.attachment_id === current.attachment_id
    })
    if (!sharedElsewhere) {
      await deleteFieldAttachment(current.attachment_id)
    }
    for (const i of cleared) {
      const target = rows.value[i]
      if (target) target[field.key] = null
    }
    emitRows()
    ElMessage.success(
      group && group.end > group.start
        ? `已删除共享佐证（同组 ${cleared.length} 行已清空），记得点「保存」`
        : '已删除佐证，记得点「保存」',
    )
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '删除佐证失败')
  }
}

/* ------------------- 复合表单（composite）的佐证 PDF（Phase 252） -------------------
 * 重复表用 `rows[index]` 定位格子，复合表单没有 rows —— 它的"一行"就是 `modelValue` 本身。
 * 交互与重复表那格**完全一致**：有附件→文件名（可预览）+ 删除；空→「上传 PDF」；只读→「—」。
 */
const flatRow = computed<FormRow>(() => ({ ...(props.modelValue ?? {}) }))
const flatUploadingKey = ref<string | null>(null)

function pickFlatAttachment(field: FormFieldDef): void {
  if (!props.instanceId) {
    ElMessage.warning('缺少表单实例，暂时无法上传；请刷新页面后重试')
    return
  }
  const input = document.createElement('input')
  input.type = 'file'
  input.accept = 'application/pdf,.pdf'
  input.onchange = () => {
    const file = input.files?.[0]
    if (file) void uploadFlatAttachment(field, file)
  }
  input.click()
}

async function uploadFlatAttachment(field: FormFieldDef, file: File): Promise<void> {
  const instanceId = props.instanceId
  if (!instanceId) return
  if (!file.name.toLowerCase().endsWith('.pdf')) {
    ElMessage.warning('佐证只接受 PDF 文件')
    return
  }
  flatUploadingKey.value = field.key
  try {
    const current = attachmentRef(flatRow.value, field)
    const created = await uploadFieldAttachment(
      instanceId,
      field.key,
      file,
      current?.attachment_id ?? null,
    )
    emitFlat({ [field.key]: created })
    ElMessage.success('已上传佐证 PDF，记得点「保存」')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '上传佐证失败')
  } finally {
    flatUploadingKey.value = null
  }
}

async function removeFlatAttachment(field: FormFieldDef): Promise<void> {
  const current = attachmentRef(flatRow.value, field)
  if (!current) return
  try {
    await deleteFieldAttachment(current.attachment_id)
    emitFlat({ [field.key]: null })
    ElMessage.success('已删除佐证，记得点「保存」')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '删除佐证失败')
  }
}

/** 点文件名 → 内联预览 PDF（与档案详情同一套全局预览弹窗）。 */
async function openAttachment(row: FormRow | undefined, field: FormFieldDef): Promise<void> {
  const ref = attachmentRef(row, field)
  if (!ref) return
  try {
    await pdfPreview.openPdfPreview({
      title: ref.file_name,
      load: () => fetchFieldAttachmentBlob(ref.attachment_id),
      download: () => downloadFieldAttachment(ref.attachment_id, ref.file_name),
      downloadLabel: '下载佐证',
    })
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '打开佐证失败')
  }
}

// ------------------------------ 矩阵 ------------------------------------ //
// Phase 22.7：支持多个矩阵字段（表19 双矩阵、表77 多区块），共享扁平 cells
// （键 `<行>__<列>`；多矩阵间行/列命名不冲突，由配置保证）。
interface MatrixDef {
  field: FormFieldDef
  columns: string[]
  rows: string[]
  auto_compute: boolean
}

const matrices = computed<MatrixDef[]>(() =>
  props.fields
    .filter((f) => f.field_type === 'matrix')
    .map((field) => {
      const options = matrixOptions(field)
      return {
        field,
        columns: options.columns,
        rows: options.rows,
        auto_compute: options.auto_compute === true,
      }
    }),
)

/**
 * 矩阵列宽自适应（2026-12-21，表19 双矩阵）：原来固定 110px，9 列的
 * 表19（4 职称 × 人数/% + 合计）合计列会被挤出容器、必须横向滚动才能看到。
 * 列多时压窄列宽、项目列同步收窄；列少（表11 7 列）保持原样。
 */
const matrixColWidth = computed(() => {
  const maxCols = matrices.value.reduce((max, m) => Math.max(max, m.columns.length), 0)
  if (maxCols >= 9) return 78
  if (maxCols >= 8) return 90
  return 110
})
const matrixLabelWidth = computed(() => {
  // 行名带前缀时（表19 上半年的「上半年-理论课」= 7 字）项目列给 112，免得换行
  const longest = matrices.value.reduce(
    (max, m) => Math.max(max, ...m.rows.map((row) => row.length)),
    0,
  )
  if (longest >= 7) return 112
  return matrixColWidth.value < 110 ? 88 : 140
})

/** 自动计算的单元格键（Phase 22.6：合计/百分比由系统算，用户只填基础数字）。 */
function computedKeysOf(m: MatrixDef): Set<string> {
  const keys = new Set<string>()
  if (!m.auto_compute) return keys
  for (const col of m.columns) {
    if (col.includes('合计') || col.includes('%')) {
      for (const row of m.rows) keys.add(matrixCellKey(row, col))
    }
  }
  return keys
}

function displayCellsOf(m: MatrixDef): Record<string, string> {
  const cells = (props.modelValue?.cells as Record<string, string> | undefined) ?? {}
  if (!m.auto_compute) return cells
  return computeMatrixCells(
    { columns: m.columns, rows: m.rows, auto_compute: true },
    cells,
  )
}

function cellValue(m: MatrixDef, row: string, col: string): string {
  return displayCellsOf(m)[matrixCellKey(row, col)] ?? ''
}

function isComputedCell(m: MatrixDef, row: string, col: string): boolean {
  return computedKeysOf(m).has(matrixCellKey(row, col))
}

function setCell(m: MatrixDef, row: string, col: string, value: string): void {
  const cells = { ...((props.modelValue?.cells as Record<string, string>) ?? {}) }
  if (value === '' || value === null || value === undefined) {
    delete cells[matrixCellKey(row, col)]
  } else {
    cells[matrixCellKey(row, col)] = value
  }
  // 自动计算即时反馈（服务端保存时重算，最终准）
  emit('update:modelValue', {
    cells: computeMatrixCells(
      { columns: m.columns, rows: m.rows, auto_compute: true },
      cells,
    ),
  })
}

// ------------------------------ 平铺字段 -------------------------------- //
function fieldValue(field: FormFieldDef): unknown {
  return props.modelValue?.[field.key] ?? null
}

/**
 * 单行表的「序号」值（Phase 253）：只有一行，序号恒为 1，**不让用户填**。
 *
 * 与重复表 `withSerials()`（按行号 1..n 写回）同一个思路，只是这里只有一行。
 */
const flatSerials = computed<Record<string, string>>(() => {
  const out: Record<string, string> = {}
  for (const key of serialKeys.value) out[key] = '1'
  return out
})

/** 单行表的统一出口：**每次都把序号带上**，免得只改了别的字段就把序号丢了。 */
function emitFlat(patch: Record<string, unknown>): void {
  emit('update:modelValue', { ...(props.modelValue ?? {}), ...flatSerials.value, ...patch })
}

function setFieldValue(field: FormFieldDef, value: unknown): void {
  emitFlat({ [field.key]: value })
}

/**
 * 平铺字段（复合表单 / 非重复表的字段区）。
 *
 * ⚠️ Phase 252：**不能再把 `attachment` 过滤掉** —— 表 79-1「教学改革立项」、
 * 79-2「教学改革成果」是 **composite**（单行），它们的「佐证内容」字段画在平铺区里；
 * 之前这里一刀切掉，用户看到的就是"别的表能传佐证 PDF，这两张表没有入口"。
 * 重复表（repeating）走 `tableColumns`，根本不进这个分支，所以放开是安全的。
 *
 * Phase 253（用户 2026-12-02 截图）：「序号自动生成，不需要单独填」——
 * 单行表只有一个序号，跟重复表的自增行号一样**不给输入框**：这里按 `serialKeys` 剔掉，
 * 值由 `emitFlat()` 每次提交时统一写 `1`（PDF 里「序号」照样有值）。
 */
const flatFields = computed(() =>
  props.fields.filter((f) => f.field_type !== 'matrix' && !serialKeys.value.has(f.key)),
)

function choicesOf(field: FormFieldDef): string[] {
  return ((field.options ?? {}) as { choices?: string[] }).choices ?? []
}

/**
 * 结构化富文本字段（Phase 63）：字段配置 `options.editor === 'markdown'` 时启用。
 *
 * **只作用于平铺字段**（doc / rich / composite 的非矩阵、非附件字段）——重复表行内编辑、
 * 矩阵单元格一律走原控件（单元格里放大编辑器既不合适也没必要）。
 * 内容仍存字符串（Markdown 源文本），老数据（历史纯文本）当普通段落显示。
 */
const RICH_EDITOR = 'markdown'

function isRichField(field: FormFieldDef): boolean {
  return (field.options ?? {}).editor === RICH_EDITOR
}

/** 平铺字段里启用富文本的 key 集合（渲染顺序里优先于 textarea / text）。 */
const richFieldKeys = computed(
  () => new Set(flatFields.value.filter(isRichField).map((f) => f.key)),
)

/**
 * 填写页提示（Phase 173）：`options.ui_hint`。
 *
 * 以前这些提示语被当成字段名写进了 `label`，于是 PDF 里长出第二个标题。
 * 现在它只在填写页/预览页以灰字出现，**永不进 PDF**（渲染器不读这个键）。
 */
function hintOf(field: FormFieldDef): string {
  const value = (field.options ?? {}).ui_hint
  return typeof value === 'string' ? value.trim() : ''
}

/**
 * 输入框占位提示（Phase 230）：`options.placeholder` 优先，退回 `ui_hint`。
 *
 * 行表（重复表）模式下没有地方挂灰字提示 —— 表格单元格里加一行说明会把行高撑歪，
 * 所以「起止时间」这类有固定写法的字段改为**把格式写在输入框 placeholder 里**，
 * 与后端 `options.pattern` 的校验配套：看得见的要求 + 提交时的硬校验。
 */
function placeholderOf(field: FormFieldDef): string {
  const value = (field.options ?? {}).placeholder
  if (typeof value === 'string' && value.trim()) return value.trim()
  return hintOf(field)
}

/** 长文本/富文本独占整行，其余短字段两列并排（表 23 的固定信息就是一排）。 */
function isWideField(field: FormFieldDef): boolean {
  return field.field_type === 'textarea' || richFieldKeys.value.has(field.key)
}

type FlushableRichField = { flush?: () => void }
const richFieldRefs = new Map<string, FlushableRichField>()

function registerRichField(key: string, el: unknown): void {
  if (el) richFieldRefs.set(key, el as FlushableRichField)
  else richFieldRefs.delete(key)
}

/** 保存 / 离开前把所有富文本编辑器的当前值刷回 v-model。 */
function flushRichFields(): void {
  for (const field of richFieldRefs.values()) field.flush?.()
}

defineExpose({ flushRichFields })

/**
 * 单行表挂载时补一次序号（Phase 253）。
 *
 * 为什么要在挂载时就写：用户可能只上传了个佐证就点保存，或者压根没动任何字段 ——
 * 那种情况下 `content` 里不会有 `col1`，归档 PDF 的「序号」就会是「—」。
 * 只在**可编辑**态补，只读/预览不动（不能顺手改别人的数据）。
 */
onMounted(() => {
  if (isRowTable.value || !canEdit.value || serialKeys.value.size === 0) return
  const current = props.modelValue ?? {}
  const missing = [...serialKeys.value].some((key) => current[key] !== flatSerials.value[key])
  if (missing) emitFlat({})
})

watch(
  () => props.modelValue,
  () => {
    if (isRowTable.value) syncRows()
  },
  { immediate: true },
)
</script>

<template>
  <div class="form-renderer tams-simsun">
    <!-- 字段未配置防御 -->
    <el-empty
      v-if="fields.length === 0"
      description="该表未配置字段，请联系管理员在表单目录中补全"
      :image-size="60"
    />
    <!-- 重复表：动态行 -->
    <template v-else-if="isRowTable">
      <el-table :data="pageRows" border size="small">
        <!-- 序号跨页连续：`type="index"` 默认从当页 1 开始，翻到第 2 页会变回 1（Phase 264 修复） -->
        <el-table-column
          type="index"
          label="序号"
          width="60"
          align="center"
          :index="(i: number) => pageOffset + i + 1"
        />
        <el-table-column
          v-for="field in tableColumns"
          :key="field.key"
          :min-width="field.field_type === 'textarea' ? 220 : 130"
        >
          <template #header>
            <span :class="{ 'req-header': field.required && !isPreview }">
              {{ field.label
              }}<span v-if="field.required && !isPreview" class="req-mark">*</span>
            </span>
          </template>
          <template #default="{ $index }">
            <el-input-number
              v-if="field.field_type === 'number'"
              :model-value="(pageRows[$index]?.[field.key] as number | null) ?? undefined"
              :disabled="!canEdit"
              controls-position="right"
              style="width: 100%"
              @update:model-value="(v: number | undefined) => { rows[pageOffset + $index][field.key] = v ?? null; emitRows() }"
            />
            <el-select
              v-else-if="field.field_type === 'select'"
              :model-value="(pageRows[$index]?.[field.key] as string | null) ?? undefined"
              :disabled="!canEdit"
              clearable
              style="width: 100%"
              @update:model-value="(v: string | undefined) => { rows[pageOffset + $index][field.key] = v ?? null; emitRows() }"
            >
              <el-option v-for="c in choicesOf(field)" :key="c" :label="c" :value="c" />
            </el-select>
            <el-date-picker
              v-else-if="field.field_type === 'date'"
              :model-value="(pageRows[$index]?.[field.key] as string | null) ?? undefined"
              type="date"
              value-format="YYYY-MM-DD"
              :disabled="!canEdit"
              style="width: 100%"
              @update:model-value="(v: string | undefined) => { rows[pageOffset + $index][field.key] = v ?? null; emitRows() }"
            />
            <!-- Phase 241：附件列（佐证 PDF）—— 一格一份；只读态只看文件名（点了能预览）。
                 上传走**原生 input**，不再引入第二套 `el-upload` 形态。
                 Phase 353：配了 `options.share_group_field` 的列，同组连续行共用一份合集
                 （非首行只读展示首行那份；首行的删除会清掉整组引用）。 -->
            <div v-else-if="field.field_type === 'attachment'" class="attach-cell">
              <template v-if="attachmentRef(pageRows[$index], field)">
                <el-button
                  link
                  type="primary"
                  size="small"
                  class="attach-name"
                  :title="`${attachmentRef(pageRows[$index], field)?.file_name}（${attachmentSizeText(attachmentRef(pageRows[$index], field)!)}）`"
                  @click.stop="openAttachment(pageRows[$index], field)"
                >
                  {{ attachmentRef(pageRows[$index], field)?.file_name }}
                </el-button>
                <span
                  v-if="sharedRowCountOf(pageOffset + $index, field.key) > 1"
                  class="attach-shared-tag"
                  title="同一个人连续的几行共用这一份 PDF（合集）"
                >
                  共用 {{ sharedRowCountOf(pageOffset + $index, field.key) }} 行
                </span>
                <el-button
                  v-if="canEdit && !isSharedFollower(pageOffset + $index, field.key)"
                  link
                  type="danger"
                  size="small"
                  class="attach-del"
                  @click.stop="removeAttachment(pageOffset + $index, field)"
                >
                  删除
                </el-button>
              </template>
              <el-button
                v-else-if="canEdit"
                size="small"
                plain
                class="attach-upload"
                :loading="isUploading(pageOffset + $index, field.key)"
                @click.stop="pickAttachment(pageOffset + $index, field)"
              >
                上传 PDF
              </el-button>
              <span v-else class="attach-empty">—</span>
            </div>
            <el-input
              v-else-if="field.field_type === 'textarea'"
              :model-value="(pageRows[$index]?.[field.key] as string | null) ?? ''"
              type="textarea"
              :autosize="{ minRows: 1, maxRows: 4 }"
              :placeholder="placeholderOf(field)"
              :disabled="!canEdit"
              @update:model-value="(v: string) => { rows[pageOffset + $index][field.key] = v; emitRows() }"
            />
            <el-input
              v-else
              :model-value="(pageRows[$index]?.[field.key] as string | null) ?? ''"
              :placeholder="placeholderOf(field)"
              :disabled="!canEdit"
              @update:model-value="(v: string) => { rows[pageOffset + $index][field.key] = v; emitRows() }"
            />
          </template>
        </el-table-column>
        <el-table-column v-if="canEdit" label="操作" width="70" align="center">
          <template #default="{ $index }">
            <el-button link type="danger" size="small" @click="removeRow(pageOffset + $index)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <TablePager v-model:page="page" :total="displayRows.length" />
      <div v-if="editable && !isPreview" class="row-actions">
        <el-button class="add-row" size="small" @click="addRow">新增一行</el-button>
        <span class="row-count">共 {{ rows.length }} 行</span>
      </div>
    </template>

    <!-- 矩阵区块（可多个：表19 双矩阵、表77 多区块）+ 平铺字段并存 -->
    <template v-else>
      <div v-for="m in matrices" :key="m.field.key" class="matrix-block">
        <div v-if="matrices.length > 1 || flatFields.length > 0" class="matrix-title">
          {{ m.field.label }}
          <!-- 只读渲染（审核比对 / 只读填报）**不显示「怎么填」的提示**：审核人根本改不了，
               提示只会被当成内容（2026-10-16 用户截图反馈：把提示与占位文案看成了数据）。 -->
          <span v-if="m.auto_compute && canEdit" class="matrix-hint">合计与百分比由系统自动计算，只需填写基础数字</span>
        </div>
        <el-table v-if="m.rows.length > 0 && m.columns.length > 0" :data="m.rows" border size="small">
          <el-table-column label="项目" :width="matrixLabelWidth" fixed>
            <template #default="{ row }">{{ row }}</template>
          </el-table-column>
          <el-table-column v-for="col in m.columns" :key="col" :label="col" :min-width="matrixColWidth">
            <template #default="{ row }">
              <el-input
                v-if="isComputedCell(m, row as string, col)"
                :model-value="cellValue(m, row as string, col)"
                class="cell-computed"
                disabled
                title="由系统自动计算"
              />
              <!-- 只读时**不给占位文案**：`el-input` 的 `placeholder` 在 `disabled` 下**仍然渲染**，
                   于是空单元格会显示灰字「数值」，在审核比对里看起来像"这一格的值是『数值』"。
                   （计算格本来就没有 placeholder，两者口径就此对齐。） -->
              <el-input
                v-else
                :model-value="cellValue(m, row as string, col)"
                class="cell-input"
                :disabled="!canEdit"
                :placeholder="editable ? '数值' : ''"
                @update:model-value="(v: string) => setCell(m, row as string, col, v)"
              />
            </template>
          </el-table-column>
        </el-table>
        <el-empty
          v-else
          description="矩阵行列未配置（columns/rows 为空），请联系管理员补全字段配置"
          :image-size="48"
        />
      </div>

      <el-form v-if="flatFields.length > 0" class="flat-form" label-width="110px">
        <el-form-item
          v-for="field in flatFields"
          :key="field.key"
          :class="{ 'flat-wide': isWideField(field) }"
          :label="field.label"
          :required="field.required && !isPreview"
        >
          <el-input-number
            v-if="field.field_type === 'number'"
            :model-value="(fieldValue(field) as number | null) ?? undefined"
            :disabled="!canEdit"
            controls-position="right"
            @update:model-value="(v: number | undefined) => setFieldValue(field, v ?? null)"
          />
          <el-select
            v-else-if="field.field_type === 'select'"
            :model-value="(fieldValue(field) as string | null) ?? undefined"
            :disabled="!canEdit"
            clearable
            @update:model-value="(v: string | undefined) => setFieldValue(field, v ?? null)"
          >
            <el-option v-for="c in choicesOf(field)" :key="c" :label="c" :value="c" />
          </el-select>
          <el-date-picker
            v-else-if="field.field_type === 'date'"
            :model-value="(fieldValue(field) as string | null) ?? undefined"
            type="date"
            value-format="YYYY-MM-DD"
            :disabled="!canEdit"
            @update:model-value="(v: string | undefined) => setFieldValue(field, v ?? null)"
          />
          <!-- Phase 252：复合表单的「佐证内容」—— 与重复表那一格同一个控件、同一套交互 -->
          <div v-else-if="field.field_type === 'attachment'" class="attach-cell">
            <template v-if="attachmentRef(flatRow, field)">
              <el-button
                link
                type="primary"
                size="small"
                class="attach-name"
                :title="`${attachmentRef(flatRow, field)?.file_name}（${attachmentSizeText(attachmentRef(flatRow, field)!)}）`"
                @click.stop="openAttachment(flatRow, field)"
              >
                {{ attachmentRef(flatRow, field)?.file_name }}
              </el-button>
              <el-button
                v-if="canEdit"
                link
                type="danger"
                size="small"
                class="attach-del"
                @click.stop="removeFlatAttachment(field)"
              >
                删除
              </el-button>
            </template>
            <el-button
              v-else-if="canEdit"
              size="small"
              plain
              class="attach-upload"
              :loading="flatUploadingKey === field.key"
              @click.stop="pickFlatAttachment(field)"
            >
              上传 PDF
            </el-button>
            <span v-else class="attach-empty">—</span>
          </div>
          <!-- Phase 63：结构化富文本（配置 options.editor === 'markdown' 的平铺字段） -->
          <RichTextField
            v-else-if="richFieldKeys.has(field.key)"
            :ref="(el) => registerRichField(field.key, el)"
            :editor-id="`rich-${field.key}`"
            :model-value="(fieldValue(field) as string | null) ?? ''"
            :editable="canEdit"
            @update:model-value="(v: string) => setFieldValue(field, v)"
          />
          <el-input
            v-else-if="field.field_type === 'textarea'"
            :model-value="(fieldValue(field) as string | null) ?? ''"
            type="textarea"
            :rows="isPreview ? 6 : 10"
            :placeholder="placeholderOf(field)"
            :disabled="!canEdit"
            @update:model-value="(v: string) => setFieldValue(field, v)"
          />
          <el-input
            v-else
            :model-value="(fieldValue(field) as string | null) ?? ''"
            :placeholder="placeholderOf(field)"
            :disabled="!canEdit"
            @update:model-value="(v: string) => setFieldValue(field, v)"
          />
          <!-- Phase 173：填写提示只在填写/预览时以灰字出现，不进 PDF -->
          <div v-if="hintOf(field)" class="field-hint">{{ hintOf(field) }}</div>
        </el-form-item>
      </el-form>
    </template>
  </div>
</template>

<style scoped>
.add-row {
  margin-top: 8px;
}

.row-actions {
  margin-top: 8px;
  display: flex;
  align-items: center;
  gap: 12px;
}

.row-count {
  font-size: 12px;
  color: #909399;
}

.attach-shared-tag {
  margin-left: 6px;
  font-size: 11px;
  color: #909399;
  white-space: nowrap;
}

.req-mark {
  color: #f56c6c;
  margin-left: 2px;
}

.req-header {
  font-weight: 600;
}

.matrix-block {
  margin-bottom: 16px;
}

.matrix-block:last-of-type {
  margin-bottom: 0;
}

.matrix-title {
  font-weight: 600;
  margin-bottom: 8px;
}

.matrix-hint {
  font-size: 12px;
  font-weight: 400;
  color: #909399;
  margin-left: 8px;
}

/* 平铺字段两列并排：短字段（姓名/职称/日期）成排，长文本独占整行（Phase 173） */
.flat-form {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  column-gap: 16px;
}

.flat-form :deep(.flat-wide) {
  grid-column: 1 / -1;
}

/* 只占半行的字段：数字/日期控件不要撑满整格 */
.flat-form :deep(.el-form-item:not(.flat-wide) .el-input-number) {
  width: 100%;
}

.field-hint {
  flex-basis: 100%;
  font-size: 12px;
  line-height: 1.6;
  color: #909399;
}

.matrix-block :deep(.cell-input .el-input__inner),
.matrix-block :deep(.cell-computed .el-input__inner) {
  text-align: center;
}

.matrix-block :deep(.cell-computed .el-input__inner) {
  color: var(--el-color-primary);
  background-color: var(--el-fill-color-light);
  font-weight: 600;
}
</style>
