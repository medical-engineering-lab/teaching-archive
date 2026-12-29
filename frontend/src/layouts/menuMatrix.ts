/**
 * 菜单唯一真源（Phase 29《任务系统重做方案》第一章）—— **菜单由角色矩阵生成，不再靠零散条件隐藏**。
 *
 * 从 `MainLayout.vue` 里单独抽出来是为了能被单测直接断言：
 * 菜单结构一旦漂移（多出「总览」、少一个「配置中心」、项目菜单又长出 children），
 * 测试会立刻红，而不是等人肉点一遍。
 *
 * ```text
 * 教师：       工作台 / 档案中心（四页签：档案填报 · 维护档案 · 已提交 · 已归档）
 *                  / 手动上传（/archives?manual=1，archive:create）
 * 教研室管理员： 工作台 / 项目中心（扁平，无子菜单）/ 档案中心 / 统计分析 / **人员**
 *                  （Phase 179：该页已瘦身成只有人员，菜单文案随之改「人员」，见 `resolveOrgMenuTitle`）
 *                  （2026-12-01：**去掉「表格配置」** —— 表目录维护归学院管理员与超管）
 * 学院管理员：   工作台 / 项目管理（扁平，无子菜单）/ 档案中心 / 统计分析 / 人员与组织 / 表格配置
 * 超级管理员：   档案中心 / 统计分析 / 组织与人员 / 配置中心 / 系统参数 / 日志审计
 *                  （**全部一级、无 children**，Phase 40）
 * ```
 *
 * Phase 40：超管菜单扁平化 —— 删「基础配置」「系统治理」两个父菜单，六个入口全部一级；
 * 「组织与人员」页签在超管端显示为「组织 / 人员」且默认「组织」（见 OrgPermissionView）。
 *
 * Phase 35（见 docs/phase35-menu-and-manual-upload.md）：
 * 1. 超管去掉「总览」，默认落地页改由路由守卫改写到 /archives；
 * 2. 表库目录 / 表库词条不再做菜单项——表格库、审核授权、角色权限统一收进「配置中心」；
 * 3. 学院「项目管理」、教研室「项目中心」扁平化（内部业务面板不动）；
 * 4. 教师新增「手动上传」入口（与档案中心共用同一个上传弹窗）。
 *
 * 规则：
 * 1. **一个角色一套菜单**，矩阵是唯一真源；矩阵里出现的条目再过一次 `permission`（菜单即权限）。
 * 2. 一个路由可被多角色复用，标题由矩阵决定（`/task-center` 对学院叫「项目管理」、对教研室叫「项目中心」）。
 * 3. 超管不参与项目发布与教师维护，故矩阵里没有「项目管理 / 项目中心」，也没有「我的档案」。
 * 4. 通知不进矩阵（顶栏铃铛，`NotificationBell`）。
 */

import { isDepartmentOnlyAdmin } from '@/utils/roles'

export interface MenuLeaf {
  title: string
  index: string
  permission?: string
}

export interface MenuItem {
  title: string
  index: string
  permission?: string
  /** 多入口渲染为子菜单；缺省 / 空数组渲染为单菜单项。 */
  children?: MenuLeaf[]
}

/** 矩阵遍历顺序（多角色账号按此顺序取并集，先命中先占位）。 */
export const MENU_ROLE_ORDER = [
  'SUPER_ADMIN',
  'COLLEGE_ADMIN',
  // Phase 346：档案检查排在学院管理员之后、教研室管理员之前 ——
  // 它的数据范围是 COLLEGE（> 教研室），但没有任何档案写权限（< 学院管理员）。
  'ARCHIVE_INSPECTOR',
  'DEPARTMENT_ADMIN',
  'TEACHER',
]

/** 「人员与组织」的唯一落地地址（四个角色共用同一项）。 */
export const ORG_MENU_INDEX = '/org-permission?tab=members'
/** 学院管理员 / 超管（含多角色账号）的菜单文案。 */
export const ORG_MENU_TITLE = '人员与组织'
/** 纯教研管理员的菜单文案（Phase 179：页面只剩人员，没有组织了）。 */
export const DEPARTMENT_ORG_MENU_TITLE = '人员'

/**
 * Phase 179：菜单文案随角色变，**不改矩阵本体**。
 *
 * 纯教研管理员的人员页已瘦身成「只有人员」（无组织树 / 无组织信息页签），
 * 再叫「人员与组织」就是名不副实；学院管理员与超管的组织页还在，文案必须保持不变。
 *
 * 为什么在 `MainLayout` 的 merge **之后**改写：矩阵合并用 `item.title` 当去重键
 * （见 `MainLayout.menus`），若在矩阵里就把标题散成「人员」，去重键会跟着变，
 * 多角色账号可能出现两项。改写放在合并之后，去重语义完全不变。
 */
export function resolveOrgMenuTitle(roles: string[]): string {
  return isDepartmentOnlyAdmin(roles) ? DEPARTMENT_ORG_MENU_TITLE : ORG_MENU_TITLE
}

export const MENU_MATRIX: Record<string, MenuItem[]> = {
  TEACHER: [
    { title: '工作台', index: '/dashboard' },
    // 教师版档案中心：待维护 / 已提交 / 已归档（原独立「我的档案」菜单删除）
    { title: '档案中心', index: '/archives', permission: 'archive:view' },
    // Phase 70：删除教师「基础信息」菜单页（所属组织 + 可用表格）——组织/角色/权限
    // 已在「个人中心」呈现，可用表格在填报流程里按需预览，独立页是死功能。
    // Phase 41：教师左侧**不再有「手动上传」菜单**。
    // Phase 228（2026-11-20 用户口径）：档案中心工具栏的「上传档案」按钮也已摘掉 ——
    // 材料上传统一在「具体档案 → 材料清单」里按条目做；
    // `/archives?manual=1` 仅作内部深链复用（教师端「手动上传」按钮仍开同一个弹窗）。
  ],
  DEPARTMENT_ADMIN: [
    { title: '统计分析', index: '/statistics', permission: 'statistics:view' },
    // Phase 327：统计分析下面的只读「档案检查」（看院系/教研室档案内容）
    { title: '档案检查', index: '/archive-check', permission: 'archive:view' },
    { title: '工作台', index: '/dashboard' },
    // 项目中心：接收学院项目 → 配教师维护哪些表 → 看维护进度（Phase 34 档案体系重构）
    // Phase 35：扁平化 —— 三个子栏目撤掉，点「项目中心」直接进 /task-center 默认页签
    {
      title: '项目中心',
      index: '/task-center',
      permission: 'maintenance:project:view',
    },
    { title: '档案中心', index: '/archives', permission: 'archive:view' },
    // Phase 321：备份/还原独立成左侧功能（院系管理员、教研室主任都能用）
    { title: '备份与还原', index: '/backup', permission: 'archive:update' },
    { title: '人员与组织', index: '/org-permission?tab=members', permission: 'department:view' },
    // 2026-12-01 用户裁决：**去掉「表格配置」** ——
    // 「去掉教研室主任的表格配置功能，这个功能归院系管理员和超级管理员」。
    // 表目录增删改本来就是 `form:manage`（只授学院 + 超管），教研室那边只剩只读；
    // 而只读目录在填报链路里已有入口（预览 / 下载空白表模板），独立页面属于死功能。
    // 路由 `/config-center` 同步加了 `roles` 白名单兜底（见 router/index.ts），
    // 深链进来跳 403 —— 不是靠「菜单没了」这种软约束。
  ],
  // Phase 346（2026-12-09 用户口径）：**档案检查**是一类独立账号 ——
  // 只做「翻档案 → 打 A/B/C/D → 看统计」，没有任何档案写权限，所以菜单只有两项。
  // 不挂「统计分析」：那是学院/超管的经营看板（含填报进度、人员活跃度），
  // 与检查员的职责不是一回事；检查员要的数字在「评级统计」里已经全了。
  ARCHIVE_INSPECTOR: [
    { title: '档案检查', index: '/archive-check', permission: 'archive:check' },
    { title: '评级统计', index: '/archive-check/stats', permission: 'archive:check:statistics' },
  ],
  COLLEGE_ADMIN: [
    { title: '统计分析', index: '/statistics', permission: 'statistics:view' },
    // Phase 327：统计分析下面的只读「档案检查」
    // Phase 346：学院管理员也能打分（见 `_COLLEGE_ADMIN_PERMISSIONS` 里的说明）
    { title: '档案检查', index: '/archive-check', permission: 'archive:view' },
    { title: '评级统计', index: '/archive-check/stats', permission: 'archive:check:statistics' },
    { title: '工作台', index: '/dashboard' },
    // 项目管理：下发项目给教研室 → 看教研室进度（Phase 34 档案体系重构）
    // Phase 35：扁平化 —— 「项目下发 / 项目进度」两个子栏目撤掉，进 /task-center 即可
    {
      title: '项目管理',
      index: '/task-center',
      permission: 'maintenance:project:view',
    },
    { title: '档案中心', index: '/archives', permission: 'archive:view' },
    { title: '备份与还原', index: '/backup', permission: 'archive:update' },
    { title: '人员与组织', index: '/org-permission?tab=members', permission: 'department:view' },
    { title: '表格配置', index: '/config-center', permission: 'form:view' },
  ],
  // Phase 40：超管**全部一级扁平项，没有 children**（删「基础配置」「系统治理」两个父菜单）。
  // 路由与权限不变；「配置中心」内部 Tab 也不变（表格库 / 学年 / 角色权限 / 审核授权仍在其中）。
  // 「组织与人员」在超管端落地为「组织 / 人员」两个页签、默认「组织」（OrgPermissionView 按角色切换文案）。
  SUPER_ADMIN: [
    { title: '统计分析', index: '/statistics', permission: 'statistics:view' },
    { title: '档案检查', index: '/archive-check', permission: 'archive:view' },
    { title: '评级统计', index: '/archive-check/stats', permission: 'archive:check:statistics' },
    { title: '档案中心', index: '/archives', permission: 'archive:view' },
    { title: '备份与还原', index: '/backup', permission: 'archive:update' },
    { title: '组织与人员', index: '/org-permission?tab=members', permission: 'department:view' },
    { title: '配置中心', index: '/config-center', permission: 'form:view' },
    { title: '系统参数', index: '/system/configs', permission: 'system:config' },
    { title: '日志审计', index: '/logs', permission: 'log:view' },
  ],
}
