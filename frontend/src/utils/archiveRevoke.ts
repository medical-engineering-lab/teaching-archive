import { ElMessageBox } from 'element-plus'

/** 所有撤销入口共用：必须填写原因，取消返回 null。 */
export async function promptArchiveRevokeReason(
  title: string,
  message: string,
  placeholder = '例如：重复建档、项目取消、配置错误',
): Promise<string | null> {
  const input = await ElMessageBox.prompt(message, title, {
    type: 'warning',
    confirmButtonText: '确认撤销',
    cancelButtonText: '取消',
    inputType: 'textarea',
    inputPlaceholder: placeholder,
    inputValidator: (value: string) => Boolean(value?.trim()) || '请填写撤销原因',
  }).catch(() => null)
  return input?.value.trim() || null
}
