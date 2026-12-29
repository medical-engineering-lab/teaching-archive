/**
 * Phase 277（2026-12-03 用户口径）：
 *
 * > 现在是有的教研室做全部档案，有的教研室只做一部分档案，这个功能应该在项目档案中实现，
 * > 可现在该功能并没有实现。
 *
 * ```text
 * 病象  「发布学年档案任务」只能选"下发到哪些教研室"，栏目一律 81 项全铺 ——
 *       现实里有的室全做、有的室只做一部分，只能事后逐个删档案（删了还会造成数量对不上）。
 * 定案  弹窗里逐个教研室给「栏目范围」：默认全部；切成自定义后可勾具体末级栏目；
 *       预览与发布都按这个范围算（后端按 department_id 过滤，缺省仍是全部）。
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

const SERVICE = source('../../backend/app/services/annual_task_service.py')
const ROUTES = source('../../backend/app/api/v1/endpoints/archives.py')
const API = source('./api/archives.ts')
const PANEL = source('./components/CollegeProjectPanel.vue')

describe('Phase 277 §1 后端：逐教研室栏目范围', () => {
  it('有统一的"这个室做哪些栏目"函数，缺省 = 全部', () => {
    expect(SERVICE).toContain('def categories_for_department(')
    expect(SERVICE).toContain('if not mapping:')
    expect(SERVICE).toContain('return leaves')
  })

  it('preview 与 publish 都按各自范围算数（不再一律 leaf_ids）', () => {
    const preview = SERVICE.slice(SERVICE.indexOf('async def preview('), SERVICE.indexOf('async def publish('))
    // Phase 312 起调用改成多行（多了 scope_dept_id 参数），断言放宽到关键片段
    expect(preview).toContain('categories_for_department(')
    expect(preview).toContain('department_categories, int(target.scope_dept_id')
    const publish = SERVICE.slice(SERVICE.indexOf('async def publish('))
    expect(publish).toContain('categories_for_department(')
    expect(publish).toContain('department_categories, int(target.scope_dept_id')
    expect(publish).not.toContain('leaf_ids')
  })

  it('GET 预览走 JSON 查询串（GET 没有 body），发布走 body', () => {
    expect(ROUTES).toContain('def _parse_department_categories(')
    expect(ROUTES).toContain('department_categories: str | None = Query(')
    expect(ROUTES).toContain('department_categories: dict[int, list[int]] | None = Body(')
  })

  it('提供栏目清单接口（给"自定义"下拉用）', () => {
    expect(ROUTES).toContain('"/archives/annual-task/categories"')
  })
})

describe('Phase 277 §2 前端：弹窗里逐室选栏目', () => {
  it('API 支持传范围（预览走 JSON 查询串，发布走 body）', () => {
    expect(API).toContain('export type AnnualTaskCategoryScope = Record<number, number[]>')
    expect(API).toContain('department_categories: departmentCategories')
    expect(API).toContain('JSON.stringify(departmentCategories)')
    expect(API).toContain('departmentCategories ? { department_categories: departmentCategories } : null')
  })

  it('弹窗有「栏目范围」块，每室一行，默认全部、可切自定义', () => {
    expect(PANEL).toContain('<el-form-item label="栏目范围">')
    expect(PANEL).toContain('v-for="room in annualSelectedRooms"')
    expect(PANEL).toContain('active-text="全部"')
    expect(PANEL).toContain('inactive-text="自定义"')
    expect(PANEL).toContain('@change="onToggleAllScopes(room.id, Boolean($event))"')
  })

  it('只带"自定义"的室，全选的室不传（后端按全部）', () => {
    const head = PANEL.indexOf('function annualCategoryScope()')
    const body = PANEL.slice(head, head + 420)
    expect(body).toContain('if (!item.all) scope[room.id] = [...item.ids]')
    expect(body).toContain('return Object.keys(scope).length ? scope : undefined')
  })

  it('自定义但没勾栏目 → 拦下来，不让人铺出 0 项', () => {
    expect(PANEL).toContain('function hasEmptyScope()')
    expect(PANEL).toContain("ElMessage.warning('「自定义」的教研室至少要选一个栏目')")
  })

  it('学年默认当前学年（异步取，必须 await 之后再赋值）', () => {
    expect(PANEL).toContain('await loadCurrentYear()')
    expect(PANEL).toContain('annualYear.value = currentYearStart.value ||')
  })
})
