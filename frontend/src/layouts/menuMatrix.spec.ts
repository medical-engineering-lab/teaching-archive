/**
 * Phase 35：菜单角色矩阵的结构断言。
 *
 * 菜单唯一真源是 `MENU_MATRIX`（本轮从 MainLayout.vue 抽出），这里锁死「谁看什么」，
 * 防止有人再加回「总览」「表库词条」，或者让项目菜单长出 children。
 */
import { describe, expect, it } from 'vitest'
import {
  DEPARTMENT_ORG_MENU_TITLE,
  MENU_MATRIX,
  MENU_ROLE_ORDER,
  ORG_MENU_INDEX,
  ORG_MENU_TITLE,
  resolveOrgMenuTitle,
  type MenuItem,
} from '@/layouts/menuMatrix'

function titles(role: string): string[] {
  return (MENU_MATRIX[role] ?? []).map((item) => item.title)
}

function find(role: string, title: string): MenuItem | undefined {
  return (MENU_MATRIX[role] ?? []).find((item) => item.title === title)
}

describe('MENU_MATRIX 角色覆盖', () => {
  it('四个角色都有菜单', () => {
    // Phase 346：新增 ARCHIVE_INSPECTOR（档案检查）—— 排在学院管理员之后、教研室之前
    expect(MENU_ROLE_ORDER).toEqual([
      'SUPER_ADMIN',
      'COLLEGE_ADMIN',
      'ARCHIVE_INSPECTOR',
      'DEPARTMENT_ADMIN',
      'TEACHER',
    ])
    for (const role of MENU_ROLE_ORDER) {
      expect((MENU_MATRIX[role] ?? []).length).toBeGreaterThan(0)
    }
  })
})

describe('超管菜单收口', () => {
  it('一级菜单为 统计分析/档案检查/档案中心/备份与还原/组织与人员/配置中心/系统参数/日志审计', () => {
    expect(titles('SUPER_ADMIN')).toEqual([
      '统计分析',
      '档案检查',
      '评级统计',
      '档案中心',
      '备份与还原',
      '组织与人员',
      '配置中心',
      '系统参数',
      '日志审计',
    ])
    expect(MENU_MATRIX.SUPER_ADMIN?.map((i) => i.index)).toEqual([
      '/statistics',
      '/archive-check',
      '/archive-check/stats',
      '/archives',
      '/backup',
      '/org-permission?tab=members',
      '/config-center',
      '/system/configs',
      '/logs',
    ])
  })

  it('没有「总览」', () => {
    expect(titles('SUPER_ADMIN')).not.toContain('总览')
    expect(find('SUPER_ADMIN', '/dashboard')).toBeUndefined()
    for (const item of MENU_MATRIX.SUPER_ADMIN ?? []) {
      if (item.index === '/dashboard') throw new Error('超管菜单不应含 /dashboard 入口')
    }
  })

  it('Phase 40：超管菜单**全部扁平**，没有任何 children', () => {
    for (const item of MENU_MATRIX.SUPER_ADMIN ?? []) {
      expect(item.children).toBeUndefined()
    }
    // 两个父菜单已被删除
    expect(titles('SUPER_ADMIN')).not.toContain('基础配置')
    expect(titles('SUPER_ADMIN')).not.toContain('系统治理')
    // 原父菜单下的四个入口升级为一级项
    expect(titles('SUPER_ADMIN')).toEqual(
      expect.arrayContaining(['组织与人员', '配置中心', '系统参数', '日志审计']),
    )
  })

  it('审核授权 / 角色权限不再是菜单项（能力留在配置中心 Tab）', () => {
    expect(titles('SUPER_ADMIN')).not.toContain('审核授权')
    expect(titles('SUPER_ADMIN')).not.toContain('角色权限')
  })

  it('全矩阵都不再有「表库目录」/「表库词条」入口', () => {
    for (const role of MENU_ROLE_ORDER) {
      for (const item of MENU_MATRIX[role] ?? []) {
        expect(item.title).not.toBe('表库词条')
        expect(item.title).not.toBe('表库目录')
        expect(item.index).not.toMatch(/\/form-entries/)
      }
    }
  })
})

describe('管理角色统计分析置顶', () => {
  it.each(['SUPER_ADMIN', 'COLLEGE_ADMIN', 'DEPARTMENT_ADMIN'])('%s 第一项是统计分析', (role) => {
    expect(MENU_MATRIX[role]?.[0]?.title).toBe('统计分析')
    expect(MENU_MATRIX[role]?.[0]?.index).toBe('/statistics')
  })
})

describe('学院 / 教研室项目菜单扁平化', () => {
  it('学院「项目管理」无子菜单且指向 /task-center', () => {
    const item = find('COLLEGE_ADMIN', '项目管理')
    expect(item?.index).toBe('/task-center')
    expect(item?.children).toBeUndefined()
  })

  it('教研室「项目中心」无子菜单且指向 /task-center', () => {
    const item = find('DEPARTMENT_ADMIN', '项目中心')
    expect(item?.index).toBe('/task-center')
    expect(item?.children).toBeUndefined()
  })

  it('两个角色都不再出现 项目下发 / 项目进度 / 我的项目 / 项目配置 / 维护进度 子菜单', () => {
    const childTitles = (MENU_MATRIX.COLLEGE_ADMIN ?? [])
      .flatMap((i) => i.children ?? [])
      .concat((MENU_MATRIX.DEPARTMENT_ADMIN ?? []).flatMap((i) => i.children ?? []))
      .map((c) => c.title)
    expect(childTitles).toEqual([])
  })
})

describe('Phase 179：教研室管理员的「人员与组织」改叫「人员」', () => {
  it('纯教研管理员 → 「人员」', () => {
    expect(resolveOrgMenuTitle(['DEPARTMENT_ADMIN'])).toBe('人员')
    expect(resolveOrgMenuTitle(['DEPARTMENT_ADMIN'])).toBe(DEPARTMENT_ORG_MENU_TITLE)
  })

  it('学院管理员 / 超管 → 保持「人员与组织」（组织页还在）', () => {
    expect(resolveOrgMenuTitle(['COLLEGE_ADMIN'])).toBe('人员与组织')
    expect(resolveOrgMenuTitle(['SUPER_ADMIN'])).toBe('人员与组织')
    expect(resolveOrgMenuTitle(['TEACHER'])).toBe(ORG_MENU_TITLE)
  })

  it('多角色账号（教研 + 学院 / 超管）不降级成「人员」', () => {
    expect(resolveOrgMenuTitle(['DEPARTMENT_ADMIN', 'COLLEGE_ADMIN'])).toBe('人员与组织')
    expect(resolveOrgMenuTitle(['DEPARTMENT_ADMIN', 'SUPER_ADMIN'])).toBe('人员与组织')
  })

  it('矩阵本体保持「人员与组织」—— 文案改写只发生在 MainLayout 合并之后', () => {
    // 若有人把矩阵里的标题直接改成「人员」，MainLayout 的去重键会跟着变，
    // 多角色账号可能同时出现「人员」与「人员与组织」两项。
    expect(titles('DEPARTMENT_ADMIN')).toContain('人员与组织')
    expect(titles('DEPARTMENT_ADMIN')).not.toContain('人员')
  })

  it('三个管理角色的落地地址都是同一个（只改文案，不改路由）；教师没有这个入口', () => {
    expect(ORG_MENU_INDEX).toBe('/org-permission?tab=members')
    for (const role of ['SUPER_ADMIN', 'COLLEGE_ADMIN', 'DEPARTMENT_ADMIN']) {
      const item = (MENU_MATRIX[role] ?? []).find((i) => i.index === ORG_MENU_INDEX)
      expect(item).toBeTruthy()
      expect(item?.title).toBe(role === 'SUPER_ADMIN' ? '组织与人员' : ORG_MENU_TITLE)
    }
    // 教师只在教研室上下文里看到人（权限来自 department:view 的落地页，不是菜单项）
    expect((MENU_MATRIX.TEACHER ?? []).some((i) => i.index === ORG_MENU_INDEX)).toBe(false)
  })
})

describe('教师菜单：手动上传（Phase 41 起不再做菜单项）', () => {
  it('教师左侧没有「手动上传」菜单项', () => {
    expect(find('TEACHER', '手动上传')).toBeUndefined()
    expect(titles('TEACHER')).not.toContain('手动上传')
  })

  it('教师菜单里也不出现 /archives?manual=1 入口（Phase 228 起上传只在「具体档案 → 材料清单」）', () => {
    const indexes = (MENU_MATRIX.TEACHER ?? []).map((i) => i.index)
    expect(indexes).not.toContain('/archives?manual=1')
    // 档案中心本身仍在（深链与教师端「手动上传」按钮都还开同一个上传弹窗）
    expect(indexes).toContain('/archives')
  })

  it('教师档案中心页签仍在（档案填报 / 维护档案 / 已提交 / 已归档由 TeacherArchiveTabs 渲染）', () => {
    expect(titles('TEACHER')).toContain('档案中心')
  })

  it('教师没有 统计分析 / 项目管理 / 项目中心 入口', () => {
    expect(titles('TEACHER')).not.toContain('统计分析')
    expect(titles('TEACHER')).not.toContain('项目管理')
    expect(titles('TEACHER')).not.toContain('项目中心')
  })

  it('Phase 70：教师菜单只剩 工作台 / 档案中心，不再有「基础信息」', () => {
    expect(titles('TEACHER')).toEqual(['工作台', '档案中心'])
    const indexes = (MENU_MATRIX.TEACHER ?? []).map((i) => i.index)
    expect(indexes).not.toContain('/basic-info')
    expect(titles('TEACHER')).not.toContain('基础信息')
  })
})
