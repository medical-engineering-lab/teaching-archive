<script setup lang="ts">
import { ArrowLeft, ArrowRight, DocumentChecked, Lock, OfficeBuilding, Reading, School, Setting, User } from '@element-plus/icons-vue'
import { computed, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import type { AxiosError } from 'axios'
import { ElMessage } from 'element-plus'
import { useAuthStore } from '@/stores/auth'
import { landingAfterLogin } from '@/router/defaultLanding'
import { messageForCode } from '@/utils/error-message'
import type { ApiEnvelope } from '@/api/types'
import { notifyError } from '@/utils/notify'

/**
 * 登录页（Phase 348 重新设计，2026-12-09 用户口径「登录页面重新设计一个现在的太普通了」）。
 *
 * ```text
 * 两种状态同一个页面，靠路由 meta.portalRole 区分：
 *   /login              → 选择入口（五个角色卡片）
 *   /login/<role>       → 该角色表单（账号 + 密码）
 * 为什么不用下拉选角色：卡片能带「这个角色能做什么」的一句话说明，
 *   也能顺手用颜色/图标区分五类账号；下拉只有一个名字，选错了没人知道自己选错。
 *
 * ⚠️ `onSubmit` 会校验「账号角色必须包含当前入口的 portalRole」——
 *   新增角色时**必须同时**在 PORTALS 与 router 里加 `/login/<x>`，否则该角色无路可进。
 * ```
 */

const authStore = useAuthStore()
const router = useRouter()
const route = useRoute()

const form = reactive({ username: '', password: '' })
const submitting = ref(false)

interface PortalInfo {
  title: string
  /** 卡片副标题：这个角色能看到/能做什么 */
  subtitle: string
  color: string
  /** 卡片图标底色（比 color 更淡，避免整块高饱和） */
  tint: string
  icon: unknown
  path: string
}

/**
 * 入口顺序＝**实际使用频率降序**（2026-12-09 用户口径）：
 * 「学院管理员放最前面，超级管理员放最后面」——学院管理员是日常使用者，
 * 超管只在系统维护时进；教师与教研室按「谁填报 → 谁审核」的链序排在中间。
 * ⚠️ 这个对象用 `Object.values()` 直接渲染，**改动顺序就等于改页面顺序**，不需要另配数组。
 */
const PORTALS: Record<string, PortalInfo> = {
  COLLEGE_ADMIN: {
    title: '学院管理员登录',
    subtitle: '本学院教学档案管理',
    color: '#2f6fed',
    tint: 'rgba(47, 111, 237, 0.1)',
    icon: School,
    path: '/login/college',
  },
  ARCHIVE_INSPECTOR: {
    title: '档案检查登录',
    subtitle: '院系 / 教研室档案打分与统计',
    color: '#7b5cd6',
    tint: 'rgba(123, 92, 214, 0.1)',
    icon: DocumentChecked,
    path: '/login/inspector',
  },
  DEPARTMENT_ADMIN: {
    title: '教研室管理员登录',
    subtitle: '本教研室任务与档案审核',
    color: '#2e9d62',
    tint: 'rgba(46, 157, 98, 0.1)',
    icon: OfficeBuilding,
    path: '/login/department',
  },
  TEACHER: {
    title: '教师登录',
    // 卡片只有半栏宽（约 180px），三个词会被挤成两行 —— 压成两个
    subtitle: '我的档案 · 在线填报',
    color: '#d78b22',
    tint: 'rgba(215, 139, 34, 0.12)',
    icon: Reading,
    path: '/login/teacher',
  },
  SUPER_ADMIN: {
    title: '超级管理员登录',
    subtitle: '全校权限 · 系统安全兜底',
    color: '#c62828',
    tint: 'rgba(198, 40, 40, 0.1)',
    icon: Setting,
    path: '/login/super',
  },
}

const portalList = Object.values(PORTALS)

const portalRole = computed(() => {
  const role = route.meta.portalRole
  return typeof role === 'string' ? role : ''
})
const portalInfo = computed(() => (portalRole.value ? PORTALS[portalRole.value] : null))

async function onSubmit(): Promise<void> {
  if (!portalRole.value) {
    ElMessage.warning('请先选择登录角色入口')
    return
  }
  if (!form.username || !form.password) {
    ElMessage.warning('请输入用户名和密码')
    return
  }
  submitting.value = true
  try {
    await authStore.login({ username: form.username, password: form.password })
    if (!authStore.roles.includes(portalRole.value)) {
      await authStore.logout()
      notifyError('该账号不属于当前登录入口，请选择正确入口', { force: true })
      return
    }
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : '/'
    await router.replace(landingAfterLogin(authStore.roles, redirect))
  } catch (err) {
    const envelope = (err as AxiosError<ApiEnvelope<unknown>>).response?.data
    // 登录失败必须每次都提示（连点两次不能静默）—— 见 utils/notify.ts 的 force
    notifyError(messageForCode(envelope?.code ?? 0, envelope?.message), { force: true })
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="login">
    <!-- ① 选择入口 -->
    <template v-if="!portalRole || !portalInfo">
      <header class="login-head">
        <h2 class="login-title">选择登录入口</h2>
        <p class="login-subtitle">请选择对应角色入口登录</p>
      </header>

      <div class="portal-grid">
        <button
          v-for="portal in portalList"
          :key="portal.path"
          type="button"
          class="portal-card"
          :style="{ '--accent': portal.color, '--tint': portal.tint }"
          @click="router.push(portal.path)"
        >
          <span class="portal-icon">
            <el-icon :size="18"><component :is="portal.icon" /></el-icon>
          </span>
          <span class="portal-text">
            <strong>{{ portal.title }}</strong>
            <small>{{ portal.subtitle }}</small>
          </span>
          <el-icon class="portal-arrow" :size="14"><ArrowRight /></el-icon>
        </button>
      </div>

      <p class="login-foot">遇到账号问题请联系学院管理员或系统管理员</p>
    </template>

    <!-- ② 该角色的账号表单 -->
    <template v-else>
      <button type="button" class="back-link" @click="router.push('/login')">
        <el-icon :size="12"><ArrowLeft /></el-icon>
        <span>返回选择角色</span>
      </button>

      <header class="login-head login-head-form">
        <span class="form-icon" :style="{ background: portalInfo.tint, color: portalInfo.color }">
          <el-icon :size="20"><component :is="portalInfo.icon" /></el-icon>
        </span>
        <div>
          <h2 class="login-title login-title-sm" :style="{ color: portalInfo.color }">
            {{ portalInfo.title }}
          </h2>
          <p class="login-subtitle login-subtitle-left">{{ portalInfo.subtitle }}</p>
        </div>
      </header>

      <el-form :model="form" class="login-form" @submit.prevent="onSubmit">
        <el-form-item>
          <el-input
            v-model="form.username"
            size="large"
            :prefix-icon="User"
            placeholder="用户名"
            autocomplete="username"
          />
        </el-form-item>
        <el-form-item>
          <el-input
            v-model="form.password"
            size="large"
            type="password"
            show-password
            :prefix-icon="Lock"
            placeholder="密码"
            autocomplete="current-password"
            @keyup.enter="onSubmit"
          />
        </el-form-item>
        <el-button
          type="primary"
          size="large"
          class="login-button"
          :loading="submitting"
          :style="{ backgroundColor: portalInfo.color, borderColor: portalInfo.color }"
          @click="onSubmit"
        >
          登录
        </el-button>
      </el-form>
    </template>
  </div>
</template>

<style scoped>
.login {
  width: 100%;
}

/* ---- 标题区 ---- */
.login-head {
  margin-bottom: 22px;
}

.login-title {
  margin: 0;
  font-size: 22px;
  font-weight: 700;
  letter-spacing: 0.5px;
  color: #1f2d3d;
}

.login-subtitle {
  margin: 8px 0 0;
  font-size: 13px;
  color: #8a94a6;
}

.login-head-form {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 24px;
}

.form-icon {
  width: 42px;
  height: 42px;
  flex: none;
  border-radius: 12px;
  display: grid;
  place-items: center;
}

.login-title-sm {
  font-size: 18px;
}

.login-subtitle-left {
  margin: 4px 0 0;
  text-align: left;
}

/* ---- 角色卡片 ---- */
.portal-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

/* 5 张卡在 2 列里会空出右下角 —— 让最后一张（教师）占满整行，
   比留一个空格子整齐；卡片内部仍是「图标 + 文字 + 箭头」那套结构。 */
.portal-card:last-child {
  grid-column: 1 / -1;
}

.portal-card {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 15px 16px;
  text-align: left;
  background: #fff;
  border: 1px solid #e6eaf2;
  border-radius: 12px;
  cursor: pointer;
  transition:
    transform 0.16s ease,
    box-shadow 0.16s ease,
    border-color 0.16s ease;
}

.portal-card:hover {
  transform: translateY(-2px);
  border-color: var(--accent);
  box-shadow: 0 10px 24px rgba(31, 45, 61, 0.1);
}

.portal-card:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}

.portal-icon {
  width: 36px;
  height: 36px;
  flex: none;
  border-radius: 10px;
  display: grid;
  place-items: center;
  background: var(--tint);
  color: var(--accent);
}

.portal-text {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.portal-text strong {
  font-size: 14px;
  font-weight: 600;
  color: var(--accent);
  white-space: nowrap;
}

.portal-text small {
  font-size: 11.5px;
  line-height: 1.45;
  color: #8a94a6;
}

.portal-arrow {
  margin-left: auto;
  color: #c3cad8;
  transition: transform 0.16s ease, color 0.16s ease;
}

.portal-card:hover .portal-arrow {
  color: var(--accent);
  transform: translateX(2px);
}

.login-foot {
  margin: 22px 0 0;
  font-size: 11.5px;
  text-align: center;
  color: #a6afbf;
}

/* ---- 表单 ---- */
.back-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-bottom: 16px;
  padding: 0;
  border: none;
  background: none;
  font-size: 12px;
  color: #8a94a6;
  cursor: pointer;
  transition: color 0.16s ease;
}

.back-link:hover {
  color: #2f6fed;
}

.login-form :deep(.el-form-item) {
  margin-bottom: 16px;
}

.login-button {
  width: 100%;
  margin-top: 4px;
  letter-spacing: 2px;
}

@media (max-width: 900px) {
  .portal-grid {
    grid-template-columns: 1fr;
  }
}
</style>
