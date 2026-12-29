/**
 * Phase 269（2026-12-03 用户报的 bug）：
 *
 * > 为什么现在撤销了项目也能正常教研室也可以正常配表、配人
 *
 * ```text
 * 病象  项目撤销后（status='void'），教研室仍能改模式 / 换人 / 选表 → 生成维护项，撤销等于没撤。
 * 根因  configure_project（POST/PATCH /maintenance/projects/{id}/config 共用）只挡
 *       submitted / archived / rejected，**漏了 void**；而 update_project、reassign_project_owner
 *       用的是 _PROJECT_EDIT_BLOCKED_STATUSES（已含 void）—— 于是"改人员"被拦、"配表配人"没拦。
 * 修法  后端把 VOID 并进配置闸门；前端在配置面板把"已撤销"显示成只读 + 禁用保存。
 * ```
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8').replace(
    /\r\n/g,
    '\n',
  )
}

const CHAIN = source('../../backend/app/services/maintenance_chain_service.py')
const PANEL = source('./components/ProjectConfigPanel.vue')

describe('Phase 269 §1 后端：已撤销（void）的项目不能再改配置', () => {
  it('configure_project 的闸门包含 VOID', () => {
    const head = CHAIN.indexOf('async def configure_project(')
    const body = CHAIN.slice(head, CHAIN.indexOf('    # 1) 模式', head))
    expect(body).toContain('ArchiveStatus.SUBMITTED')
    expect(body).toContain('ArchiveStatus.ARCHIVED')
    expect(body).toContain('ArchiveStatus.REJECTED')
    expect(body).toContain('ArchiveStatus.VOID')
    expect(body).toContain('已撤销的项目只能查看')
  })

  it('同族写操作早就挡 void（这次是把配置补齐，不是新开口径）', () => {
    // 改人员 / 改派：共用同一个状态集合
    expect(CHAIN).toContain('_PROJECT_EDIT_BLOCKED_STATUSES = ("submitted", "reviewing", "archived", "void")')
    expect(CHAIN).toContain('if archive.status in _PROJECT_EDIT_BLOCKED_STATUSES:')
  })
})

describe('Phase 269 §2 前端：配置面板对已撤销项目只读', () => {
  it('判据看选中项目的 status', () => {
    expect(PANEL).toContain("const isSelectedVoid = computed(() => String(selectedProjects.value?.status ?? '') === 'void')")
  })

  it('顶部换成警告条，说清"只能查看"', () => {
    expect(PANEL).toContain('v-if="isSelectedVoid"')
    expect(PANEL).toContain('该项目已撤销：只能查看，不能再配表 / 配人。')
  })

  it('保存按钮跟着禁用 + 旁边给一句说明', () => {
    expect(PANEL).toContain(':disabled="!canConfig || isSelectedVoid"')
    expect(PANEL).toContain('项目已撤销，不能再保存配置')
  })
})
