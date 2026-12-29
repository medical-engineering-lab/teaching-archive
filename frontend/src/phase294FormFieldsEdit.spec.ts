/**
 * Phase 294（2026-12-03 用户口径，截图 T39 教学任务书 / T41 同行专家评价统计表）：
 *
 * > 如何修改表格，如表39
 *
 * ```text
 * 病象  表格配置里只能改「表号 / 表名 / 类型」，改不了"表里有哪些列"；
 *       T39 这种还没有表的条目，连改的对象都没有。
 * 定案  行内加「字段」→ 逐列改名称/类型/必填、增删列 → 保存。
 *       ⚠️ 保存**生成新版本**（version_no+1），旧版本与已填报数据完全不动。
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
const SERVICE = source('../../backend/app/services/form_service.py')
const ROUTES = source('../../backend/app/api/v1/endpoints/forms.py')

describe('Phase 294 §1 后端：改字段 = 新版本', () => {
  it('replace_fields 新建版本并复制模板路径', () => {
    const head = SERVICE.indexOf('async def replace_fields(')
    const body = SERVICE.slice(head, head + 2000)
    expect(body).toContain('next_no = (int(latest.version_no) + 1)')
    expect(body).toContain('template_path=getattr(latest, "template_path", None)')
    expect(body).toContain('ArchiveFormField(')
  })

  it('路由 PUT /archive-forms/{id}/fields（form:manage）', () => {
    expect(ROUTES).toContain('"/archive-forms/{form_id}/fields"')
    const head = ROUTES.indexOf('"/archive-forms/{form_id}/fields"')
    const body = ROUTES.slice(head, head + 700)
    expect(body).toContain('form_service.replace_fields(')
    expect(body).toContain('_form_manage_checker')
  })
})

describe('Phase 294 §2 前端：字段弹窗', () => {
  it('行内有「字段」按钮，弹窗能增删列并保存', () => {
    expect(VIEW).toContain('@click="openFieldsDialog(row)">字段</el-button>')
    expect(VIEW).toContain('const fieldRows = ref<')
    expect(VIEW).toContain('function addFieldRow()')
    expect(VIEW).toContain('function removeFieldRow(index: number)')
    expect(VIEW).toContain('await replaceFormFields(')
  })

  it('保存后提示版本号，且文案说明历史数据不受影响', () => {
    expect(VIEW).toContain('字段已保存，生成新版本 v')
    expect(VIEW).toContain('保存会生成一个新版本：已填写的历史数据不受影响')
  })

  it('API 走 PUT /archive-forms/{id}/fields', () => {
    expect(API).toContain('export async function replaceFormFields(')
    expect(API).toContain('`/archive-forms/${formId}/fields`')
  })
})
