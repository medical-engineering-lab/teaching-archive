/** 业务错误码到用户可见提示的映射。不根据错误文案猜测权限。 */

const FILE_MESSAGES: Record<number, string> = {
  41001: '文件超过大小限制',
  41002: '文件类型不被允许',
  41003: '文件内容与扩展名不一致',
  41004: '文件头校验失败，可能不是真实文件',
  41005: '文件不存在或已被清理',
  41006: '文件存储不可用，请稍后重试',
  41007: '文件校验值不一致',
  41008: '文件格式转换失败，请重试或重新上传',
  41009: '预览凭证已过期，请重新打开预览',
  // Phase 155 §5：页数超过 `MATERIAL_PREVIEW_MAX_PAGES`（默认 200）→ 不可在线预览。
  41010: '文件页数过多，请下载原件',
  40910: '版本冲突，请刷新后重试',
}

export function messageForCode(code: number, fallback?: string): string {
  if (code === 40300 || code === 40301 || code === 40302) return '无权限访问该资源'
  if (code === 40100 || code === 40102 || code === 40103) return '登录状态已失效，请重新登录'
  if (code === 40101) return '用户名或密码错误'
  if (code === 40106) return '该账号已在其他终端登录，请重新登录'
  if (code === 40105) return '登录失败次数过多，请稍后再试'
  // Phase 92 §3：**只有真 403 才说「无权限」**；400 / 404 一律**透出后端原文** ——
  // 后端为「状态类」失败（如材料缺可填写实例）写的是可执行的人话，吞成
  // 「资源不存在或无权查看」会把状态问题伪装成权限问题（用户读成「协作人没权限」）。
  // 仅在确实拿不到后端 message 时才回退通用文案。
  if (code === 40400) {
    const detail = (fallback ?? '').trim()
    return detail || '资源不存在或无权查看'
  }
  if (code === 42200) return '提交的参数有误，请检查表单'
  if (code === 50000) {
    // Phase 38：500 必须把**后端给出的明确原因**透出来，不能统一吞成「服务异常」。
    // 后端在可读场景（业务校验失败、依赖缺失等）会把具体 message 放在信封里；
    // 只有确实拿不到有用信息时才退回通用文案。
    const detail = (fallback ?? '').trim()
    if (detail && detail !== 'Internal Server Error' && detail !== '服务异常，请稍后重试') {
      return detail
    }
    return '服务异常，请稍后重试'
  }
  return FILE_MESSAGES[code] ?? fallback ?? '请求失败'
}

export function isAuthError(code: number): boolean {
  return code >= 40100 && code < 40200
}
