<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  createUser,
  updateUser,
  setUserStatus,
  replaceUserRoles,
  resetUserPassword,
  deleteUser,
  exportUsers,
  importUsers,
  downloadImportTemplate,
  listRoles,
  getPasswordPolicy,
  type RoleRow,
  type UserImportResult,
} from '@/api/admin'
import {
  fetchUsersPage,
  listColleges,
  listRooms,
  getUserRoleIds,
  getEffectivePermissions,
  getUserScopes,
  replaceUserScopes,
  type EffectivePermissionsRead,
  type OrgNode,
  type ResolvedDataScopeRead,
  type UserRow,
  type UserScopeItem,
} from '@/api/organization'
import { saveBlob, fileNameFromHeader } from '@/utils/download'
import { primaryRoleCode } from '@/utils/roles'
import RoleTag from '@/components/RoleTag.vue'
import { useAuthStore } from '@/stores/auth'
import { notifyError } from '@/utils/notify'
import TablePager from '@/components/TablePager.vue'
import { useTablePageSize } from '@/utils/tablePager'
import { useServerTableSort } from '@/composables/useTableSort'
import AppFormDialog from '@/components/AppFormDialog.vue'

const authStore = useAuthStore()

// Phase 23 阶段五：「组织与权限」左侧组织树传入的筛选（可选；裸用本页时为空）
// Phase 33（追加整改）：组织信息统一搜索框会把「人员姓名 / 用户名 / 工号」关键词透传进来。
// Phase 179：`showSearch=false` —— 教研管理员的人员页由页面决定筛选条件，不再给第二个搜索框。
// 2026-11-18（用户裁决）：搜索功能仅超管可见 —— 缺省 false（fail-closed，与 OrganizationView
// 同口径，忘传也不漏搜索），由 OrgPermissionView 的 `isSuperAdmin` 统一下发。
const props = withDefaults(
  defineProps<{
    collegeId?: number | null
    departmentId?: number | null
    searchKeyword?: string
    showSearch?: boolean
  }>(),
  { collegeId: null, departmentId: null, searchKeyword: '', showSearch: false },
)

const rows = ref<UserRow[]>([])
const total = ref(0)
const page = ref(1)
// Phase 343：分页器与每页条数全站统一（`TablePager` + `useTablePageSize`）
const { pageSize } = useTablePageSize()
/** Phase 348：人员列表列头排序走服务端白名单（后端 `SORTABLE_USER_COLUMNS`）。 */
const { sortBy, sortOrder, onSortChange } = useServerTableSort('id', 'asc')
const loading = ref(false)
const colleges = ref<OrgNode[]>([])
const rooms = ref<OrgNode[]>([])
const roles = ref<RoleRow[]>([])
const keyword = ref('')
const passwordMinLength = ref(10)

/** Phase 33：外部（组织信息统一搜索框）下发的人员关键词，命中即回到第 1 页重查。 */
watch(
  () => props.searchKeyword,
  (value) => {
    keyword.value = value ?? ''
    page.value = 1
    void load()
  },
)

const canUpdate = computed(() => authStore.hasPermission('user:update'))
const canViewRoles = computed(() => authStore.hasPermission('role:view'))
/**
 * 2026-11-18：拆开「分配角色」与「配置角色权限」——
 * `role:view` 被撤出学院管理员后，`canViewRoles` 对他们恒 false，
 * 若继续与 `user:assign_role` 做 AND，学院管理员就再也分配不了角色了。
 * 分配角色只需要看角色列表（后端 `list_roles` 对 `user:assign_role` 也放行），
 * 不需要看角色权限矩阵（那是「角色权限」页签的事）。
 */
const canAssignRole = computed(() => authStore.hasPermission('user:assign_role'))

/**
 * Phase 308（2026-12-04 用户口径「需要各院系管理员改角色的权限」）：
 * 分配角色弹窗只列**自己能授予的**角色 —— 内置角色按等级：
 * 超管 100 > 学院管理员 80 > 教研室管理员 60 > 教师 10，**只能授比自己低的**。
 * （后端同样按等级校验，这里只是不让人点到必失败的选项。）
 */
const ROLE_RANK: Record<string, number> = {
  SUPER_ADMIN: 100,
  COLLEGE_ADMIN: 80,
  DEPARTMENT_ADMIN: 60,
  TEACHER: 10,
}

const assignableRoles = computed(() => {
  if (authStore.profile.isSuper) return roles.value
  const ownRank = Math.max(
    0,
    ...authStore.roles.map((code) => ROLE_RANK[code] ?? 0),
  )
  return roles.value.filter((role) => (ROLE_RANK[role.code] ?? 0) < ownRank)
})
const isDepartmentScope = computed(() => authStore.dataScope === 'DEPARTMENT')
const currentCollegeName = computed(
  () => colleges.value.find((item) => item.id === authStore.profile.collegeId)?.name ?? '当前学院',
)
const currentDepartmentName = computed(
  () => rooms.value.find((item) => item.id === authStore.profile.departmentId)?.name ?? '当前教研室',
)
const canReset = computed(() => authStore.hasPermission('user:reset_password'))
/** 数据扩充入口：超管 + 学院管理员（教研室/教师没有配置权）。 */
const canExpandScopes = computed(
  () => authStore.profile.isSuper || authStore.dataScope === 'COLLEGE',
)
const canDelete = computed(() => authStore.hasPermission('user:delete'))
/**
 * Phase 186：导出按钮按权限显隐。
 *
 * 之前按钮是**无条件渲染**的，而教研管理员没有 `user:export` —— 点下去必然 403，
 * 用户只看到一句「请求失败」。现在两边对齐：没权限就不给入口。
 */
const canExport = computed(() => authStore.hasPermission('user:export'))
const exporting = ref(false)

/**
 * Phase 179：「所属学院 / 教研室」列只给**学院管理员与超管**。
 *
 * 他们看到的是「全院 / 全校」，缺这一列就得逐行点「权限预览」才知道归属；
 * 而教研管理员与教师的列表已被后端裁到本室（或本人），这一列是常量、纯占宽。
 * 数据直接来自 `UserRead` 既有的 `college_name` / `department_name`，**无需后端改动**。
 */
const showOrgColumn = computed(
  () => authStore.roles.includes('SUPER_ADMIN') || authStore.roles.includes('COLLEGE_ADMIN'),
)

/** 组织路径文案：`计算机学院 / 计算机应用教研室` → `计算机学院 / —` → 只显示教研室（异常兜底）→ `—`。 */
function orgPath(row: UserRow): string {
  const college = (row.college_name ?? '').trim()
  const dept = (row.department_name ?? '').trim()
  if (college && dept) return `${college} / ${dept}`
  if (college) return `${college} / —`
  if (dept) return dept
  return '—'
}

/**
 * Phase 186：列表与导出**共用同一个查询体**。
 *
 * 以前导出只传 `keyword`，于是「组织树里选中计算机应用教研室 → 列表是筛选后的、导出是全学院」。
 * 只要这两处各写一份参数，迟早还会漂移；收成一个函数后，新增筛选条件自动两边同步。
 */
function currentQuery(): {
  keyword?: string
  college_id?: number
  department_id?: number
} {
  return {
    keyword: keyword.value || undefined,
    college_id: props.collegeId ?? undefined,
    department_id: props.departmentId ?? undefined,
  }
}

async function load(): Promise<void> {
  loading.value = true
  try {
    const result = await fetchUsersPage({
      ...currentQuery(),
      page: page.value,
      page_size: pageSize.value,
      sort_by: sortBy.value,
      sort_order: sortOrder.value,
    })
    rows.value = result.items
    total.value = result.total
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '加载人员失败')
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  await load()
  try {
    const [collegeList, policy] = await Promise.all([
      listColleges(),
      getPasswordPolicy(),
    ])
    colleges.value = collegeList
    passwordMinLength.value = policy.password_min_length
    // 2026-11-18：`role:view` 被撤出学院管理员后，分配角色仍需角色列表
    // （后端 `list_roles` 对 `user:assign_role` 也放行），故两个权限任一即可拉取。
    if (canViewRoles.value || canAssignRole.value) {
      roles.value = await listRoles()
    }
    // 预置学院的组织（学院管理员 / 教研室管理员）要先把教研室候选拉好，
    // 否则新增弹窗里「教研室」会显示「无数据」（超管自己选学院时由 onCollegeChange 触发）。
    if (authStore.profile.collegeId) {
      rooms.value = await listRooms(authStore.profile.collegeId)
    }
  } catch {
    /* 忽略 */
  }
})

// 组织树筛选变化（「组织与权限」页）→ 回到第一页重载
watch(
  () => [props.collegeId, props.departmentId],
  () => {
    page.value = 1
    void load()
  },
)

watch([sortBy, sortOrder], () => {
  page.value = 1
  void load()
})

const editVisible = ref(false)
const editingId = ref<number | null>(null)
const form = reactive({
  username: '',
  real_name: '',
  employee_no: '',
  password: '',
  college_id: undefined as number | undefined,
  department_id: undefined as number | undefined,
})

async function onCollegeChange(collegeId: number | undefined): Promise<void> {
  form.department_id = undefined
  rooms.value = collegeId ? await listRooms(collegeId) : []
}

function primaryRole(row: UserRow): string | null {
  return primaryRoleCode(row.roles)
}

function roleCodes(row: UserRow): string[] {
  return (row.roles ?? []).map((role) => role.code)
}

function canConfigureScopes(row: UserRow): boolean {
  if (!canExpandScopes.value) return false
  const codes = roleCodes(row)
  if (authStore.profile.isSuper) {
    return codes.includes('COLLEGE_ADMIN') || codes.includes('DEPARTMENT_ADMIN')
  }
  return (
    row.id !== authStore.profile.id &&
    row.college_id === authStore.profile.collegeId &&
    codes.includes('DEPARTMENT_ADMIN')
  )
}

function canManageRow(row: UserRow): boolean {
  if (authStore.profile.isSuper) return true
  if (authStore.dataScope === 'COLLEGE') {
    return row.college_id === authStore.profile.collegeId
  }
  if (authStore.dataScope === 'DEPARTMENT') {
    return row.department_id === authStore.profile.departmentId
  }
  return row.id === authStore.profile.id
}

async function openCreate(): Promise<void> {
  editingId.value = null
  editingRow.value = null
  Object.assign(form, {
    username: '',
    real_name: '',
    employee_no: '',
    password: '',
    // 学院管理员只在本院新建；教研室管理员还固定到本室；超管自由选择。
    college_id: authStore.profile.isSuper ? undefined : authStore.profile.collegeId ?? undefined,
    department_id: isDepartmentScope.value ? authStore.profile.departmentId ?? undefined : undefined,
  })
  if (form.college_id) {
    // 学院已预置（学院管理员 / 教研室管理员）时同步拉取该院教研室，避免下拉「无数据」
    rooms.value = await listRooms(form.college_id)
  }
  editVisible.value = true
}

async function openEdit(row: UserRow): Promise<void> {
  editingId.value = row.id
  editingRow.value = row
  // Phase 284：编辑态也要回填用户名与工号（否则两个输入框是空的，一保存就把账号名清掉）
  form.username = row.username ?? ''
  form.employee_no = row.employee_no ?? ''
  form.real_name = row.real_name
  if (row.college_id) {
    rooms.value = await listRooms(row.college_id)
  }
  form.college_id = row.college_id ?? undefined
  form.department_id = row.department_id ?? undefined
  editVisible.value = true
}

async function submit(): Promise<void> {
  // 用户名 / 工号 / 姓名：新增与编辑都必填（Phase 284：编辑态也能改）
  if (!form.username.trim()) {
    ElMessage.warning('请填写用户名')
    return
  }
  if (!form.employee_no.trim()) {
    ElMessage.warning('请填写工号')
    return
  }
  if (!form.real_name.trim()) {
    ElMessage.warning('请填写姓名')
    return
  }
  if (!editingId.value) {
    const initialPassword = form.password.trim()
    if (initialPassword && initialPassword.length < passwordMinLength.value) {
      ElMessage.warning(`初始密码长度不能少于 ${passwordMinLength.value} 位`)
      return
    }
  }
  try {
    if (editingId.value) {
      await updateUser(editingId.value, {
        username: form.username.trim(),
        employee_no: form.employee_no.trim(),
        real_name: form.real_name,
        college_id: form.college_id,
        // 学院级职责（学院管理员/超管）不写教研室
        department_id: isCollegeLevelUser.value ? null : form.department_id,
      })
    } else {
      // 2026-10-01：新增人员默认带「教师」角色，避免建出无角色的“三无账号”
      const teacherRoleId = roles.value.find((r) => r.code === 'TEACHER')?.id
      await createUser({
        username: form.username,
        real_name: form.real_name,
        employee_no: form.employee_no,
        password: form.password.trim() || undefined,
        college_id: form.college_id,
        department_id: form.department_id,
        role_ids: teacherRoleId ? [teacherRoleId] : [],
      })
    }
    ElMessage.success('已保存')
    editVisible.value = false
    await load()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '保存失败')
  }
}

async function toggleStatus(row: UserRow): Promise<void> {
  await setUserStatus(row.id, row.status === 1 ? 0 : 1)
  ElMessage.success('状态已更新')
  await load()
}

const roleVisible = ref(false)
const roleUserId = ref<number | null>(null)
const selectedRoles = ref<number[]>([])

async function openRoles(row: UserRow): Promise<void> {
  roleUserId.value = row.id
  selectedRoles.value = []
  roleVisible.value = true
  try {
    // 回显当前角色，避免"未勾选即保存"把角色清空
    selectedRoles.value = await getUserRoleIds(row.id)
  } catch {
    /* 回显失败不影响手动勾选 */
  }
}

async function saveRoles(): Promise<void> {
  if (!roleUserId.value) return
  await replaceUserRoles(roleUserId.value, selectedRoles.value)
  ElMessage.success('角色已更新')
  roleVisible.value = false
}

async function onReset(row: UserRow): Promise<void> {
  const { value } = await ElMessageBox.prompt(
    `输入新密码（不少于 ${passwordMinLength.value} 位）`,
    '重置密码',
  )
  if (!value) return
  if (value.length < passwordMinLength.value) {
    ElMessage.warning(`新密码长度不能少于 ${passwordMinLength.value} 位`)
    return
  }
  await resetUserPassword(row.id, value)
  ElMessage.success('密码已重置，该用户下次登录需修改')
}

/** 软删除人员（Phase 23 阶段四 4.1）：名下有未完成工作由后端拒绝（提示先交接）。 */
async function onDelete(row: UserRow): Promise<void> {
  await ElMessageBox.confirm(
    `确认删除人员「${row.real_name || row.username}」？\n删除为软删除，历史档案与任务保留归属；` +
      // Phase 31：「未归档」是派生口径，只对维护人讲 草稿 / 审核中
      '若名下仍有未完成任务项，或草稿、审核中的档案，需先完成交接。',
    '删除人员',
    { type: 'warning', confirmButtonText: '确认删除', confirmButtonClass: 'el-button--danger' },
  )
  try {
    await deleteUser(row.id)
    ElMessage.success('已删除')
    await load()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '删除失败')
  }
}

/** 有效权限预览（Phase 23 阶段四 4.6）：多角色权限并集 + 数据范围 + 有效审核授权。 */
const permVisible = ref(false)
const permLoading = ref(false)
const permData = ref<EffectivePermissionsRead | null>(null)

/** 模块中文名（后端 permission.module 是英文标识）。 */
const MODULE_LABELS: Record<string, string> = {
  archive: '档案',
  archive_category: '档案栏目',
  task: '任务',
  form: '表格与填报',
  department: '组织',
  user: '人员',
  role: '角色权限',
  review: '审核授权',
  statistics: '统计',
  log: '日志审计',
  system: '系统配置',
  notification: '通知',
}

const permOpenModules = ref<string[]>([])

/** 权限清单按模块分组（有中文名就用中文名，没有则回退 code）。 */
const permissionGroups = computed(() => {
  const details = permData.value?.permission_details ?? []
  const source = details.length
    ? details
    : (permData.value?.permissions ?? []).map((code) => ({ code, name: code, module: 'other' }))
  const map = new Map<string, { code: string; name: string; module: string }[]>()
  for (const item of source) {
    map.set(item.module, [...(map.get(item.module) ?? []), item])
  }
  return [...map.entries()]
    .map(([module, items]) => ({ module, items: items.sort((a, b) => a.name.localeCompare(b.name)) }))
    .sort((a, b) => b.items.length - a.items.length)
})

async function openPermissions(row: UserRow): Promise<void> {
  permVisible.value = true
  permLoading.value = true
  permData.value = null
  try {
    permData.value = await getEffectivePermissions(row.id)
    permOpenModules.value = permissionGroups.value.map((g) => g.module)
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '加载有效权限失败')
  } finally {
    permLoading.value = false
  }
}

// 数据范围（推导 + 例外）（Phase 23 阶段四 4.4）
const SCOPE_LABELS: Record<string, string> = {
  ALL: '全部',
  COLLEGE: '本学院',
  DEPARTMENT: '本教研室',
  SELF: '仅本人',
}
const scopeVisible = ref(false)
const scopeLoading = ref(false)
const scopeSaving = ref(false)
const scopeUserId = ref<number | null>(null)
const scopeData = ref<ResolvedDataScopeRead | null>(null)
interface ScopeRow {
  org_id: number | undefined
  include_descendants: boolean
  access: 'READ' | 'WRITE'
  remark: string
}
const scopeRows = ref<ScopeRow[]>([])

/** 被配置的人（数据扩充时按他的职务决定可扩充哪些组织）。 */
const scopeTargetRow = ref<UserRow | null>(null)
/** 数据扩充可选组织：学院管理员→其它学院；教研室管理员/教师→本院其它教研室。 */
const scopeOrgOptions = ref<{ id: number; name: string }[]>([])
/** 只有「学院管理员 / 教研室管理员」需要扩充；超管与教师默认范围已够用，不提供扩充。 */
/** 配置入口按“谁在配置”决定：超管可配所有，学院管理员只能配本院教研室（只读）。 */
const scopeCanExpand = computed(
  () => scopeTargetRow.value !== null && canConfigureScopes(scopeTargetRow.value),
)

/** 说明文案（按当前配置人的身份）。 */
const scopeHint = computed(() => {
  if (authStore.profile.isSuper) {
    return '超管可配置任意组织（学院含下级 / 具体教研室），用于跨院只读查看。'
  }
  return '学院管理员只能给本院教研室管理员配置只读扩充；不能修改自己的数据扩充。'
})

/** 编辑对象是否为学院级职责（学院管理员 / 超管）：不设教研室。 */
const isCollegeLevelUser = computed(() => {
  const codes = (editingRow.value?.roles ?? []).map((r) => r.code)
  return codes.includes('SUPER_ADMIN') || codes.includes('COLLEGE_ADMIN')
})

/** 教研室下拉候选：当前学院下的教研室 + 该用户当前所属教研室（避免回显成数字 id）。 */
const roomOptionsWithCurrent = computed(() => {
  const map = new Map<number, { id: number; name: string }>()
  rooms.value.forEach((item) => map.set(item.id, { id: item.id, name: item.name }))
  const currentId = form.department_id
  if (currentId && !map.has(currentId)) {
    map.set(currentId, { id: currentId, name: editingRow.value?.department_name ?? `教研室 ${currentId}` })
  }
  return [...map.values()]
})

/** 编辑时保存的原始行（用于角色判断与名称回显）。 */
const editingRow = ref<UserRow | null>(null)

async function openScopes(row: UserRow): Promise<void> {
  scopeVisible.value = true
  scopeLoading.value = true
  scopeUserId.value = row.id
  scopeTargetRow.value = row
  scopeData.value = null
  scopeOrgOptions.value = []
  try {
    const mine = authStore.profile.isSuper
    const targetRoles = roleCodes(row)
    const targetIsCollege = targetRoles.includes('COLLEGE_ADMIN')
    const targetIsDepartment = targetRoles.includes('DEPARTMENT_ADMIN')
    if (mine) {
      // 超管：可为学院管理员/教研室管理员配置其它组织，排除其默认范围。
      const all: { id: number; name: string }[] = []
      for (const college of colleges.value) {
        if (targetIsCollege && college.id === row.college_id) continue
        all.push({ id: college.id, name: college.name })
        const list = await listRooms(college.id)
        all.push(
          ...list
            .filter((room) => !(targetIsDepartment && room.id === row.department_id))
            .map((room) => ({ id: room.id, name: `${college.name} / ${room.name}` })),
        )
      }
      scopeOrgOptions.value = all
    } else {
      // 学院管理员：只配置本院教研室管理员的其它教研室，排除其默认教研室。
      const roomsOfCollege = row.college_id ? await listRooms(row.college_id) : []
      scopeOrgOptions.value = roomsOfCollege
        .filter((room) => room.id !== row.department_id)
        .map((room) => ({
          id: room.id,
          name: room.name,
        }))
    }
    const data = await getUserScopes(row.id)
    scopeData.value = data
    scopeRows.value = data.scopes.map((s) => ({
      org_id: s.org_id,
      include_descendants: s.include_descendants,
      access: s.access === 'WRITE' ? 'WRITE' : 'READ',
      remark: s.remark ?? '',
    }))
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '加载数据范围失败')
  } finally {
    scopeLoading.value = false
  }
}

function addScopeRow(): void {
  scopeRows.value.push({ org_id: undefined, include_descendants: true, access: 'READ', remark: '' })
}

function removeScopeRow(index: number): void {
  scopeRows.value.splice(index, 1)
}

async function saveScopes(): Promise<void> {
  if (!scopeUserId.value) return
  const items: UserScopeItem[] = scopeRows.value.map((r) => ({
    org_id: r.org_id as number,
    include_descendants: r.include_descendants,
    access: r.access,
    remark: r.remark || null,
  }))
  if (items.some((i) => !i.org_id)) {
    ElMessage.warning('每一条扩充范围都要选择组织')
    return
  }
  scopeSaving.value = true
  try {
    scopeData.value = await replaceUserScopes(scopeUserId.value, items)
    ElMessage.success('数据扩充已保存')
    scopeVisible.value = false
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '保存失败')
  } finally {
    scopeSaving.value = false
  }
}

// ------------------------------ 导入 ---------------------------------- //
const importVisible = ref(false)
const importFile = ref<File | null>(null)
const importPassword = ref('Tams@2026init')
const importing = ref(false)
const importResult = ref<UserImportResult | null>(null)

/** Phase 181：模板档位跟着数据范围走 —— 教研 3 列，学院 / 超管 5 列（归属 + 角色）。 */
const templateLabel = computed(() =>
  isDepartmentScope.value ? '导入模板（3 列）' : '导入模板（5 列）',
)
const templateHint = computed(() =>
  isDepartmentScope.value
    ? '模板只有 3 列：工号 / 姓名 / 用户名。学院、教研室、角色由系统按你的身份自动补齐，不用填。'
    : '模板 5 列：工号 / 姓名 / 用户名 / 归属 / 角色。「归属」「角色」请用单元格下拉选择，角色留空默认「教师」。请勿修改表头。',
)

async function onTemplate(): Promise<void> {
  // 说明在前、下载在后：即使点右上角关掉也照常下载 —— 提示是说明，不是拦截。
  await ElMessageBox.alert(templateHint.value, '导入模板说明', {
    confirmButtonText: '下载模板',
    type: 'info',
  }).catch(() => undefined)
  const blob = await downloadImportTemplate()
  saveBlob(blob, fileNameFromHeader(undefined, 'user-import-template.xlsx'))
}

async function runImport(dryRun: boolean): Promise<void> {
  if (!importFile.value) {
    ElMessage.warning('请选择 xlsx 文件')
    return
  }
  if (importPassword.value.length < passwordMinLength.value) {
    ElMessage.warning(`统一初始密码长度不能少于 ${passwordMinLength.value} 位`)
    return
  }
  importing.value = true
  try {
    importResult.value = await importUsers(importFile.value, importPassword.value, dryRun)
    ElMessage.success(dryRun ? '校验完成，请查看结果后确认导入' : '导入完成')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '导入失败')
  } finally {
    importing.value = false
  }
}

/**
 * 导出人员清单（Phase 186）。
 *
 * 三点与旧实现不同：
 * 1. 带**列表同款筛选**（`currentQuery()`），不再只传关键字；
 * 2. 有 loading —— 全校几千行时请求不是瞬间返回，不锁按钮会被连点出好几份文件；
 * 3. 文件名用后端 `Content-Disposition` 给的规范名（`人员清单_计算机应用教研室_20261023.xlsx`），
 *    失败时给可读的中文提示，而不是让异常冒到控制台。
 */
async function onExport(): Promise<void> {
  if (exporting.value) return
  exporting.value = true
  try {
    const { blob, fileName } = await exportUsers(currentQuery())
    // 文件名已在 api 层从 `Content-Disposition` 解出（含中文 percent-decode），直接用
    saveBlob(blob, fileName)
    ElMessage.success('导出完成')
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '导出失败，请稍后重试')
  } finally {
    exporting.value = false
  }
}

/** Phase 60 / P2-2：供父级（组织与人员）实时刷新调用 —— 只重拉数据，不重建组件。 */
defineExpose({ reload: load })
</script>

<template>
  <div class="tams-page">
    <el-card shadow="never" class="tams-card">
      <el-form :inline="true" @submit.prevent="load">
        <el-form-item v-if="showSearch" label="关键字">
          <el-input v-model="keyword" placeholder="姓名/工号/用户名" clearable style="width: 180px" />
        </el-form-item>
        <el-form-item>
          <el-button v-if="showSearch" type="primary" @click="load">查询</el-button>
          <el-button v-if="canExport" :loading="exporting" @click="onExport">导出</el-button>
          <el-button
            v-if="authStore.hasPermission('user:import')"
            @click="importVisible = true"
          >
            Excel 导入
          </el-button>
          <el-button
            v-if="authStore.hasPermission('user:import')"
            link
            type="primary"
            @click="onTemplate"
          >
            {{ templateLabel }}
          </el-button>
          <el-button v-if="canUpdate" type="success" @click="openCreate">新增人员</el-button>
        </el-form-item>
      </el-form>

      <el-table v-loading="loading" :data="rows" border size="small" @sort-change="onSortChange">
        <el-table-column prop="real_name" label="姓名" width="170" sortable="custom">
          <template #default="{ row }">
            <span class="person-cell">
              {{ row.real_name }}
              <RoleTag :role="primaryRole(row)" />
            </span>
          </template>
        </el-table-column>
        <el-table-column prop="username" label="用户名" width="130" sortable="custom" />
        <el-table-column prop="employee_no" label="工号" width="120" sortable="custom" />
        <!-- Phase 179：学院管理员 / 超管专用列（教研与教师端不渲染） -->
        <el-table-column v-if="showOrgColumn" label="所属学院 / 教研室" min-width="220">
          <template #default="{ row }">{{ orgPath(row) }}</template>
        </el-table-column>
        <el-table-column prop="status" label="状态" width="80" sortable="custom">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 1 ? 'success' : 'info'">
              {{ row.status === 1 ? '启用' : '停用' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="500">
          <template #default="{ row }">
            <el-button v-if="canUpdate && canManageRow(row)" link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button v-if="canUpdate && canManageRow(row)" link type="primary" @click="toggleStatus(row)">启停</el-button>
            <el-button v-if="canAssignRole && canManageRow(row)" link type="primary" @click="openRoles(row)">角色</el-button>
            <el-button v-if="canUpdate" link type="primary" @click="openPermissions(row)">权限预览</el-button>
            <el-button v-if="canConfigureScopes(row)" link type="primary" @click="openScopes(row)">数据扩充</el-button>
            <el-button v-if="canReset && canManageRow(row)" link type="warning" @click="onReset(row)">重置密码</el-button>
            <el-button v-if="canDelete && canManageRow(row)" link type="danger" @click="onDelete(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>

      <!-- Phase 343：服务端分页 —— 翻页 / 换每页条数都要重查 -->
      <TablePager
        v-model:page="page"
        :total="total"
        @update:page="load"
        @update:page-size="load"
      />
    </el-card>

    <AppFormDialog v-model="editVisible" :title="editingId ? '编辑人员' : '新增人员'" width="520px">
      <el-form label-width="90px">
        <!-- Phase 284（用户口径「编辑里需要修改用户名和工号」）：编辑态也能改，两个字段都不再只在新增时出现 -->
        <el-form-item label="用户名" required>
          <el-input v-model="form.username" />
          <p v-if="editingId" class="hint">
            登录名，改完要用「新用户名」登录（只接受字母/数字/下划线，2–50 位）
          </p>
        </el-form-item>
        <el-form-item label="姓名" required>
          <el-input v-model="form.real_name" />
        </el-form-item>
        <el-form-item label="工号" required>
          <el-input v-model="form.employee_no" />
        </el-form-item>
        <el-form-item v-if="!editingId" label="初始密码">
          <el-input
            v-model="form.password"
            type="password"
            show-password
            :placeholder="`不填默认 123456；填写时不少于 ${passwordMinLength} 位`"
          />
        </el-form-item>
        <template v-if="isDepartmentScope">
          <el-form-item label="所属组织">
            <span>{{ currentCollegeName }} / {{ currentDepartmentName }}</span>
          </el-form-item>
        </template>
        <template v-else>
          <el-form-item label="学院">
            <el-select
              v-model="form.college_id"
              style="width: 100%"
              :disabled="!authStore.profile.isSuper"
              @change="onCollegeChange"
            >
              <el-option v-for="item in colleges" :key="item.id" :label="item.name" :value="item.id" />
            </el-select>
          </el-form-item>
          <!-- 2026-10-01：学院管理员 / 超管是学院级职责，不挂教研室（否则会被算进该教研室人员、数据范围也会被拉低） -->
          <el-form-item v-if="!isCollegeLevelUser" label="教研室">
            <el-select v-model="form.department_id" clearable style="width: 100%">
              <el-option v-for="item in roomOptionsWithCurrent" :key="item.id" :label="item.name" :value="item.id" />
            </el-select>
          </el-form-item>
          <el-alert
            v-else
            type="info"
            :closable="false"
            show-icon
            class="mb8"
            title="学院管理员 / 超管属于学院级职责：不设置教研室，默认数据范围为本学院（超管为全校）。"
          />
        </template>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" @click="submit">保存</el-button>
      </template>
    </AppFormDialog>

    <AppFormDialog v-model="roleVisible" title="分配角色" width="520px">
      <el-checkbox-group v-model="selectedRoles">
        <el-checkbox v-for="role in assignableRoles" :key="role.id" :value="role.id" :label="role.id">
          {{ role.name }}（{{ role.code }}）
        </el-checkbox>
      </el-checkbox-group>
      <template #footer>
        <el-button @click="roleVisible = false">取消</el-button>
        <el-button type="primary" @click="saveRoles">保存</el-button>
      </template>
    </AppFormDialog>

    <AppFormDialog v-model="importVisible" title="Excel 导入人员" width="820px">
      <el-alert
        :closable="false"
        type="info"
        show-icon
        class="mb8"
        :title="
          isDepartmentScope
            ? '本模板只有 3 列，学院 / 教研室 / 角色由系统按你的身份补齐'
            : '「归属」「角色」请从下拉选择；归属必填，角色留空默认「教师」'
        "
      />
      <el-form label-width="120px">
        <el-form-item label="文件">
          <input
            type="file"
            accept=".xlsx"
            @change="(e) => { const t = e.target as HTMLInputElement; importFile = t.files?.[0] ?? null }"
          />
        </el-form-item>
        <el-form-item label="统一初始密码">
          <el-input v-model="importPassword" show-password />
          <div class="hint">导入用户首次登录会强制修改密码（后端置 must_change_password）。</div>
        </el-form-item>
        <el-form-item>
          <el-button :loading="importing" @click="runImport(true)">校验预览</el-button>
          <el-button type="primary" :loading="importing" @click="runImport(false)">
            确认导入
          </el-button>
          <el-button link @click="onTemplate">下载模板</el-button>
        </el-form-item>
      </el-form>

      <el-alert
        v-if="importResult"
        :type="importResult.errors.length ? 'warning' : 'success'"
        :closable="false"
        :title="`共 ${importResult.total} 行，有效 ${importResult.valid} 行，已创建 ${importResult.created} 行（${importResult.dry_run ? '预览' : '已入库'}）`"
        style="margin-bottom: 8px"
      />
      <template v-if="importResult?.preview?.length">
        <div class="hint">校验通过的行 —— 确认导入前请核对「归属」与「角色」</div>
        <el-table
          :data="importResult.preview"
          size="small"
          border
          max-height="240"
          class="mb8"
        >
          <el-table-column prop="row" label="行" width="60" />
          <el-table-column prop="employee_no" label="工号" width="110" />
          <el-table-column prop="real_name" label="姓名" width="100" />
          <el-table-column prop="username" label="用户名" width="120" />
          <el-table-column prop="org_path" label="归属" min-width="200" />
          <el-table-column prop="role_names" label="角色" width="140" />
        </el-table>
      </template>
      <el-table v-if="importResult?.errors.length" :data="importResult.errors" size="small" border max-height="240">
        <el-table-column prop="row" label="行号" width="80" />
        <el-table-column prop="field" label="字段" width="120" />
        <el-table-column prop="message" label="错误" min-width="200" />
      </el-table>
      <template #footer>
        <el-button @click="importVisible = false">关闭</el-button>
      </template>
    </AppFormDialog>

    <!-- 有效权限预览（Phase 23 阶段四 4.6） -->
    <el-dialog v-model="permVisible" title="有效权限预览" width="720px">
      <div v-loading="permLoading">
        <template v-if="permData">
          <el-descriptions :column="2" border size="small" class="mb8">
            <el-descriptions-item label="姓名">
              <span class="person-cell">
                {{ permData.real_name || permData.username || '—' }}
                <RoleTag :role="permData.roles[0]?.code" />
              </span>
            </el-descriptions-item>
            <el-descriptions-item label="账号">{{ permData.username || '—' }}</el-descriptions-item>
            <el-descriptions-item label="学院">{{ permData.college_name || '—' }}</el-descriptions-item>
            <el-descriptions-item label="教研室">{{ permData.department_name || '—' }}</el-descriptions-item>
            <el-descriptions-item label="角色">
              {{ permData.roles.map((r) => r.name).join('、') || '—' }}
            </el-descriptions-item>
            <el-descriptions-item label="默认数据范围">
              <el-tag size="small" type="success">
                {{ SCOPE_LABELS[permData.derived_scope ?? ''] ?? permData.derived_scope ?? '—' }}
                {{ permData.derived_org_name ? `· ${permData.derived_org_name}` : '' }}
              </el-tag>
            </el-descriptions-item>
          </el-descriptions>

          <h4>审核授权（谁被他审 / 他审谁）</h4>
          <el-table v-if="permData.review_grants.length" :data="permData.review_grants" size="small" border>
            <el-table-column label="审核范围" min-width="180">
              <template #default="{ row }">{{ row.org_name ?? row.org_id }}</template>
            </el-table-column>
            <el-table-column label="层级" width="140">
              <template #default="{ row }">
                {{ row.scope_level === 'COLLEGE_ADMIN' ? '学院层级' : row.scope_level === 'ROOM_TEACHER' ? '教研室层级' : '历史配置' }}
              </template>
            </el-table-column>
            <el-table-column label="可退回" width="90">
              <template #default="{ row }">{{ row.can_reject ? '可退回' : '仅通过' }}</template>
            </el-table-column>
            <el-table-column label="有效期" min-width="180">
              <template #default="{ row }">
                {{ row.effective_from || '立即' }} ~ {{ row.effective_to || '长期' }}
              </template>
            </el-table-column>
          </el-table>
          <div v-else class="hint">
            无审核授权（审核权由「配置中心 → 审核授权」单独配置，与职务无关）
          </div>

          <h4>权限清单（{{ permData.permission_details?.length || permData.permissions.length }} 项，按模块）</h4>
          <el-collapse v-model="permOpenModules">
            <el-collapse-item
              v-for="group in permissionGroups"
              :key="group.module"
              :name="group.module"
            >
              <template #title>
                <span class="perm-module-title">
                  {{ MODULE_LABELS[group.module] ?? group.module }}
                  <el-tag size="small" type="info">{{ group.items.length }}</el-tag>
                </span>
              </template>
              <div class="perm-codes">
                <el-tag
                  v-for="item in group.items"
                  :key="item.code"
                  size="small"
                  class="perm-tag"
                  effect="plain"
                >
                  {{ item.name }}<span class="perm-code">{{ item.code }}</span>
                </el-tag>
              </div>
            </el-collapse-item>
          </el-collapse>
        </template>
      </div>
      <template #footer>
        <el-button @click="permVisible = false">关闭</el-button>
      </template>
    </el-dialog>

    <!-- 数据扩充（原「数据范围」，2026-10-01 改版） -->
    <AppFormDialog v-model="scopeVisible" title="数据扩充" width="720px">
      <div v-loading="scopeLoading">
        <el-alert
          type="info"
          :closable="false"
          show-icon
          title="默认数据范围按职务自动决定，无需配置：超管=全校、学院管理员=本院、教研室管理员=本教研室、教师=仅本人。此处只添加额外的扩充范围。"
          class="mb8"
        />
        <template v-if="scopeData">
          <el-descriptions :column="1" border size="small" class="mb8">
            <el-descriptions-item label="默认范围">
              <el-tag size="small" type="success">
                {{ SCOPE_LABELS[scopeData.derived_scope] ?? scopeData.derived_scope }}
                {{ scopeData.derived_org_name ? `· ${scopeData.derived_org_name}` : '' }}
              </el-tag>
              <span class="hint" style="margin-left: 8px">{{ scopeHint }}</span>
            </el-descriptions-item>
          </el-descriptions>

          <h4>扩充范围（{{ scopeRows.length }}）</h4>
          <el-table :data="scopeRows" size="small" border>
            <el-table-column label="组织" min-width="180">
              <template #default="{ row }">
                <el-select v-model="row.org_id" filterable size="small" style="width: 100%">
                  <el-option v-for="o in scopeOrgOptions" :key="o.id" :label="o.name" :value="o.id" />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="含下级" width="80">
              <template #default="{ row }">
                <el-checkbox v-model="row.include_descendants" />
              </template>
            </el-table-column>
            <el-table-column label="访问" width="110">
              <template #default="{ row }">
                <el-select v-model="row.access" size="small" disabled>
                  <el-option label="只读" value="READ" />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="备注" min-width="140">
              <template #default="{ row }">
                <el-input v-model="row.remark" size="small" maxlength="255" />
              </template>
            </el-table-column>
            <el-table-column label="操作" width="70">
              <template #default="{ $index }">
                <el-button link type="danger" @click="removeScopeRow($index)">移除</el-button>
              </template>
            </el-table-column>
          </el-table>
          <el-button v-if="scopeCanExpand" class="mt8" @click="addScopeRow">+ 添加扩充范围</el-button>
          <div class="hint">
            「含下级」= 连同该组织下的所有下级（如选学院含下级，则该学院所有教研室一并可见）。
          </div>
        </template>
      </div>
      <template #footer>
        <el-button @click="scopeVisible = false">取消</el-button>
        <el-button type="primary" :loading="scopeSaving" @click="saveScopes">保存</el-button>
      </template>
    </AppFormDialog>
  </div>
</template>

<style scoped>
.person-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.hint {
  font-size: 12px;
  color: #909399;
  margin-top: 4px;
}

.mb8 {
  margin-bottom: 8px;
}

.perm-codes {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.perm-module-title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
}

.perm-code {
  margin-left: 6px;
  color: #c0c4cc;
  font-size: 11px;
}

.perm-tag {
  font-family: monospace;
}

.mt8 {
  margin-top: 8px;
}
</style>
