/**
 * Phase 200 §2A：**退回不再是「已退回」状态，退回后就是草稿**。
 *
 * Phase 166 当时的问题是「`rejected` 拿不到提交入口」—— 靠给 `rejected` 补一条
 * 「重新提交」分支解决。Phase 200 第 1 步把退回的落点改成：
 *
 * ```text
 * 首次提交退回   → draft   （可继续修改重提）
 * 删除申请退回   → prev_status（通常 archived）
 * 归档后修改退回 → archived（本轮修改整体撤销）
 * ```
 *
 * 于是 Phase 166 的那条特例分支**整个消失**：退回后再提交就是「草稿提交」，
 * `rejected` 只剩存量行（生产 0 条），既不参与状态映射，也不再产出文案。
 *
 * 本 spec 钉住：
 *  ① 退回后的 `draft` 有提交入口，文案是「提交…」而不是「重新提交…」；
 *  ② 能力位为假（协作人）时仍落「查看内容」；
 *  ③ 存量 `rejected` 行不再有特例（落「查看内容」）；
 *  ④ 既有优先级（修改中 / 审核中 / 已归档 / 确认）一条不动；
 *  ⑤ 源码层面 `isResubmit` 已删除、「已退回」只以**筛选项**存在。
 */

import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import type { ArchiveDetail } from '@/api/archives'
import { resolvePrimaryAction, type ArchiveEntrySummary } from '@/utils/archiveActions'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
}

/** 详情 fixture（只填与主操作解析相关的字段）。默认是「被退回后的草稿」。 */
function detail(patch: Partial<ArchiveDetail> = {}): ArchiveDetail {
  return {
    id: 301,
    name: '教学改革项目',
    archive_no: 'P-1-3-202500-7',
    category_id: 2,
    category_name: '项目档案',
    college_id: 1,
    college_name: '信息学院',
    department_id: 10,
    department_name: '软件教研室',
    year: 2025,
    responsible_user_id: 6,
    responsible_name: '张三',
    uploader_id: 6,
    uploader_name: '张三',
    task_item_id: null,
    task_kind: null,
    archive_type: 'PROJECT',
    status: 'draft',
    current_version_id: null,
    created_at: '2026-10-06T10:00:00',
    description: null,
    deleted_at: null,
    versions: [],
    has_online_form: false,
    has_form: true,
    can_edit_metadata: false,
    can_submit_project: false,
    can_manage_archive: false,
    can_review_archive: false,
    can_attempt_submit_maintenance: false,
    ...patch,
  }
}

function primary(patch: Partial<ArchiveDetail> = {}, entry: ArchiveEntrySummary | null = null) {
  return resolvePrimaryAction({ detail: detail(patch), entry })
}

// ------------------------------------------- ① 退回后落 draft → 仍有提交入口

describe('Phase 200 §2A §1 退回后是草稿 → 「提交」', () => {
  it('项目档案退回后（draft）+ 可提交 → 提交项目', () => {
    const action = primary({ status: 'draft', can_submit_project: true })
    expect(action?.code).toBe('submit_archive')
    expect(action?.label).toBe('提交项目')
  })

  it('文案里不再出现「重新提交」—— 退回原因只从通知里读', () => {
    const action = primary({ status: 'draft', can_submit_project: true })
    expect(action?.label).not.toContain('重新')
  })

  it('主按钮仍是 primary（视觉上一眼能看到）', () => {
    const action = primary({ status: 'draft', can_submit_project: true })
    expect(action?.type).toBe('primary')
    expect(action?.disabled).toBeFalsy()
  })

  it('教研管理员 + 有审核人 → 提交审核档案', () => {
    const action = resolvePrimaryAction({
      detail: detail({ status: 'draft', can_submit_project: true }),
      deptAdmin: true,
      hasReviewer: true,
      entry: null,
    })
    expect(action?.code).toBe('submit_archive')
    expect(action?.label).toBe('提交审核档案')
  })

  it('教研管理员 + 无审核人 → 提交档案', () => {
    const action = resolvePrimaryAction({
      detail: detail({ status: 'draft', can_submit_project: true }),
      deptAdmin: true,
      hasReviewer: false,
      entry: null,
    })
    expect(action?.label).toBe('提交档案')
  })

  it('复用既有 submit_archive 动作码（抽屉分发不用改）', () => {
    expect(primary({ status: 'draft', can_submit_project: true })?.code).toBe('submit_archive')
  })
})

// --------------------------------------------- ② 能力位为假 → 仍不给入口

describe('Phase 200 §2A §2 无提交能力（协作人）→ 查看内容', () => {
  it('草稿 + 无提交能力 → 查看内容', () => {
    const action = primary({ status: 'draft', can_submit_project: false })
    expect(action?.code).toBe('view_content')
    expect(action?.label).toBe('查看内容')
  })

  it('能力位缺失（旧契约 / 未下发）也不冒充可提交', () => {
    const action = resolvePrimaryAction({
      detail: { ...detail({ status: 'draft' }), can_submit_project: undefined } as ArchiveDetail,
      entry: null,
    })
    expect(action?.code).toBe('view_content')
  })
})

// ------------------------------------------- ③ 存量 rejected 行不再有特例

describe('Phase 200 §2A §3 存量 rejected 行', () => {
  it('不再产出「重新提交」—— 落「查看内容」', () => {
    const action = primary({ status: 'rejected', can_submit_project: true })
    expect(action?.code).toBe('view_content')
    expect(action?.label).toBe('查看内容')
  })

  it('存量 rejected 也不再出现在草稿 / 未归档口径里', () => {
    const status = source('./utils/archiveStatus.ts')
    expect(status).toContain("export const UNARCHIVED_STATUSES = ['draft', 'submitted']")
  })
})

// ------------------------------------------------------------- ④ 回归面

describe('Phase 200 §2A §4 既有优先级一条不动', () => {
  it('审核中 → 审核 / 查看审核进度', () => {
    const timeline = primary({ status: 'submitted', can_review_archive: false })
    expect(timeline?.code).toBe('view_timeline')
    expect(timeline?.label).toBe('查看审核进度')
    const review = primary({ status: 'submitted', can_review_archive: true })
    expect(review?.code).toBe('review')
    expect(review?.label).toBe('审核')
  })

  it('已归档 / 已撤销 → 「查看内容」（不给提交入口）', () => {
    for (const status of ['archived', 'void']) {
      const action = primary({ status, can_submit_project: true })
      expect(action?.code).toBe('view_content')
    }
  })

  it('「修改中」优先于「提交」：待提交修改 → 提交修改', () => {
    const action = primary({
      status: 'draft',
      has_pending_amend: true,
      can_submit_amend: true,
      can_submit_project: true,
      requires_review: true,
    })
    expect(action?.code).toBe('submit_amend')
    expect(action?.label).toBe('提交修改并审核')
  })

  it('协作人「确认 / 取消确认」优先级仍在最前', () => {
    const confirm = resolvePrimaryAction({
      detail: detail({ status: 'draft', can_submit_project: true }),
      can_confirm_member: true,
      entry: null,
    })
    expect(confirm?.code).toBe('confirm_project_member')
    const unconfirm = resolvePrimaryAction({
      detail: detail({ status: 'draft', can_submit_project: true }),
      can_unconfirm_member: true,
      entry: null,
    })
    expect(unconfirm?.code).toBe('unconfirm_project_member')
  })
})

// ------------------------------------ ⑤ 源码层面：特例分支删除、筛选保留

describe('Phase 200 §2A §5 源码口径', () => {
  const util = source('./utils/archiveActions.ts')
  const status = source('./utils/archiveStatus.ts')
  const view = source('./views/ArchivesView.vue')
  const drawer = source('./components/ArchiveDetailDrawer.vue')

  it('`projectPrimary()` 里不再有 `isResubmit` / `rejected` 特例', () => {
    const body = util.slice(
      util.indexOf('function projectPrimary('),
      util.indexOf('export function resolvePrimaryAction('),
    )
    expect(body).not.toContain('isResubmit')
    expect(body).not.toContain('rejected')
    expect(body).not.toContain('重新提交')
    // 判据只剩「草稿 + 能力位」，能力位仍是唯一显隐依据
    expect(body).toContain("if (status === 'draft' && canSubmit)")
    expect(body).not.toContain('hasPermission')
  })

  it('`archiveStatus.ts` 不再给 `rejected` 配状态标签 / 色值', () => {
    expect(status).not.toContain("rejected: '已退回'")
    expect(status).not.toContain("rejected: 'danger'")
  })

  it('Phase 205：管理端状态筛选不再展示「已退回」', () => {
    expect(view).not.toContain('<el-option label="已退回" value="rejected" />')
    expect(view).not.toContain("rejected: 'rejected'")
  })

  it('抽屉分发 submit_archive → onSubmitArchive → submitArchive(archive.id)，无状态闸', () => {
    const action = drawer.slice(drawer.indexOf("case 'submit_archive'"))
    expect(action.slice(0, 400)).toContain('onSubmitArchive')
    const handler = drawer.slice(
      drawer.indexOf('async function onSubmitArchive('),
      drawer.indexOf('const reviewVisible'),
    )
    expect(handler).toContain('await submitArchive(current.id)')
    expect(handler).not.toContain("status === 'draft'")
    expect(handler).not.toContain("status !== 'draft'")
  })
})

// ------------------------------------------------- ⑥ 文案矩阵

describe('Phase 200 §2A §6 文案矩阵', () => {
  const cases: Array<[string, boolean, boolean, string]> = [
    // status, deptAdmin, hasReviewer, 期望文案
    ['draft', false, true, '提交项目'],
    ['draft', false, false, '提交项目'],
    ['draft', true, true, '提交审核档案'],
    ['draft', true, false, '提交档案'],
  ]

  it('草稿四种组合逐条对得上', () => {
    for (const [status, deptAdmin, hasReviewer, label] of cases) {
      const action = resolvePrimaryAction({
        detail: detail({ status, can_submit_project: true }),
        deptAdmin,
        hasReviewer,
        entry: null,
      })
      expect(
        action,
        `${status} / deptAdmin=${deptAdmin} / hasReviewer=${hasReviewer}`,
      ).toMatchObject({ code: 'submit_archive', label })
    }
  })

  it('存量 rejected 八种组合全部落「查看内容」（不再有「重新提交」文案）', () => {
    for (const deptAdmin of [false, true]) {
      for (const hasReviewer of [false, true]) {
        const action = resolvePrimaryAction({
          detail: detail({ status: 'rejected', can_submit_project: true }),
          deptAdmin,
          hasReviewer,
          entry: null,
        })
        expect(action).toMatchObject({ code: 'view_content', label: '查看内容' })
      }
    }
  })
})
