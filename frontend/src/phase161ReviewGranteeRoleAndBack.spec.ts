/**
 * Phase 161 收尾：审核人只能是管理员 + 列表打开详情后浏览器后退可回详情。
 *
 * 本文件是源码契约守卫（与仓库既有 ArchivesView / ReviewGrants 口径一致）：
 * 1. 审核授权 UI 不能把普通教师当审核人；
 * 2. 后端必须拒绝 TEACHER 被授权；
 * 3. 列表打开详情时要把 archive_id 写进 URL，关闭时清掉；
 * 4. 填报页返回 /archives 时，深链 watcher 依赖 path，能重新打开详情。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8')
}

function stripComments(text: string): string {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
    .replace(/<!--[\s\S]*?-->/g, '')
}

const USER_SELECT = stripComments(source('./components/UserSelect.vue'))
const GRANTS_VIEW = stripComments(source('./views/ReviewGrantsView.vue'))
const ARCHIVES = stripComments(source('./views/ArchivesView.vue'))
const SERVICE = stripComments(source('../../backend/app/services/review_grant_service.py'))
const NAVIGATION = stripComments(source('./utils/archiveNavigation.ts'))
const FILL = stripComments(source('./views/FormFillView.vue'))
const MY_MAINTENANCE = stripComments(source('./components/MyMaintenancePanel.vue'))
const DRAWER = stripComments(source('./components/ArchiveDetailDrawer.vue'))

describe('Phase 161 收尾：审核人角色与详情返回', () => {
  it('审核授权只列学院管理员 / 教研室管理员，不再允许任意教师', () => {
    expect(GRANTS_VIEW).toContain('college-role-code="COLLEGE_ADMIN"')
    expect(GRANTS_VIEW).toContain('department-role-code="DEPARTMENT_ADMIN"')
    expect(GRANTS_VIEW).toContain('审核人只能是学院管理员或教研室管理员')
    expect(GRANTS_VIEW).not.toContain('任意教师')
  })

  it('UserSelect 选定教研室后按 DEPARTMENT_ADMIN 过滤候选人', () => {
    expect(USER_SELECT).toContain('departmentRoleCode')
    expect(USER_SELECT).toMatch(/props\.departmentRoleCode/)
    expect(USER_SELECT).toContain("return '该教研室暂无可选管理员'")
    expect(USER_SELECT).toContain('该学院暂无学院管理员，可继续选择教研室后指定教研室管理员')
  })

  it('后端 create/update 授权入口拒绝 TEACHER', () => {
    expect(SERVICE).toContain('审核人只能是学院管理员或教研室管理员')
    expect(SERVICE).toMatch(/COLLEGE_ADMIN.*DEPARTMENT_ADMIN/s)
    expect(SERVICE).toContain('if not ({"COLLEGE_ADMIN", "DEPARTMENT_ADMIN"} & set(roles))')
  })

  it('项目中心编辑后按来源返回，而不是硬编码档案中心', () => {
    expect(NAVIGATION).toContain('return_path')
    expect(DRAWER).toContain("returnPath: props.returnPath ?? '/archives'")
    expect(MY_MAINTENANCE).toContain('return-path="/task-center?tab=my-maintenance"')
    expect(FILL).toContain('route.query.return_path')
    expect(FILL).toContain("params.set(path === '/archives' ? 'tab' : 'detail_tab', returnTab)")
    expect(MY_MAINTENANCE).toContain('route.query.detail_tab')
    expect(MY_MAINTENANCE).toContain('void openArchiveDetail(row, tab)')
  })

  it('列表打开详情写 archive_id；关闭时清掉；返回时按 path 重新打开', () => {
    expect(ARCHIVES).toMatch(/function openDetail\(row: ArchiveRow\): void \{[\s\S]{0,200}?openDetailById\(row\.id\)/)
    expect(ARCHIVES).toMatch(/openDetailById[\s\S]{0,500}?router\.replace[\s\S]{0,200}?archive_id: String\(archiveId\)/)
    expect(ARCHIVES).toMatch(/watch\(detailVisible[\s\S]{0,300}?delete query\.archive_id/)
    expect(ARCHIVES).toMatch(/watch\(\s*\(\) => \[route\.path, route\.query\.archive_id, route\.query\.tab\]/)
    expect(ARCHIVES).toContain("if (path !== '/archives') return")
  })
})