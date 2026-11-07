<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useAuthStore } from '@/stores/auth'
import { listColleges, listRooms, type OrgNode } from '@/api/organization'
import { getPasswordPolicy } from '@/api/admin'
import { notifyError } from '@/utils/notify'

const authStore = useAuthStore()

// B6：个人中心显示组织名称、角色与数据范围，而不是裸 ID
const colleges = ref<OrgNode[]>([])
const rooms = ref<OrgNode[]>([])
const passwordMinLength = ref(10)

onMounted(async () => {
  try {
    const [collegeList, roomList, policy] = await Promise.all([
      listColleges(),
      listRooms(authStore.profile.collegeId ?? undefined),
      getPasswordPolicy(),
    ])
    colleges.value = collegeList
    rooms.value = roomList
    passwordMinLength.value = policy.password_min_length
  } catch {
    /* 组织加载失败时退化为「—」，不影响改密 */
  }
})

const collegeName = computed(
  () =>
    colleges.value.find((item) => item.id === authStore.profile.collegeId)?.name ??
    (authStore.profile.collegeId ? `学院 #${authStore.profile.collegeId}` : '—'),
)

const departmentName = computed(
  () =>
    rooms.value.find((item) => item.id === authStore.profile.departmentId)?.name ??
    (authStore.profile.departmentId ? `教研室 #${authStore.profile.departmentId}` : '—'),
)

const ROLE_LABELS: Record<string, string> = {
  SUPER_ADMIN: '超级管理员',
  COLLEGE_ADMIN: '学院管理员',
  DEPARTMENT_ADMIN: '教研室管理员',
  TEACHER: '教师',
}

const roleNames = computed(() => {
  if (authStore.roles.length === 0) return '未分配角色（请联系管理员）'
  return authStore.roles.map((role) => ROLE_LABELS[role] ?? role).join('、')
})

const SCOPE_LABELS: Record<string, string> = {
  ALL: '全校',
  COLLEGE: '本学院及下级教研室',
  DEPARTMENT: '本教研室',
  SELF: '仅本人数据',
}

const scopeText = computed(() => SCOPE_LABELS[authStore.dataScope] ?? authStore.dataScope)
const form = reactive({ old_password: '', new_password: '', confirm: '' })
const submitting = ref(false)

const valid = computed(
  () =>
    form.old_password.length > 0 &&
    form.new_password.length >= passwordMinLength.value &&
    form.new_password === form.confirm,
)

async function submit(): Promise<void> {
  submitting.value = true
  try {
    await authStore.changePassword(form.old_password, form.new_password)
    ElMessage.success('密码已修改，请重新登录')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '修改失败')
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="tams-page">
    <el-card shadow="never" class="tams-card" style="max-width: 560px">
      <template #header>个人中心</template>
      <el-descriptions :column="1" border size="small" style="margin-bottom: 16px">
        <el-descriptions-item label="用户名">{{ authStore.profile.username }}</el-descriptions-item>
        <el-descriptions-item label="姓名">{{ authStore.profile.realName }}</el-descriptions-item>
        <el-descriptions-item label="学院">{{ collegeName }}</el-descriptions-item>
        <el-descriptions-item label="教研室">{{ departmentName }}</el-descriptions-item>
        <el-descriptions-item label="角色">{{ roleNames }}</el-descriptions-item>
        <el-descriptions-item label="数据范围">{{ scopeText }}</el-descriptions-item>
      </el-descriptions>

      <el-form label-width="110px">
        <el-form-item label="原密码">
          <el-input v-model="form.old_password" type="password" show-password />
        </el-form-item>
        <el-form-item label="新密码">
          <el-input v-model="form.new_password" type="password" show-password />
        </el-form-item>
        <el-form-item label="确认新密码">
          <el-input v-model="form.confirm" type="password" show-password />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :disabled="!valid" :loading="submitting" @click="submit">
            修改密码
          </el-button>
        </el-form-item>
      </el-form>
      <el-alert
        :closable="false"
        type="info"
        :title="`密码长度不少于 ${passwordMinLength} 位；修改成功后所有会话失效，需要重新登录。`"
      />
    </el-card>
  </div>
</template>
