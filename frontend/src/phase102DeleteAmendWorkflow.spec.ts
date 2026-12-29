/**
 * Phase 102：删除/修改工作流（只改前后端接线）—— 契约。
 *
 * 覆盖（docs/phase102-maintenance-delete-and-amend-workflow.md §7 前端部分）：
 * ① 详情主按钮「提交修改并审核 / 提交修改」（`amendPrimary` 两态 + 优先级最高）；
 * ② `discardArchiveAmend` API（`POST /archives/{id}/discard-amend`）；
 * ③ FormFillView：档案填报统一「保存并返回」，提交 / 废弃只在详情页；
 * ④ FormFillView.beforeRouteLeave / Drawer.before-close **退出三选项**
 *    （保存并返回 / 放弃修改 / 继续编辑，`distinguishCancelAndClose`）；
 * ⑤ ArchivesView 删除按钮文案按 `row.can_delete` 分流（不再拼 isSuper / hasReviewer）；
 * ⑥ ArchiveEntryContent review 模式 =「提交删除申请」；2026-10-17 反转（DR-013）：
 *    只登记待删（pending），提示去点「提交修改并审核」，不再自动送审。
 *
 * ⚠️ 源码审查断言前**必须先剥注释**（JSDoc 会文档化端点 / 符号，裸断言必误挂）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'

const mocks = vi.hoisted(() => ({
  post: vi.fn(),
}))

vi.mock('@/api/http', () => ({
  default: { get: vi.fn(), post: mocks.post },
}))

import { discardArchiveAmend } from '@/api/archives'
import {
  resolvePrimaryAction,
  type ArchiveActionInput,
} from '@/utils/archiveActions'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
}

function envelope<T>(data: T) {
  return { data: { code: 0, message: 'ok', data } }
}

beforeEach(() => {
  mocks.post.mockReset()
})

describe('Phase 102 §4.2 discardArchiveAmend API', () => {
  it('POST /archives/{id}/discard-amend 并解包详情', async () => {
    const detail = { id: 277, review_kind: null }
    mocks.post.mockResolvedValue(envelope(detail))
    const out = await discardArchiveAmend(277)
    expect(mocks.post.mock.calls[0][0]).toBe('/archives/277/discard-amend')
    expect(out).toEqual(detail)
  })
})

describe('Phase 102 §4.3 详情主按钮「提交修改」', () => {
  const base = {
    confirm_blocked_reason: null,
    detail: {
      id: 277,
      archive_no: 'M-1-3-S1-202500-6',
      archive_type: 'MAINTENANCE',
      status: 'archived',
      has_pending_amend: true,
      can_submit_amend: true,
      can_attempt_submit_maintenance: true,
      can_submit_project: false,
      can_review_archive: false,
      requires_review: true,
    },
    entry: null,
  } as unknown as ArchiveActionInput

  it('修改中 + 本人申请人 + 有审核人 → 「提交修改并审核」，且优先级高于「提交」', () => {
    const action = resolvePrimaryAction(base)
    expect(action?.code).toBe('submit_amend')
    expect(action?.label).toBe('提交修改并审核')
  })

  it('无审核人（requires_review=false）→ 「提交修改」（免审直接生效）', () => {
    const action = resolvePrimaryAction({
      ...base,
      detail: { ...base.detail, requires_review: false },
    } as ArchiveActionInput)
    expect(action?.code).toBe('submit_amend')
    expect(action?.label).toBe('提交修改')
  })

  it('非申请人（can_submit_amend=false）→ 不给提交修改（回落「提交」）', () => {
    const action = resolvePrimaryAction({
      ...base,
      detail: { ...base.detail, can_submit_amend: false },
    } as ArchiveActionInput)
    expect(action?.code).toBe('submit_maintenance')
  })

  it('仅处于修改中但能力位未下发 → 不误显示提交修改', () => {
    const action = resolvePrimaryAction({
      ...base,
      detail: { ...base.detail, has_pending_amend: true, can_submit_amend: false },
    } as ArchiveActionInput)
    expect(action?.code).not.toBe('submit_amend')
  })

  it('项目档案同样支持「提交修改」主按钮', () => {
    const action = resolvePrimaryAction({
      ...base,
      detail: {
        ...base.detail,
        archive_type: 'PROJECT',
        can_submit_project: true,
        status: 'draft',
      },
    } as unknown as ArchiveActionInput)
    expect(action?.code).toBe('submit_amend')
    expect(action?.label).toBe('提交修改并审核')
  })
})

describe('Phase 102 §4.3 FormFillView：统一保存并返回', () => {
  const view = source('./views/FormFillView.vue')

  it('填报页不再承载提交 / 废弃，详情页是唯一入口', () => {
    expect(view).not.toContain('onSubmitAmend')
    expect(view).not.toContain('amendSubmitLabel')
    expect(view).not.toContain('submitArchiveAmend')
    expect(view).not.toContain('discardArchiveAmend')
    // Phase 254：那句灰色说明已按用户口径删除，改钉**行为**（保存并返回 = 唯一出口）
    expect(view).toContain('onSaveAndReturn')
    expect(view).not.toContain('onSubmitAmend')
  })

  it('保存并返回：保存成功置 skipExitGuard，并按来源携带原页签返回', () => {
    const archives = source('./views/ArchivesView.vue')
    expect(view).toContain('保存并返回')
    expect(view).toContain('skipExitGuard = true')
    expect(view).toContain("const [path, search = ''] = returnPath.value.split('?')")
    expect(view).toContain("params.set('archive_id', String(archiveId))")
    expect(view).toContain("params.set(path === '/archives' ? 'tab' : 'detail_tab', returnTab)")
    expect(archives).toContain('const queryArchiveId = Number(route.query.archive_id ?? 0)')
    expect(archives).toContain('void openDetailById(queryArchiveId, queryTab)')
  })

  it('退出三选项：保存并返回 / 放弃修改 / 继续编辑', () => {
    expect(view).toContain('distinguishCancelAndClose: true')
    expect(view).toContain("confirmButtonText: '保存并返回'")
    expect(view).toContain("cancelButtonText: '放弃修改'")
    expect(view).toContain('await performSaveDraft()')
  })

  it('未保存离开提示只对管理端保留，教师填报不拦', () => {
    expect(view).toContain('const isManagement = computed(')
    expect(view).toContain("authStore.roles.includes('COLLEGE_ADMIN')")
    expect(view).toContain("authStore.roles.includes('DEPARTMENT_ADMIN')")
    expect(view).toContain(
      'const shouldGuardUnsavedExit = computed(() => isManagement.value && isDirty.value)',
    )
    expect(view).toContain('if (skipExitGuard || !shouldGuardUnsavedExit.value) return true')
    expect(view).toContain('if (shouldGuardUnsavedExit.value) {')
  })

  it('打开填报页只建立基线，不显示假的“已保存于”', () => {
    expect(view).toContain('function markContentBaseline(): void {')
    expect(view).toContain('markContentBaseline()')
    expect(view).not.toContain('    markSaved()\n    await reloadPdfs()')
  })

  it('保存前强制 flush 富文本，避免输入后立即保存丢最后一次修改', () => {
    expect(view).toContain('formRendererRef.value?.flushRichFields?.()')
    expect(view).toContain('await flushRichFields()')
    expect(view).toContain('ref="formRendererRef"')
  })
})

describe('Phase 102 §5 ArchiveDetailDrawer：主按钮 + 关闭三选项', () => {
  const drawer = source('./components/ArchiveDetailDrawer.vue')

  it('主操作分发 submit_amend → onSubmitAmendFromDetail', () => {
    expect(drawer).toContain("case 'submit_amend':")
    expect(drawer).toContain('await onSubmitAmendFromDetail()')
  })

  it('提交走 amend-submit，按 approved 给准确反馈', () => {
    expect(drawer).toContain('await submitArchiveAmend(current.id)')
    expect(drawer).toContain("result.approved ? '已提交（免审），已生效' : '已提交，等待学院审核'")
  })

  it('before-close 两选项（has_pending_amend && can_submit_amend 才弹）', () => {
    expect(drawer).toContain(
      'detail.value?.has_pending_amend && detail.value?.can_submit_amend',
    )
    // ⚠️ 2026-10-17 **二次裁决**（Phase 139 / DR-011 §12）：确认框上的 ✕ / Esc 收回为**取消**，
    // 不再区分 cancel / close ⇒ `distinguishCancelAndClose` **已移除**（守卫**反向钉**，不是删断言）。
    expect(drawer).not.toContain('distinguishCancelAndClose')
    // 取消 =「继续修改」；确认 =「废弃本次修改」（**提交**仍在关闭流程之外，只走右上角主按钮）。
    expect(drawer).toContain("cancelButtonText: '继续修改'")
    expect(drawer).toContain("confirmButtonText: '废弃本次修改'")
    expect(drawer).not.toContain("confirmButtonText: '提交本次修改'")
    expect(drawer).toContain('closeOnClickModal: false')
    // Phase 138：判定升为 `canClose(): Promise<boolean>`，"放行"= 返回废弃结果（旧写法 `if (await onDiscardAmend()) done()`）
    expect(drawer).toContain('return await onDiscardAmend()')
    expect(drawer).not.toContain("if (action !== 'close')")
    expect(drawer).not.toContain('onSubmitAmendFromDetail(true)')
  })

  it('废弃走 discard-amend，成功后刷新详情', () => {
    expect(drawer).toContain('await discardArchiveAmend(current.id)')
    expect(drawer).toContain("'已废弃本次修改，内容已恢复到修改前'")
  })
})

describe('Phase 195：已归档删除恢复，业务中档案不提供删除/撤销', () => {
  const view = source('./views/ArchivesView.vue')

  it('卡片恢复已归档删除，但不恢复撤销和永久删除', () => {
    expect(view).toContain('data-action="delete"')
    expect(view).toContain('canDeleteArchived(row)')
    expect(view).toContain('deleteArchiveWithConfirm(')
    expect(view).not.toContain('data-action="revoke"')
    expect(view).toContain('data-action="purge"')
  })

  it('批量删除存在且只允许已归档档案', () => {
    expect(view).toContain('onBatchDelete')
    expect(view).toContain("item.status !== 'archived'")
    expect(view).toContain('批量删除仅支持已归档档案')
    // Phase 274（2026-12-03 用户口径）：「批量永久删除」整体下线，只剩行内单条 onPurge
    expect(view).not.toContain('批量永久删除')
  })
})
describe('Phase 195 ArchiveEntryContent：删除文案统一', () => {
  const view = source('./components/ArchiveEntryContent.vue')

  it('review 与 direct 模式按钮都统一叫「删除」', () => {
    expect(view).toContain('              删除')
    expect(view).not.toContain("{{ row.delete_mode === 'review' ? '提交删除申请' : '删除' }}")
  })

  it('确认框按钮统一叫「删除」', () => {
    expect(view).toContain("confirmButtonText: '删除'")
  })

  it('成功提示（2026-10-17 反转 / DR-013）：pending 不再说「已提交」', () => {
    // `submitted` 分支仅兼容旧后端（登记即送审）
    expect(view).toContain('if (result.submitted)')
    // `pending` = 只登记待删 → 引导去点「提交修改并审核」
    expect(view).toContain(
      "ElMessage.success('已标记删除，点右上角「提交修改并审核」后才会送审')",
    )
    // 旧的 `pending || submitted` 合并分支已拆开
    expect(view).not.toContain('if (result.pending || result.submitted)')
  })
})
