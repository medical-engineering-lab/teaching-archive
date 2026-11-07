/**
 * Phase 168：**删除档案**的前端唯一入口（管理端卡片 / 教师端「已归档」卡片共用）。
 *
 * 之前这段（确认框文案 + 删除原因 + `deleteArchive` + 成功提示）只存在于
 * `ArchivesView.onDelete`；教师端要加「删除 / 申请删除」就得再抄一份 —— 两份文案
 * 必然漂移。这里收成一处，两端只决定**按钮文案**（按后端能力位），执行完全共用。
 *
 * 文案分档只看 `canDelete`（= 后端 `delete_mode === 'direct'`）：
 *
 * ```text
 * true  直删：删除后可在「含已删除」筛选中恢复
 * false 申请：教师由教研室审核（未设则学院）、教研室管理员由学院审核
 * ```
 *
 * ⚠️ 权限判据**不在这里**：调用方必须读后端能力位（`can_delete` / `delete_mode`），
 * 前端不按角色写死「教研 = 申请删除」。本函数只按传入的 `canDelete` 切文案。
 */
import { ElMessage, ElMessageBox } from 'element-plus'
import { deleteArchive } from '@/api/archives'
import { notifyError } from '@/utils/notify'

export interface DeleteArchiveInput {
  archiveId: number
  /** 档案名（确认框里给人看，项目档案传 project_name / 表名）。 */
  name: string
  /** 是否**直接删除**（后端 `can_delete` / `delete_mode === 'direct'`）；否则走申请审核。 */
  canDelete: boolean
}

/**
 * 弹确认框并删除 / 申请删除档案。
 *
 * @returns `true` = 已提交（直删成功 / 审核申请已提交）；`false` = 用户取消或失败
 *          （失败已 `notifyError` 上屏）。**列表刷新由调用方负责**（管理端还要拉全量、
 *          教师端只刷自己那三个页签）。
 */
export async function deleteArchiveWithConfirm(
  input: DeleteArchiveInput,
): Promise<boolean> {
  const { archiveId, name, canDelete } = input
  const confirmed = await ElMessageBox.prompt(
    canDelete
      ? `删除档案「${name}」？删除后可在「含已删除」筛选中恢复。\n可填写删除原因（可选）：`
      : `删除档案「${name}」需审核：提交后由审核人处理。\n请填写删除原因（可选）：`,
    '删除档案',
    {
      type: 'warning',
      confirmButtonText: canDelete ? '确认删除' : '提交删除',
      cancelButtonText: '取消',
      inputType: 'textarea',
      inputPlaceholder: '例如：重复上传、内容作废',
    },
  ).catch(() => null)
  if (!confirmed) return false
  try {
    const result = await deleteArchive(
      archiveId,
      (confirmed.value || '').trim() || undefined,
    )
    // 后端终判：`deleted`（直删生效）/ 否则 `review_requested`（进入 ARCHIVE_DELETE 审核）
    if (result.deleted) ElMessage.success('档案已删除，可在「含已删除」筛选中恢复')
    else ElMessage.success('已提交删除审核，审核通过后档案才会删除')
    return true
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '删除失败')
    return false
  }
}
