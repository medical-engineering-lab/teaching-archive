/**
 * Phase 290（2026-12-03 用户口径）：
 *
 * > 表30去掉，在表格配置中应该有对表格的增删改功能
 *
 * ```text
 * ① 数据  T30「实习教案制度与实习教案」软删（栏目 + 无表无档案）→ 表格配置 81 → 80 个条目
 * ② 功能  表格行原来只有 预览/编辑/停用；「停用」只是软删，加「删除」= 真删（表+版本+字段）
 *         被材料/实例/分配引用过的一律 409，提示改用「停用」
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

const SERVICE = source('../../backend/app/services/form_service.py')
const ROUTES = source('../../backend/app/api/v1/endpoints/forms.py')
const API = source('./api/forms.ts')
const VIEW = source('./views/ConfigCenterView.vue')

describe('Phase 290 §1 后端：物理删除表格', () => {
  it('引用检查：材料 / 填报实例 / 分配，任一非零就 409', () => {
    const head = SERVICE.indexOf('async def purge_form(')
    const body = SERVICE.slice(head, SERVICE.indexOf('async def deactivate_form(', head))
    expect(body).toContain('MaintenanceItem.form_id == int(form_id)')
    expect(body).toContain('ArchiveFormInstance.form_id == int(form_id)')
    expect(body).toContain('MaintenanceAssignment.form_id == int(form_id)')
    expect(body).toContain('不能删除，只能「停用」')
  })

  it('真删：先删字段、再删版本、最后删表', () => {
    const head = SERVICE.indexOf('async def purge_form(')
    const body = SERVICE.slice(head, SERVICE.indexOf('async def deactivate_form(', head))
    expect(body).toContain('sa_delete(ArchiveFormField)')
    expect(body).toContain('sa_delete(ArchiveFormVersion)')
    expect(body).toContain('await session.delete(form)')
  })

  it('路由 DELETE /archive-forms/{id}/purge，走 form:manage', () => {
    expect(ROUTES).toContain('"/archive-forms/{form_id}/purge"')
    const head = ROUTES.indexOf('"/archive-forms/{form_id}/purge"')
    const body = ROUTES.slice(head, head + 600)
    expect(body).toContain('_form_manage_checker')
    expect(body).toContain('form_service.purge_form(')
  })
})

describe('Phase 290 §2 前端：表格配置的「增删改」齐全', () => {
  it('行内有 预览 / 编辑 / 停用或启用 / 删除', () => {
    expect(VIEW).toContain('>编辑</el-button>')
    expect(VIEW).toMatch(/>\s*停用\s*<\/el-button>/)
    expect(VIEW).toMatch(/>\s*启用\s*<\/el-button>/)
    expect(VIEW).toContain('@click="onPurge(row)">删除</el-button>')
  })

  it('删除有强确认，且说明「不可恢复 / 被引用只能停用」', () => {
    const head = VIEW.indexOf('async function onPurge(row: FormDef)')
    const body = VIEW.slice(head, head + 900)
    expect(body).toContain('ElMessageBox.confirm')
    expect(body).toContain('「不可恢复」')
    expect(body).toContain('改用「停用」')
    expect(body).toContain('purgeForm(row.id)')
  })

  it('API 走 DELETE /archive-forms/{id}/purge', () => {
    expect(API).toContain('export async function purgeForm(')
    expect(API).toContain('`/archive-forms/${formId}/purge`')
  })
})
