/**
 * Phase 327（2026-12-05 用户口径，截图「统计分析」栏目）：
 *
 * > 在这个栏目下面增加一个档案检查，具体功能就是查看院系，教研室的档案内容，记得分页
 *
 * ```text
 * 入口  左侧菜单「档案检查」紧跟「统计分析」（超管 / 院系管理员 / 教研室主任）
 * 内容  只读列表：全部档案 / 院系档案 / 教研室档案 三档 + 学年 / 状态 / 关键字
 * 分页  服务端分页（TablePager，默认 20，可切 50/100）
 * 查看  行内「查看内容」→ 档案详情抽屉（材料清单 / 填报内容）
 * 口径  院系档案 = department_id == college_id；教研室档案 = 其余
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

const VIEW = source('./views/ArchiveCheckView.vue')
const ROUTER = source('./router/index.ts')
const LOADERS = source('./router/loaders.ts')
const MENU = source('./layouts/menuMatrix.ts')
const API = source('./api/archives.ts')
const ENDPOINT = source('../../backend/app/api/v1/endpoints/archives.py')
const SERVICE = source('../../backend/app/services/archive_service.py')
const REPO = source('../../backend/app/repositories/archive_repository.py')

describe('Phase 327 §1 入口：菜单 + 路由', () => {
  it('三个角色都有「档案检查」，且紧跟统计分析', () => {
    // Phase 346：新增 ARCHIVE_INSPECTOR（档案检查角色本身）→ 4 处
    const count = (MENU.match(/title: '档案检查'/g) ?? []).length
    expect(count).toBe(4)
    expect(MENU).toContain("{ title: '档案检查', index: '/archive-check', permission: 'archive:view' }")
  })

  it('路由 /archive-check 带角色白名单', () => {
    expect(ROUTER).toContain("path: 'archive-check'")
    expect(ROUTER).toContain("component: routeLoaders['/archive-check']")
    expect(ROUTER).toContain("roles: ['SUPER_ADMIN', 'COLLEGE_ADMIN', 'DEPARTMENT_ADMIN']")
    expect(LOADERS).toContain("'/archive-check': () => import('@/views/ArchiveCheckView.vue')")
  })
})

describe('Phase 327 §2 页面：筛选 / 分页 / 查看内容', () => {
  it('三档档案范围 + 学年 / 状态 / 关键字', () => {
    expect(VIEW).toContain('<el-radio-button value="">全部档案</el-radio-button>')
    expect(VIEW).toContain('<el-radio-button value="college">院系档案</el-radio-button>')
    expect(VIEW).toContain('<el-radio-button value="department">教研室档案</el-radio-button>')
    expect(VIEW).toContain('scope_kind: scopeKind.value || undefined')
  })

  it('Phase 328：默认院系档案 + 档案编号升序', () => {
    // Phase 332 起：管理端默认 'college'，教研室主任固定 'department'
    expect(VIEW).toContain("isDeptScoped.value ? 'department' : 'college'")
    expect(VIEW).toContain('const isDeptScoped = computed(')
    // 用 name（「T01 发展史」补零编号打头）而不是 archive_no —— 后者的数字段会被字典序打乱。
    // Phase 348：默认排序仍是 name 升序，但改由 useServerTableSort 持有（列头可切换）。
    expect(VIEW).toContain("useServerTableSort('name', 'asc')")
    expect(VIEW).toContain('sort_by: sortBy.value')
    expect(VIEW).toContain('sort_order: sortOrder.value')
  })

  it('Phase 331：列宽按内容调开且一律不折行（show-overflow-tooltip）', () => {
    expect(VIEW).toContain('label="栏目" width="240" show-overflow-tooltip')
    expect(VIEW).toContain('label="归属" width="200" show-overflow-tooltip')
    expect(VIEW).toContain('label="档案名称" min-width="280" show-overflow-tooltip')
  })

  it('服务端分页（TablePager + page/page_size）', () => {
    expect(VIEW).toContain("import TablePager from '@/components/TablePager.vue'")
    expect(VIEW).toContain('<TablePager v-model:page="page" :total="total" />')
    expect(VIEW).toContain('page_size: pageSize.value')
  })

  it('Phase 329：「查看内容」只弹只读内容预览，不再打开管理型抽屉', () => {
    expect(VIEW).toContain('<ArchiveContentViewer')
    expect(VIEW).toContain('@click="openDetail(row)"')
    // 不能用档案详情抽屉（那带提交审核/上传/删除等操作）
    expect(VIEW).not.toContain('ArchiveDetailDrawer')
    const viewer = source('./components/ArchiveContentViewer.vue')
    expect(viewer).toContain('FormRenderer')
    expect(viewer).toContain(':editable="false"')
  })

  it('API 类型与后端都认 scope_kind', () => {
    expect(API).toContain("scope_kind?: 'college' | 'department'")
    expect(ENDPOINT).toContain('pattern="^(college|department)$"')
    expect(SERVICE).toContain('"scope_kind": scope_kind,')
    expect(REPO).toContain('Archive.department_id == Archive.college_id')
    expect(REPO).toContain('Archive.department_id != Archive.college_id')
  })
})
