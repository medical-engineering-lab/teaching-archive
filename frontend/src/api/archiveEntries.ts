/**
 * 维护档案「年度记录 + 内容版本」API（Phase 64）。
 *
 * 口径（见 `docs/phase64-maintenance-archive-rework.md`、`docs/api.md` §2.20）：
 *
 * - 一个**逻辑档案**（`archive`）挂多个**年度记录**（`maintenance_item`，2026 / 2027 / …）；
 * - 维护档案**不走审核流程**：`saveArchiveEntry` 就是**直接保存**，每次保存新增一条
 *   `archive_revision`（内容版本），返回 `revision_no`；
 * - `restoreEntryRevision` 是**回退**（新增一条 revision，历史全部保留），不是删除；
 * - `cancelArchiveEntry` 是**只改状态**（`→ cancelled`，不新增版本、不删内容）；
 * - **Phase 154 第 2 批**：附件挂载整体下线 —— 材料只有「在线表格材料 / 文件材料（一个文件）」两类，
 *   文件材料的正文由 `fetchMaterialFile` / `previewMaterialFile` / `downloadMaterialFile` 读取。
 */
import type { AxiosResponse } from 'axios'
import http from './http'
import { rethrowBlobError } from './blobError'
import type { ApiEnvelope } from './types'
import { saveBlob } from '@/utils/download'

/**
 * 年度记录状态（维护档案新状态机；旧值仅存量兼容）。
 *
 * Phase 68：**没有 `locked`** —— 确认只是状态标记，`finalized` 仍可继续编辑，
 * 保存后自动回退 `draft` 并新增一条版本（口径见
 * `docs/phase68-maintenance-unlock-and-entry-attachments.md`）。
 */
export type ArchiveEntryStatus = 'draft' | 'finalized' | 'cancelled'

/** 材料（一个逻辑档案下的一份独立维护材料；Phase 72：不再有「年度」语义）。 */
export interface ArchiveEntry {
  entry_id: number
  archive_id: number
  archive_no: string | null
  /** 学年（仅展示用，Phase 72 起材料面板不再按年分组）。 */
  year: number
  term: number
  /** 材料名（Phase 72）；提交时可自定义，留空由后端自动生成。 */
  title: string | null
  /** 材料编号（Phase 72：`工号-时间戳`），提交后生成。 */
  entry_no: string | null
  /** 归一后的状态（新状态机优先，存量映射到 draft/finalized/cancelled）。 */
  status: string
  /** 库内原始状态（排查 / 兼容用）。 */
  raw_status: string
  user_id: number
  user_name: string | null
  form_id: number | null
  form_instance_id: number | null
  deadline: string | null
  remark: string | null
  /** 内容版本总数。 */
  revision_count: number
  /** 提交次数（`change_type='submit'` 的版本数；Phase 72）。 */
  submit_count: number
  /** 最近提交时间（Phase 72：`maintenance_item.submitted_at`）。 */
  submitted_at: string | null
  /** Phase 73 + Phase 91 §2.3.2：最近提交人（未提交时**回落材料归属人**）。 */
  submitted_by: number | null
  /** Phase 73 + Phase 91 §2.3.2：最近提交人姓名（未提交时显示归属人姓名）。 */
  submitted_by_name: string | null
  /** Phase 91 §2.4.1：该材料归属人对应的协作人记录 id（维护档案无成员 → null）。 */
  member_id: number | null
  /** Phase 91 §2.4.1：协作人姓名（与归属人同源；无成员 → null）。 */
  member_name: string | null
  /** Phase 91 §2.4.1：协作人状态 pending/draft/ready/returned（无成员 → null）。 */
  member_status: string | null
  /**
   * Phase 105 §四.5：该材料归属成员的角色（`OWNER` / `CONTRIBUTOR`；无成员 → null）。
   * 前端据此**不给负责人显示「未确认」**（负责人不需要对自己确认）。
   */
  member_role?: string | null
  current_revision_id: number | null
  current_revision_no: number | null
  current_revision_at: string | null
  current_revision_by: number | null
  current_revision_by_name: string | null
  /** 当前版本对应的归档 PDF（`archive_version.id`）。⚠️ Phase 192 起**仅供下载兼容**，预览不得读它。 */
  pdf_version_id: number | null
  /**
   * Phase 192：材料预览目标与整档 PDF **拆分语义**（后端 `_entry_reads` 下发）。
   * - `entry_pdf_version_id`：材料**自己**的最新归档 PDF（没有就是没有，不回落整档）；
   * - `preview_kind`：预览目标类型，判定顺序固定——自身 PDF → 在线表格实例 →
   *   文件材料附件 → `none`；预览**只准**按它分流，禁止用 `pdf_version_id`（项目档
   *   负责人行会回落整档 PDF，用它预览就是「新建材料预览串档」的根因）。
   */
  entry_pdf_version_id: number | null
  /** Phase 192：项目整档当前 PDF（信息下发；协作人受限视角为 null）。 */
  archive_pdf_version_id: number | null
  /** Phase 192：预览目标类型（`entry_pdf` / `form_instance` / `material_file` / `none`）。 */
  preview_kind?: "entry_pdf" | "form_instance" | "material_file" | "none"
  /** Phase 192：预览目标 ID（PDF 版本 / 实例 / 材料本身；`none` → null）。 */
  preview_target_id?: number | null
  /** Phase 192：不能预览的原因（`none` → 「尚未填写 / 未上传文件」；无权 → 提示语）。 */
  preview_blocked_reason?: string | null
  /**
   * Phase 65 **能力字段**：前端只按这些字段显隐按钮，
   * 不再用 `isSuper` / 角色名 / 多个权限码拼判断（口径见 docs/phase65-teacher-permission-rework.md §7）。
   */
  can_edit: boolean
  /**
   * Phase 81：能否**改名**（材料名列点击）—— 与 `can_edit` **解耦**。
   *
   * 归档后改名属「编辑类写入」，须先进「修改中」再改；而 `can_edit` 在归档态对管理员
   * 仍为 `true`（那是给**填报页进修改流程**用的）→ 不能由它派生改名入口。
   */
  can_rename: boolean
  /** Phase 72：能否提交（保存/提交分离后的独立能力位）。 */
  can_submit: boolean
  can_finalize: boolean
  can_cancel: boolean
  can_reopen: boolean
  can_restore: boolean
  /** Phase 73 §5.4：能否删除该材料（等值 `delete_mode !== 'deny'`，保留旧位不破断言）。 */
  can_delete: boolean
  /**
   * Phase 100 §3：**行级**预览 / 下载能力位（后端 `_entry_reads` 下发）。
   *
   * 协作人看**其他成员**的材料 → 双双 `false`（该行只展示材料名 / 编号 / 状态）；
   * 协作人已确认后**自己**的材料仍可预览 / 下载（只锁编辑 / 删除）。
   * 前端只读本字段显隐按钮，不重算规则。
   */
  can_preview?: boolean
  can_download?: boolean
  /**
   * Phase 97 §3.1（后端 `_entry_reads` 逐行下发）：**删除裁决** ——
   * `direct`（立即真删，不可恢复）/ `review`（登记待删，进档案级审核，通过才真删）/
   * `deny`（无删除权，**不渲染**删除按钮）。前端**只读**，禁止自拼角色规则。
   */
  delete_mode?: 'direct' | 'draft_direct' | 'review' | 'deny'
  /**
   * Phase 74 §3.3：该材料**未软删**的附件数（材料列表展开行显示；一次分组计数下发，无 N+1）。
   */
  attachment_count: number
  /**
   * 2026-12-23：材料用途标记。`'evidence'` = 表29「佐证材料」行（只收 zip/rar/7z 压缩包，
   * 上传入口与下载按钮按它切换策略）；其余行恒为 `null`。
   */
  entry_purpose?: 'evidence' | null
  /** Phase 72：只读原因（后端下发，前端只渲染不推断）。None = 可编辑。 */
  readonly_reason: string | null
}

/** 年度记录详情（多一段所属逻辑档案信息）。 */
export interface ArchiveEntryDetail extends ArchiveEntry {
  archive: {
    id: number
    name: string
    archive_no: string | null
    series_key: string | null
    lifecycle_status: string | null
    status: string
  }
}

/** 保存结果：新增了一条内容版本（Phase 72：保存**不出 PDF**，`pdf_version_id` 恒 null）。 */
export interface ArchiveEntrySaveResult {
  entry_id: number
  archive_id: number
  /** 本次生成的新版本号 —— 前端提示「已保存，生成 vN」。 */
  revision_no: number
  revision_id: number
  status: string
  pdf_version_id: number | null
}

/** 历史版本（列表项，不含内容）。 */
export interface ArchiveEntryRevision {
  revision_id: number
  archive_id: number
  entry_id: number
  revision_no: number
  change_type: 'save' | 'restore' | 'attachment' | 'submit'
  note: string | null
  created_by: number | null
  created_by_name: string | null
  created_at: string
  has_content: boolean
  attachment_count: number
  /** 该版本对应的归档 PDF（`archive_version.id`），可下载「当时 PDF」。 */
  pdf_version_id: number | null
  /** 是否即当前版本。 */
  is_current: boolean
}

/** 版本内附件快照条目。 */
export interface ArchiveEntryAttachmentSnapshot {
  attachment_id: number
  field_key: string
  file_name: string
  file_size: number
  /** 该版本时是否为删除状态（用于还原清单）。 */
  deleted: boolean
}

/** 单个历史版本（含完整内容与附件快照）。 */
export interface ArchiveEntryRevisionDetail extends ArchiveEntryRevision {
  content: Record<string, unknown> | null
  attachments: ArchiveEntryAttachmentSnapshot[]
}

/** 回退结果（新增一条 revision）。 */
export interface ArchiveEntryRestoreResult {
  entry_id: number
  archive_id: number
  revision_no: number
  revision_id: number
  restored_from: number
  status: string
  pdf_version_id: number | null
}

/**
 * Phase 154 第 2 批：**附件挂在 API 层已整体下线**。
 *
 * 材料只剩两类：在线表格材料（内容在 `archive_form_instance`）+ 文件材料
 * （一份材料 = 一个文件）。原 `ArchiveEntryAttachment` 行模型、附件列表 / 上传 /
 * 软删除 / 打包下载全部移除；文件材料的正文走 `previewMaterialFile` / `downloadMaterialFile`。
 * `archive_form_attachment` 表仍由后端保留（单文件存储 + 历史快照来源），但**不再有行级 API**。
 */

function unwrap<T>(payload: ApiEnvelope<T> | T): T {
  if (payload && typeof payload === 'object' && 'data' in (payload as ApiEnvelope<T>)) {
    return (payload as ApiEnvelope<T>).data as T
  }
  return payload as T
}

/* ------------------------------ 材料 ------------------------------ */

/** 逻辑档案下的全部材料（Phase 72：不再按学年/学期分组）。 */
export async function listArchiveEntries(archiveId: number): Promise<ArchiveEntry[]> {
  const response = await http.get<ApiEnvelope<ArchiveEntry[]>>(`/archives/${archiveId}/entries`)
  return unwrap(response.data)
}

/**
 * 新增一份材料（Phase 72 §6.3）：挂到**既有**逻辑档案（不新建 archive），
 * **每次调用新建**（不再按 year/term/form 幂等取旧）；有表时新开一份独立实例。
 * `year`/`term` 已退出业务，留空取档案学年。
 */
export async function addArchiveEntry(
  archiveId: number,
  payload: {
    title?: string | null
    form_id?: number | null
    user_id?: number | null
    deadline?: string | null
  } = {},
): Promise<ArchiveEntryDetail> {
  const response = await http.post<ApiEnvelope<ArchiveEntryDetail>>(
    `/archives/${archiveId}/entries`,
    payload,
  )
  return unwrap(response.data)
}

/** 幂等补建结果：`created=false` 表示未新建（已存在，或无创建权限）。 */
export interface ArchiveEntryEnsureResult {
  archive_id: number
  created: boolean
  entry_id: number | null
  form_instance_id: number | null
  revision_no: number | null
  entries: ArchiveEntry[]
  /** Phase 65 档案级能力：`can_add_entry` 决定「新增年度」入口显隐（教师端恒 false）。 */
  capabilities: ArchiveEntryCapabilities
}

/** 档案级能力（Phase 65，随 `ensure` 返回）。 */
export interface ArchiveEntryCapabilities {
  can_add_entry: boolean
  can_ensure: boolean
}

/**
 * **幂等补建**当前年度记录（打开维护档案详情时调用）。
 *
 * 取或建 `(archive_id, year, term)` 年度记录，并补 `form_instance` 与初始 revision；
 * 重复调用不产生重复数据，**绝不创建新 archive**。
 * 无创建权限时后端只读返回（`created=false`），不报错。
 * 调用方应**静默处理失败** —— 绝不能因此让详情页打不开。
 */
export async function ensureArchiveEntries(
  archiveId: number,
  payload: { year?: number; term?: number } = {},
): Promise<ArchiveEntryEnsureResult> {
  const response = await http.post<ApiEnvelope<ArchiveEntryEnsureResult>>(
    `/archives/${archiveId}/entries/ensure`,
    payload,
  )
  return unwrap(response.data)
}

export async function getArchiveEntry(entryId: number): Promise<ArchiveEntryDetail> {
  const response = await http.get<ApiEnvelope<ArchiveEntryDetail>>(`/archive-entries/${entryId}`)
  return unwrap(response.data)
}

/**
 * **直接保存**年度记录内容（不提交审核）。
 *
 * `content` 留空时后端快照当前在线表格内容；每次调用都新增一个内容版本。
 */
export async function saveArchiveEntry(
  entryId: number,
  payload: { content?: Record<string, unknown> | null; note?: string | null } = {},
): Promise<ArchiveEntrySaveResult> {
  const response = await http.put<ApiEnvelope<ArchiveEntrySaveResult>>(
    `/archive-entries/${entryId}`,
    payload,
  )
  return unwrap(response.data)
}

/** 确认年度记录（`draft → finalized`）。 */
export async function finalizeArchiveEntry(
  entryId: number,
  payload: { note?: string | null } = {},
): Promise<ArchiveEntryDetail> {
  const response = await http.post<ApiEnvelope<ArchiveEntryDetail>>(
    `/archive-entries/${entryId}/finalize`,
    payload,
  )
  return unwrap(response.data)
}

/**
 * **提交材料**（Phase 72 保存/提交分离）：
 * 落一条 `change_type='submit'` 版本 + **生成一份归档 PDF**；`title` 可留空（后端自动生成编号）。
 * 可多次提交 —— 每次提交都会新增版本与对应 PDF。
 */
export async function submitArchiveEntry(
  entryId: number,
  payload: { title?: string | null } = {},
): Promise<ArchiveEntrySubmitResult> {
  const response = await http.post<ApiEnvelope<ArchiveEntrySubmitResult>>(
    `/archive-entries/${entryId}/submit`,
    payload,
  )
  return unwrap(response.data)
}

/** 提交结果（Phase 72）。 */
export interface ArchiveEntrySubmitResult {
  entry_id: number
  archive_id: number
  status: string
  /** 本次生成的材料名（留空时为自动命名）。 */
  title: string
  /** 本次生成的材料编号（工号-时间）。 */
  entry_no: string
  revision_no: number
  revision_id: number
  /** 本次提交生成的归档 PDF（`archive_version.id`）。 */
  pdf_version_id: number | null
  /** 提交时间（ISO）。 */
  submitted_at: string | null
}

/**
 * 作废年度记录（`draft/finalized → cancelled`）。
 *
 * **只改状态**：不新增 revision、不删内容 / 版本 / 附件，也不删档案。
 * 负责人只能作废 `draft`；管理员可作废 `finalized`（`reopen` 可撤销取消）。
 */
export async function cancelArchiveEntry(
  entryId: number,
  payload: { reason?: string | null } = {},
): Promise<ArchiveEntryDetail> {
  const response = await http.post<ApiEnvelope<ArchiveEntryDetail>>(
    `/archive-entries/${entryId}/cancel`,
    payload,
  )
  return unwrap(response.data)
}

/**
 * 撤销取消（仅管理员：`cancelled → draft`）。
 *
 * Phase 68：「重新开放」这个说法已废 —— 维护档案没有锁定，`finalized` 教师本人
 * 直接继续编辑即可，只有「已取消」需要管理员撤销。
 */
export async function reopenArchiveEntry(
  entryId: number,
  payload: { reason?: string | null } = {},
): Promise<ArchiveEntryDetail> {
  const response = await http.post<ApiEnvelope<ArchiveEntryDetail>>(
    `/archive-entries/${entryId}/reopen`,
    payload,
  )
  return unwrap(response.data)
}

/**
 * **修改信息**（Phase 73 §3.2）：只改材料名 —— 不生成 revision、不出 PDF、不改编号。
 * 权限走 Phase 73 §5.2 状态矩阵；已归档需先发起修改申请。
 */
export async function updateArchiveEntryInfo(
  entryId: number,
  payload: { title: string },
): Promise<{ entry_id: number; archive_id: number; title: string; old_title: string | null }> {
  const response = await http.patch<
    ApiEnvelope<{ entry_id: number; archive_id: number; title: string; old_title: string | null }>
  >(`/archive-entries/${entryId}`, payload)
  return unwrap(response.data)
}

/** 删除材料返回体（Phase 95 §3 / Phase 97 §3.4）：`cancelled=true` = 登记待删而非真删。 */
export interface DeleteArchiveEntryResult {
  entry_id: number
  archive_id: number
  /** 直删（超管 / 学院）→ 缺省；教研登记待删 → `true`。 */
  cancelled?: boolean
  /** Phase 97：与 `cancelled` 同义的显式待删位（前端两处都判，向后兼容）。 */
  pending?: boolean
  /**
   * Phase 102 §3.2：本次是否已把档案送入 `ARCHIVE_AMEND` 流程（review 模式恒 `true`）——
   * 配套文案「删除申请已提交，等待审核」。`pending=true && submitted=true` = 已送审待删。
   */
  submitted?: boolean
  deleted_revisions: number
  deleted_attachments: number
  deleted_pdf_versions: number
  deleted_files: number
  /**
   * v3 §1.1：维护配置「接棒」**真发生**时非空 ——
   * `{"item_id", "title"}` 指向接手该配置的同表材料；否则为 `null`（防误报）。
   * 前端据此提示「关联维护配置已转至〈材料名〉」（B 档：告知，不二次确认）。
   */
  transferred_to?: { item_id: number; title: string | null } | null
  /**
   * 2026-12-22：仅附件型档案只剩一份文件材料时，删除 = **清空已上传文件**（材料行保留）。
   * 后端返回 `cleared: true`，前端据此提示「已清空该材料的上传内容」而不是「已删除材料」。
   */
  cleared?: boolean
}

/**
 * **删除材料**（Phase 97 §3.3/§3.4 分级，判据 = 后端 `material_delete_mode`）：
 * 超管（可跨院）/ 学院（本院）→ **直接真删**（连内容版本、附件、归档 PDF、表格实例与
 * 物理文件一起删，不可恢复）；教研（本院本室 + 档案已归档）→ **登记待删**
 * （返回体 `cancelled=true`，随「提交审核档案」送审，通过才真删、退回则恢复原状态）；
 * 教师 → 403。一个档案至少留 1 条未作废材料（违反 → 400）。调用方必须先二次确认。
 */
export async function deleteArchiveEntry(
  entryId: number,
): Promise<DeleteArchiveEntryResult> {
  const response = await http.delete<ApiEnvelope<DeleteArchiveEntryResult>>(
    `/archive-entries/${entryId}`,
  )
  return unwrap(response.data)
}

/* ------------------------------ 内容版本 ------------------------------ */

/** 历史版本列表（元数据，不含内容）。 */
export async function listEntryRevisions(entryId: number): Promise<ArchiveEntryRevision[]> {
  const response = await http.get<ApiEnvelope<ArchiveEntryRevision[]>>(
    `/archive-entries/${entryId}/revisions`,
  )
  return unwrap(response.data)
}

/** 单个历史版本（含内容与附件快照）—— 供预览 / 对比。 */
export async function getEntryRevision(
  entryId: number,
  revisionId: number,
): Promise<ArchiveEntryRevisionDetail> {
  const response = await http.get<ApiEnvelope<ArchiveEntryRevisionDetail>>(
    `/archive-entries/${entryId}/revisions/${revisionId}`,
  )
  return unwrap(response.data)
}

/** 回退到指定版本（**新增** revision，历史版本全部保留）。 */
export async function restoreEntryRevision(
  entryId: number,
  revisionId: number,
): Promise<ArchiveEntryRestoreResult> {
  const response = await http.post<ApiEnvelope<ArchiveEntryRestoreResult>>(
    `/archive-entries/${entryId}/revisions/${revisionId}/restore`,
  )
  return unwrap(response.data)
}

/** 删除历史记录的结果（Phase 75 §2.5）。 */
export interface ArchiveEntryRevisionDeleteResult {
  entry_id: number
  archive_id: number
  revision_id: number
  revision_no: number
  pdf_version_id: number | null
  deleted_files: number
  current_revision_no: number
}

/**
 * Phase 75 §2.5：**删除某条历史记录**（仅**非当前版本**）—— 连同其归档 PDF 与文件一起删。
 *
 * 当前版本（该材料最新 `revision_no`）会被后端 400 拒绝：需先回退到别的版本再删。
 * 破坏留痕的操作，后端强制写审计日志。
 */
export async function deleteEntryRevision(
  entryId: number,
  revisionId: number,
): Promise<ArchiveEntryRevisionDeleteResult> {
  const response = await http.delete<ApiEnvelope<ArchiveEntryRevisionDeleteResult>>(
    `/archive-entries/${entryId}/revisions/${revisionId}`,
  )
  return unwrap(response.data)
}

/* --------------------- 档案级内容版本（Phase 93，项目档案） --------------------- */

/**
 * 档案级历史版本（`maintenance_item_id IS NULL` 的 `archive_revision`）。
 *
 * Phase 93 §1：项目档案的历史 = **内容版本**（一次保存 / 提交 / 回退 / 附件增删 = 一条），
 * `content_json` 是**全实例聚合** `{ "<form_instance_id>": {…} }`（整档回退才原子）。
 * 与「归档文件」（`archive_version`）是两条并存的链。
 */
export interface ArchiveRevisionRow {
  revision_id: number
  archive_id: number
  revision_no: number
  change_type: 'save' | 'submit' | 'restore' | 'attachment'
  note: string | null
  pdf_version_id: number | null
  created_by: number | null
  created_by_name: string | null
  created_at: string
  attachment_count: number
  has_content: boolean
  /** 是否即当前（最大 `revision_no`）版本 —— 当前版本不可删。 */
  is_current: boolean
}

/** 档案级版本列表 + 能力位（回退 / 删除，后端下发，前端不重算）。 */
export interface ArchiveRevisionListResult {
  archive_id: number
  can_restore: boolean
  can_delete: boolean
  items: ArchiveRevisionRow[]
}

/** 单个档案级版本（含聚合内容与附件清单快照）。 */
export interface ArchiveRevisionDetail extends ArchiveRevisionRow {
  /** 聚合内容：`{ "<form_instance_id>": {…} }`。 */
  content: Record<string, Record<string, unknown>>
  attachments: ArchiveEntryAttachmentSnapshot[]
}

/** 整档回退结果（**新增**一条 `restore`，历史全留）。 */
export interface ArchiveRevisionRestoreResult {
  archive_id: number
  revision_id: number
  revision_no: number
  restored_from: number
  instances_restored: number
}

/** 删除档案级历史记录的结果（当前版本会被后端 400 拒删）。 */
export interface ArchiveRevisionDeleteResult {
  archive_id: number
  revision_id: number
  revision_no: number
  current_revision_no: number
  /** 该版本关联的归档 PDF 是否保留（「归档文件」是另一条链，恒 true）。 */
  pdf_version_kept: boolean
}

/** Phase 93 §3.3：档案级历史版本列表（项目档案「历史记录」页签）。 */
export async function listArchiveRevisions(
  archiveId: number,
): Promise<ArchiveRevisionListResult> {
  const response = await http.get<ApiEnvelope<ArchiveRevisionListResult>>(
    `/archives/${archiveId}/archive-revisions`,
  )
  return unwrap(response.data)
}

/** Phase 93 §3.3：单个档案级版本（含聚合内容）—— 预览走字段级渲染，不走 preview-ticket。 */
export async function getArchiveRevision(
  archiveId: number,
  revisionId: number,
): Promise<ArchiveRevisionDetail> {
  const response = await http.get<ApiEnvelope<ArchiveRevisionDetail>>(
    `/archives/${archiveId}/archive-revisions/${revisionId}`,
  )
  return unwrap(response.data)
}

/** Phase 93 §1：整档回退（**新增** `restore`，不覆盖、不删历史；不动归档 PDF）。 */
export async function restoreArchiveRevision(
  archiveId: number,
  revisionId: number,
): Promise<ArchiveRevisionRestoreResult> {
  const response = await http.post<ApiEnvelope<ArchiveRevisionRestoreResult>>(
    `/archives/${archiveId}/archive-revisions/${revisionId}/restore`,
  )
  return unwrap(response.data)
}

/** Phase 93 §1：删除一条**非当前版本**的档案级历史记录（当前版本后端 400）。 */
export async function deleteArchiveRevision(
  archiveId: number,
  revisionId: number,
): Promise<ArchiveRevisionDeleteResult> {
  const response = await http.delete<ApiEnvelope<ArchiveRevisionDeleteResult>>(
    `/archives/${archiveId}/archive-revisions/${revisionId}`,
  )
  return unwrap(response.data)
}

/** Phase 88：**上传文件即建材料**的结果。 */
export interface ArchiveEntryUploadResult {
  entry_id: number
  archive_id: number
  /** 材料名（后端取文件名，或调用方传入的 `title`）。 */
  title: string | null
  attachment_id: number
  file_name: string
  file_size: number
}

/**
 * Phase 88 §2.1：**上传文件即建材料**（`POST /archives/{archive_id}/entries/upload`）。
 *
 * 「材料清单 → 上传文件」（无表档案）与「附件页签 → 上传附件」（仅附件档案）**共用**：
 * 服务端先建一条 `form_id IS NULL` 的材料，再把文件挂到它上面。
 * ⚠️ **每次调用 = 一条新的独立材料**（后端口径：材料条数随上传次数增长是**预期**，
 * 不要做成「合并到同一条材料」——那会丢掉「每次提交」的语义）。
 *
 * **Phase 88 §2.6**：`ownerUserId` 传值时 = **管理员代该负责人上传** ——
 * 材料归属该负责人，附件上传人仍记实际调用者；非管理员传该参数后端 403。
 *
 * **Phase 154**：它是**文件材料**的唯一创建入口（附件挂载下线后「行内追加附件」已不存在）。
 *
 * ⚠️ **Phase 240：前端已无调用点** —— 材料清单的 `+ 新增材料 → 上传文件建材料` 入口被
 * 用户裁决下线（与行内「上传文件」重复），材料改由后端按任务 / 栏目自动铺。
 * 函数与后端端点（`POST /archives/{id}/entries/upload`）**都保留**：它是
 * 「上传即建材料」的唯一实现，将来需要「额外补交一份材料」时直接复用，别另写一套。
 */
export async function uploadArchiveEntry(
  archiveId: number,
  file: File,
  title?: string | null,
  ownerUserId?: number | null,
): Promise<ArchiveEntryUploadResult> {
  const form = new FormData()
  form.append('file', file)
  const params: Record<string, string | number> = {}
  if (title) params.title = title
  if (ownerUserId != null) params.owner_user_id = ownerUserId
  const response = await http.post<ApiEnvelope<ArchiveEntryUploadResult>>(
    `/archives/${archiveId}/entries/upload`,
    form,
    { params: Object.keys(params).length ? params : undefined },
  )
  return unwrap(response.data)
}

/* ------------------------- 文件材料正文（单文件） ------------------------- */

/**
 * 文件材料（`form_id IS NULL`）的**唯一正文文件**（Phase 154 §2.3）。
 *
 * 返回 Blob（inline=true 时后端以内联方式输出，供 `PdfViewer` 直接渲染）。
 * 在线表格材料调用会 400 —— 它的内容在填报页，不在这里。
 */
export async function fetchMaterialFile(entryId: number, inline = false): Promise<Blob> {
  const response = await http.get(`/archive-entries/${entryId}/material-file`, {
    params: inline ? { inline: true } : undefined,
    responseType: 'blob',
  })
  return response.data as Blob
}

/**
 * 预览文件材料：取**后端渲染好的 PDF**（Phase 155）。
 *
 * Word / Excel / PPT 浏览器不能内联渲染，用「新窗口打开 blob」只会触发下载
 * （文件名还是 UUID）。所以预览统一走后端 `material-preview`：原件 → PDF，
 * 前端交给 `PdfViewer` 渲染。**下载原件**仍走 `downloadMaterialFile`。
 *
 * 失败时抛后端错误（415 不支持 / 422 转换失败或页数过多 / 404 无文件），
 * `error.message` 是**后端原文**（经 `messageForCode` 换中文），调用方原样展示。
 *
 * `silent: true` —— 错误由预览弹窗内的 `el-result` 呈现；不再让拦截器弹一次
 * 转瞬即逝的全局 toast（用户还没看清就被弹窗盖住，等于没提示）。
 */
export async function previewMaterialPdf(entryId: number): Promise<Blob> {
  try {
    // Phase 249：**单独放宽超时**（与 `fetchFormPdfBlob` / `fetchRevisionPdfBlob` 对齐）。
    // 首次预览要等后端把 docx/xlsx 转成 PDF，旧值走全局 20s —— 20 秒一到前端先断开，
    // 用户看到「无法在线预览 / timeout of 20000ms exceeded」，而转换其实还在跑。
    const response = await http.get(`/archive-entries/${entryId}/material-preview`, {
      responseType: 'blob',
      silent: true,
      timeout: 120_000,
    })
    return response.data as Blob
  } catch (err) {
    return rethrowBlobError(err)
  }
}

/** `POST /archive-entries/{id}/file` 的返回体（Phase 154 §3）。 */
export interface MaterialFileReplaceResult {
  entry_id: number
  attachment_id: number
  file_name: string
  file_size: number
  revision_no: number | null
}

/**
 * **替换文件材料的正文文件**（Phase 154 §3）。
 *
 * 原地换掉该材料的唯一正文文件 —— **不新建材料、不改 `entry_id`**；
 * 旧文件由后端软删（不物理删、不回写历史附件快照），新文件落一条 `attachment` 版本。
 * 材料名默认不动，传 `title` 才改。在线表格材料调用 → 400。
 */
export async function replaceMaterialFile(
  entryId: number,
  file: File,
  title?: string | null,
): Promise<MaterialFileReplaceResult> {
  const form = new FormData()
  form.append('file', file)
  const params: Record<string, string> = {}
  if (title && title.trim()) params.title = title.trim()
  const response = await http.post<ApiEnvelope<MaterialFileReplaceResult>>(
    `/archive-entries/${entryId}/file`,
    form,
    { params: Object.keys(params).length ? params : undefined },
  )
  return unwrap(response.data)
}

/** 下载文件材料的正文（文件名优先取响应头，其次调用方给的名字）。 */
export async function downloadMaterialFile(
  entryId: number,
  fallbackName?: string | null,
): Promise<void> {
  let response: AxiosResponse<Blob>
  try {
    // Phase 167 §7：`silent` + 解包 —— 否则 403 / 404 的后端原文会被 Blob 吞成「请求失败」
    response = await http.get(`/archive-entries/${entryId}/material-file`, {
      responseType: 'blob',
      silent: true,
    })
  } catch (err) {
    return rethrowBlobError(err)
  }
  const disposition = response.headers['content-disposition'] as string | undefined
  const encodedName = disposition?.match(/filename\*=UTF-8''([^;]+)/i)?.[1]
  const name = encodedName
    ? decodeURIComponent(encodedName)
    : (fallbackName?.trim() || `material-${entryId}`)
  saveBlob(response.data as Blob, name)
}

/* --------------------------- 版本 PDF 下载 --------------------------- */

/**
 * 下载指定归档版本文件（历史版本页「下载当时 PDF」）。
 *
 * `versionId` 取版本项里的 `pdf_version_id`。缺失时抛错，由调用方提示「该版本无 PDF」。
 */
export async function downloadArchiveVersion(
  versionId: number,
  fileName?: string | null,
): Promise<void> {
  let response: AxiosResponse<Blob>
  try {
    response = await http.get(`/archive-versions/${versionId}/download`, {
      responseType: 'blob',
      silent: true,
    })
  } catch (err) {
    return rethrowBlobError(err)
  }
  saveBlob(response.data as Blob, fileName || `archive-${versionId}.pdf`)
}
