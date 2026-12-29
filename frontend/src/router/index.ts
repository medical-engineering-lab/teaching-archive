import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'
import AuthLayout from '@/layouts/AuthLayout.vue'
import MainLayout from '@/layouts/MainLayout.vue'
import { useAuthStore } from '@/stores/auth'
import { defaultLandingFor } from '@/router/defaultLanding'
import { routeLoaders } from '@/router/loaders'
import { beginRouteProgress, endRouteProgress } from '@/router/progress'
import { clearRouteError, claimChunkLoadReload, isChunkLoadError, reportRouteError } from '@/router/routeError'

/**
 * Phase 1 注册骨架路由：登录、首页、403、404。
 * 业务路由按权限码进入（meta.permission），未经授权访问时跳 403。
 *
 * **Phase 159**：主壳下的页面统一从 `router/loaders.ts` 取 loader —— 菜单 hover 预取
 * 与路由表用的是**同一批函数**（早先各写一份 `() => import(...)`，路径一改就漂）。
 * 懒加载照旧，预取只是提前调用同一个动态 import。
 */
const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    component: AuthLayout,
    children: [
      {
        path: '',
        name: 'login',
        component: () => import('@/views/LoginView.vue'),
        meta: { title: '登录', public: true },
      },
      {
        path: 'super',
        name: 'login-super',
        component: () => import('@/views/LoginView.vue'),
        meta: { title: '超级管理员登录', public: true, portalRole: 'SUPER_ADMIN' },
      },
      {
        path: 'college',
        name: 'login-college',
        component: () => import('@/views/LoginView.vue'),
        meta: { title: '学院管理员登录', public: true, portalRole: 'COLLEGE_ADMIN' },
      },
      {
        // Phase 346（2026-12-09）：第 5 个角色入口 —— 档案检查。
        // 没有这个入口，ARCHIVE_INSPECTOR 账号在「选择登录入口」页无路可走：
        // LoginView 的 `onSubmit` 会校验 `portalRole` 必须在自己角色里，缺入口 = 根本登不进来。
        path: 'inspector',
        name: 'login-inspector',
        component: () => import('@/views/LoginView.vue'),
        meta: { title: '档案检查登录', public: true, portalRole: 'ARCHIVE_INSPECTOR' },
      },
      {
        path: 'department',
        name: 'login-department',
        component: () => import('@/views/LoginView.vue'),
        meta: { title: '教研室管理员登录', public: true, portalRole: 'DEPARTMENT_ADMIN' },
      },
      {
        path: 'teacher',
        name: 'login-teacher',
        component: () => import('@/views/LoginView.vue'),
        meta: { title: '教师登录', public: true, portalRole: 'TEACHER' },
      },
    ],
  },
  {
    path: '/',
    component: MainLayout,
    // 登录后的根路径按角色落地；进入业务页后，菜单之间可自由互切。
    redirect: () => defaultLandingFor(useAuthStore().roles),
    children: [
      {
        path: 'dashboard',
        name: 'dashboard',
        component: routeLoaders['/dashboard'],
        meta: { title: '首页' },
      },
      {
        path: 'notifications',
        name: 'notifications',
        component: routeLoaders['/notifications'],
        meta: { title: '通知中心' },
      },
      {
        path: 'forms/instances/:instanceId',
        name: 'form-fill',
        component: () => import('@/views/FormFillView.vue'),
        meta: { title: '在线填报' },
      },
      {
        // Phase 327（2026-12-05 用户口径）：统计分析下面的只读「档案检查」
        // Phase 346：升级为「打分 + 统计」，并开放给新的 ARCHIVE_INSPECTOR 角色
        path: 'archive-check',
        name: 'archive-check',
        component: routeLoaders['/archive-check'],
        meta: {
          title: '档案检查',
          permission: 'archive:view',
          roles: ['SUPER_ADMIN', 'COLLEGE_ADMIN', 'ARCHIVE_INSPECTOR', 'DEPARTMENT_ADMIN'],
        },
      },
      {
        // Phase 346：评级统计（从档案检查页右上角「评级统计」进来）
        path: 'archive-check/stats',
        name: 'archive-check-stats',
        component: routeLoaders['/archive-check/stats'],
        meta: {
          title: '评级统计',
          permission: 'archive:check:statistics',
          roles: ['SUPER_ADMIN', 'COLLEGE_ADMIN', 'ARCHIVE_INSPECTOR'],
        },
      },
      {
        path: 'archives',
        name: 'archives',
        component: routeLoaders['/archives'],
        meta: { title: '档案中心', permission: 'archive:view' },
      },
      // Phase 29 第 2 轮：删除 /maintenance/mine（独立「我的档案」菜单与路由）。
      // 教师档案维护统一进「档案中心」教师版三页签（待维护 / 已提交 / 已归档），
      // 页面内容迁入 components/TeacherArchiveTabs.vue。
      // Phase 29：删除 /maintenance/admin 兼容 redirect（Phase 26 起已无该页面，全仓无引用）。
      // Phase 34：删除 /maintenance/batches（旧「学院任务」整页），学院下发/进度改走 /task-center
      // 的 ProjectDispatchPanel / ProjectProgressPanel；路由项与页面文件一并删除（方案 §8.1）。
      // Phase 35：删除 /form-entries 路由（表库词条前端入口下线）。
      // 后端 form_entry 表 / API / 权限种子一律保留，只移前台入口，留待死代码阶段清理。
      {
        // Phase 34 档案体系重构：旧的「年度任务 / 发布记录 / 改派 / 催办」入口整体淘汰，
        // 换成「维护档案 + 项目档案」体系；菜单由 MainLayout 角色矩阵生成，
        // 权限守门统一到项目档案权限码（学院：dispatch / 教研室：view + config）。
        path: 'task-center',
        name: 'task-center',
        component: routeLoaders['/task-center'],
        meta: { title: '任务中心', permission: 'maintenance:project:view' },
      },
      // Phase 29：删除 /tasks 兼容 redirect（全仓无引用，不保留旧书签兼容）。
      {
        path: 'statistics',
        name: 'statistics',
        component: routeLoaders['/statistics'],
        meta: { title: '统计分析', permission: 'statistics:view' },
      },
      {
        path: 'logs',
        name: 'logs',
        component: routeLoaders['/logs'],
        meta: { title: '日志审计', permission: 'log:view' },
      },
      // Phase 70：删除教师端「基础信息」页（Phase 29 建立）及其路由 —— 组织信息在
      // 「个人中心」呈现，可用表格在填报流程里按需预览，独立页是死功能。
      // Phase 23 阶段五 IA 重构（整改方案第 7 章）：合并页 + 旧路径重定向
      {
        // Phase 25 方案第八章：原「人员与组织」改名「所属组织」，与「表格库」同归「基础配置」菜单
        path: 'org-permission',
        name: 'org-permission',
        component: routeLoaders['/org-permission'],
        meta: { title: '所属组织', permission: 'department:view' },
      },
      // Phase 29 第 2 轮：删除 /organization、/users 两个旧 redirect（Phase 25 起已被
      // 「基础信息」页取代，教师端无引用；教师组织信息只读页为 /basic-info）。
      // 2026-09-30：角色权限 / 审核授权 已迁入配置中心，旧路径改为指向新位置
      { path: 'roles', redirect: { name: 'config-center', query: { tab: 'roles' } } },
      { path: 'review-grants', redirect: { name: 'config-center', query: { tab: 'grants' } } },
      {
        // Phase 321（2026-12-04 用户口径）：备份/还原从档案中心工具栏独立成一页
        path: 'backup',
        name: 'backup',
        component: routeLoaders['/backup'],
        meta: {
          title: '备份与还原',
          permission: 'archive:update',
          roles: ['SUPER_ADMIN', 'COLLEGE_ADMIN', 'DEPARTMENT_ADMIN'],
        },
      },
      {
        path: 'config-center',
        name: 'config-center',
        component: routeLoaders['/config-center'],
        /**
         * 2026-09-30：表格库对所有角色开放，页内管理 Tab 再按权限裁剪
         * Phase 35：标题由「表格库与配置」改为「配置中心」（超管基础配置菜单项同名）
         *
         * 2026-12-01 用户裁决：「去掉教研室主任的表格配置功能，这个功能归院系管理员和超级管理员」。
         * 于是用 `roles` **白名单**收口，而不是靠 `form:view` —— 那个码四个角色都有
         * （教师填报要读表字段），撤掉会把在线填报一起弄坏。教研室主任深链进来跳 403。
         */
        meta: {
          title: '配置中心',
          permission: 'form:view',
          roles: ['COLLEGE_ADMIN', 'SUPER_ADMIN'],
        },
      },
      { path: 'academic-years', redirect: { name: 'config-center', query: { tab: 'years' } } },
      {
        path: 'system/configs',
        name: 'system-configs',
        component: routeLoaders['/system/configs'],
        meta: { title: '系统配置', permission: 'system:config' },
      },
      {
        path: 'profile',
        name: 'profile',
        component: routeLoaders['/profile'],
        meta: { title: '个人中心' },
      },
      {
        path: '403',
        name: 'forbidden',
        component: () => import('@/views/ForbiddenView.vue'),
        meta: { title: '无权限' },
      },
    ],
  },
  {
    path: '/:pathMatch(.*)*',
    name: 'not-found',
    component: () => import('@/views/NotFoundView.vue'),
    meta: { title: '页面不存在', public: true },
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

router.beforeEach((to, from) => {
  /**
   * Phase 159：顶部进度条（`RouteProgress`）。
   *
   * **只在真正放行时 `begin`**（放在函数末尾 `return true` 之前）：
   * 前面几个分支全是重定向 / 改写落地页，本轮并不渲染新页面 ——
   * 那时起条会「闪一下又不走」，反倒更闹心；这些分支直接返回，`afterEach` 收尾空跑一次也无害。
   * 同路由只变 query 不算切换，不起条（否则筛选一改就闪一下）。
   */
  const title = (to.meta.title as string | undefined) ?? ''
  document.title = title ? `${title} - 教学档案管理系统` : '教学档案管理系统'

  const auth = useAuthStore()
  const isPublic = to.meta.public === true

  // 未登录访问受保护路由：跳转登录并携带回跳地址。
  if (!isPublic && !auth.isAuthenticated) {
    return { path: '/login', query: { redirect: to.fullPath } }
  }
  // 已登录再访问登录页（含 /login/super 等角色入口）：回到首页或回跳地址。
  if (to.path.startsWith('/login') && auth.isAuthenticated) {
    return { path: typeof to.query.redirect === 'string' ? to.query.redirect : '/' }
  }
  // A6①（整改方案 v5）：无任何角色的账号不允许进入业务页 —— 否则"能登录但处处 403"。
  // 登录页与个人中心放行，保证用户至少能看到提示并自行退出。
  if (auth.isAuthenticated && auth.roles.length === 0) {
    if (to.path !== '/profile' && to.path !== '/403') {
      return { path: '/403' }
    }
    return true
  }
  // Phase 32 曾把教师端 `/notifications` 回落工作台（「教师有通知、无通知中心」）。
  // **Phase 158 推翻**：通知统一到同一个页面 —— 教师也从铃铛「查看全部」进 `/notifications`，
  // 不再维护第二套教师抽屉（两套实现必然漂）。
  // 默认落地页只在登录成功 / 根路径进入时决定；
  // 不能在这里继续拦截 /dashboard，否则管理角色无法从统计分析切回工作台。
  // 业务路由按权限码进入；越权访问直接跳 403（对应越权反向 E2E 用例）。
  const permission = to.meta.permission as string | undefined
  if (permission && !auth.hasPermission(permission)) {
    return { path: '/403' }
  }
  // A6③：学年管理仅超管 / 学院管理员可用（教师与教研室管理员不参与学年配置）。
  const roles = to.meta.roles as string[] | undefined
  if (roles && !roles.some((role) => auth.roles.includes(role))) {
    return { path: '/403' }
  }
  // 真正放行才起条：此时已确定不会在本轮被重定向改写；
  // 同路由只变 query 的导航（筛选、分页）不算切换，不起条。
  if (to.name !== from.name || to.path !== from.path) {
    beginRouteProgress()
  }
  return true
})

router.afterEach(() => {
  endRouteProgress()
  // 导航真的完成了 → 上次的错误状态作废（否则「加载失败」提示会一直挂在新页面上）
  clearRouteError()
})

router.onError((error) => {
  endRouteProgress()
  /**
   * 发版后旧页面引用已删除分包时，动态 import 会直接 404。
   * 此时旧页面内藏的分包名永远无法靠“重试当前组件”恢复，必须拉取新的
   * index.html / 新分包。这里自动整页刷新一次；10 秒内再次失败则回落到
   * 可见错误提示，避免网络故障时无限刷新。
   */
  if (isChunkLoadError(error) && claimChunkLoadReload()) {
    window.location.reload()
    return
  }
  /**
   * Phase 160 热修：懒加载 chunk 拉不下来时，`afterEach` **不会触发**，
   * 内容区就只剩一个空壳（侧栏 + 空 main）。这里把错误记下来由 `MainLayout` 展示，
   * 让「白屏」至少变成「一句人话 + 重试按钮」。
   */
  reportRouteError(error)
})

export default router
