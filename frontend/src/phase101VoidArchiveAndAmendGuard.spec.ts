/**
 * Phase 101（`docs/phase101-maintenance-void-archive-and-amend-guard.md`）前端契约。
 *
 * Spec A「作废整个档案」+ Spec B「整档提交不得绕过 amend 审核 / 统一 `M-` 编号」。
 * 多为「补唯一出路 / 加闸门」型改动，用两类断言盯住：
 *  ① 纯函数：维护档案主操作在**审核中**不再回落「查看内容」；
 *  ② 源码审查：能力位驱动的显隐、唯一 API 入口、端点路径（防回退）。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import type { ArchiveDetail } from '@/api/archives'
import {
  resolvePrimaryAction,
  type ArchiveEntrySummary,
} from '@/utils/archiveActions'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
}

/** 详情 fixture（只填与主操作解析相关的字段）。 */
function detail(patch: Partial<ArchiveDetail> = {}): ArchiveDetail {
  return {
    id: 277,
    name: '维护档案（仅附件）',
    archive_no: 'M-1-3-S1-202500-6',
    category_id: 1,
    category_name: '教学活动',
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
    archive_type: 'MAINTENANCE',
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

// ------------------------------------------------------------------- Spec A

describe('Phase 101 §A 作废整个档案：唯一 API 入口与端点', () => {
  const raw = source('./api/maintenance.ts')

  it('导出 voidMaintenanceArchive / voidSelfMaintenanceArchive + VoidArchiveResult', () => {
    expect(raw).toContain('export interface VoidArchiveResult')
    expect(raw).toContain('export async function voidMaintenanceArchive')
    expect(raw).toContain('export async function voidSelfMaintenanceArchive')
  })

  it('两个端点路径（配置页 / 本人自服务）齐备', () => {
    expect(raw).toContain('`/maintenance/assignments/${assignmentId}/void-archive`')
    expect(raw).toContain('`/maintenance/self/assignments/${assignmentId}/void-archive`')
  })
})

describe('Phase 101 §A 列表能力位（后端唯一真源，前端只读）', () => {
  const raw = source('./api/maintenance.ts')

  it('MaintenanceAssignmentRow 暴露四态能力位', () => {
    for (const field of [
      'live_material_count',
      'can_cancel_assignment',
      'can_void_archive',
      'void_blocked_reason',
    ]) {
      expect(raw).toContain(field)
    }
  })
})

describe('Phase 101 §A 配置页操作列（⚠️ 2026-10-13 记录更正：作废已按既有记录下线）', () => {
  const raw = source('./components/MaintenanceConfigPanel.vue')

  it('配置页**不再**有「作废整个档案」——记录源：src/archiveListNavigation.spec.ts 第 4 例', () => {
    // 「removes the obsolete void action from maintenance configuration」
    // → `not.toContain('onVoidArchive')` / `not.toContain('voidMaintenanceArchive')`。
    // 该记录早于本轮、在基线 673bb58 内（部署包 10-09 快照里配置页**还有**作废、且无本 spec）
    // → 本次重构把作废从配置页移除是**有记录的既有决定**，本组原断言属**存量红**，
    //   按「spec 追上实现」改向。作废的入口落在**自服务面板的档案详情抽屉**（见下一组）。
    expect(raw).not.toContain('onVoidArchive')
    expect(raw).not.toContain('voidMaintenanceArchive')
  })

  it('配置页操作列 = 撤销（不可撤销时置灰 + 透出后端原因），没有删除', () => {
    expect(raw).toContain('v-if="!isTerminalRow(row)"')
    expect(raw).toContain(':disabled="!canConfig || row.can_cancel_assignment === false"')
    expect(raw).toContain('row.cancel_blocked_reason')
    expect(raw).toContain('@click.stop="onCancel(row)"')
    expect(raw).not.toContain('@click.stop="onDelete(row)"')
  })
})

describe('Phase 101 §A 我维护的档案：同能力位、同口径', () => {
  const raw = source('./components/MyMaintenancePanel.vue')
  const drawer = source('./components/ArchiveDetailDrawer.vue')

  it('Phase 191 / 209：作废下线；撤销与终态删除记录由卡片各自承担', () => {
    // 2026-10-13 曾把「作废整个档案」补进抽屉；2026-10-17（Phase 152）抽屉只留这一个；
    // **2026-10-19（Phase 163）取消「作废」这个中间态** —— 撤销就是整档删除，
    // 所以能力位、动作数组、抽屉接线一并消失（不是「藏起来」）。
    expect(raw.slice(raw.indexOf('<template>'))).not.toContain('row.can_void_archive')
    expect(raw).not.toContain('archiveDrawerExtraActions')
    expect(raw).not.toContain(':extra-actions="archiveDrawerExtraActions"')
    expect(raw).not.toContain("key: 'void'")
    // 2026-10-19（Phase 168）：抽屉**不再承载任何档案级动作**（下载 / 删除 / 恢复都回到
    // 卡片操作区），`extraActions` 这层能力已从抽屉整体删除 —— 反向钉住，防止被加回来。
    expect(drawer).not.toContain('extraActions')
    expect(drawer).not.toContain('extraActionList')
    expect(drawer).not.toContain("emit('extra-action'")
    // 撤销只给进行中；删除记录只给后端标记的终态行
    expect(raw).toContain('@click.stop="onCancel(row)"')
    expect(raw).toContain('@click.stop="onDeleteRecord(row)"')
  })

  it('撤销仍走**本人自服务**端点，且成功后不补删记录', () => {
    expect(raw).toContain('cancelSelfAssignment(row.assignment_id, reason)')
    // 撤销成功后不能补删；删除记录只由独立终态入口触发
    expect(raw).not.toContain('voidSelfMaintenanceArchive')
    expect(raw).toContain('deleteSelfAssignmentRecord(')
  })
})

// ------------------------------------------------------------------- Spec B

describe('Phase 101 §B 维护档案主操作：审核中不再回落「查看内容」', () => {
  it('submitted → 「查看审核进度」(view_timeline)', () => {
    const action = primary({ status: 'submitted' })
    expect(action?.code).toBe('view_timeline')
    expect(action?.label).toBe('查看审核进度')
  })

  it('reviewing → 「查看审核进度」(view_timeline)', () => {
    const action = primary({ status: 'reviewing' })
    expect(action?.code).toBe('view_timeline')
    expect(action?.label).toBe('查看审核进度')
  })

  it('草稿 + 可尝试提交 → 「提交」（正常路径未被收紧误伤）', () => {
    const action = primary({ status: 'draft', can_attempt_submit_maintenance: true })
    expect(action?.code).toBe('submit_maintenance')
    expect(action?.label).toBe('提交')
  })

  it('已归档（无提交能力）→ 「查看内容」', () => {
    const action = primary({ status: 'archived' })
    expect(action?.code).toBe('view_content')
    expect(action?.label).toBe('查看内容')
  })
})

describe('Phase 101 §B 「提交」显隐只读后端能力位', () => {
  const raw = source('./utils/archiveActions.ts')

  it('主操作读 can_attempt_submit_maintenance（前端不拼角色 / 不看 review_kind）', () => {
    expect(raw).toContain('detail.can_attempt_submit_maintenance')
    // 审核中分支在后端能力位之后（能力位为 false 时才轮到它）
    expect(raw).toContain("status === 'submitted' || status === 'reviewing'")
  })
})
