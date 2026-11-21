/**
 * Phase 191：撤销 = 只读 void，记录、材料与审计全部保留。
 *
 * 前端仍走原 /cancel 端点，但必须提交撤销原因；
 * 撤销动作本身不再附带删除记录；终态清理走 Phase 209 的独立入口。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  // 2026-11-17：CRLF 检出会让 `functionBody` 的 `\n}\n` 找不到边界，统一归一成 LF
  return readFileSync(filePath, 'utf-8').replace(/\r\n/g, '\n')
}

function functionBody(raw: string, name: string): string {
  const start = raw.indexOf('async function ' + name + '(')
  if (start < 0) return ''
  const end = raw.indexOf('\n}\n', start)
  return end < 0 ? raw.slice(start) : raw.slice(start, end)
}

describe('Phase 191：撤销保留记录', () => {
  it('API 仍走 /cancel，并提交 reason', () => {
    const raw = source('./api/maintenance.ts')
    expect(raw).toContain('reason: string')
    expect(raw).toContain('/cancel')
    expect(raw).toContain('{ reason }')
  })

  it('配置页：必须填写原因，撤销后不再补删记录', () => {
    const raw = source('./components/MaintenanceConfigPanel.vue')
    const body = functionBody(raw, 'onCancel')
    expect(body).toContain('promptArchiveRevokeReason(')
    expect(body).toContain('cancelAssignment(row.assignment_id, reason)')
    expect(body).not.toContain('deleteAssignmentRecord(')
    expect(body).toContain('审计记录保留')
  })

  it('自服务面板：必须填写原因，撤销后不再补删记录', () => {
    const raw = source('./components/MyMaintenancePanel.vue')
    const body = functionBody(raw, 'onCancel')
    expect(body).toContain('promptArchiveRevokeReason(')
    expect(body).toContain('cancelSelfAssignment(row.assignment_id, reason)')
    expect(body).not.toContain('deleteSelfAssignmentRecord(')
    expect(body).not.toContain('voidSelfMaintenanceArchive')
  })
})
