<template>
  <div class="user-select-root">
    <div v-if="orgFirst" class="org-select-row">
      <el-select
        v-model="scopeCollegeId"
        filterable
        clearable
        placeholder="选择学院"
        :disabled="disabled"
        @change="onCollegeChange"
      >
        <el-option v-for="item in colleges" :key="item.id" :label="item.name" :value="item.id" />
      </el-select>
      <el-select
        v-model="scopeDepartmentId"
        filterable
        clearable
        placeholder="选择教研室"
        :disabled="disabled || !scopeCollegeId"
        @change="onDepartmentChange"
      >
        <el-option v-for="item in rooms" :key="item.id" :label="item.name" :value="item.id" />
      </el-select>
    </div>
    <el-select
      :model-value="modelValue ?? undefined"
      filterable
      remote
      :remote-method="onSearch"
      :loading="loading"
      :disabled="disabled || (orgFirst && !scopeCollegeId && !scopeDepartmentId)"
      :clearable="clearable"
      :placeholder="placeholder || '搜索姓名/工号并选择'"
      reserve-keyword
      popper-class="tams-user-select-popper"
      @update:model-value="onUpdate"
      @visible-change="onVisibleChange"
    >
      <el-option
        v-for="item in options"
        :key="item.id"
        :label="labelOf(item)"
        :value="item.id"
      >
        <span class="user-select-option">
          {{ labelOf(item) }}
          <RoleTag :role="primaryRoleCode(item.roles)" />
        </span>
      </el-option>
      <template #empty>
        <div class="user-select-empty">
          {{ emptyText }}
        </div>
      </template>
      <template #footer>
        <div class="user-select-footer">
          <span v-if="loading">加载中…</span>
          <span v-else-if="finished">已加载全部（{{ options.length }}）</span>
          <span v-else>已显示 {{ options.length }} / {{ total }} · 继续下滑自动加载</span>
        </div>
      </template>
    </el-select>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { fetchUsersPage, getUser, listColleges, listRooms, type OrgNode, type UserRow } from '@/api/organization'
import { primaryRoleCode } from '@/utils/roles'
import RoleTag from '@/components/RoleTag.vue'
import { useAuthStore } from '@/stores/auth'

const authStore = useAuthStore()

const props = withDefaults(
  defineProps<{
    modelValue: number | null | undefined
    collegeId?: number | null
    departmentId?: number | null
    placeholder?: string
    disabled?: boolean
    clearable?: boolean
    excludeIds?: number[]
    orgFirst?: boolean
    /** orgFirst 且只选学院未选教研室时，按该角色码收窄候选人（如 COLLEGE_ADMIN）。 */
    collegeRoleCode?: string | null
    /** 选定教研室后，按该角色码收窄候选人（审核授权用 DEPARTMENT_ADMIN）。 */
    departmentRoleCode?: string | null
    /** Phase 54：候选人里**必须包含当前登录人自己**（学院管理员可选自己为负责人）。 */
    includeSelf?: boolean
  }>(),
  {
    collegeId: null,
    departmentId: null,
    placeholder: '',
    disabled: false,
    clearable: true,
    excludeIds: () => [],
    orgFirst: false,
    collegeRoleCode: null,
    departmentRoleCode: null,
    includeSelf: false,
  },
)

const emit = defineEmits<{
  'update:modelValue': [value: number | undefined]
}>()

const keyword = ref('')
const scopeCollegeId = ref<number | null>(props.collegeId ?? null)
const scopeDepartmentId = ref<number | null>(props.departmentId ?? null)
const colleges = ref<OrgNode[]>([])
const rooms = ref<OrgNode[]>([])
const page = ref(1)
const pageSize = 20
const options = ref<UserRow[]>([])
/** 服务端已取回条数（含被 excludeIds 过滤掉的），用于判断是否真的取完。 */
const rawCount = ref(0)
const total = ref(0)
const loading = ref(false)
let debounceTimer: ReturnType<typeof setTimeout> | null = null

const finished = computed(() => total.value > 0 && rawCount.value >= total.value)
const excluded = computed(() => new Set(props.excludeIds))
const emptyText = computed(() => {
  if (props.orgFirst && scopeCollegeId.value && !scopeDepartmentId.value) {
    return '该学院暂无学院管理员，可继续选择教研室后指定教研室管理员'
  }
  if (props.orgFirst && scopeDepartmentId.value) return '该教研室暂无可选管理员'
  return '暂无可选人员'
})

function labelOf(u: UserRow): string {
  const name = u.real_name || u.username
  return u.employee_no ? `${name}（${u.employee_no}）` : name
}

async function doFetch(replace: boolean): Promise<void> {
  loading.value = true
  try {
    const collegeId = props.orgFirst ? scopeCollegeId.value : props.collegeId
    const departmentId = props.orgFirst ? scopeDepartmentId.value : props.departmentId
    const collegeLevelOnly = Boolean(props.orgFirst && collegeId && !departmentId)
    const data = await fetchUsersPage({
      keyword: keyword.value || undefined,
      college_id: collegeId ?? undefined,
      department_id: departmentId ?? undefined,
      // 只选学院：按学院管理员过滤；选定教研室：按教研室管理员过滤。
      role_code: collegeLevelOnly
        ? (props.collegeRoleCode ?? undefined)
        : departmentId
          ? (props.departmentRoleCode ?? undefined)
          : undefined,
      page: page.value,
      page_size: pageSize,
    })
    const items = data.items.filter((item) => !excluded.value.has(item.id))
    total.value = data.total
    rawCount.value = replace ? data.items.length : rawCount.value + data.items.length
    if (replace) {
      options.value = items
    } else {
      const exist = new Set(options.value.map((o) => o.id))
      options.value = [
        ...options.value,
        ...items.filter((i) => !exist.has(i.id)),
      ]
    }
  } catch {
    /* 下拉加载失败不阻塞表单 */
  } finally {
    loading.value = false
  }
}

/**
 * Phase 54：学院管理员手动上传时「负责人」候选必须包含**自己**——
 * 选了某个教研室后列表里只有该室的人，管理员自己会被过滤掉，
 * 因此这里无条件把本人补到候选首位（后端仍会校验组织范围）。
 */
async function ensureSelf(): Promise<void> {
  if (!props.includeSelf) return
  const selfId = authStore.profile.id
  if (selfId == null || excluded.value.has(selfId)) return
  if (options.value.some((o) => o.id === selfId)) return
  try {
    options.value = [await getUser(selfId), ...options.value]
  } catch {
    /* 忽略：取不到本人信息不阻塞下拉 */
  }
}

async function fetchFirst(): Promise<void> {
  page.value = 1
  await doFetch(true)
  await ensureSelf()
}

async function loadMore(): Promise<void> {
  if (finished.value || loading.value) return
  page.value += 1
  await doFetch(false)
}

function onSearch(q: string): void {
  if (debounceTimer) clearTimeout(debounceTimer)
  debounceTimer = setTimeout(() => {
    keyword.value = q
    void fetchFirst().then(() => ensureListFilled())
  }, 300)
}

// ---------------- 下拉滚动到底自动加载（替代「加载更多」按钮） ---------------- //
let scrollEl: HTMLElement | null = null

function onDropdownScroll(): void {
  if (!scrollEl) return
  const { scrollTop, scrollHeight, clientHeight } = scrollEl
  if (scrollHeight - scrollTop - clientHeight < 32) {
    void loadMore()
  }
}

function detachScrollListener(): void {
  if (scrollEl) scrollEl.removeEventListener('scroll', onDropdownScroll)
  scrollEl = null
}

function attachScrollListener(): void {
  detachScrollListener()
  const poppers = Array.from(
    document.querySelectorAll<HTMLElement>('.tams-user-select-popper'),
  )
  const visiblePopper = poppers.find((el) => el.offsetParent !== null) ?? poppers[0]
  const wrap = visiblePopper?.querySelector<HTMLElement>('.el-select-dropdown__wrap')
  if (!wrap) return
  scrollEl = wrap
  wrap.addEventListener('scroll', onDropdownScroll, { passive: true })
}

/** 过滤掉已选人员后列表可能很短，自动再补一页，避免必须滚动才能看到人。 */
async function ensureListFilled(depth = 0): Promise<void> {
  if (depth > 4 || finished.value || loading.value) return
  if (options.value.length >= 10) return
  await loadMore()
  await ensureListFilled(depth + 1)
}

function onVisibleChange(visible: boolean): void {
  if (visible) {
    if (options.value.length === 0) {
      void fetchFirst().then(() => ensureListFilled())
    } else {
      void ensureListFilled()
    }
    // 下拉面板挂载后再绑定滚动监听
    window.setTimeout(attachScrollListener, 0)
  } else {
    detachScrollListener()
  }
}

onBeforeUnmount(detachScrollListener)

async function loadColleges(): Promise<void> {
  if (!props.orgFirst) return
  try {
    colleges.value = await listColleges()
  } catch {
    colleges.value = []
  }
}

async function onCollegeChange(): Promise<void> {
  scopeDepartmentId.value = null
  rooms.value = scopeCollegeId.value ? await listRooms(scopeCollegeId.value) : []
  resetOptions()
}

function onDepartmentChange(): void {
  resetOptions()
}

function resetOptions(): void {
  options.value = []
  rawCount.value = 0
  total.value = 0
  keyword.value = ''
  emit('update:modelValue', undefined)
}

onMounted(async () => {
  await loadColleges()
  if (props.orgFirst && scopeCollegeId.value == null && props.collegeId) {
    scopeCollegeId.value = props.collegeId
  }
  if (props.orgFirst && scopeCollegeId.value != null) {
    try {
      rooms.value = await listRooms(scopeCollegeId.value)
    } catch {
      rooms.value = []
    }
  }
})

async function ensureSelected(): Promise<void> {
  const id = props.modelValue
  if (id == null || excluded.value.has(id)) return
  if (options.value.some((o) => o.id === id)) return
  try {
    const u = await getUser(id)
    if (props.orgFirst) {
      if (!scopeCollegeId.value && u.college_id) {
        scopeCollegeId.value = u.college_id
        rooms.value = await listRooms(u.college_id)
      }
      if (!scopeDepartmentId.value && u.department_id) {
        scopeDepartmentId.value = u.department_id
      }
    }
    options.value = [u, ...options.value]
  } catch {
    /* 忽略 */
  }
}

function onUpdate(val: unknown): void {
  emit('update:modelValue', typeof val === 'number' ? val : undefined)
  void ensureSelected()
}

watch(
  () => [props.collegeId, props.departmentId],
  async () => {
    if (props.orgFirst) {
      // 外部（上级表单）改变组织约束时，同步组织选择并重置已选成员。
      scopeCollegeId.value = props.collegeId ?? null
      scopeDepartmentId.value = props.departmentId ?? null
      rooms.value = scopeCollegeId.value ? await listRooms(scopeCollegeId.value) : []
    }
    options.value = []
    rawCount.value = 0
    total.value = 0
    keyword.value = ''
    void ensureSelected()
  },
)

watch(
  () => props.excludeIds,
  () => {
    options.value = options.value.filter((item) => !excluded.value.has(item.id))
  },
  { deep: true },
)

watch(
  () => props.modelValue,
  () => {
    void ensureSelected()
  },
  { immediate: true },
)
</script>

<style scoped>
.user-select-root {
  width: 100%;
}

.org-select-row {
  display: flex;
  gap: 8px;
  margin-bottom: 8px;
}

.org-select-row :deep(.el-select) {
  flex: 1;
}

.user-select-option {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.user-select-empty {
  padding: 8px 12px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.user-select-footer {
  padding: 6px 8px;
  text-align: center;
  font-size: 12px;
  color: var(--el-text-color-secondary);
  border-top: 1px solid var(--el-border-color-lighter);
}
</style>
