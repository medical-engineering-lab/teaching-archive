/**
 * Phase 291（2026-12-03 用户口径，截图 T45/T51 那种条目）：
 *
 * > 表格51这种怎么增删改查？
 *
 * ```text
 * 病象  「文件上传」类条目（如 T51 考教分离制度）在表格配置里只有「下载 word 模板」，
 *       既没有建表入口；而顶部的「新增表格」建出来的表也**没有栏目归属**（落「未归类」），
 *       挂不到具体条目上。
 * 定案  ① 每个条目组标题加「+ 新增表格」，建表时带上 category_id；
 *       ② 该条目原来是 UPLOAD 的，建完自动改成 FORM（不改的话那张表不会被渲染）+ 强刷栏目树。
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

const VIEW = source('./views/ConfigCenterView.vue')
const API = source('./api/forms.ts')
const BIZ = source('./api/business.ts')
const SCHEMA = source('../../backend/app/schemas/forms.py')

describe('Phase 291 §1 后端：建表可指定栏目', () => {
  it('FormCreate 带 category_id，create_form 落到行上', () => {
    expect(SCHEMA).toContain('category_id: int | None = Field(default=None, ge=1)')
  })
})

describe('Phase 291 §2 前端：文件上传条目也能建表', () => {
  it('组标题有「+ 新增表格」（仅 form:manage）', () => {
    expect(VIEW).toContain('v-if="canManageForms && group.catId"')
    expect(VIEW).toContain('@click.stop="openCreateFormFor(group)"')
    expect(VIEW).toContain('+ 新增表格')
  })

  it('建表带上 category_id，并把 UPLOAD 条目升级成 FORM + 强刷栏目树', () => {
    expect(VIEW).toContain('category_id: formDialog.categoryId || undefined')
    expect(VIEW).toContain("await updateCategory(formDialog.categoryId, { entry_mode: 'FORM' })")
    expect(VIEW).toContain('await loadLeafCategories(true)')
    expect(VIEW).toContain('async function loadLeafCategories(force = false)')
  })

  it('表号预填「条目编号-1」', () => {
    expect(VIEW).toContain('formDialog.display_no = group.code ? `${group.code}-1` : \'\'')
  })

  it('API：createForm 带 category_id、新增 updateCategory', () => {
    expect(API).toContain('category_id?: number')
    expect(BIZ).toContain('export async function updateCategory(')
    expect(BIZ).toContain('`/archive-categories/${categoryId}`')
  })
})
