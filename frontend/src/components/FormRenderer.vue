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
import { computed, ref, watch } from 'vue'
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
import { attachmentRefOf, attachmentSizeText } from '@/utils/fieldAttachment'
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
const serialKeys = computed(
  () =>
    new Set(
      props.fields.filter((f) => (f.label ?? '').trim() === '序号').map((f) => f.key),
    ),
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

function addRow(): void {
  rows.value.push(newEmptyRow())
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
    // 已有附件 → 带 `replace_attachment_id`：后端软删旧行，避免反复换文件把存储撑大
    const created = await uploadFieldAttachment(
      instanceId,
      field.key,
      file,
      current?.attachment_id ?? null,
    )
    const row = rows.value[index]
    if (row) row[field.key] = created
    emitRows()
    ElMessage.success('已上传佐证 PDF，记得点「保存」')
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
    await deleteFieldAttachment(current.attachment_id)
    const row = rows.value[index]
    if (row) row[field.key] = null
    emitRows()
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

function setFieldValue(field: FormFieldDef, value: unknown): void {
  emit('update:modelValue', { ...(props.modelValue ?? {}), [field.key]: value })
}

const flatFields = computed(() =>
  props.fields.filter((f) => f.field_type !== 'matrix' && f.field_type !== 'attachment'),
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
      <el-table :data="displayRows" border size="small">
        <el-table-column type="index" label="序号" width="60" align="center" />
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
              :model-value="(displayRows[$index]?.[field.key] as number | null) ?? undefined"
              :disabled="!canEdit"
              controls-position="right"
              style="width: 100%"
              @update:model-value="(v: number | undefined) => { rows[$index][field.key] = v ?? null; emitRows() }"
            />
            <el-select
              v-else-if="field.field_type === 'select'"
              :model-value="(displayRows[$index]?.[field.key] as string | null) ?? undefined"
              :disabled="!canEdit"
              clearable
              style="width: 100%"
              @update:model-value="(v: string | undefined) => { rows[$index][field.key] = v ?? null; emitRows() }"
            >
              <el-option v-for="c in choicesOf(field)" :key="c" :label="c" :value="c" />
            </el-select>
            <el-date-picker
              v-else-if="field.field_type === 'date'"
              :model-value="(displayRows[$index]?.[field.key] as string | null) ?? undefined"
              type="date"
              value-format="YYYY-MM-DD"
              :disabled="!canEdit"
              style="width: 100%"
              @update:model-value="(v: string | undefined) => { rows[$index][field.key] = v ?? null; emitRows() }"
            />
            <!-- Phase 241：附件列（佐证 PDF）—— 一格一份；只读态只看文件名（点了能预览）。
                 上传走**原生 input**，不再引入第二套 `el-upload` 形态。 -->
            <div v-else-if="field.field_type === 'attachment'" class="attach-cell">
              <template v-if="attachmentRef(displayRows[$index], field)">
                <el-button
                  link
                  type="primary"
                  size="small"
                  class="attach-name"
                  :title="`${attachmentRef(displayRows[$index], field)?.file_name}（${attachmentSizeText(attachmentRef(displayRows[$index], field)!)}）`"
                  @click.stop="openAttachment(displayRows[$index], field)"
                >
                  {{ attachmentRef(displayRows[$index], field)?.file_name }}
                </el-button>
                <el-button
                  v-if="canEdit"
                  link
                  type="danger"
                  size="small"
                  class="attach-del"
                  @click.stop="removeAttachment($index, field)"
                >
                  删除
                </el-button>
              </template>
              <el-button
                v-else-if="canEdit"
                size="small"
                plain
                class="attach-upload"
                :loading="isUploading($index, field.key)"
                @click.stop="pickAttachment($index, field)"
              >
                上传 PDF
              </el-button>
              <span v-else class="attach-empty">—</span>
            </div>
            <el-input
              v-else-if="field.field_type === 'textarea'"
              :model-value="(displayRows[$index]?.[field.key] as string | null) ?? ''"
              type="textarea"
              :autosize="{ minRows: 1, maxRows: 4 }"
              :placeholder="placeholderOf(field)"
              :disabled="!canEdit"
              @update:model-value="(v: string) => { rows[$index][field.key] = v; emitRows() }"
            />
            <el-input
              v-else
              :model-value="(displayRows[$index]?.[field.key] as string | null) ?? ''"
              :placeholder="placeholderOf(field)"
              :disabled="!canEdit"
              @update:model-value="(v: string) => { rows[$index][field.key] = v; emitRows() }"
            />
          </template>
        </el-table-column>
        <el-table-column v-if="canEdit" label="操作" width="70" align="center">
          <template #default="{ $index }">
            <el-button link type="danger" size="small" @click="removeRow($index)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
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
          <el-table-column label="项目" width="140" fixed>
            <template #default="{ row }">{{ row }}</template>
          </el-table-column>
          <el-table-column v-for="col in m.columns" :key="col" :label="col" min-width="110">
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
