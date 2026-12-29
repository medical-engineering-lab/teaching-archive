<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import type { AxiosError } from 'axios'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  createCollege,
  updateCollege,
  deleteCollege,
  setCollegeStatus,
  createRoom,
  updateRoom,
  deleteRoom,
  setRoomStatus,
} from '@/api/admin'
import {
  listColleges,
  listRooms,
  getOrgPositions,
  replaceOrgPositions,
  type OrgNode,
  type OrgPositionCode,
  type OrgPositionItem,
} from '@/api/organization'
import { useAuthStore } from '@/stores/auth'
import UserSelect from '@/components/UserSelect.vue'
import { notifyError } from '@/utils/notify'
import AppFormDialog from '@/components/AppFormDialog.vue'
import { usePagedRows } from '@/composables/usePagedRows'
import { useClientTableSort } from '@/composables/useTableSort'
import TablePager from '@/components/TablePager.vue'

const props = withDefaults(
  defineProps<{
    initialTab?: 'college' | 'room'
    collegeId?: number | null
    /** Phase 33（追加整改）：教研管理员只做**只读层级浏览**（学院 → 教研室 → 人员），不出现组织架构编辑板块。 */
    readOnlyOrg?: boolean
    /**
     * 2026-11-18（用户裁决）：搜索功能仅超管可见 —— 关键字框（「搜索名称或编码」）随本属性收放。
     * 缺省 false（忘传也不漏搜索）；判据由 OrgPermissionView 的 `isSuperAdmin` 统一下发。
     * 状态筛选（「全部状态」）不是搜索，不受影响。
     */
    showSearch?: boolean
  }>(),
  { initialTab: 'college', collegeId: null, readOnlyOrg: false, showSearch: false },
)
const emit = defineEmits<{
  navigate: [{ type: string; id: number; name: string; parent_id: number | null }]
  changed: []
}>()

const authStore = useAuthStore()
const canManage = computedCanManage()
const canUpdate = authStore.hasPermission('department:update')
const canDelete = authStore.hasPermission('department:delete')

function computedCanManage() {
  // 后端权限码为 department:create（新增组织）
  return authStore.hasPermission('department:create')
}

interface OrgTreeRow extends OrgNode {
  children?: OrgTreeRow[]
}

const colleges = ref<OrgNode[]>([])
const rooms = ref<OrgNode[]>([])
const loading = ref(false)
const keyword = ref('')
const statusFilter = ref<number | undefined>()

const orgTree = computed<OrgTreeRow[]>(() =>
  colleges.value.map((college) => ({
    ...college,
    type: 'COLLEGE' as const,
    children: rooms.value
      .filter((room) => room.parent_id === college.id)
      .map((room) => ({ ...room, type: 'ROOM' as const, children: [] })),
  })),
)

function matchesKeyword(row: OrgTreeRow, text: string): boolean {
  if (!text) return true
  return `${row.name} ${row.code}`.toLowerCase().includes(text)
}

const visibleRows = computed<OrgTreeRow[]>(() => {
  const text = keyword.value.trim().toLowerCase()
  const status = statusFilter.value
  const match = (row: OrgTreeRow) =>
    matchesKeyword(row, text) && (status === undefined || row.status === status)

  const rows: OrgTreeRow[] = []
  for (const college of orgTree.value) {
    const children = (college.children ?? []).filter(match)
    if (match(college)) {
      rows.push({ ...college, children: college.children })
    } else if (children.length) {
      rows.push({ ...college, children })
    }
  }
  return rows
})

/** Phase 348：组织树表列头排序（只重排顶层学院，子节点层级保留；搜索筛选在 visibleRows 已有）。 */
const { onSortChange: onOrgSortChange, sortedRows: sortedVisibleRows } =
  useClientTableSort<OrgTreeRow>(visibleRows)

const collegeCount = computed(() => orgTree.value.length)
const roomCount = computed(() =>
  orgTree.value.reduce((total, college) => total + (college.children?.length ?? 0), 0),
)
const resultCount = computed(() =>
  visibleRows.value.reduce((total, college) => total + 1 + (college.children?.length ?? 0), 0),
)

const focusedCollegeId = computed(() => props.collegeId ?? null)


function rowClassName({ row }: { row: OrgTreeRow }): string {
  return row.type === 'COLLEGE' && row.id === focusedCollegeId.value ? 'org-focus-row' : ''
}

function canWriteRow(row: OrgTreeRow): boolean {
  if (authStore.profile.isSuper) return true
  if (authStore.dataScope === 'COLLEGE') {
    return row.type === 'COLLEGE'
      ? row.id === authStore.profile.collegeId
      : row.parent_id === authStore.profile.collegeId
  }
  if (authStore.dataScope === 'DEPARTMENT') {
    return row.type === 'ROOM' && row.id === authStore.profile.departmentId
  }
  return false
}


async function load(): Promise<void> {
  loading.value = true
  try {
    const [collegeList, roomList] = await Promise.all([listColleges(), listRooms()])
    colleges.value = collegeList
    rooms.value = roomList
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '加载组织失败')
  } finally {
    loading.value = false
  }
}

onMounted(load)

const dialogVisible = ref(false)
const dialogKind = ref<'college' | 'room'>('college')
const editingId = ref<number | null>(null)
const form = reactive({
  name: '',
  code: '',
  college_id: undefined as number | undefined,
  leader_id: undefined as number | undefined,
  description: '',
})

const dialogTitle = computed(() => {
  const action = editingId.value ? '编辑' : '新增'
  return `${action}${dialogKind.value === 'college' ? '学院' : '教研室'}`
})

function openCreate(kind: 'college' | 'room'): void {
  editingId.value = null
  dialogKind.value = kind
  form.name = ''
  form.code = ''
  form.college_id = kind === 'room' ? (props.collegeId ?? undefined) : undefined
  form.leader_id = undefined
  form.description = ''
  dialogVisible.value = true
}

function openEdit(row: OrgTreeRow): void {
  editingId.value = row.id
  dialogKind.value = row.type === 'ROOM' ? 'room' : 'college'
  form.name = row.name
  form.code = row.code
  form.college_id = row.type === 'ROOM' ? (row.parent_id ?? undefined) : undefined
  form.leader_id = row.leader_id ?? undefined
  form.description = row.description ?? ''
  dialogVisible.value = true
}

/** 组织编码规则（Phase 23 阶段四 4.2）：字母开头、2–50 位、字母/数字/下划线/连字符。 */
const ORG_CODE_PATTERN = /^[A-Za-z][A-Za-z0-9_-]{1,49}$/

async function submit(): Promise<void> {
  if (!form.name.trim()) {
    ElMessage.warning('请填写名称')
    return
  }
  if (!ORG_CODE_PATTERN.test(form.code.trim())) {
    ElMessage.warning('编码须以字母开头，2–50 位，仅限字母、数字、下划线或连字符（如 C-JX-01）')
    return
  }
  if (dialogKind.value === 'room' && !form.college_id) {
    ElMessage.warning('请选择所属学院')
    return
  }
  try {
    if (dialogKind.value === 'college') {
      const payload = {
        name: form.name,
        code: form.code,
        leader_id: form.leader_id ?? null,
        description: form.description || null,
      }
      if (editingId.value) await updateCollege(editingId.value, payload)
      else await createCollege(payload)
    } else if (editingId.value) {
      await updateRoom(editingId.value, {
        name: form.name,
        code: form.code,
        college_id: form.college_id,
        leader_id: form.leader_id ?? null,
        description: form.description || null,
      })
    } else {
      await createRoom({
        college_id: form.college_id!,
        name: form.name,
        code: form.code,
        leader_id: form.leader_id ?? null,
        description: form.description || null,
      })
    }
    ElMessage.success('已保存')
    emit('changed')
    dialogVisible.value = false
    await load()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '保存失败')
  }
}

async function onDelete(row: OrgTreeRow): Promise<void> {
  const kind = row.type === 'COLLEGE' ? '学院' : '教研室'
  await ElMessageBox.confirm(
    `确认删除${kind}「${row.name}」？有引用时会被后端拒绝。`,
    '删除确认',
    { type: 'warning' },
  )
  try {
    if (row.type === 'COLLEGE') await deleteCollege(row.id)
    else await deleteRoom(row.id)
    ElMessage.success('已删除')
    emit('changed')
    await load()
  } catch (err) {
    // 409：后端返回引用明细（下级组织/人员/档案/任务/年度要求），逐项提示
    const envelope = (err as AxiosError<{ data?: { references?: Record<string, number> } }>)
      .response?.data
    const refs = envelope?.data?.references
    const labels: Record<string, string> = {
      children: '下级组织',
      users: '人员',
      archives: '档案',
      tasks: '任务',
      requirements: '年度要求',
      annual_requirements: '年度要求',
    }
    const detail = refs
      ? Object.entries(refs)
          .filter(([, value]) => value > 0)
          .map(([key, value]) => `${labels[key] ?? key} ${value} 个`)
          .join('、')
      : ''
    notifyError(
      detail
        ? `无法删除「${row.name}」：仍被 ${detail} 引用，请先处理后再删除`
        : err instanceof Error
          ? err.message
          : '删除失败',
    )
  }
}

async function toggleStatus(row: OrgTreeRow): Promise<void> {
  const next = row.status === 1 ? 0 : 1
  try {
    if (row.type === 'COLLEGE') await setCollegeStatus(row.id, next)
    else await setRoomStatus(row.id, next)
    ElMessage.success(next === 1 ? '已启用' : '已停用')
    emit('changed')
    await load()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '状态更新失败')
  }
}

function navigateRow(row: OrgTreeRow): void {
  emit('navigate', {
    type: row.type,
    id: row.id,
    name: row.name,
    parent_id: row.parent_id ?? null,
  })
}

function handleRowCommand(command: unknown, row: OrgTreeRow): void {
  switch (String(command)) {
    case 'view':
      navigateRow(row)
      break
    case 'create-room':
      openCreate('room')
      form.college_id = row.id
      break
    case 'edit':
      openEdit(row)
      break
    case 'positions':
      void openPositions(row)
      break
    case 'toggle':
      void toggleStatus(row)
      break
    case 'delete':
      void onDelete(row)
      break
  }
}

// ------------------------------ 岗位（Phase 23 阶段四 4.2b）------------- //
const POSITION_LABELS: Record<OrgPositionCode, string> = {
  FILLER: '填报人',
  REVIEWER1: '初审人',
  REVIEWER2: '复审人',
}
const POSITION_OPTIONS: OrgPositionCode[] = ['FILLER', 'REVIEWER1', 'REVIEWER2']

interface PosRow {
  position: OrgPositionCode
  user_id: number | undefined
  is_agent: boolean
  remark: string
}

const posVisible = ref(false)
const posNode = ref<OrgNode | null>(null)
const posRows = ref<PosRow[]>([])
const { page: posPage, pageRows: posPageRows } = usePagedRows(posRows)
const posLoading = ref(false)
const posSaving = ref(false)

async function openPositions(row: OrgTreeRow): Promise<void> {
  posNode.value = row
  posVisible.value = true
  posLoading.value = true
  try {
    const items = await getOrgPositions(row.id)
    posRows.value = items.map((item) => ({
      position: item.position,
      user_id: item.user_id,
      is_agent: item.is_agent,
      remark: item.remark ?? '',
    }))
  } catch (err) {
    posRows.value = []
    notifyError(err instanceof Error ? err.message : '加载岗位失败')
  } finally {
    posLoading.value = false
  }
}

function addPosRow(): void {
  posRows.value.push({ position: 'FILLER', user_id: undefined, is_agent: false, remark: '' })
}

function removePosRow(index: number): void {
  posRows.value.splice(index, 1)
}

async function savePositions(): Promise<void> {
  if (!posNode.value) return
  const items: OrgPositionItem[] = posRows.value.map((row) => ({
    position: row.position,
    user_id: row.user_id as number,
    is_agent: row.is_agent,
    remark: row.remark || null,
  }))
  if (items.some((item) => !item.user_id)) {
    ElMessage.warning('每行都要选择人员')
    return
  }
  posSaving.value = true
  try {
    await replaceOrgPositions(posNode.value.id, items)
    ElMessage.success('岗位已保存')
    posVisible.value = false
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '保存失败')
  } finally {
    posSaving.value = false
  }
}

/** Phase 60 / P2-2：供父级（组织与人员）实时刷新调用 —— 只重拉数据，不重建组件。 */
defineExpose({ reload: load })
</script>

<template>
  <div class="org-workbench">
    <div class="org-head">
      <div>
        <div class="org-title">组织架构</div>
        <div class="org-subtitle">学院下展开教研室；点击名称可查看下级或人员</div>
      </div>
      <div class="org-actions">
        <span v-if="readOnlyOrg" class="org-readonly-tip">只读浏览（无组织架构编辑权限）</span>
        <el-button
          v-if="authStore.profile.isSuper && !readOnlyOrg"
          type="primary"
          @click="openCreate('college')"
        >
          新增学院
        </el-button>
        <el-button v-if="canManage && !readOnlyOrg" @click="openCreate('room')">新增教研室</el-button>

      </div>
    </div>

    <div class="org-filterbar">
      <el-input
        v-if="showSearch"
        v-model="keyword"
        clearable
        placeholder="搜索名称或编码"
        class="org-search"
      />
      <el-select v-model="statusFilter" clearable placeholder="全部状态" class="org-status">
        <el-option label="启用" :value="1" />
        <el-option label="停用" :value="0" />
      </el-select>
      <span class="org-summary">
        共 {{ collegeCount }} 个学院 · {{ roomCount }} 个教研室
        <template v-if="resultCount !== collegeCount + roomCount">（当前显示 {{ resultCount }} 条）</template>
      </span>
    </div>

    <el-table
      v-loading="loading"
      :data="sortedVisibleRows"
      row-key="id"
      default-expand-all
      :row-class-name="rowClassName"
      stripe
      class="org-table"
      @sort-change="onOrgSortChange"
    >
      <el-table-column prop="name" label="名称" min-width="280" sortable="custom">
        <template #default="{ row }">
          <div class="org-name-cell">
            <span class="org-type-mark" :class="row.type === 'COLLEGE' ? 'is-college' : 'is-room'">
              {{ row.type === 'COLLEGE' ? '院' : '室' }}
            </span>
            <div class="org-name-main">
              <el-button link type="primary" class="org-name-button" @click.stop="navigateRow(row)">
                {{ row.name }}
              </el-button>

            </div>
          </div>
        </template>
      </el-table-column>

      <el-table-column prop="code" label="编码" min-width="150" sortable="custom" />
      <el-table-column prop="leader_name" label="负责人" min-width="130" sortable="custom">
        <template #default="{ row }">{{ row.leader_name || '-' }}</template>
      </el-table-column>
      <el-table-column prop="status" label="状态" width="90" sortable="custom">
        <template #default="{ row }">
          <el-tag size="small" effect="light" :type="row.status === 1 ? 'success' : 'info'">
            {{ row.status === 1 ? '启用' : '停用' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column
        v-if="!readOnlyOrg && (canUpdate || canDelete || canManage)"
        label="操作"
        width="250"
        fixed="right"
      >
        <template #default="{ row }">
          <el-button v-if="canUpdate && canWriteRow(row)" link type="primary" @click.stop="openEdit(row)">编辑</el-button>
          <el-button v-if="canUpdate && canWriteRow(row)" link type="primary" @click.stop="openPositions(row)">岗位</el-button>
          <el-button
            v-if="canDelete && canWriteRow(row) && (row.type === 'ROOM' || authStore.profile.isSuper)"
            link
            type="danger"
            @click.stop="onDelete(row)"
          >
            删除
          </el-button>
          <el-dropdown trigger="click" @command="handleRowCommand($event, row)">
            <el-button link type="primary">更多 <span class="org-caret">⌄</span></el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="view">
                  {{ row.type === 'COLLEGE' ? '查看下级' : '查看人员' }}
                </el-dropdown-item>
                <el-dropdown-item
                  v-if="canManage && row.type === 'COLLEGE' && canWriteRow(row)"
                  command="create-room"
                  divided
                >
                  新增教研室
                </el-dropdown-item>
                <el-dropdown-item v-if="canUpdate && canWriteRow(row)" command="toggle" divided>
                  {{ row.status === 1 ? '停用' : '启用' }}
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty description="没有符合条件的组织" :image-size="72" />
      </template>
    </el-table>

    <AppFormDialog v-model="dialogVisible" :title="dialogTitle" width="540px" append-to-body>
      <el-form label-width="90px">
        <el-form-item v-if="dialogKind === 'room'" label="所属学院" required>
          <el-select v-model="form.college_id" placeholder="请选择学院" style="width: 100%">
            <el-option
              v-for="item in colleges"
              :key="item.id"
              :label="item.name"
              :value="item.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="名称" required>
          <el-input v-model="form.name" maxlength="100" placeholder="例如：计算机应用教研室" />
        </el-form-item>
        <el-form-item label="编码" required>
          <el-input
            v-model="form.code"
            maxlength="50"
            placeholder="字母开头，2–50 位，如 C-JX-01"
          />
        </el-form-item>
        <el-form-item label="负责人">
          <UserSelect v-model="form.leader_id" clearable style="width: 100%" />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="form.description" type="textarea" :rows="2" maxlength="2000" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" @click="submit">保存</el-button>
      </template>
    </AppFormDialog>

    <!-- 岗位（Phase 23 阶段四 4.2b）：声明性元数据，审核人实际来源仍是 review_grant -->
    <AppFormDialog v-model="posVisible" :title="`${posNode?.name ?? ''} · 岗位`" width="640px" append-to-body>
      <el-alert
        type="info"
        :closable="false"
        show-icon
        title="岗位为声明性信息（填报人/初审人/复审人）；审核人实际来源仍是审核授权"
        class="mb8"
      />
      <el-table v-loading="posLoading" :data="posPageRows" size="small" border>
        <el-table-column label="岗位" width="130">
          <template #default="{ row }">
            <el-select v-model="row.position" size="small">
              <el-option
                v-for="code in POSITION_OPTIONS"
                :key="code"
                :label="POSITION_LABELS[code]"
                :value="code"
              />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="人员" min-width="180">
          <template #default="{ row }">
            <UserSelect v-model="row.user_id" clearable />
          </template>
        </el-table-column>
        <el-table-column label="代理" width="70">
          <template #default="{ row }">
            <el-checkbox v-model="row.is_agent" />
          </template>
        </el-table-column>
        <el-table-column label="备注" min-width="140">
          <template #default="{ row }">
            <el-input v-model="row.remark" size="small" maxlength="255" />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="70">
          <template #default="{ row }">
            <el-button link type="danger" @click="removePosRow(posRows.indexOf(row))">移除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <TablePager v-model:page="posPage" :total="posRows.length" />
      <el-button class="mt8" @click="addPosRow">添加一行</el-button>
      <template #footer>
        <el-button @click="posVisible = false">取消</el-button>
        <el-button type="primary" :loading="posSaving" @click="savePositions">保存</el-button>
      </template>
    </AppFormDialog>
  </div>
</template>

<style scoped>
.org-workbench {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

.org-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.org-title {
  color: #1f2d3d;
  font-size: 18px;
  font-weight: 600;
  line-height: 28px;
}

.org-subtitle {
  margin-top: 2px;
  color: #909399;
  font-size: 13px;
}

.org-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 4px;
}

.org-readonly-tip {
  margin-right: 8px;
  font-size: 12px;
  color: #909399;
}

.org-filterbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  background: #fafcff;
}

.org-search {
  width: 260px;
}

.org-status {
  width: 130px;
}

.org-summary {
  margin-left: auto;
  color: #909399;
  font-size: 13px;
}

.org-table {
  width: 100%;
}

.org-name-cell {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.org-type-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 28px;
  width: 28px;
  height: 28px;
  border-radius: 7px;
  font-size: 12px;
  font-weight: 600;
}

.org-type-mark.is-college {
  color: #1d64c1;
  background: #e8f1ff;
}

.org-type-mark.is-room {
  color: #5b6b7f;
  background: #eef2f6;
}

.org-name-main {
  min-width: 0;
}

.org-name-button {
  padding: 0;
  font-weight: 500;
}


.org-caret {
  margin-left: 2px;
  font-size: 14px;
}

:deep(.el-table .cell) {
  line-height: 22px;
}

:deep(.org-focus-row > td.el-table__cell) {
  background: #ecf5ff !important;
}

.mb8 {
  margin-bottom: 8px;
}

.mt8 {
  margin-top: 8px;
}

@media (max-width: 900px) {
  .org-head {
    flex-direction: column;
  }

  .org-actions {
    justify-content: flex-start;
  }

  .org-search {
    width: 100%;
  }

  .org-summary {
    width: 100%;
    margin-left: 0;
  }
}
</style>