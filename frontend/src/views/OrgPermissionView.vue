<script setup lang="ts">
/**
 * 所属组织（Phase 25 方案第八章）。
 *
 * 由原「组织管理 + 人员管理」两个页签合并为**单一页面**：
 * ```text
 * 左侧：组织树  右侧：当前组织成员（Tab：本教研室成员 / 组织信息）
 * ```
 * 门禁用 `department:view` —— 最低权限（教师）也能进入，但：
 * - 组织树按**本人所属组织**裁剪（非组织管理者只看得到自己的学院 / 教研室）；
 * - 页内新增 / 编辑 / 删除 / 启停 / 角色分配等按钮由 `department:create|update|delete`
 *   与 `user:*` 控制 —— 教师全无这些权限，因此自然只看到只读列表；
 * - 人员列表后端用 `user_service.user_scope_filter` 强制裁剪（教师 = 本教研室成员或本人）。
 *
 * Phase 33（追加整改）：统一搜索框一次覆盖两类目标 ——
 * ```text
 * 输入命中组织（名称 / 编码）→ 树收敛到该学院 / 教研室，并切到「组织信息」看层级浏览
 * 输入命中人员（姓名 / 用户名 / 工号）→ 切到「本教研室成员」，关键词透传给后端过滤
 * ```
 * 组织信息对**教研管理员**以只读层级呈现（学院 → 教研室 → 人员），不出现组织架构编辑板块。
 *
 * 2026-11-18（用户裁决）：**搜索功能仅超管可见** —— 统一搜索卡、人员列表关键字框、
 * 组织架构关键字框一律以 `isSuperAdmin` 为判据（两个子视图收 `show-search` 属性），
 * 其余角色只浏览不搜索；状态筛选 / 导出等入口不受影响。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElTree } from 'element-plus'
import { useRoute, useRouter } from 'vue-router'
import { fetchDepartmentTree, type OrgTree } from '@/api/organization'
import { useAuthStore } from '@/stores/auth'
import { isDepartmentOnlyAdmin } from '@/utils/roles'
import { debouncedRefresh, onRealtime, onRealtimeReady } from '@/utils/realtime'
import OrganizationView from '@/views/OrganizationView.vue'
import UsersView from '@/views/UsersView.vue'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()

/** 非组织管理者（如教师）：只能看本人所属组织，不做任何组织变更。 */
const canManageOrg = computed(
  () =>
    authStore.hasPermission('department:create') ||
    authStore.hasPermission('department:update') ||
    authStore.hasPermission('department:delete'),
)

/**
 * Phase 33（追加整改）：教研管理员的组织信息是**只读层级浏览** ——
 * 学院 →（点学院看）教研室 →（点教研室看）人员，没有组织架构的编辑 / 新增 / 岗位管理。
 * 注意与 `canManageOrg` 的区别：后者判断的是「有没有组织管理权」（教师为 false）。
 */
const isDepartment = computed(() => authStore.roles.includes('DEPARTMENT_ADMIN'))

/**
 * Phase 40：超管端页签是「组织 / 人员」两个**扁平**文案，且**默认落在「组织」**；
 * 其余角色保持「本教研室成员 / 组织信息」，默认「本教研室成员」。
 */
const isSuperAdmin = computed(() => authStore.roles.includes('SUPER_ADMIN'))

/**
 * Phase 54（整改建议①）：学院管理员端不再出现「本教研室成员」——
 * 学院层级看到的是**整个学院的人**，直接叫「成员」；
 * 教研室管理员 / 教师仍在教研室上下文里，保持「本教研室成员」。
 */
const isCollege = computed(() => authStore.roles.includes('COLLEGE_ADMIN'))
const membersTabLabel = computed(() => (isCollege.value ? '成员' : '本教研室成员'))

/**
 * Phase 179：**纯教研管理员**只保留「人员」。
 *
 * 教研管理员的组织是固定的一院一室 —— 组织树只能点自己这一支、组织信息是只读、
 * 页面级搜索命中的组织也只有自己，三个控件都是纯噪声。故对这种账号：
 * 不渲染搜索卡片 / 组织树 / 页签，直接给全宽的人员列表，且**不再请求** `/departments/tree`。
 *
 * 多角色账号（教研 + 学院 / 超管）不算「纯教研」，完整形态原样保留。
 */
const isDepartmentOnly = computed(() => isDepartmentOnlyAdmin(authStore.roles))

/** 只接受两个页签名，未知值（旧链接带来的 organization / users）一律回落默认页签。 */
const TAB_NAMES = ['members', 'org']
const DEFAULT_TAB = computed(() => (isSuperAdmin.value ? 'org' : 'members'))

/** 纯教研管理员没有页签：`?tab=org` 这类旧链接一律回落到人员列表。 */
const activeTab = ref<string>(
  !isDepartmentOnly.value &&
    typeof route.query.tab === 'string' &&
    TAB_NAMES.includes(route.query.tab)
    ? route.query.tab
    : DEFAULT_TAB.value,
)

const treeData = ref<OrgTree[]>([])
const treeLoading = ref(false)
const selectedCollegeId = ref<number | null>(null)
const selectedDepartmentId = ref<number | null>(null)

/** 教师/普通成员视角：只保留本人所属学院（及其教研室分支）。 */
function restrictTree(nodes: OrgTree[]): OrgTree[] {
  if (canManageOrg.value) return nodes
  const myCollege = authStore.profile.collegeId
  const myDepartment = authStore.profile.departmentId
  const limited: OrgTree[] = []
  for (const college of nodes) {
    if (myCollege && college.id !== myCollege) continue
    const rooms = (college.children ?? []).filter(
      (room) => !myDepartment || room.id === myDepartment,
    )
    limited.push({ ...college, children: rooms })
  }
  return limited
}

/** Phase 33：统一搜索词（组织名称 / 编码，或人员姓名 / 用户名 / 工号）。 */
const searchText = ref('')
/** 透传给「本教研室成员」的外部关键词（空 = 不额外过滤）。 */
const userKeyword = ref('')
/** 组织树过滤：命中自身或子孙的分支保留，其余剪掉。 */
const filteredTree = computed<OrgTree[]>(() => {
  const kw = searchText.value.trim().toLowerCase()
  if (!kw) return treeData.value
  const walk = (nodes: OrgTree[]): OrgTree[] => {
    const out: OrgTree[] = []
    for (const node of nodes) {
      const hitSelf =
        (node.name ?? '').toLowerCase().includes(kw) ||
        (node.code ?? '').toLowerCase().includes(kw)
      const children = hitSelf ? node.children ?? [] : walk(node.children ?? [])
      if (hitSelf || children.length > 0) out.push({ ...node, children })
    }
    return out
  }
  return walk(treeData.value)
})

/** 命中组织（学院 / 教研室）时返回该节点，用于决定搜索落在组织还是人员上。 */
function matchOrgNode(kw: string): OrgTree | null {
  const low = kw.toLowerCase()
  for (const college of treeData.value) {
    if (
      (college.name ?? '').toLowerCase().includes(low) ||
      (college.code ?? '').toLowerCase().includes(low)
    ) {
      return college
    }
    for (const room of college.children ?? []) {
      if (
        (room.name ?? '').toLowerCase().includes(low) ||
        (room.code ?? '').toLowerCase().includes(low)
      ) {
        return room
      }
    }
  }
  return null
}

/** Phase 33：一次搜索同时支组织与人员两条路径（命中组织看层级，命中人员看成员）。 */
function onSearch(): void {
  const kw = searchText.value.trim()
  if (!kw) {
    userKeyword.value = ''
    return
  }
  const hit = matchOrgNode(kw)
  if (hit) {
    userKeyword.value = ''
    onNodeClick(hit)
    revealInTree(hit.id)
    return
  }
  activeTab.value = 'members'
  userKeyword.value = kw
  onTabChange('members')
}

async function loadTree(): Promise<void> {
  treeLoading.value = true
  try {
    const raw = await fetchDepartmentTree()
    treeData.value = restrictTree(raw)
  } catch {
    treeData.value = []
  } finally {
    treeLoading.value = false
  }
}

const treeRef = ref<InstanceType<typeof ElTree> | null>(null)

function revealInTree(nodeId: number): void {
  nextTick(() => {
    treeRef.value?.setCurrentKey(nodeId, true)
  })
}

/** 在组织树上定位到某个节点（展开并高亮）。 */
function onOrgNavigate(payload: { type: string; id: number; name?: string; parent_id?: number | null }): void {
  if (payload.type === 'COLLEGE') {
    selectedCollegeId.value = payload.id
    selectedDepartmentId.value = null
    activeTab.value = 'org'
  } else {
    selectedDepartmentId.value = payload.id
    selectedCollegeId.value =
      payload.parent_id ?? resolveCollegeId({ id: payload.id, type: 'ROOM' } as OrgTree)
    activeTab.value = 'members'
  }
  onTabChange(activeTab.value)
  void loadTree().then(() => revealInTree(payload.id))
}

/**
 * 点教研室时定位所属学院。
 *
 * 2026-10-05 修复：`/departments/tree` 的子节点曾经 `parent_id=null`，这里 `?? node.id`
 * 会把**教研室 id 当成学院 id** → 人员查询恒为「共 0 条」。现在优先用 `parent_id`，
 * 缺失时按树结构反查父学院（即使后端是旧载荷也不会再错）。
 */
function resolveCollegeId(node: OrgTree): number {
  if (node.parent_id) return node.parent_id
  for (const college of treeData.value) {
    if ((college.children ?? []).some((room) => room.id === node.id)) return college.id
  }
  return node.id
}

function onNodeClick(node: OrgTree): void {
  if (node.type === 'COLLEGE') {
    selectedCollegeId.value = node.id
    selectedDepartmentId.value = null
    activeTab.value = 'org'
  } else {
    selectedCollegeId.value = resolveCollegeId(node)
    selectedDepartmentId.value = node.id
    activeTab.value = 'members'
  }
  onTabChange(activeTab.value)
}

function onTabChange(name: string | number): void {
  void router.replace({ query: { ...route.query, tab: String(name) } })
}

/**
 * Phase 60 / P2-2：组织与人员实时刷新。
 *
 * 组织树（`loadTree`）与两个子页（`UsersView` / `OrganizationView` 的 `reload`）各自重拉，
 * 用 `defineExpose({ reload })` 只刷新数据、**不重建组件**（不会关掉正在编辑的弹窗）。
 */
const usersViewRef = ref<{ reload: () => void } | null>(null)
const orgViewRef = ref<{ reload: () => void } | null>(null)

const scheduleOrgRefresh = debouncedRefresh(() => {
  // Phase 179：纯教研管理员没有组织树，别为此白付一次 `/departments/tree`。
  if (!isDepartmentOnly.value) void loadTree()
  // 子组件未暴露 reload（例如被测试空壳替换）时静默跳过
  usersViewRef.value?.reload?.()
  orgViewRef.value?.reload?.()
})

let offOrgUsers: (() => void) | null = null
let offOrgReady: (() => void) | null = null

onMounted(() => {
  if (!isDepartmentOnly.value) {
    void loadTree()
    // 默认定位到本人所属教研室：教师（无组织管理权）一进来看到的就是自己的组织与成员。
    if (!selectedCollegeId.value && authStore.profile.collegeId) {
      selectedCollegeId.value = authStore.profile.collegeId
      selectedDepartmentId.value = authStore.profile.departmentId ?? null
    }
  }
  offOrgUsers = onRealtime('org-users', scheduleOrgRefresh)
  offOrgReady = onRealtimeReady(scheduleOrgRefresh)
})

onBeforeUnmount(() => {
  offOrgUsers?.()
  offOrgReady?.()
  scheduleOrgRefresh.cancel()
})
</script>

<template>
  <div class="tams-page">
    <!-- Phase 33：统一搜索（组织名称 / 编码 → 层级浏览；人员姓名 / 用户名 → 成员列表）。
         2026-11-18（用户裁决）：搜索功能仅超管可见 —— 其余角色只浏览不搜索，卡片整体不渲染。 -->
    <el-card v-if="isSuperAdmin" shadow="never" class="tams-card search-bar">
      <el-input
        v-model="searchText"
        placeholder="搜索组织名称 / 组织编码 / 人员姓名 / 用户名"
        clearable
        class="search-input"
        @keyup.enter="onSearch"
        @clear="onSearch"
      >
        <template #append>
          <el-button @click="onSearch">搜索</el-button>
        </template>
      </el-input>
    </el-card>

    <!--
      Phase 179：纯教研管理员只保留「人员」—— 全宽人员列表，无搜索卡 / 组织树 / 页签。
      `UsersView` 自带 `el-card`，这里**不再套一层**，否则会出现双框。
      组织筛选条件直接取登录态（一院一室是固定的），不依赖组织树。
    -->
    <UsersView
      v-if="isDepartmentOnly"
      ref="usersViewRef"
      :show-search="false"
      :college-id="authStore.profile.collegeId"
      :department-id="authStore.profile.departmentId"
    />

    <el-row v-else :gutter="12">
      <el-col :span="6">
        <el-card v-loading="treeLoading" shadow="never" class="tams-card">
          <template #header>
            <div class="tree-head">
              <span>组织树</span>
              <!-- 2026-11-18：搜索卡收归超管后，教研只读提示随树卡保留（提示不是搜索，不陪葬）。 -->
              <span v-if="isDepartment" class="tree-tip">教研管理员：只读浏览（学院 → 教研室 → 人员）</span>
              <span v-else-if="!canManageOrg" class="tree-tip">本人所属组织</span>
            </div>
          </template>
          <el-tree
            ref="treeRef"
            :data="filteredTree"
            node-key="id"
            :props="{ label: 'name', children: 'children' }"
            default-expand-all
            highlight-current
            :expand-on-click-node="false"
            @node-click="onNodeClick"
          />
        </el-card>
      </el-col>

      <el-col :span="18">
        <el-card shadow="never" class="tams-card">
          <el-tabs v-model="activeTab" @tab-change="onTabChange">
            <!--
              Phase 40：超管端「组织 / 人员」（组织在前、默认组织）；
              Phase 54：学院管理员端「成员 / 组织信息」；
              其余角色保持「本教研室成员 / 组织信息」（教研室上下文文案只给它们用）。
            -->
            <template v-if="isSuperAdmin">
              <el-tab-pane label="组织" name="org">
                <OrganizationView
                  ref="orgViewRef"
                  :initial-tab="'room'"
                  :college-id="selectedCollegeId"
                  :read-only-org="isDepartment"
                  :show-search="isSuperAdmin"
                  @navigate="onOrgNavigate"
                  @changed="loadTree"
                />
              </el-tab-pane>
              <el-tab-pane label="人员" name="members">
                <UsersView
                  ref="usersViewRef"
                  :college-id="selectedCollegeId"
                  :department-id="selectedDepartmentId"
                  :search-keyword="userKeyword"
                  :show-search="isSuperAdmin"
                />
              </el-tab-pane>
            </template>
            <template v-else>
              <el-tab-pane :label="membersTabLabel" name="members">
                <UsersView
                  ref="usersViewRef"
                  :college-id="selectedCollegeId"
                  :department-id="selectedDepartmentId"
                  :search-keyword="userKeyword"
                  :show-search="isSuperAdmin"
                />
              </el-tab-pane>
              <el-tab-pane label="组织信息" name="org">
                <OrganizationView
                  ref="orgViewRef"
                  :initial-tab="'room'"
                  :college-id="selectedCollegeId"
                  :read-only-org="isDepartment"
                  :show-search="isSuperAdmin"
                  @navigate="onOrgNavigate"
                  @changed="loadTree"
                />
              </el-tab-pane>
            </template>
          </el-tabs>
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>

<style scoped>
.tree-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.tree-tip {
  font-size: 12px;
  color: #909399;
}

.search-bar {
  margin-bottom: 12px;
  display: flex;
  align-items: center;
  gap: 12px;
}

.search-input {
  max-width: 460px;
}
</style>
