/**
 * Phase 66/67/76：档案详情「页签集合 + 顶部唯一主操作」纯函数契约。
 *
 * 口径见 `docs/phase67-archive-detail-ia-v2.md` §2 / §3 与
 * `docs/phase76-material-list-and-config-form.md`（v2）：
 * - 维护档案 5 个页签（无「归档文件」），项目档案 6 个（Phase 92 §3.3-b 起**含**「材料清单」，Phase 87 §2.4 起**含**「历史记录」）；
 * - **Phase 76 §2.3**：维护档案的 `content` 页签**只对有配置表（`has_form`）的档案开放**，
 *   无表时去掉 `content` 且默认页签退化为 `attachments`；
 * - **Phase 76 §2.2**：`content` 页签显示名 = 「材料清单」；
 * - 顶部**只有一个**主操作，动作显隐**只读后端 `detail.can_*`**。
 */
import { describe, expect, it } from 'vitest'
import type { ArchiveDetail } from '@/api/archives'
import {
  ARCHIVE_TAB_LABELS,
  resolvePrimaryAction,
  resolveArchiveTabKeys,
  resolveDefaultTab,
  type ArchiveEntrySummary,
} from '@/utils/archiveActions'

/** 详情 fixture（只填与页签 / 动作解析相关的字段）。 */
function detail(patch: Partial<ArchiveDetail> = {}): ArchiveDetail {
  return {
    id: 1,
    name: '教学活动',
    archive_no: 'TAMS-2027-001',
    category_id: 1,
    category_name: '教学活动',
    college_id: 1,
    college_name: '信息学院',
    department_id: 10,
    department_name: '软件教研室',
    year: 2027,
    responsible_user_id: 6,
    responsible_name: '张三',
    uploader_id: 6,
    uploader_name: '张三',
    task_item_id: null,
    task_kind: null,
    archive_type: 'MAINTENANCE',
    status: 'draft',
    current_version_id: null,
    created_at: '2026-10-06T10:00:00',
    description: null,
    deleted_at: null,
    versions: [],
    has_online_form: false,
    /** Phase 76 §2.3：该档案是否配置了在线表格（默认有表）。 */
    has_form: true,
    can_edit_metadata: false,
    can_submit_project: false,
    can_manage_archive: false,
    can_review_archive: false,
    /** Phase 76 §2.1：维护档案主操作「提交」的唯一依据（取代 P75 从未装配的旧位）。 */
    can_attempt_submit_maintenance: false,
    ...patch,
  }
}

function entry(patch: Partial<ArchiveEntrySummary> = {}): ArchiveEntrySummary {
  return {
    entry_id: 11,
    form_instance_id: 187,
    status: 'draft',
    can_edit: true,
    can_finalize: true,
    can_cancel: false,
    can_reopen: false,
    can_restore: true,
    ...patch,
  }
}

describe('resolveArchiveTabKeys / resolveDefaultTab / 页签文案', () => {
  it('Phase 154：**附件页签退役**，全类型统一 4 个页签', () => {
    const expected = ['overview', 'content', 'history', 'timeline']
    for (const type of ['MAINTENANCE', 'PROJECT', null, undefined]) {
      expect(resolveArchiveTabKeys(type)).toEqual(expected)
    }
    expect(resolveArchiveTabKeys('MAINTENANCE')).not.toContain('outcome')
    expect(resolveArchiveTabKeys('PROJECT')).not.toContain('outcome')
  })

  it('Phase 154：页签集合与 `has_form` / 档案类型**都无关**（两套矩阵收敛为一套）', () => {
    const expected = ['overview', 'content', 'history', 'timeline']
    for (const type of ['MAINTENANCE', 'PROJECT', null, undefined]) {
      for (const hasForm of [true, false, undefined]) {
        expect(resolveArchiveTabKeys(type, { hasForm })).toEqual(expected)
      }
    }
    // 附件页签在**任何**组合下都不存在
    for (const type of ['MAINTENANCE', 'PROJECT', null, undefined]) {
      for (const hasForm of [true, false, undefined]) {
        expect(resolveArchiveTabKeys(type, { hasForm })).not.toContain('attachments')
      }
    }
  })

  it('默认页签：无表一律「材料清单」；有表维护「材料清单」/ 有表项目「概览」', () => {
    expect(resolveDefaultTab('MAINTENANCE', { hasForm: true })).toBe('content')
    expect(resolveDefaultTab('MAINTENANCE', { hasForm: false })).toBe('content')
    expect(resolveDefaultTab('MAINTENANCE')).toBe('content')
    expect(resolveDefaultTab('PROJECT', { hasForm: false })).toBe('content')
    expect(resolveDefaultTab('PROJECT', { hasForm: true })).toBe('overview')
    expect(resolveDefaultTab('PROJECT')).toBe('overview')
    expect(resolveDefaultTab(undefined)).toBe('overview')
  })

  it('Phase 105：页签文案里**没有**「归档文件」；content 仍是「材料清单」', () => {
    expect(ARCHIVE_TAB_LABELS.content).toBe('材料清单')
    expect(ARCHIVE_TAB_LABELS.history).toBe('历史记录')
    expect(Object.values(ARCHIVE_TAB_LABELS)).not.toContain('归档文件')
  })
})

describe('维护档案主操作（Phase 76 §2.1：改读 can_attempt_submit_maintenance）', () => {
  it('可尝试提交 → 「提交」(submit_maintenance)', () => {
    const action = resolvePrimaryAction({
      detail: detail({ can_attempt_submit_maintenance: true }),
      entry: entry(),
    })
    expect(action).toMatchObject({ code: 'submit_maintenance', label: '提交' })
  })

  it('不可尝试（已归档 / 非本人）→ 回落「查看内容」', () => {
    const action = resolvePrimaryAction({
      detail: detail({ can_attempt_submit_maintenance: false }),
      entry: entry(),
    })
    expect(action).toMatchObject({ code: 'view_content', label: '查看内容' })
  })

  it('主操作**不看**「当前材料」状态 —— entry 为 null 也照样给「提交」', () => {
    const action = resolvePrimaryAction({
      detail: detail({ can_attempt_submit_maintenance: true }),
      entry: null,
    })
    expect(action).toMatchObject({ code: 'submit_maintenance', label: '提交' })
  })

  it('维护档案**不看**项目档案的能力位（can_submit_project / can_review_archive 为真也不出「提交项目 / 审核」）', () => {
    const action = resolvePrimaryAction({
      detail: detail({
        can_attempt_submit_maintenance: true,
        can_submit_project: true,
        can_review_archive: true,
      }),
      entry: entry({ status: 'finalized' }),
    })
    expect(action).toMatchObject({ code: 'submit_maintenance' })
  })

  it('Phase 76：**P75 旧字段不再参与** —— 只塞 can_submit_maintenance（未装配位）不出「提交」', () => {
    const action = resolvePrimaryAction({
      detail: { ...detail(), can_submit_maintenance: true } as ArchiveDetail,
      entry: entry(),
    })
    // 旧字段已被废弃：主操作只认 can_attempt_submit_maintenance
    expect(action).toMatchObject({ code: 'view_content' })
  })

  it('Phase 76：无配置表（仅附件型）也照样给「提交」 —— 主操作与页签显隐解耦', () => {
    const action = resolvePrimaryAction({
      detail: detail({ has_form: false, can_attempt_submit_maintenance: true }),
      entry: null,
    })
    expect(action).toMatchObject({ code: 'submit_maintenance' })
  })
})

describe('项目档案主操作（读档案状态 + 后端能力位）', () => {
  const project = (patch: Partial<ArchiveDetail> = {}) =>
    detail({ archive_type: 'PROJECT', status: 'draft', ...patch })

  it('草稿 + can_submit_project → 「提交项目」', () => {
    const action = resolvePrimaryAction({
      detail: project({ can_submit_project: true }),
      entry: null,
    })
    expect(action).toMatchObject({ code: 'submit_archive', label: '提交项目' })
  })

  it('草稿但无提交能力 → 「查看内容」（Phase 105：归档文件页签退役）', () => {
    const action = resolvePrimaryAction({ detail: project(), entry: null })
    expect(action).toMatchObject({ code: 'view_content', label: '查看内容' })
  })

  it('Phase 83 §2.2：修改中（归档）→ **详情页不给任何提交入口**，回落「查看内容」', () => {
    const action = resolvePrimaryAction({
      detail: project({
        status: 'archived',
        review_kind: 'ARCHIVE_AMEND_DRAFT',
        can_submit_project: true,
      }),
      entry: null,
    })
    // 旧版返回 { code: 'submit_amend', label: '提交修改' } —— **只看 review_kind 不看人**，
    // 非申请人点了必 403；归档后修改的提交已统一到填报页（按 can_submit_amend 显隐）。
    expect(action).toMatchObject({ code: 'view_content', label: '查看内容' })
  })

  it('审核中 + can_review_archive → 「审核」', () => {
    const action = resolvePrimaryAction({
      detail: project({ status: 'submitted', can_review_archive: true }),
      entry: null,
    })
    expect(action).toMatchObject({ code: 'review', label: '审核' })
  })

  it('审核中但不可审核 → 「查看审核进度」', () => {
    const action = resolvePrimaryAction({
      detail: project({ status: 'submitted' }),
      entry: null,
    })
    expect(action).toMatchObject({ code: 'view_timeline', label: '查看审核进度' })
  })

  it('已归档 / 已作废（无提交能力）→ 「查看内容」', () => {
    for (const status of ['archived', 'void']) {
      const action = resolvePrimaryAction({ detail: project({ status }), entry: null })
      expect(action).toMatchObject({ code: 'view_content', label: '查看内容' })
    }
  })

  it('存量 `rejected` 行（无提交能力）→ 「查看内容」', () => {
    // Phase 200 §2A：`rejected` 已不是存活状态，只剩存量行；这类行后端能力位恒假，
    // 所以主操作落「查看内容」。退回后的正常形态是 `draft`，见
    // `phase166RejectedProjectResubmit.spec.ts`。
    const action = resolvePrimaryAction({
      detail: project({ status: 'rejected' }),
      entry: null,
    })
    expect(action).toMatchObject({ code: 'view_content', label: '查看内容' })
  })

  it('修改中但不可提交（非申请人）→ 回落「查看内容」', () => {
    const action = resolvePrimaryAction({
      detail: project({ status: 'archived', review_kind: 'ARCHIVE_AMEND_DRAFT' }),
      entry: null,
    })
    expect(action).toMatchObject({ code: 'view_content' })
  })
})

/**
 * Phase 92 §3：「确认」的**置灰 + tooltip 说真话**。
 *
 * 原因一律由后端 `confirm_blocked_reason` 下发（Phase 91b 6「乙」的机制不变），
 * 本批新增一档「材料 / 实例不完整」—— 前端**只透传**，不自己编原因、不按状态自拼。
 */
describe('Phase 92 §3：协作人「确认」的阻止原因（后端下发 → 按钮置灰 + 原因）', () => {
  /**
   * 接线方式与 `ArchiveDetailDrawer` 一致：能力位与原因由 `detail` 派生后
   * **作为独立入参**传给纯函数（不是只在 `detail` 里）。
   */
  const input = (patch: { confirm_blocked_reason?: string | null } = {}) => ({
    detail: detail({ archive_type: 'PROJECT' }),
    can_confirm_member: true,
    member_id: 157,
    entry: null,
    ...patch,
  })

  it('材料缺可填写实例 → 仍给「确认」入口，但 disabled 且带真话原因', () => {
    const reason = '该材料尚未生成可填写的表格，请刷新页面重试，必要时联系管理员'
    const action = resolvePrimaryAction(input({ confirm_blocked_reason: reason }))
    expect(action).toMatchObject({
      code: 'confirm_project_member',
      label: '确认',
      disabled: true,
      disabledReason: reason,
    })
  })

  it('原因清空 → 「确认」可点（不残留置灰）', () => {
    const action = resolvePrimaryAction(input({ confirm_blocked_reason: null }))
    expect(action).toMatchObject({ code: 'confirm_project_member', disabled: false })
    expect(action?.disabledReason).toBeUndefined()
  })

  it('未下发原因（附件模式正常 / 旧契约）→ 不置灰', () => {
    const action = resolvePrimaryAction(input())
    expect(action).toMatchObject({ code: 'confirm_project_member', disabled: false })
    expect(action?.disabledReason).toBeUndefined()
  })
})
