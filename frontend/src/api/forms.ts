import type { AxiosResponse } from 'axios'
import http from './http'
import { rethrowBlobError } from './blobError'
import type { ApiEnvelope } from './types'
import { saveBlob } from '@/utils/download'
/** 在线表单（Phase 18/19）。表单是任务项的个人资源，无需权限码；权限由后端按数据范围裁剪。 */

export interface FormFieldDef {
  id: number
  key: string
  label: string
  field_type: string
  required: boolean
  options: Record<string, unknown> | null
  sort_order: number
}

export interface FormVersionDef {
  id: number
  version_no: number
  status: number
  effective_year: number | null
  template_path: string | null
}

export interface FormTopic {
  id: number
  code: string
  name: string
}

export interface FormDef {
  id: number
  form_no: string
  name: string
  form_type: string
  form_frequency: string
  category_id: number | null
  status: number
  remark: string | null
  /**
   * Phase 42：主题编号（`S1`）与主题内序号，以及**页面主显示编号 `S1-1`**。
   * `form_no` 只作内部兼容，不再作为主编号展示；`display_no` 由后端给出，前端不拼。
   */
  theme_code?: string | null
  theme_seq?: number | null
  display_no?: string
  /** 阶段六 6.1：表 ↔ 主题多对多（后端 listForms 批量装配）。 */
  topics?: FormTopic[]
}

export interface FormDetail extends FormDef {
  version: FormVersionDef | null
  fields: FormFieldDef[]
}

export interface FormInstance {
  id: number
  form_id: number
  version_id: number
  /** 任务通道实例有任务项；手工选表建档的实例为 null（迁移 0027 起）。 */
  task_item_id: number | null
  /** 手工选表建档档案 id；任务通道为 null。二者恰有其一。 */
  archive_id: number | null
  /**
   * Phase 73 补丁：维护档案的**材料**（`maintenance_item`）id —— 填报页据此直接
   * `POST /archive-entries/{entry_id}/submit`（不再回查 `/archives/{id}/entries` 再匹配
   * `form_instance_id`）。项目 / 任务通道实例为 null。
   */
  entry_id?: number | null
  member_user_id?: number | null
  /** 2026-10-05：MAINTENANCE 维护档案（不能手动提交）/ PROJECT 项目档案。 */
  archive_type?: string | null
  /**
   * Phase 78 §2.4：关联**档案**状态（`draft` / `submitted` / `archived` / `void`）。
   * 维护档案归档后：填报页仍可「保存」（首次保存即进「修改中」）；
   * **Phase 83 起**：「提交修改」入口已统一迁到**填报页**（详情页不再提供），
   * 按后端能力位 `can_submit_amend` 显隐。
   */
  archive_status?: string | null
  year: number
  term: number
  form: FormDef
  fields: FormFieldDef[]
  content: Record<string, unknown> | null
  /**
   * 2026-10-16（审核比对左栏「原件」）：该表**本轮修改之前**的内容快照（`archive_revision.id`），
   * 由**后端下发**；`null` = 无原件（本轮新增 / 首次提交 / 判不出本轮起点）→ 左栏显示「无原件（新增）」。
   *
   * ⚠️ 为什么不用 `archive_version`（文件版本）：那只在「免审直通」或**审核通过之后**才产生，
   * 审核人打开比对那一刻**必然没有** ⇒ 改过的材料也被当成新增（回归修复，见 phase134 §0.1）。
   */
  original_revision_id?: number | null
  editable: boolean
  /** Phase 71：只读原因（后端下发，前端只渲染不推断）。缺省/None = 不显示原因。 */
  readonly_reason?: string | null
  /** 2026-10-05：当前人能否提交该档案；false = 协作人，只能「确认并提交」自己那份。 */
  can_submit?: boolean
  /**
   * Phase 83：当前人能否提交**归档后修改**（`review_kind='ARCHIVE_AMEND_DRAFT'`
   * 且本人就是修改申请人）。填报页据此显隐唯一提交入口；后端同源纯函数
   * `can_submit_amend` 把关，非申请人点了会 403。
   */
  can_submit_amend?: boolean
  /** 2026-10-05：当前人在项目档案里的 archive_member.id（协作人确认提交用）。 */
  member_id?: number | null
  item_status: string | null
  can_generate_pdf: boolean
  updated_at: string | null
}

/** 归档 PDF 成果（Phase 20/21；不可变，重生成产生新行）。 */
export interface FormPdfRecord {
  id: number
  instance_id: number
  version_id: number
  pdf_no: string
  file_name: string
  file_hash: string
  file_size: number
  generated_by: number | null
  generated_at: string
}

/** 矩阵字段 options 约定（表11/19 等）。 */
export interface MatrixOptions {
  columns: string[]
  rows: string[]
  /** Phase 22.6：自动计算（合计列求和、% 列 = 主列/合计），服务端为最终准。 */
  auto_compute?: boolean
}

export function matrixOptions(field: FormFieldDef): MatrixOptions {
  const options = (field.options ?? {}) as Partial<MatrixOptions>
  return {
    columns: options.columns ?? [],
    rows: options.rows ?? [],
    auto_compute: options.auto_compute === true,
  }
}

/** 矩阵单元格键：`<行>__<列>`。 */
export function matrixCellKey(row: string, col: string): string {
  return `${row}__${col}`
}

// ----------------------- Phase 22.6：矩阵自动计算 ------------------------ //
// 与后端 form_service.compute_matrix_cells 同规则：合计列求和、% 列 = 主列/合计。
// 服务端保存时会重算（最终准），前端计算用于即时反馈。

function asNumber(value: unknown): number | null {
  if (value === null || value === undefined || typeof value === 'boolean') return null
  if (typeof value === 'number') return value
  const parsed = Number.parseFloat(String(value).replace(/%$/, ''))
  return Number.isNaN(parsed) ? null : parsed
}

function fmt(value: number): string {
  return Number.isInteger(value) ? String(value) : value.toFixed(1)
}

export function computeMatrixCells(
  options: MatrixOptions,
  cells: Record<string, string>,
): Record<string, string> {
  if (!options.auto_compute) return cells
  const columns = options.columns
  const sumCols = columns.filter((c) => c.includes('合计'))
  const pctCols = columns.filter((c) => c.includes('%'))
  const baseCols = columns.filter((c) => !c.includes('合计') && !c.includes('%'))
  const out: Record<string, string> = { ...cells }

  for (const row of options.rows) {
    const num = (col: string): number | null => asNumber(out[matrixCellKey(row, col)])
    if (sumCols.length === 1) {
      let total = 0
      let has = false
      for (const col of baseCols) {
        const value = num(col)
        if (value !== null) {
          total += value
          has = true
        }
      }
      if (has) out[matrixCellKey(row, sumCols[0])] = fmt(total)
    }
    const denominator = sumCols.length === 1 ? num(sumCols[0]) : null
    for (const col of pctCols) {
      // % 列 = 同组主列 / 合计（组 = `-%` 前的类别前缀，如 正高职-% ← 正高职-人数）
      const prefix = col.split('%')[0].replace(/-$/, '')
      const base = baseCols.find((c) => c.split('-')[0] === prefix.split('-')[0]) ?? prefix
      const numerator = num(base)
      if (numerator === null || !denominator) continue
      out[matrixCellKey(row, col)] = fmt(Math.round((numerator / denominator) * 1000) / 10)
    }
  }
  return out
}

function unwrap<T>(payload: ApiEnvelope<T> | T): T {
  if (payload && typeof payload === 'object' && 'data' in (payload as ApiEnvelope<T>)) {
    return (payload as ApiEnvelope<T>).data as T
  }
  return payload as T
}

/** 表单目录。 */
/**
 * **物理删除**表格（Phase 290）：表 + 全部版本 + 字段一起删。
 * 被材料 / 填报实例 / 分配引用过的一律 409 —— 那种情况只能用「停用」。
 */
export async function purgeForm(formId: number): Promise<void> {
  await http.delete<ApiEnvelope<null>>(`/archive-forms/${formId}/purge`)
}

export async function listForms(params: {
  form_type?: string
  status?: number
  keyword?: string
} = {}): Promise<FormDef[]> {
  const response = await http.get<ApiEnvelope<FormDef[]>>('/archive-forms', { params })
  return unwrap(response.data)
}

/** 阶段六 6.1：表的主题列表。 */
export async function replaceFormTopics(formId: number, topicIds: number[]): Promise<FormTopic[]> {
  const response = await http.put<ApiEnvelope<FormTopic[]>>(`/archive-forms/${formId}/topics`, {
    topic_ids: topicIds,
  })
  return unwrap(response.data)
}

/* ---------------------------------------------------------------- 表格配置 */

/**
 * 2026-11-18「表格配置」：表目录行的增删改（原「表格库」只读）。
 *
 * `display_no` 是界面上看到的表号：`S9-1`（主题-序号）或 `T99`（无主题）。
 * 表号的拆解在后端做，前端只传这一串，不拼 `theme_code` / `theme_seq`。
 */
export interface FormCreatePayload {
  display_no: string
  name: string
  form_type?: string
  form_frequency?: string
  /** Phase 291：建表时直接挂到某个档案条目；不传 = 未归类 */
  category_id?: number
}

export interface FormUpdatePayload {
  display_no?: string
  name?: string
  form_type?: string
  form_frequency?: string
  /** 0 = 停用，1 = 启用。 */
  status?: number
}

export async function createForm(payload: FormCreatePayload): Promise<FormDef> {
  const response = await http.post<ApiEnvelope<FormDef>>('/archive-forms', payload)
  return unwrap(response.data)
}

/**
 * 改表结构（Phase 294）：整表字段覆盖，**后端会生成一个新版本**（旧版本与旧数据不动）。
 */
export interface FormFieldInput {
  key?: string
  label: string
  field_type?: string
  required?: boolean
  options?: Record<string, unknown> | null
}

export async function replaceFormFields(
  formId: number,
  fields: FormFieldInput[],
): Promise<FormDetail> {
  const response = await http.put<ApiEnvelope<FormDetail>>(`/archive-forms/${formId}/fields`, {
    fields,
  })
  return unwrap(response.data)
}

export async function updateForm(formId: number, payload: FormUpdatePayload): Promise<FormDef> {
  const response = await http.put<ApiEnvelope<FormDef>>(`/archive-forms/${formId}`, payload)
  return unwrap(response.data)
}

/** 停用（软删）：后端只置 `status=0`，历史档案与材料照旧可读。 */
export async function deactivateForm(formId: number): Promise<FormDef> {
  const response = await http.delete<ApiEnvelope<FormDef>>(`/archive-forms/${formId}`)
  return unwrap(response.data)
}

/** 阶段六 6.6：打开任务项上指定表的实例（应提交清单 / 自主选表）。 */
export async function fetchFormDetail(formId: number): Promise<FormDetail> {
  const response = await http.get<ApiEnvelope<FormDetail>>(`/archive-forms/${formId}`)
  return unwrap(response.data)
}

/**
 * 打开任务项的表单实例（不存在则自动创建）。
 * 栏目未配置在线表单时后端返回 404（提示走档案附件路径）。
 */

/** 空表 PDF：所有已登录权限均可预览当前启用版本的原表空白样式。 */
export async function fetchFormEmptyPdf(formId: number): Promise<Blob> {
  const response = await http.get('/archive-forms/' + formId + '/empty-pdf', {
    responseType: 'blob',
  })
  return response.data as Blob
}

/** 任务项下全部在线表格实例（审核人只读查看；不创建实例）。 */
export async function openTaskItemForm(taskItemId: number): Promise<FormInstance> {
  const response = await http.get<ApiEnvelope<FormInstance>>(
    `/archive-forms/task-items/${taskItemId}/instance`,
  )
  return unwrap(response.data)
}

/** 读取填报实例（审核人查看用）。 */
/** 删除一份空白在线表格实例（有内容/附件/成果或被维护项引用时后端 400）。 */
export async function deleteFormInstance(instanceId: number): Promise<void> {
  await http.delete(`/archive-forms/instances/${instanceId}`)
}

export async function getFormInstance(instanceId: number): Promise<FormInstance> {
  const response = await http.get<ApiEnvelope<FormInstance>>(
    `/archive-forms/instances/${instanceId}`,
  )
  return unwrap(response.data)
}

/** 保存草稿结果（Phase 64：维护档案会带 `revision_no` = 新生成的内容版本号）。 */
export interface DraftSaveResult {
  instance_id: number
  editable: boolean
  warnings: string[]
  /** 维护档案年度记录：本次保存新增的内容版本号（前端提示「已保存，生成 vN」）。 */
  revision_no?: number | null
}

/** 保存草稿（宽松校验；锁定状态后端 409）。 */
export async function saveFormDraft(
  instanceId: number,
  content: Record<string, unknown>,
  archiveId?: number,
): Promise<DraftSaveResult> {
  const response = await http.put<ApiEnvelope<DraftSaveResult>>(
    `/archive-forms/instances/${instanceId}/draft`,
    { content },
    // 无 archiveId 时不传 config，保持调用形态与契约测试一致（params 缺省即 undefined）
    ...(archiveId ? [{ params: { archive_id: archiveId } }] : []),
  )
  return unwrap(response.data)
}

/**
 * 归档件视图项（Phase 129）。
 *
 * `virtual=true` = **按当前内容渲染的视图**（无存储对象 / 无编号 / `file_size` 为空）；
 * `virtual=false` = 存量的 `archive_form_pdf` 成果（149 条那批，`includeHistory` 才返回）。
 */
export interface FormPdfViewRecord extends FormPdfRecord {
  render_key?: string | null
  cached?: boolean
  virtual?: boolean
}

/**
 * 实例的「归档件」列表（Phase 129：**按当前内容渲染的视图**）。
 *
 * 默认只返 1 条虚拟视图项；`includeHistory=true` 时**追加**存量成果（默认不显示、可查）。
 */
export async function listFormPdfs(
  instanceId: number,
  includeHistory = false,
): Promise<FormPdfViewRecord[]> {
  // 无 includeHistory 时**不传第二参** —— 单参调用形态被契约测试锁定
  const extra: [] | [{ params: { include_history: boolean } }] = includeHistory
    ? [{ params: { include_history: true } }]
    : []
  const response = await http.get<ApiEnvelope<FormPdfViewRecord[]>>(
    `/archive-forms/instances/${instanceId}/pdf`,
    ...extra,
  )
  return unwrap(response.data)
}

/**
 * 取归档件（**按当前内容即时渲染**）的 PDF Blob（Phase 129 → Phase 156）。
 *
 * 首次约 5s（含 soffice 转换），命中缓存毫秒返回。走 Blob 而非直链，
 * 保证鉴权与其它请求同源同凭据。
 *
 * **Phase 156**：本函数**只负责取数** —— 曾经在这里 `URL.createObjectURL` +
 * `window.open(url, '_blank')` 开新标签，导致「文件材料是弹窗、表格是新页」两套交互。
 * 现在展示交给 `usePdfPreview().openPdfPreview({ load: () => fetchFormPdfBlob(id) })`，
 * 打开方式（弹窗 / 新页）**不由 API 层决定**。
 */
export async function fetchFormPdfBlob(instanceId: number): Promise<Blob> {
  try {
    // Phase 167 §7：`silent` + 解包 —— 失败原因由预览弹窗展示后端原文
    // 2026-11-17：**单独放宽超时**。全局实例是 20s，而首次渲染要跑一次 soffice
    // （本机实测冷启动 30–70s，生产约 5s），20s 会让"第一次点预览"必然失败、
    // 第二次（命中 Redis 渲染缓存）才毫秒返回 —— 用户看到的就是"预览坏了"。
    const response = await http.get(`/archive-forms/instances/${instanceId}/pdf/render`, {
      responseType: 'blob',
      silent: true,
      timeout: 120_000,
    })
    return response.data as Blob
  } catch (err) {
    return rethrowBlobError(err)
  }
}

/**
 * 取**历史版本**（`archive_revision` 内容快照）渲染出的 PDF Blob（Phase 134 → Phase 156）。
 *
 * 与 `api/archives.ts::fetchRevisionPdfBlob` **同一个端点** —— 那边是审核比对左栏
 * （并排对照）在用，这里是「历史版本 → 预览」在用；两条路都不开新标签，
 * 所以合并成一个语义：**返回 Blob，展示方式由调用方决定**。
 */
export async function fetchRevisionPdfBlob(revisionId: number): Promise<Blob> {
  try {
    const response = await http.get(`/archive-forms/revisions/${revisionId}/pdf/render`, {
      responseType: 'blob',
      silent: true,
      // 同上：首次渲染含 soffice 转换，不能用 20s 默认值
      timeout: 120_000,
    })
    return response.data as Blob
  } catch (err) {
    return rethrowBlobError(err)
  }
}

/** 下载归档件（Phase 129）：按当前内容即时渲染后落盘。 */
export async function downloadFormPdfRendered(
  instanceId: number,
  fileName?: string,
): Promise<void> {
  let response: AxiosResponse<Blob>
  try {
    response = await http.get(`/archive-forms/instances/${instanceId}/pdf/download`, {
      responseType: 'blob',
      silent: true,
    })
  } catch (err) {
    return rethrowBlobError(err)
  }
  saveBlob(response.data as Blob, fileName || `归档件-${instanceId}.pdf`)
}

/** 生成归档 PDF（task:review；同实例同版本幂等返回已有成果）。 */
export async function generateFormPdf(
  instanceId: number,
  force = false,
  archiveId?: number,
): Promise<FormPdfRecord> {
  // 无参数时保持单参调用形态（契约测试锁定）；有 force/archive_id 时才补 body 与 params
  const args: unknown[] = [`/archive-forms/instances/${instanceId}/pdf`]
  if (force || archiveId) {
    args.push(
      undefined,
      {
        params: {
          ...(force ? { force: true } : {}),
          ...(archiveId ? { archive_id: archiveId } : {}),
        },
      },
    )
  }
  const response = await http.post<ApiEnvelope<FormPdfRecord>>(...(args as Parameters<typeof http.post>))
  return unwrap(response.data)
}

/** 下载归档 PDF：统一 Blob 落盘，不拼直链。 */
export async function downloadFormPdf(record: FormPdfRecord): Promise<void> {
  const response = await http.get(`/archive-forms/pdfs/${record.id}/download`, {
    responseType: 'blob',
  })
  saveBlob(response.data as Blob, record.file_name || `${record.pdf_no}.pdf`)
}

// ------------------- Phase 154：表单附件 API 已整体下线 ------------------- //
/**
 * 附件挂载已从前端与旧接口**彻底移除**（Phase 154 §2.3）：
 * 原 `/archive-forms/instances/{id}/attachments`（上传 / 列表）、
 * `/archive-forms/attachments/{id}[/download|/preview-pdf]`（预览 / 下载 / 删除）
 * 全部下线，对应的 `FormAttachmentRecord` / `uploadFormAttachment` / `listFormAttachments` /
 * `deleteFormAttachment` / `previewFormAttachmentPdf` / `downloadFormAttachment(*)` 一并删除。
 *
 * 保留的只有**文件校验**（`utils/attachment.ts` 的白名单 + 50MB 预检）—— 它是
 * 「上传文件即建材料」的前端预检，服务端仍是最终准。
 */


// ------------------- Phase 241：表格「附件列」的佐证 PDF ------------------- //
/**
 * 表81「佐证」这类列：**一格一份 PDF**（用户口径：每行 1 个 / 非必填 / 归档 PDF 显示文件名）。
 *
 * 与 Phase 154 下线的「任务附件」不是一回事：那条是"整个实例挂一批附件"，
 * 这条是"重复表某一行的某一格挂一个文件"，落 `archive_form_attachment`
 * （`instance_id` + `field_key`），内容里存 `{attachment_id, file_name, file_size}`。
 */
export interface FieldAttachmentRef {
  attachment_id: number
  file_name: string
  file_size: number
}

export async function uploadFieldAttachment(
  instanceId: number,
  fieldKey: string,
  file: File,
  replaceAttachmentId?: number | null,
): Promise<FieldAttachmentRef> {
  const form = new FormData()
  form.append('file', file)
  const params: Record<string, string | number> = { field_key: fieldKey }
  if (replaceAttachmentId != null) params.replace_attachment_id = replaceAttachmentId
  const response = await http.post<ApiEnvelope<FieldAttachmentRef>>(
    `/archive-forms/instances/${instanceId}/field-attachments`,
    form,
    { params },
  )
  return unwrap(response.data)
}

export async function deleteFieldAttachment(attachmentId: number): Promise<void> {
  await http.delete(`/archive-forms/field-attachments/${attachmentId}`)
}

export async function fetchFieldAttachmentBlob(attachmentId: number): Promise<Blob> {
  try {
    const response = await http.get(`/archive-forms/field-attachments/${attachmentId}/file`, {
      responseType: 'blob',
      silent: true,
      params: { inline: 1 },
    })
    return response.data as Blob
  } catch (err) {
    return rethrowBlobError(err)
  }
}

/** 下载佐证 PDF（文件名用材料原名）。 */
export async function downloadFieldAttachment(
  attachmentId: number,
  fileName: string,
): Promise<void> {
  const blob = await fetchFieldAttachmentBlob(attachmentId)
  saveBlob(blob, fileName)
}

/** 从 Word（.docx）导入重复表行（2026-12-21）。只解析不写库：调用方把 rows 并入 content 后再保存。 */
export interface WordImportColumn {
  index: number
  header: string
  label: string
  key: string
}

export interface WordImportResult {
  rows: Record<string, string>[]
  total: number
  columns: WordImportColumn[]
  unmatched_headers: string[]
  missing_fields: { key: string; label: string }[]
}

export async function importWordRows(instanceId: number, file: File): Promise<WordImportResult> {
  const body = new FormData()
  body.append('file', file)
  const response = await http.post<ApiEnvelope<WordImportResult>>(
    `/archive-forms/instances/${instanceId}/import-word`,
    body,
  )
  return unwrap(response.data)
}

export async function importPdfRows(instanceId: number, file: File): Promise<WordImportResult> {
  const body = new FormData()
  body.append('file', file)
  const response = await http.post<ApiEnvelope<WordImportResult>>(
    `/archive-forms/instances/${instanceId}/import-pdf`,
    body,
  )
  return unwrap(response.data)
}
