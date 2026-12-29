<script setup lang="ts">
/**
 * 角色权限两栏界面（Phase 23 阶段四 4.5，整改方案 6.4）。
 * 左：角色列表（内置/自定义 + 新增/编辑/删除）；右：权限矩阵（按域分组勾选 + 保存）。
 * 角色成员调整统一在人员管理中完成，这里不再提供成员维护入口。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  listRoles,
  listPermissions,
  listRolePermissions,
  createRole,
  updateRole,
  deleteRole,
  setRolePermissions,
  type RoleRow,
  type PermissionRow,
} from '@/api/admin'

import { useAuthStore } from '@/stores/auth'
import { notifyError } from '@/utils/notify'
import AppFormDialog from '@/components/AppFormDialog.vue'
import { usePagedRows } from '@/composables/usePagedRows'
import { filterRowsByKeyword, useClientTableSort } from '@/composables/useTableSort'
import TablePager from '@/components/TablePager.vue'

const authStore = useAuthStore()

const roles = ref<RoleRow[]>([])
/** Phase 348：角色表全量排序 + 搜索后再分页切片。 */
const { onSortChange: onRoleSortChange, sortedRows: sortedRoles } =
  useClientTableSort<RoleRow>(roles)
const roleKeyword = ref('')
const filteredRoles = computed(() =>
  filterRowsByKeyword(sortedRoles.value, roleKeyword.value, ['name', 'code', 'data_scope']),
)
const { page: rolesPage, pageRows: rolePageRows } = usePagedRows(() => filteredRoles.value)
const permissions = ref<PermissionRow[]>([])
const loading = ref(false)

const selectedRole = ref<RoleRow | null>(null)
const granted = ref<string[]>([]) // 已保存的权限码
const draft = ref<string[]>([]) // 矩阵勾选（可编辑）


const canCreate = computed(() => authStore.hasPermission('role:create'))
const canUpdate = computed(() => authStore.hasPermission('role:update'))
const canDelete = computed(() => authStore.hasPermission('role:delete'))
const canAssignPermission = computed(() => authStore.hasPermission('role:assign_permission'))

const DATA_SCOPE_LABELS: Record<string, string> = {
  ALL: '全部',
  COLLEGE: '本学院',
  DEPARTMENT: '本教研室',
  SELF: '仅本人',
}
const DATA_SCOPE_OPTIONS = ['ALL', 'COLLEGE', 'DEPARTMENT', 'SELF']

const modules = computed(() => [...new Set(permissions.value.map((item) => item.module))])

function permissionsOf(module: string): PermissionRow[] {
  return permissions.value.filter((item) => item.module === module)
}

function codeToId(code: string): number | undefined {
  return permissions.value.find((item) => item.code === code)?.id
}

/** 矩阵可编辑：需 role:assign_permission，且超管权限不可改（后端 403）。 */
const matrixEditable = computed(
  () =>
    canAssignPermission.value &&
    selectedRole.value !== null &&
    selectedRole.value.code !== 'SUPER_ADMIN',
)

const dirty = computed(
  () => [...granted.value].sort().join(',') !== [...draft.value].sort().join(','),
)

async function load(): Promise<void> {
  loading.value = true
  try {
    const [roleList, permissionList] = await Promise.all([listRoles(), listPermissions()])
    roles.value = roleList
    permissions.value = permissionList
    const stillThere = selectedRole.value
      ? roleList.find((item) => item.id === selectedRole.value?.id)
      : undefined
    await selectRole(stillThere ?? roleList[0] ?? null)
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '加载角色失败')
  } finally {
    loading.value = false
  }
}

function onRoleChange(row: RoleRow | null): void {
  if (row) void selectRole(row)
}

async function selectRole(role: RoleRow | null): Promise<void> {
  selectedRole.value = role
  if (!role) {
    granted.value = []
    draft.value = []
    return
  }
  const codes = await listRolePermissions(role.id)
  granted.value = codes
  draft.value = [...codes]
}

/**
 * 保存权限矩阵。
 * 风险防护：若该角色原本有权限、而本次提交的 id 集合为空，等于「清空角色权限」，
 * 必须二次确认；保存失败时回滚本地基线，避免界面与后端不一致被下一次误判为「有变更」。
 */
async function savePermissions(): Promise<void> {
  if (!selectedRole.value) return
  const role = selectedRole.value
  const ids = draft.value
    .map(codeToId)
    .filter((id): id is number => typeof id === 'number')

  if (granted.value.length > 0 && ids.length === 0) {
    const confirm = await ElMessageBox
      .confirm(
        `角色「${role.name}」当前已授予 ${granted.value.length} 项权限，本次提交为空将全部移除（保存后该角色无任何权限）。确认继续？`,
        '风险确认：将清空角色权限',
        {
          type: 'warning',
          confirmButtonText: '确认清空',
          confirmButtonClass: 'el-button--danger',
        },
      )
      .catch(() => false)
    if (!confirm) return
  }

  try {
    await setRolePermissions(role.id, ids)
    granted.value = [...draft.value]
    ElMessage.success('权限已保存')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '权限保存失败，已回滚本地状态')
    // 以服务端为准重建基线，draft 同步回来
    granted.value = await listRolePermissions(role.id)
    draft.value = [...granted.value]
  }
}


// ------------------------------ 角色新增 / 编辑 ------------------------------ //
const formVisible = ref(false)
const editing = ref<RoleRow | null>(null)
const saving = ref(false)
const form = reactive<{ name: string; code: string; data_scope: string; description: string }>({
  name: '',
  code: '',
  data_scope: 'SELF',
  description: '',
})

function openCreate(): void {
  editing.value = null
  form.name = ''
  form.code = ''
  form.data_scope = 'SELF'
  form.description = ''
  formVisible.value = true
}

function openEdit(role: RoleRow): void {
  editing.value = role
  form.name = role.name
  form.code = role.code
  form.data_scope = role.data_scope
  form.description = role.description ?? ''
  formVisible.value = true
}

async function submitForm(): Promise<void> {
  if (!form.name.trim() || (!editing.value && !form.code.trim())) {
    ElMessage.warning('请填写名称与编码')
    return
  }
  saving.value = true
  try {
    if (editing.value) {
      await updateRole(editing.value.id, {
        name: form.name.trim(),
        data_scope: form.data_scope,
        description: form.description || null,
      })
      ElMessage.success('角色已更新')
    } else {
      const created = await createRole({
        name: form.name.trim(),
        code: form.code.trim(),
        data_scope: form.data_scope,
        description: form.description || null,
      })
      // 2026-10-01：新建角色默认继承「教师」的最低权限（避免建出空权限的“三无角色”）。
      const teacherRole = roles.value.find((r) => r.code === 'TEACHER')
      if (created?.id && teacherRole) {
        const codes = await listRolePermissions(teacherRole.id)
        const ids = codes.map(codeToId).filter((id): id is number => typeof id === 'number')
        if (ids.length) {
          await setRolePermissions(created.id, ids)
        }
      }
      ElMessage.success(`角色已创建（已默认继承教师权限${''}）`)
    }
    formVisible.value = false
    await load()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '保存失败')
  } finally {
    saving.value = false
  }
}

async function onDelete(role: RoleRow): Promise<void> {
  await ElMessageBox.confirm(
    `确认删除角色「${role.name}」？删除后不可恢复；若仍有成员使用将无法删除。`,
    '删除角色',
    { type: 'warning', confirmButtonText: '确认删除', confirmButtonClass: 'el-button--danger' },
  )
  try {
    await deleteRole(role.id)
    ElMessage.success('已删除')
    if (selectedRole.value?.id === role.id) selectedRole.value = null
    await load()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '删除失败')
  }
}

onMounted(load)
</script>

<template>
  <div class="tams-page">
    <el-row :gutter="12">
      <!-- 左：角色列表 -->
      <el-col :span="6">
        <el-card shadow="never" class="tams-card">
          <template #header>
            <div class="col-head">
              <span>角色</span>
              <el-button v-if="canCreate" type="primary" size="small" @click="openCreate">
                新增角色
              </el-button>
            </div>
          </template>
          <el-input
            v-model="roleKeyword"
            clearable
            size="small"
            placeholder="搜索角色"
            style="margin-bottom: 8px"
          />
          <el-table
            v-loading="loading"
            :data="rolePageRows"
            size="small"
            highlight-current-row
            :current-row-key="selectedRole?.id"
            row-key="id"
            @current-change="onRoleChange"
            @sort-change="onRoleSortChange"
          >
            <el-table-column prop="name" label="角色" min-width="120" sortable="custom">
              <template #default="{ row }">
                <span class="role-name">{{ row.name }}</span>
                <el-tag v-if="row.is_system" size="small" type="info" class="ml4">内置</el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="data_scope" label="范围" width="86" sortable="custom">
              <template #default="{ row }">
                {{ DATA_SCOPE_LABELS[row.data_scope] ?? row.data_scope }}
              </template>
            </el-table-column>
            <el-table-column label="操作" width="110">
              <template #default="{ row }">
                <el-button v-if="canUpdate" link type="primary" @click.stop="openEdit(row)">
                  编辑
                </el-button>
                <el-button
                  v-if="canDelete && !row.is_system"
                  link
                  type="danger"
                  @click.stop="onDelete(row)"
                >
                  删除
                </el-button>
              </template>
            </el-table-column>
          </el-table>
          <TablePager v-model:page="rolesPage" :total="filteredRoles.length" />
        </el-card>
      </el-col>

      <!-- 右：权限矩阵 -->
      <el-col :span="18">
        <el-card shadow="never" class="tams-card">
          <template #header>
            <div class="col-head">
              <span>{{ selectedRole ? `${selectedRole.name} · 权限矩阵` : '权限矩阵' }}</span>
              <el-button
                v-if="matrixEditable"
                type="primary"
                size="small"
                :disabled="!dirty"
                @click="savePermissions"
              >
                保存
              </el-button>
            </div>
          </template>
          <el-empty v-if="!selectedRole" description="请选择左侧角色" />
          <template v-else>
            <el-alert
              v-if="selectedRole.code === 'SUPER_ADMIN'"
              type="info"
              :closable="false"
              show-icon
              title="超级管理员权限固定，不可修改"
              class="mb8"
            />
            <el-collapse>
              <el-collapse-item v-for="module in modules" :key="module" :title="module">
                <el-checkbox-group v-model="draft" :disabled="!matrixEditable">
                  <el-checkbox
                    v-for="item in permissionsOf(module)"
                    :key="item.code"
                    :value="item.code"
                    :label="item.code"
                  >
                    {{ item.name }}（{{ item.code }}）
                  </el-checkbox>
                </el-checkbox-group>
              </el-collapse-item>
            </el-collapse>
          </template>
        </el-card>
      </el-col>


    </el-row>

    <AppFormDialog v-model="formVisible" :title="editing ? '编辑角色' : '新增角色'" width="460px">
      <el-form label-width="80px">
        <el-form-item label="名称">
          <el-input v-model="form.name" maxlength="100" placeholder="如：跨学院只读督导" />
        </el-form-item>
        <el-form-item label="编码">
          <el-input
            v-model="form.code"
            maxlength="50"
            :disabled="!!editing"
            placeholder="如：CUSTOM_SUPERVISOR"
          />
        </el-form-item>
        <el-form-item label="数据范围">
          <el-select v-model="form.data_scope" :disabled="editing?.code === 'SUPER_ADMIN'">
            <el-option
              v-for="scope in DATA_SCOPE_OPTIONS"
              :key="scope"
              :label="DATA_SCOPE_LABELS[scope]"
              :value="scope"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="form.description" type="textarea" :rows="2" maxlength="2000" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="formVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitForm">保存</el-button>
      </template>
    </AppFormDialog>
  </div>
</template>

<style scoped>

.col-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.role-name {
  font-weight: 600;
}

.ml4 {
  margin-left: 4px;
}


.mb8 {
  margin-bottom: 8px;
}


</style>
