/**
 * 填报页只读原因的展示映射（Phase 71 建立，Phase 72 扩充）。
 *
 * 口径：只读原因由**后端下发**（`FormInstanceRead.readonly_reason`），
 * 前端只渲染、**禁止在视图里自行推断**（此前「维护档案一律显示已作废」的
 * 误导文案就是视图推断导致的，见 `docs/phase71-maintenance-archive-editable-gate.md` §4.4）。
 *
 * 取值（`backend/app/schemas/forms.py`）：
 * - `task_item_locked` —— 任务项通道，`item.status` 不可编辑（已提交 / 审核中 / 已完成）；
 * - `maintenance_cancelled` —— 材料已删除（撤销取消后恢复）；
 * - `maintenance_archived` —— 维护档案已归档（Phase 73：教研/学院需先发起修改申请，
 *   修改中申请人可编辑；负责人只读）；
 * - `deadline_passed` —— 已过截止（Phase 72 遗留枚举，Phase 73 起截止时间不再是编辑闸门，
 *   后端不再产生；保留映射兜底旧数据）；
 * - `maintenance_no_entry` —— 未找到对应材料（兜底）；
 * - `project_scope_denied` —— **Phase 82**：项目档案里协作人打开了**不在自己
 *   `assigned_scope`** 里的表（或别的成员的表）→ 只读可查看（负责人全可写）；
 * - `archive_status` —— 档案状态闸门（项目 / 手工档案 archived / void）。
 * - `archive_reviewing` —— **Phase 154**：档案正在审核中（`submitted` / `reviewing`），
 *   负责人 / 管理员 / 超管**一律只读**，唯一出口是审核弹窗；退回后自动恢复编辑。
 */

export const FORM_READONLY_REASON_LABELS: Record<string, string> = {
  task_item_locked: '当前任务环节已锁定（已提交 / 审核中 / 已完成），不能再修改。',
  maintenance_cancelled: '该材料已删除，不可再编辑；如需恢复请联系管理员「撤销取消」。',
  maintenance_archived: '档案已归档，不能直接修改；教研/学院管理员请先发起修改申请。',
  deadline_passed: '已到截止时间并自动提交，如需修改请联系教研室。',
  maintenance_no_entry: '未找到对应的材料，暂不可编辑；请联系管理员核查。',
  project_scope_denied:
    '这张表不在你的负责范围内，只能查看不能修改；如需调整请让项目负责人重新分配。',
  archive_status:
    '当前状态不允许编辑（已提交 / 审核中 / 已归档），保存与提交均已禁用；如需变更请先发起修改申请。',
  // Phase 154：审核中专属文案（口径由交办单固定，别再改写成「已提交 / 已归档」混合句）。
  archive_reviewing: '档案正在审核中，当前不可修改；请等待审核结果，退回后再修改。',
}

/** 兜底文案（后端给了未识别的枚举值时）。 */
export const FORM_READONLY_REASON_FALLBACK = '当前状态不允许编辑。'

/**
 * 只读原因 → 提示文案。可编辑（`reason` 为空）返回 null，视图侧用 `v-if` 隐藏。
 */
export function readonlyHint(reason?: string | null): string | null {
  if (!reason) return null
  return FORM_READONLY_REASON_LABELS[reason] ?? FORM_READONLY_REASON_FALLBACK
}
