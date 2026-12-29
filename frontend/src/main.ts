import { createApp } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import 'element-plus/dist/index.css'
import { ElMessage } from 'element-plus'
import App from './App.vue'
import router from './router'
import { AUTH_EXPIRED_MESSAGE, onUnauthorized, setTokenRefresher } from './api/http'
import { endSession, ensureFreshAccessToken, installAuthSession } from './api/authSession'
import { useAuthStore } from './stores/auth'
import './styles/index.css'

const app = createApp(App)

const pinia = createPinia()
app.use(pinia)
app.use(ElementPlus, { locale: zhCn })

setActivePinia(pinia)

const authStore = useAuthStore()

/** 一次失效只提示一次：并发 401 会同时触发多个回调。 */
let expiredNoticeShown = false

/**
 * 会话真失效时的统一收尾：清本页状态 → 提示 → 回登录页。
 *
 * **不调用后端 `/auth/logout`**（Phase 184）：Refresh Cookie 可能只是这张标签页
 * 没刷新到而已，真撤销会连带把其他标签页踢下线。
 */
function forceRelogin(options: { notify: boolean; message?: string }): void {
  authStore.reset()
  if (options.notify && !expiredNoticeShown) {
    expiredNoticeShown = true
    ElMessage.warning(options.message ?? AUTH_EXPIRED_MESSAGE)
  }
  const current = router.currentRoute.value
  if (current.path !== '/login') {
    void router.push({ path: '/login', query: { redirect: current.fullPath } })
  }
}

// 401 且续期也救不回来 → 结束会话：广播给其他标签页 + 跳登录页
// （`http` 层已经清掉 sessionStorage 里的令牌，这里不再重复清）
onUnauthorized(() => {
  endSession('expired')
})

// Phase 184：把「续期能力」注入 http 层（http 不直接依赖会话协调器，避免成环）
setTokenRefresher(ensureFreshAccessToken)

// Phase 184：跨标签页同步 —— 别的标签页刷新成功就落令牌，退出就跟着退出
installAuthSession({
  onTokenRefreshed: (token, expiresIn) => {
    expiredNoticeShown = false
    authStore.applyAccessToken(token, expiresIn)
  },
  onSessionEnded: (reason) => {
    // 主动退出不提示；被另一终端挤下线要给专属文案，其余按登录失效处理
    forceRelogin({
      notify: reason !== 'logout',
      message: reason === 'replaced' ? '该账号已在其他终端登录，请重新登录' : undefined,
    })
  },
})

/**
 * 2026-10-01：**登录页不静默恢复会话**。
 *
 * 之前打开 `/login`（或直接刷新登录页）时仍会用 Refresh Cookie 把上一个账号
 * 悄悄登回来（现象：明明在“选择登录入口”，点角色却直接以 GM 进了系统）。
 * 现在登录相关路由一律先清会话，保证“选择角色 → 输密码 → 进系统”的预期路径。
 *
 * Phase 184 修：这里只清**本标签页**（`reset()`），**不再调用后端 `/auth/logout`** ——
 * 那个接口会撤销共享的 Refresh Cookie，等于「进一次登录页就把其他标签页全踢下线」。
 */
const onLoginRoute = window.location.pathname.startsWith('/login')

async function bootstrapAndMount(): Promise<void> {
  if (onLoginRoute) {
    authStore.reset()
    expiredNoticeShown = false
  } else {
    await authStore.bootstrap()
  }
  /**
   * Phase 200 §2B：**路由必须在会话恢复之后才装上**。
   *
   * `app.use(router)` 会**立刻**触发首次导航，守卫 `beforeEach` 随即读
   * `auth.isAuthenticated`。装在这里之前，新标签页（只带 Refresh Cookie、内存里
   * 没有 Access Token）会被守卫判成未登录，直接踢去 `/login?redirect=...` ——
   * 这就是「下载链接开新标签页就跳登录页」的根因。
   *
   * `router.isReady()` 等首次导航落定再挂载，避免挂载后又闪一次。
   */
  app.use(router)
  try {
    await router.isReady()
  } catch {
    /* 首次导航失败（chunk 拉不下来等）也照常挂载：MainLayout 会展示错误与重试 */
  }
  app.mount('#app')
}

void bootstrapAndMount()
