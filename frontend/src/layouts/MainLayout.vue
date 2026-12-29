<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, toRefs } from 'vue'
import { Fold, Expand } from '@element-plus/icons-vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useAppStore } from '@/stores/app'
import { useAuthStore } from '@/stores/auth'
import { startRealtime, stopRealtime } from '@/utils/realtime'
import { bindRealtimeQueries } from '@/utils/realtimeQueries'
import NotificationBell from '@/components/NotificationBell.vue'
import RoleTag from '@/components/RoleTag.vue'
import PdfPreviewDialog from '@/components/PdfPreviewDialog.vue'
import RouteProgress from '@/components/RouteProgress.vue'
import { prefetchLikelyPages, prefetchRoute } from '@/router/loaders'
import { clearRouteError, routeError } from '@/router/routeError'
import { usePdfPreview } from '@/composables/usePdfPreview'

const appStore = useAppStore()
const authStore = useAuthStore()
const router = useRouter()
const route = useRoute()

/**
 * Phase 156：全站唯一的预览弹窗，在这里挂一次。
 *
 * 所有「普通预览」（文件材料 / 在线表格 / 历史版本 / 归档文件）都调
 * `usePdfPreview().openPdfPreview(...)`，不再有页面自己弹窗、也不再 `window.open`
 * 开新标签。组件挂在布局壳上，页面切换不销毁 → 同一时间只有一份 blob / 一个 PdfViewer。
 *
 * **Phase 161：`usePdfPreview()` 是模块级单例** —— 谁调都返回同一份状态。
 * 早先状态定义在函数体内，每个调用方各一套，而弹窗只绑 `MainLayout` 那一套，
 * 于是页面点预览毫无反应。单例之后 `dispose()`（相当于旧的 `onBeforeUnmount`）
 * 只能由**本组件**调一次，见下方 `onBeforeUnmount`。
 */
const pdfPreview = usePdfPreview()
/**
 * 把 composable 的字段**平铺成顶层绑定**再交给弹窗。
 *
 * 模板只解包「setup 顶层 ref」，`pdfPreview.visible` 这种**嵌在普通对象里的 ref 不会被解包**，
 * 传下去的就是 `RefImpl` —— prop 类型检查报 `Expected Boolean, got Object`，且不跟随更新。
 * 所以要么 `toRefs` 平铺（这里），要么在模板里写 `pdfPreview.visible.value`。
 *
 * Phase 160：`usePdfPreview()` 的返回值已改成 `reactive({...})` —— 早先是裸普通对象，
 * `toRefs()` 对它每次挂载都刷一条 `expects a reactive object but received a plain one`。
 */
const {
  visible: pdfPreviewVisible,
  title: pdfPreviewTitle,
  src: pdfPreviewSrc,
  loading: pdfPreviewLoading,
  errorText: pdfPreviewErrorText,
  downloading: pdfPreviewDownloading,
  downloadLabel: pdfPreviewDownloadLabel,
} = toRefs(pdfPreview)

/**
 * 菜单定义：Phase 29《任务系统重做方案》第一章 —— **菜单由角色矩阵生成，不再靠零散条件隐藏**。
 *
 * ```text
 * 教师：       工作台 / 档案中心（四页签：档案填报 · 维护档案 · 已提交 · 已归档）
 *                  / 手动上传（/archives?manual=1，archive:create）
 * 教研室管理员： 工作台 / 项目中心（扁平，无子菜单）/ 档案中心 / 统计分析 / 人员与组织
 *                  （2026-12-01：去掉「表格配置」，表目录维护归学院管理员与超管）
 * 学院管理员：   工作台 / 项目管理（扁平，无子菜单）/ 档案中心 / 统计分析 / 人员与组织 / 表格配置
 * 超级管理员：   档案中心 / 统计分析
 *                  / 基础配置（组织与人员 · 配置中心）
 *                  / 系统治理（系统参数 · 日志审计）
 * ```
 *
 * Phase 35（菜单收口，见 docs/phase35-menu-and-manual-upload.md）：
 * 1. 超管去掉「总览」，默认落地页改为 /archives（路由守卫按「仅超管唯一角色」改写，多角色不误伤）；
 * 2. 表库目录 / 表库词条不再做菜单项——表格库、审核授权、角色权限统一收进「配置中心」；
 * 3. 学院「项目管理」、教研室「项目中心」扁平化（内部业务面板不动）；
 * 4. 教师新增「手动上传」入口（与档案中心同一个上传弹窗）。
 *
 * Phase 34（档案体系重构）：项目中心按角色**互斥**——教研室只配（项目配置）、学院只发
 * （项目下发），互相不出现对方的入口（见 docs/phase34-archive-system-rework.md 第 2 章）。
 *
 * 规则：
 * 1. **一个角色一套菜单**，矩阵是唯一真源；矩阵里出现的条目再过一次 `permission`（菜单即权限）。
 * 2. 一个路由可被多角色复用，标题由矩阵决定（`/task-center` 对学院叫「项目管理」、对教研室叫「项目中心」）。
 * 3. 超管不参与项目发布与教师维护，故矩阵里没有「项目管理 / 项目中心」，也没有「我的档案」。
 * 4. 通知不进矩阵（顶栏铃铛，`NotificationBell`）。
 *
 * Phase 35：矩阵本体抽到 `menuMatrix.ts`，这里只保留可见性计算与渲染。
 */
import {
  MENU_MATRIX,
  MENU_ROLE_ORDER,
  ORG_MENU_INDEX,
  resolveOrgMenuTitle,
  type MenuItem,
} from '@/layouts/menuMatrix'
import { notifyError } from '@/utils/notify'

type MenuLeaf = MenuItem

/** 叶子是否可见：有 permission 就过权限，子菜单要求至少一条可见子项。 */
function leafVisible(item: MenuLeaf): boolean {
  if (item.permission && !authStore.hasPermission(item.permission)) return false
  return true
}

function itemVisible(item: MenuItem): boolean {
  if (item.permission && !authStore.hasPermission(item.permission)) return false
  if (!item.children) return true
  return item.children.some(leafVisible)
}

/**
 * 多角色账号取并集（按标题去重，保持首个命中角色的顺序），再逐条过滤可见性。
 *
 * Phase 179：**合并之后**再改写「人员与组织」的标题 —— 纯教研管理员的页面只剩人员，
 * 菜单要跟着叫「人员」。放在 merge 之后是为了不动去重键（`merged` 以 `item.title` 为键），
 * 否则多角色账号可能同时出现「人员」与「人员与组织」两项。
 */
const menus = computed<MenuItem[]>(() => {
  const merged = new Map<string, MenuItem>()
  for (const role of MENU_ROLE_ORDER) {
    if (!authStore.roles.includes(role)) continue
    for (const item of MENU_MATRIX[role] ?? []) {
      if (merged.has(item.title)) continue
      merged.set(item.title, item)
    }
  }
  return Array.from(merged.values())
    .filter(itemVisible)
    .map((item) =>
      item.index === ORG_MENU_INDEX
        ? { ...item, title: resolveOrgMenuTitle(authStore.roles) }
        : item,
    )
})

/**
 * 教师端「有通知、无通知中心」（Phase 29 收口 + Phase 32 补通知 + Phase 38 开铃铛）：
 * 教师**有**顶栏铃铛（能收能读自己的通知）、有工作台「我的通知」卡片，
 * 但**没有**通知菜单、没有通知中心页面（直接访问 /notifications 回落工作台）；
 * 铃铛内「查看全部」对教师隐藏（见 NotificationBell），避免跳向受保护的独立页。
 */

/**
 * Phase 70：顶栏「表明是什么权限的用户」—— 按管理级别顺序展示当前账号的角色标签
 * （超管 / 学院 / 教研 / 教师）。多角色账号（如同一人既管学院又带课）逐个显示。
 */
/**
 * Phase 94：顶栏展示的所属组织（纯文本，非按钮）。
 * - 超管 → 空（不展示）
 * - 学院管理员 → 学院名
 * - 教研管理员 / 教师 → 「学院 · 教研室」
 */
const orgLabel = computed(() => {
  // profile 可能尚未初始化（测试 / 未登录）→ 全程可选链，不抛错
  const profile = authStore.profile as
    | { isSuper?: boolean; collegeName?: string | null; departmentName?: string | null }
    | undefined
  if (!profile || profile.isSuper === true) return ''
  const college = profile.collegeName ?? ''
  const dept = profile.departmentName ?? ''
  if (college && dept) return `${college} · ${dept}`
  return college || dept || ''
})

const displayRoles = computed(() =>
  MENU_ROLE_ORDER.filter((role) => authStore.roles.includes(role)),
)

/**
 * Phase 207：顶栏“帮助”下载当前角色对应的 Word 使用说明。
 * 多角色账号按菜单角色的管理级别取一份：超管 > 学院 > 教研 > 教师。
 */
interface HelpManual {
  href: string
  download: string
}

const HELP_MANUALS: Record<string, HelpManual> = {
  TEACHER: {
    href: '/help/tams-teacher-guide.docx',
    download: 'TAMS-教师使用说明.docx',
  },
  DEPARTMENT_ADMIN: {
    href: '/help/tams-department-admin-guide.docx',
    download: 'TAMS-教研室管理员使用说明.docx',
  },
  COLLEGE_ADMIN: {
    href: '/help/tams-college-admin-guide.docx',
    download: 'TAMS-学院管理员使用说明.docx',
  },
  SUPER_ADMIN: {
    href: '/help/tams-super-admin-guide.docx',
    download: 'TAMS-超级管理员使用说明.docx',
  },
}

const helpManual = computed<HelpManual>(() => {
  for (const role of MENU_ROLE_ORDER) {
    if (!authStore.roles.includes(role)) continue
    const manual = HELP_MANUALS[role]
    if (manual) return manual
  }
  return HELP_MANUALS.TEACHER
})

/**
 * Phase 159：`<keep-alive :include>` 的白名单 —— **必须是组件 name**。
 *
 * `<script setup>` 组件的 name 默认取自文件名（`DashboardView.vue` → `DashboardView`），
 * 所以这三个视图文件**不能改名**，否则缓存会静默失效（不报错、只是又变慢）。
 * 该契约由 `phase159NavFeels.spec.ts` 断言。
 */
const KEEP_ALIVE_VIEWS: string[] = ['DashboardView', 'ArchivesView', 'TaskCenterView']

/**
 * 菜单高亮项（Phase 160 热修）。
 *
 * ```text
 * 问题：`el-menu` 原来是纯 `router` 模式、**没传 `:default-active`** ——
 *      `default-active` 缺省为空串，高亮完全依赖 Element Plus 的内部推断，
 *      结果「有时亮有时不亮」（刷新后在 /task-center 侧栏却不选中）。
 * 做法：把「当前路径 → 菜单 index」显式算出来，与 `menus` 里的 index **字面量比对**。
 * ```
 *
 * ⚠️ 必须与 `menuMatrix` 里的 index **字符级一致**才亮：`/org-permission?tab=members`
 * 这类带 query 的项，只按 `route.path` 是匹配不上的 —— 所以这里把当前路由拼成
 * 「path + 关键 query」再与菜单项逐个比对，而不是只比 path。
 */
const activeMenu = computed<string>(() => {
  const current = route.path
  // 把所有可见菜单项（含子项）摊平，按 index 的 path 部分归组
  const leaves: { index: string; path: string }[] = []
  for (const item of menus.value) {
    if (!item.children || item.children.length === 0) {
      leaves.push({ index: item.index, path: item.index.split('?')[0] })
      continue
    }
    for (const child of item.children) {
      leaves.push({ index: child.index, path: child.index.split('?')[0] })
    }
  }
  // 1) 完全相同的 index 优先（精确命中，含 query）
  const exact = leaves.find((leaf) => leaf.index === route.fullPath)
  if (exact) return exact.index
  // 2) 同一个 path 的菜单项：带 query 的项用当前 route.query 重新拼一个 index 比对
  const samePath = leaves.filter((leaf) => leaf.path === current)
  if (samePath.length === 0) return current
  for (const leaf of samePath) {
    const queryIndex = leaf.index.indexOf('?')
    if (queryIndex < 0) continue
    const query = new URLSearchParams(leaf.index.slice(queryIndex + 1))
    const matched = [...query.entries()].every(
      ([key, value]) => String(route.query[key] ?? '') === value,
    )
    if (matched) return leaf.index
  }
  // 3) 该 path 只有不带 query 的菜单项 → 直接用它
  return samePath[0].index
})

/** 右上角个人中心快捷入口（所有登录用户可用）。 */
function gotoProfile(): void {
  void router.push('/profile')
}

async function onLogout(): Promise<void> {
  try {
    await authStore.logout()
    ElMessage.success('已退出登录')
    await router.push('/login')
  } catch {
    notifyError('退出失败，请重试')
  } finally {
    // 无论成功与否都断掉长连接：带着旧 token 的 SSE 没有任何意义
    stopRealtime()
  }
}

/**
 * Phase 60（P0-1）：实时连接提升为「全站一条」。
 *
 * 登录后的页面壳统一建连、离开壳（含 token 失效被踢回登录页）即断连，
 * 各页面只负责订阅自己关心的 topic（`onRealtime`），不再自己 start/stop ——
 * 否则第 2 个接入页一挂载就会重复建连、一卸载就把别人的连接断掉。
 *
 * 连不上时 `realtime.ts` 内部静默降级：各页面原有的「进入即加载 + 手动刷新」不受影响。
 */
onMounted(() => {
  startRealtime()
  /**
   * Phase 161：实时查询的**全局绑定**只在这里挂一次。
   *
   * 各页面用 `useRealtimeQuery(...)` 登记「这份数据依赖哪些主题」，订阅由
   * `utils/realtimeQueries` 统一做（一个主题全局只有一条订阅）。这里补一遍
   * 「就绪 / 重连兜底 + 已注册 query 的主题订阅」，重复调用是幂等的。
   *
   * 放在 `startRealtime()` 之后：先有连接，再谈订阅（顺序反过来也能工作，
   * 但先建连能少一次「注册了却听不到」的窗口）。
   */
  bindRealtimeQueries()
  /**
   * Phase 159：空闲时预取「按当前角色最可能去的 2–3 个页面」。
   *
   * 从可见菜单里取前几个（工作台总是第一个），**绝不预取全部** ——
   * 超管有 6 个菜单，全预取等于把整个应用提前下载一遍。
   */
  prefetchLikelyPages(menus.value.slice(0, 2).map((item) => item.index))
})

/**
 * Phase 159：菜单 hover / focus / touch 时预取目标页的 chunk。
 *
 * `prefetchRoute` 内部有 Set 去重 + 进行中 Promise 复用，所以这里可以随便高频触发
 * （鼠标划过 3 个菜单只会发 3 个请求，不会重复）。
 * 子菜单的父项（`el-sub-menu`）没有可跳转的 index，直接跳过。
 */
function onMenuIntent(index: string | undefined): void {
  if (!index) return
  // `/roles`、`/review-grants` 这类 redirect 项查不到 loader，函数内部静默忽略
  prefetchRoute(index)
}

/**
 * Phase 160 热修：错误兜底的「重试」。
 *
 * - **不用 `window.location.reload()`**：强制刷新会丢掉当前路由上下文，也不是修根因的办法；
 * - 递增 `viewKey` 会让 `<component :key>` 变化 → Vue 丢弃旧实例、重新走一次动态 import
 *   （发版后旧 chunk 404 的场景，重新 import 能拿到新的 chunk 名）；
 * - 同时清错误态，让内容区有机会重新渲染。
 */
const viewKey = ref(0)

function retryRoute(): void {
  clearRouteError()
  viewKey.value += 1
}

/** `viewKey` 参与 `<component :key>`：`route.name` 保证换页重建，`viewKey` 保证重试能重建。 */
const viewKeyComputed = computed(() => `${String(route.name)}#${viewKey.value}`)

onBeforeUnmount(() => {
  stopRealtime()
  /**
   * Phase 161：预览单例的**唯一**清理点。
   *
   * 状态搬到模块级之后，`usePdfPreview` 内部不再有 `onBeforeUnmount`（那会绑在
   * 「第一个调用它的页面」上，页面一卸载就关掉全站预览）。作废在飞请求 + 回收 blob
   * 这件事改由持有弹窗的布局壳负责，且**只调这一次**。
   */
  pdfPreview.dispose()
})
</script>

<template>
  <el-container class="layout">
    <!-- Phase 159：顶部 2px 进度条（fixed，不占位、不遮内容） -->
    <RouteProgress />

    <el-aside :width="appStore.sidebarCollapsed ? '64px' : '220px'" class="layout-aside">
      <!-- 2026-12-04（用户口径）：左上角标题改成中文全称，下面小字标注项目资助编号 -->
      <div class="layout-logo" :class="{ 'is-collapsed': appStore.sidebarCollapsed }">
        <span class="logo-title">{{ appStore.sidebarCollapsed ? '档案' : '教学档案管理系统' }}</span>
        <span v-if="!appStore.sidebarCollapsed" class="logo-sub">项目受到SJGZB2026100支持</span>
      </div>
      <el-menu
        :default-active="activeMenu"
        :collapse="appStore.sidebarCollapsed"
        router
        class="layout-menu"
      >
        <template v-for="group in menus" :key="group.title">
          <el-menu-item
            v-if="!group.children || group.children.length === 0"
            :index="group.index"
            @mouseenter="onMenuIntent(group.index)"
            @focus="onMenuIntent(group.index)"
            @touchstart.passive="onMenuIntent(group.index)"
          >
            <span>{{ group.title }}</span>
          </el-menu-item>
          <el-sub-menu v-else :index="group.index">
            <template #title>
              <span>{{ group.title }}</span>
            </template>
            <el-menu-item
              v-for="child in group.children"
              :key="child.index"
              :index="child.index"
              @mouseenter="onMenuIntent(child.index)"
              @focus="onMenuIntent(child.index)"
              @touchstart.passive="onMenuIntent(child.index)"
            >
              {{ child.title }}
            </el-menu-item>
          </el-sub-menu>
        </template>
      </el-menu>
    </el-aside>

    <el-container>
      <el-header class="layout-header">
        <el-button
          text
          :icon="appStore.sidebarCollapsed ? Expand : Fold"
          @click="appStore.toggleSidebar()"
        />
        <el-breadcrumb separator="/">
          <el-breadcrumb-item :to="{ path: '/dashboard' }">首页</el-breadcrumb-item>
        </el-breadcrumb>
        <div class="layout-user">
          <!-- Phase 38：教师端也有铃铛（能收通知），但仍然**没有**通知菜单 / 通知中心页面 -->
          <NotificationBell />
          <span class="layout-user-name">{{ authStore.displayName }}</span>
          <!-- Phase 70：角色标签（表明当前账号是什么权限的用户），无角色时不渲染 -->
          <RoleTag v-for="role in displayRoles" :key="role" :role="role" />
        <!-- Phase 94：直接展示所属组织（纯文本，不是按钮；超管不显示） -->
        <span v-if="orgLabel" class="layout-user-org">{{ orgLabel }}</span>
          <a class="layout-help" :href="helpManual.href" :download="helpManual.download">帮助</a>
          <el-button text type="primary" @click="gotoProfile">个人中心</el-button>
          <el-button text type="primary" @click="onLogout">退出</el-button>
        </div>
      </el-header>

      <el-main class="layout-main">
        <!--
          Phase 159：页面过渡 + 局部 keep-alive。

          ```text
          缓存哪三个：Dashboard / Archives / TaskCenter —— 切走再回来不重新挂载、
                    不重新请求、滚动位置与筛选条件都在（「回来后闪一下」的根因）。
          不缓存：    FormFill（在线填报，草稿状态必须每次干净重建）、
                     Login（不在本壳内）、Notifications（未读语义，重新拉才对）。
          ```
          `:key` 用 `route.name`：同页只变 query（筛选/翻页）**不重建组件**，
          否则每点一次筛选整页闪一遍。过渡只有 120ms 淡入，不做位移/缩放。
        -->
        <router-view v-slot="{ Component }">
          <!--
            Phase 160 热修：`<transition>` 必须拿到**唯一的元素子节点**。

            ⚠️ 不能写成 `<template v-if="Component"><transition>...` ——
            `transition` 的 `mode="out-in"` 依赖「进入/离开各一个 vnode」，
            外层再套 `v-if` 时编译出来的是注释占位 + Fragment，过渡逻辑拿不到元素。

            **实测记录（2026-10-18，Edge 155 + CDP 打生产构建）**：
            这一层只是 transition 的硬性要求，**不是**本次白屏的根因 ——
            CDP 复现里 `/task-center` 内容区渲染出 12516 字符（正常），
            真正空成两个空注释节点的是 `/dashboard`：
            `DashboardView` 的 metrics computed 里 `ov?.departments.filter(...)`
            漏了第二个 `?.`，后端少下发 `departments` 时抛 TypeError，
            整个 computed 崩掉 → Vue 把该页渲染成两个空注释节点 → 侧栏还在、内容区全白。
            （错误信息正是 `TypeError: Cannot read properties of undefined (reading 'filter')`。）
            所以：结构按下面的写法收口，**根因修在 DashboardView 的可选链上**。
          -->
          <transition name="page-fade" mode="out-in">
            <keep-alive v-if="Component" :include="KEEP_ALIVE_VIEWS">
              <component :is="Component" :key="viewKeyComputed" />
            </keep-alive>
            <el-skeleton v-else :rows="6" animated class="route-skeleton" />
          </transition>
        </router-view>

        <!-- Phase 160 热修：加载失败不再白屏（chunk 404 / 弱网 / 发版） -->
        <div v-if="routeError" class="route-error">
          <p class="route-error-text">{{ routeError }}</p>
          <el-button type="primary" link @click="retryRoute">点击重试</el-button>
        </div>
      </el-main>
    </el-container>

    <!-- Phase 156：全站唯一的 PDF 预览弹窗（挂在壳上，页面切换不重建）。
         绑定的是上面 `toRefs` 平铺出来的**顶层 ref**，模板才会自动解包成值；
         不要改回 `v-bind="pdfPreview"` 或 `:visible="pdfPreview.visible"` ——
         嵌在普通对象里的 ref 模板不解包，弹窗会拿到 RefImpl、永远停在「正在生成预览…」。 -->
    <PdfPreviewDialog
      :visible="pdfPreviewVisible"
      :title="pdfPreviewTitle"
      :src="pdfPreviewSrc"
      :loading="pdfPreviewLoading"
      :error-text="pdfPreviewErrorText"
      :downloading="pdfPreviewDownloading"
      :download-label="pdfPreviewDownloadLabel"
      @update:visible="pdfPreview.close"
      @closed="pdfPreview.onDialogClosed"
      @download="pdfPreview.runDownload"
    />
  </el-container>
</template>

<style scoped>
.layout {
  height: 100%;
}

.layout-aside {
  background: #fff;
  border-right: 1px solid #ebeef5;
  transition: width 0.2s;
}

.layout-logo {
  height: 56px;
  display: flex;
  flex-direction: column;
  justify-content: center;
  align-items: center;
  gap: 1px;
  border-bottom: 1px solid #ebeef5;
  padding: 0 8px;
  box-sizing: border-box;
}

.logo-title {
  font-size: 15px;
  font-weight: 600;
  letter-spacing: 1px;
  line-height: 20px;
  white-space: nowrap;
}

/* 项目资助编号：字号更小、颜色更淡，跟在标题下面一行 */
.logo-sub {
  font-size: 10px;
  font-weight: 400;
  line-height: 12px;
  color: #909399;
  white-space: nowrap;
  transform: scale(0.95);
  transform-origin: center;
}

.layout-logo.is-collapsed .logo-title {
  font-size: 14px;
  letter-spacing: 0;
}

.layout-header {
  display: flex;
  align-items: center;
  gap: 12px;
  background: #fff;
  border-bottom: 1px solid #ebeef5;
}

.layout-user {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 8px;
}

.layout-user-name {
  font-size: 14px;
  color: #303133;
}

.layout-help {
  color: var(--el-color-primary);
  font-size: 14px;
  text-decoration: none;
  line-height: 1;
  padding: 4px 2px;
}

.layout-help:hover {
  color: var(--el-color-primary-light-3);
}

/* Phase 94：所属组织（纯展示，非按钮） */
.layout-user-org {
  font-size: 13px;
  color: var(--el-text-color-secondary);
  max-width: 260px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.layout-main {
  padding: 16px;
}

/*
 * Phase 159：菜单「跟手感」—— hover 有 120ms 背景过渡、按下有即时变深、
 * 选中态是**左侧 3px 竖条 + 浅背景**（不再整块重蓝：整块蓝在长菜单里太抢眼，
 * 也让人误以为那一项是按钮）。
 */
.layout-menu {
  border-right: none;
}

.layout-menu :deep(.el-menu-item) {
  position: relative;
  transition:
    background-color 120ms ease,
    color 120ms ease;
}

.layout-menu :deep(.el-menu-item:hover) {
  background-color: #f5f7fa;
}

/* 按下瞬间轻微变深，给指尖一个「点到了」的反馈 */
.layout-menu :deep(.el-menu-item:active) {
  background-color: #ebeef5;
}

.layout-menu :deep(.el-menu-item.is-active) {
  background-color: #ecf5ff;
  color: var(--el-color-primary, #409eff);
}

.layout-menu :deep(.el-menu-item.is-active)::before {
  content: '';
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 3px;
  background: var(--el-color-primary, #409eff);
}

/* Phase 159：页面过渡只有淡入，100–120ms（不做位移/缩放，避免任何 CLS） */
.page-fade-enter-active,
.page-fade-leave-active {
  transition: opacity 120ms ease;
}

.page-fade-enter-from,
.page-fade-leave-to {
  opacity: 0;
}

/* Phase 160：内容区骨架（Component 还没解析出来时，别让用户看空白） */
.route-skeleton {
  padding: 8px 4px;
}

/* Phase 160：加载失败提示 —— 一行字 + 重试，不弹窗、不遮内容 */
.route-error {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 8px 12px;
  margin-bottom: 12px;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  background: #fdf6ec;
}

.route-error-text {
  margin: 0;
  font-size: 13px;
  color: var(--el-text-color-regular);
}
</style>