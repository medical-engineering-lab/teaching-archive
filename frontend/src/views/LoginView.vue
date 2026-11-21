<script setup lang="ts">
import { Lock, User } from '@element-plus/icons-vue'
import { computed, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import type { AxiosError } from 'axios'
import { ElMessage } from 'element-plus'
import { useAuthStore } from '@/stores/auth'
import { landingAfterLogin } from '@/router/defaultLanding'
import { messageForCode } from '@/utils/error-message'
import type { ApiEnvelope } from '@/api/types'
import { notifyError } from '@/utils/notify'

const authStore = useAuthStore()
const router = useRouter()
const route = useRoute()

const form = reactive({ username: '', password: '' })
const submitting = ref(false)

interface PortalInfo {
  title: string
  subtitle: string
  color: string
  path: string
}

const PORTALS: Record<string, PortalInfo> = {
  SUPER_ADMIN: {
    title: '超级管理员登录',
    subtitle: '全校权限 · 系统安全兜底',
    color: '#c62828',
    path: '/login/super',
  },
  COLLEGE_ADMIN: {
    title: '学院管理员登录',
    subtitle: '本学院教学档案管理',
    color: '#2f6fed',
    path: '/login/college',
  },
  DEPARTMENT_ADMIN: {
    title: '教研室管理员登录',
    subtitle: '本教研室任务与档案审核',
    color: '#2e9d62',
    path: '/login/department',
  },
  TEACHER: {
    title: '教师登录',
    subtitle: '我的任务 · 我的档案 · 在线填报',
    color: '#d78b22',
    path: '/login/teacher',
  },
}

const portalRole = computed(() => {
  const role = route.meta.portalRole
  return typeof role === 'string' ? role : ''
})
const portalInfo = computed(() => (portalRole.value ? PORTALS[portalRole.value] : null))

/**
 * 测试快捷登录（联调用）。
 *
 * 2026-10-01：按需求提供测试账号一键登录；2026-10-22 扩为管理账号 + 本系教师。
 * 2026-11-18：换成《信息-2026年基础工作量统计表》**真实花名册**（2 系统账号 +
 * 3 位教研室主任 + 每室 2 位教师代表；完整 17 人名单见 backend/scripts/demo_accounts.py，
 * 登录名 = 工号）。正式上线请把 `QUICK_LOGIN_ENABLED` 改为 false
 * （或直接删掉本段与模板里的快捷登录卡片）。
 */
const QUICK_LOGIN_ENABLED = true

interface QuickAccount {
  /** 真实姓名。**不要**把角色名（「教研管理员」）或组织写进来 —— 按钮靠它认人。 */
  label: string
  /** 所属组织，按钮里作为副标题显示（原来把它拼进了 `label`，改组织时必然漂）。 */
  org: string
  username: string
  role: string
  color: string
}

/**
 * 2026-11-18：**按真实花名册重建**（源表：信息-2026年基础工作量统计表）。
 *
 * 旧测试账号（张三 / 王海峰 / 孙丽…）已随数据重建下线；登录名 = 工号。
 * 快捷位有限：3 位教研室主任全列，教师每室取 2 位代表（其余见 demo_accounts.py）。
 */
const QUICK_ACCOUNTS: QuickAccount[] = [
  // 管理层（按 数据范围 从大到小）
  { label: '张明', org: '校级超管', username: 'GM', role: 'SUPER_ADMIN', color: '#c62828' },
  {
    label: '李建国',
    org: '院系管理员',
    username: '院系管理员',
    role: 'COLLEGE_ADMIN',
    color: '#2f6fed',
  },
  // 教研室主任（真实花名册「说明」列 = 教研室主任）
  {
    label: '刘跃娟',
    org: '计算机应用教研室',
    username: '030546',
    role: 'DEPARTMENT_ADMIN',
    color: '#2e9d62',
  },
  {
    label: '白雪峰',
    org: '信息系统教研室',
    username: '030740',
    role: 'DEPARTMENT_ADMIN',
    color: '#2e9d62',
  },
  {
    label: '崔文娟',
    org: '学生部门',
    username: '004008',
    role: 'DEPARTMENT_ADMIN',
    color: '#2e9d62',
  },
  // 教师代表：每室 2 位（完整 17 人名单见 backend/scripts/demo_accounts.py）
  { label: '赵峻', org: '计算机应用教研室', username: '079052', role: 'TEACHER', color: '#d78b22' },
  { label: '李学沧', org: '计算机应用教研室', username: '070748', role: 'TEACHER', color: '#d78b22' },
  { label: '韩晓乐', org: '信息系统教研室', username: '070756', role: 'TEACHER', color: '#d78b22' },
  { label: '邢开原', org: '信息系统教研室', username: '079054', role: 'TEACHER', color: '#d78b22' },
  { label: '毕禛', org: '学生部门', username: '079061', role: 'TEACHER', color: '#d78b22' },
  { label: '张秀秀', org: '学生部门', username: '079053', role: 'TEACHER', color: '#d78b22' },
]
const QUICK_PASSWORD = '1234567890'
const quickLoading = ref('')
/** 默认折叠：避免把「测试快捷登录」误当成正式登录按钮（尤其第一个是超管 GM）。 */
const quickLoginOpen = ref(false)

async function onQuickLogin(account: QuickAccount): Promise<void> {
  quickLoading.value = account.username
  try {
    await authStore.login({ username: account.username, password: QUICK_PASSWORD })
    if (!authStore.roles.includes(account.role)) {
      await authStore.logout()
      notifyError(`账号 ${account.username} 的角色与「${account.label}」入口不匹配`, {
        force: true,
      })
      return
    }
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : '/'
    await router.replace(landingAfterLogin(authStore.roles, redirect))
  } catch (err) {
    const envelope = (err as AxiosError<ApiEnvelope<unknown>>).response?.data
    // 登录失败必须每次都提示（连点两次不能静默）—— 见 utils/notify.ts 的 force
    notifyError(messageForCode(envelope?.code ?? 0, envelope?.message), { force: true })
  } finally {
    quickLoading.value = ''
  }
}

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
  <div>
    <template v-if="portalRole && portalInfo">
      <h2 class="login-title" :style="{ color: portalInfo.color }">{{ portalInfo.title }}</h2>
      <p class="login-subtitle">{{ portalInfo.subtitle }}</p>
      <el-form :model="form" @submit.prevent="onSubmit">
        <el-form-item>
          <el-input
            v-model="form.username"
            :prefix-icon="User"
            placeholder="用户名"
            autocomplete="username"
          />
        </el-form-item>
        <el-form-item>
          <el-input
            v-model="form.password"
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
          class="login-button"
          :loading="submitting"
          :style="{ backgroundColor: portalInfo.color, borderColor: portalInfo.color }"
          @click="onSubmit"
        >
          登录
        </el-button>
      </el-form>
      <div class="back-link">
        <el-button link type="primary" @click="router.push('/login')">返回选择角色</el-button>
      </div>
    </template>

    <template v-else>
      <h2 class="login-title">选择登录入口</h2>
      <p class="login-subtitle">请选择对应角色入口登录</p>
      <div class="portal-grid">
        <button
          v-for="portal in PORTALS"
          :key="portal.path"
          class="portal-card"
          :style="{ borderColor: portal.color, color: portal.color }"
          @click="router.push(portal.path)"
        >
          <strong>{{ portal.title }}</strong>
          <span>{{ portal.subtitle }}</span>
        </button>
      </div>

      <div v-if="QUICK_LOGIN_ENABLED" class="quick-login">
        <div class="quick-login-title">
          <el-button link size="small" type="info" @click="quickLoginOpen = !quickLoginOpen">
            测试账号（联调专用）{{ quickLoginOpen ? '▲' : '▼' }}
          </el-button>
        </div>
        <div v-if="quickLoginOpen" class="quick-login-grid">
          <el-button
            v-for="account in QUICK_ACCOUNTS"
            :key="account.username"
            size="small"
            plain
            :loading="quickLoading === account.username"
            :style="{ borderColor: account.color, color: account.color }"
            :title="account.username"
            @click="onQuickLogin(account)"
          >
            {{ account.label }}（{{ account.org }}）
          </el-button>
        </div>
        <div v-if="quickLoginOpen" class="quick-login-hint">
          密码统一 1234567890；点按钮会直接以该账号进入系统（正式上线请在 LoginView 里关闭
          QUICK_LOGIN_ENABLED）。
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.login-title {
  margin: 0 0 24px;
  font-size: 20px;
  text-align: center;
}

.login-subtitle {
  margin: -14px 0 20px;
  text-align: center;
  color: #909399;
  font-size: 13px;
}

.quick-login {
  margin-top: 22px;
  padding-top: 14px;
  border-top: 1px dashed var(--el-border-color);
}

.quick-login-title {
  margin-bottom: 10px;
  font-size: 13px;
  color: #909399;
  text-align: center;
}

.quick-login-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: center;
}

.quick-login-hint {
  margin-top: 10px;
  font-size: 12px;
  color: #c0c4cc;
  text-align: center;
}

.login-button {
  width: 100%;
}

.back-link {
  margin-top: 12px;
  text-align: center;
}

.portal-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
  margin-top: 18px;
}

.portal-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  padding: 14px;
  background: #fff;
  border: 1px solid;
  border-radius: 8px;
  cursor: pointer;
  text-align: left;
}

.portal-card span {
  color: #909399;
  font-size: 12px;
}
</style>
