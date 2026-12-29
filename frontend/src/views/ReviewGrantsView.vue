<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  createReviewGrantsBatch,
  listReviewGrants,
  replaceUserReviewRights,
  revokeReviewGrant,
  updateReviewGrant,
  type ReviewGrant,
  type ReviewScopeLevel,
} from '@/api/reviewGrants'
import { getUser, listColleges, listRooms, type OrgNode } from '@/api/organization'
import { useAuthStore } from '@/stores/auth'
import UserSelect from '@/components/UserSelect.vue'
import RoleTag from '@/components/RoleTag.vue'
import { notifyError } from '@/utils/notify'
import { debouncedRefresh, onRealtime, onRealtimeReady } from '@/utils/realtime'
import AppFormDialog from '@/components/AppFormDialog.vue'
import { usePagedRows } from '@/composables/usePagedRows'
import { filterRowsByKeyword, useClientTableSort } from '@/composables/useTableSort'
import TablePager from '@/components/TablePager.vue'

const authStore = useAuthStore()
const canManage = computed(() => authStore.hasPermission('review:grant:manage'))

const SCOPE_LABELS: Record<ReviewScopeLevel, string> = {
  COLLEGE_ADMIN: '学院（只审教研室管理员）',
  ROOM_TEACHER: '教研室（审教师）',
}

const loading = ref(false)
const grants = ref<ReviewGrant[]>([])
const colleges = ref<OrgNode[]>([])

interface CollegeScopeEntry {
  collegeId: number
  collegeName: string
  collegeLevel: boolean
  rooms: string[]
}

/** 2026-10-02：审核范围展示标签。学院标签只在**真的配了学院层授权**时出现，
 *  否则「只审指定教研室教师」的配置会被误显示成「学院：xxx」。 */
interface ScopeTag {
  key: string
  kind: 'college' | 'rooms'
  text: string
}

interface ReviewerGroup {
  userId: number
  name: string
  role: string | null
  grants: ReviewGrant[]
  /** 2026-10-01：允许一位审核人挂多个学院，按学院分组展示。 */
  collegeEntries: CollegeScopeEntry[]
  /** 2026-10-02：由 collegeEntries 派生的展示标签（区分学院层 / 教研室层）。 */
  scopeTags: ScopeTag[]
  active: boolean
}

const reviewerGroups = computed<ReviewerGroup[]>(() => {
  const map = new Map<number, ReviewerGroup>()
  for (const grant of grants.value) {
    let group = map.get(grant.grantee_user_id)
    if (!group) {
      group = {
        userId: grant.grantee_user_id,
        name: grant.grantee_name ?? String(grant.grantee_user_id),
        role: grant.grantee_role ?? null,
        grants: [],
        collegeEntries: [],
        scopeTags: [],
        active: false,
      }
      map.set(grant.grantee_user_id, group)
    }
    if (!group.role && grant.grantee_role) group.role = grant.grantee_role
    group.grants.push(grant)
    group.active = group.active || grant.status === 1

    const collegeId =
      grant.scope_level === 'COLLEGE_ADMIN' ? grant.org_id : (grant.parent_org_id ?? grant.org_id)
    let entry = group.collegeEntries.find((e) => e.collegeId === collegeId)
    if (!entry) {
      entry = {
        collegeId,
        collegeName:
          colleges.value.find((c) => c.id === collegeId)?.name ??
          (grant.scope_level === 'COLLEGE_ADMIN' ? grant.org_name ?? String(collegeId) : `学院 ${collegeId}`),
        collegeLevel: false,
        rooms: [],
      }
      group.collegeEntries.push(entry)
    }
    // 历史授权（2010 迁移前的 scope_level 为空）按组织节点类型兜底判断
    const collegeLevel =
      grant.scope_level === 'COLLEGE_ADMIN' ||
      (grant.scope_level === null && grant.org_type === 'COLLEGE')
    if (collegeLevel) {
      entry.collegeLevel = true
    } else {
      entry.rooms.push(grant.org_name ?? String(grant.org_id))
    }
  }
  const groups = [...map.values()]
  for (const group of groups) {
    group.scopeTags = buildScopeTags(group)
  }
  return groups
})

/** Phase 348：审核授权表全量排序 + 搜索后再分页切片。 */
const { onSortChange: onGrantSortChange, sortedRows: sortedGrantGroups } =
  useClientTableSort<ReviewerGroup>(reviewerGroups, {
    sortKeyOf: (prop) =>
      prop === 'name'
        ? (row) => row.name
        : prop === 'active'
          ? (row) => row.active
          : undefined,
  })
const grantKeyword = ref('')
const filteredGrantGroups = computed(() =>
  filterRowsByKeyword(sortedGrantGroups.value, grantKeyword.value, ['name']),
)
const { page: grantsPage, pageRows: grantPageRows } = usePagedRows(
  () => filteredGrantGroups.value,
)

/** 按学院层 / 教研室层分别出标签：学院层标签只在确有学院层授权时出现。 */
function buildScopeTags(group: ReviewerGroup): ScopeTag[] {
  const tags: ScopeTag[] = []
  for (const entry of group.collegeEntries) {
    if (entry.collegeLevel) {
      tags.push({
        key: `college-${entry.collegeId}`,
        kind: 'college',
        text: `学院：${entry.collegeName}（审全院教研室管理员）`,
      })
    }
    if (entry.rooms.length) {
      tags.push({
        key: `rooms-${entry.collegeId}`,
        kind: 'rooms',
        text: `${entry.collegeName} 教研室：${entry.rooms.join('、')}`,
      })
    }
  }
  return tags
}

const existingReviewerIds = computed(() => [...new Set(grants.value.map((item) => item.grantee_user_id))])

/** 编辑态回显当前审核人所属组织：学院 / 教研室。 */
async function loadEditingUserOrg(userId: number): Promise<void> {
  editingUserOrg.value = ''
  try {
    const u = await getUser(userId)
    const collegeName = colleges.value.find((c) => c.id === u.college_id)?.name ?? null
    let roomName: string | null = null
    if (u.college_id && u.department_id) {
      const rooms = await listRooms(u.college_id)
      roomName = rooms.find((r) => r.id === u.department_id)?.name ?? null
    }
    const parts: string[] = []
    if (collegeName) parts.push(`学院：${collegeName}`)
    if (roomName) parts.push(`教研室：${roomName}`)
    editingUserOrg.value = parts.join(' · ')
  } catch {
    editingUserOrg.value = ''
  }
}

async function loadGrants(): Promise<void> {
  loading.value = true
  try {
    grants.value = await listReviewGrants()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '加载审核配置失败')
  } finally {
    loading.value = false
  }
}

async function loadColleges(): Promise<void> {
  try {
    colleges.value = await listColleges()
  } catch {
    colleges.value = []
  }
}


/**
 * Phase 60 / P2-1：审核授权实时刷新。
 *
 * 授权变更影响「谁能审」——本组织管理员打开着的页面要立刻反映变化；
 * 只重拉授权清单（`loadGrants()`），不动正在编辑的弹窗状态。
 */
const scheduleReload = debouncedRefresh(() => {
  void loadGrants()
})

let offGrants: (() => void) | null = null
let offReady: (() => void) | null = null

onMounted(() => {
  void Promise.all([loadGrants(), loadColleges()])
  offGrants = onRealtime('review-grants', scheduleReload)
  offReady = onRealtimeReady(scheduleReload)
})

onBeforeUnmount(() => {
  offGrants?.()
  offReady?.()
  scheduleReload.cancel()
})

const dialogVisible = ref(false)
const editingId = ref<number | null>(null)
const editingScopeText = ref('')
/** 编辑态回显：先组织、后成员。 */
const editingUserOrg = ref('')
const saving = ref(false)
/** 一个学院块：该审核人在这个学院下的审核范围。 */
interface CollegeBlock {
  key: number
  college_id: number | undefined
  scope_mode: 'COLLEGE' | 'ROOM' | 'BOTH'
  department_ids: number[]
  rooms: OrgNode[]
  /** 编辑时该学院原有的授权 id（用于计算需要撤销的学院） */
  existing_grant_ids: number[]
}

let blockSeq = 0
function newBlock(collegeId?: number): CollegeBlock {
  blockSeq += 1
  return {
    key: blockSeq,
    college_id: collegeId,
    // 2026-10-02：新增默认「只审指定教研室的教师」（ROOM）。
    // 原先默认 COLLEGE，选完学院手滑直接保存就会静默多出一条学院层授权，
    // 导致该审核人把所有教研室管理员的提交都收走。ROOM 必须显式勾选教研室，
    // 保存时前端还会校验「至少选一个教研室」，更难误配。
    scope_mode: 'ROOM',
    department_ids: [],
    rooms: [],
    existing_grant_ids: [],
  }
}

const form = reactive({
  grantee_user_id: undefined as number | undefined,
  blocks: [newBlock()] as CollegeBlock[],
  can_reject: true,
  effective_from: null as string | null,
  effective_to: null as string | null,
  status: 1,
  remark: '',
})

/** 某学院块可选教研室：该学院下的教研室 + 该审核人在此学院已有的（避免回显成 id）。 */
function roomOptionsOf(block: CollegeBlock) {
  const map = new Map<number, { id: number; name: string }>()
  block.rooms.forEach((item) => map.set(item.id, { id: item.id, name: item.name }))
  grants.value.forEach((g) => {
    if (g.grantee_user_id !== form.grantee_user_id) return
    if (g.scope_level !== 'ROOM_TEACHER') return
    if (g.parent_org_id !== block.college_id) return
    if (!map.has(g.org_id)) {
      map.set(g.org_id, { id: g.org_id, name: g.org_name ?? `组织 ${g.org_id}` })
    }
  })
  return [...map.values()]
}

async function loadBlockRooms(block: CollegeBlock): Promise<void> {
  block.rooms = block.college_id ? await listRooms(block.college_id) : []
}

async function onBlockCollegeChange(block: CollegeBlock): Promise<void> {
  block.department_ids = []
  await loadBlockRooms(block)
}

function addBlock(): void {
  form.blocks.push(newBlock())
}

function removeBlock(index: number): void {
  if (form.blocks.length <= 1) {
    ElMessage.warning('至少保留一个学院配置')
    return
  }
  form.blocks.splice(index, 1)
}

function collegeNameOf(collegeId?: number): string {
  return colleges.value.find((item) => item.id === collegeId)?.name ?? '所选学院'
}

const editingUser = computed(() => {
  const userId = form.grantee_user_id
  if (!userId) return null
  const hit = grants.value.find((g) => g.grantee_user_id === userId)
  return hit ? { name: hit.grantee_name ?? String(userId), role: hit.grantee_role ?? null } : null
})

/** 整单小结：这位审核人都会审什么。 */
const scopeSummary = computed(() =>
  form.blocks
    .map((b) => {
      const parts: string[] = []
      if (b.scope_mode === 'COLLEGE' || b.scope_mode === 'BOTH') {
        parts.push(`「${collegeNameOf(b.college_id)}」所有教研室管理员`)
      }
      if ((b.scope_mode === 'ROOM' || b.scope_mode === 'BOTH') && b.department_ids.length) {
        const names = roomOptionsOf(b)
          .filter((r) => b.department_ids.includes(r.id))
          .map((r) => r.name)
          .join('、')
        parts.push(`${names} 的教师`)
      }
      return parts.join(' + ')
    })
    .filter(Boolean)
    .join('；'),
)

function resetForm(): void {
  editingScopeText.value = ''
  editingUserOrg.value = ''
  form.grantee_user_id = undefined
  form.blocks = [newBlock()]
  form.can_reject = true
  form.effective_from = null
  form.effective_to = null
  form.status = 1
  form.remark = ''
}

function openCreate(): void {
  editingId.value = null
  resetForm()
  dialogVisible.value = true
}

async function openEdit(row: ReviewGrant): Promise<void> {
  editingId.value = row.id
  resetForm()
  form.grantee_user_id = row.grantee_user_id
  void loadEditingUserOrg(row.grantee_user_id)
  const sameUser = grants.value.filter((item) => item.grantee_user_id === row.grantee_user_id)

  // 按学院分组：该用户在每个学院下的 (学院层级? / 教研室层级列表)
  const byCollege = new Map<number, { collegeGrant?: ReviewGrant; roomGrants: ReviewGrant[] }>()
  for (const g of sameUser) {
    const collegeId = g.scope_level === 'COLLEGE_ADMIN' ? g.org_id : g.parent_org_id ?? g.org_id
    const entry = byCollege.get(collegeId) ?? { roomGrants: [] }
    if (g.scope_level === 'COLLEGE_ADMIN') entry.collegeGrant = g
    else entry.roomGrants.push(g)
    byCollege.set(collegeId, entry)
  }

  const blocks: CollegeBlock[] = []
  for (const [collegeId, entry] of byCollege) {
    const block = newBlock(collegeId)
    block.department_ids = entry.roomGrants.map((g) => g.org_id)
    block.existing_grant_ids = [
      ...(entry.collegeGrant ? [entry.collegeGrant.id] : []),
      ...entry.roomGrants.map((g) => g.id),
    ]
    block.scope_mode = entry.collegeGrant
      ? (block.department_ids.length ? 'BOTH' : 'COLLEGE')
      : 'ROOM'
    blocks.push(block)
  }
  form.blocks = blocks.length ? blocks : [newBlock()]
  for (const block of form.blocks) {
    await loadBlockRooms(block)
  }
  form.can_reject = row.can_reject
  form.effective_from = row.effective_from
  form.effective_to = row.effective_to
  form.status = row.status
  form.remark = row.remark ?? ''
  editingScopeText.value = sameUser.map((g) => `${scopeLabel(g)} / ${g.org_name ?? g.org_id}`).join('；')
  dialogVisible.value = true
}

async function submit(): Promise<void> {
  if (!form.grantee_user_id) {
    ElMessage.warning('请选择审核人')
    return
  }
  const blocks = form.blocks.filter((b) => b.college_id)
  if (blocks.length === 0) {
    ElMessage.warning('请至少选择一个学院')
    return
  }
  const dup = new Set<number>()
  for (const block of blocks) {
    const collegeId = block.college_id as number
    if (dup.has(collegeId)) {
      ElMessage.warning(`「${collegeNameOf(collegeId)}」重复配置了，请合并为一个学院块`)
      return
    }
    dup.add(collegeId)
    if (
      (block.scope_mode === 'ROOM' || block.scope_mode === 'BOTH') &&
      block.department_ids.length === 0
    ) {
      ElMessage.warning(`「${collegeNameOf(collegeId)}」选择了审教师，请至少选一个教研室`)
      return
    }
  }

  saving.value = true
  try {
    const userId = form.grantee_user_id as number
    const newCollegeIds = new Set(blocks.map((b) => b.college_id as number))

    if (editingId.value) {
      // 2026-10-01：允许一位审核人持有**多个学院**的审核权。
      // 保存时：删掉本次不再保留的学院 → 其余学院按新范围 replace 覆盖。
      const stale = grants.value.filter((g) => {
        if (g.grantee_user_id !== userId) return false
        const collegeId = g.scope_level === 'COLLEGE_ADMIN' ? g.org_id : g.parent_org_id ?? g.org_id
        return !newCollegeIds.has(collegeId)
      })
      for (const g of stale) {
        await revokeReviewGrant(g.id)
      }
      const touchedGrantIds: number[] = []
      for (const block of blocks) {
        const created = await replaceUserReviewRights(userId, {
          college_id: block.college_id as number,
          college_admin: block.scope_mode === 'COLLEGE' || block.scope_mode === 'BOTH',
          department_ids:
            block.scope_mode === 'ROOM' || block.scope_mode === 'BOTH' ? block.department_ids : [],
          can_reject: form.can_reject,
          effective_from: form.effective_from,
          effective_to: form.effective_to,
          remark: form.remark,
        })
        touchedGrantIds.push(...created.map((g) => g.id))
      }
      // 统一状态（暂停/启用）
      if (form.status !== 1) {
        for (const gid of touchedGrantIds) {
          await updateReviewGrant(gid, { status: form.status })
        }
      }
      ElMessage.success('审核配置已更新')
    } else {
      let count = 0
      const createdIds: number[] = []
      for (const block of blocks) {
        const base = {
          grantee_user_id: userId,
          college_id: block.college_id as number,
          can_reject: form.can_reject,
          effective_from: form.effective_from,
          effective_to: form.effective_to,
          remark: form.remark,
        }
        if (block.scope_mode === 'COLLEGE' || block.scope_mode === 'BOTH') {
          const created = await createReviewGrantsBatch({
            ...base,
            scope_level: 'COLLEGE_ADMIN',
            department_ids: [],
          })
          count += created.length
          createdIds.push(...created.map((g) => g.id))
        }
        if (block.scope_mode === 'ROOM' || block.scope_mode === 'BOTH') {
          const created = await createReviewGrantsBatch({
            ...base,
            scope_level: 'ROOM_TEACHER',
            department_ids: block.department_ids,
          })
          count += created.length
          createdIds.push(...created.map((g) => g.id))
        }
      }
      if (form.status !== 1) {
        for (const gid of createdIds) {
          await updateReviewGrant(gid, { status: form.status })
        }
      }
      ElMessage.success(`已新增 ${count} 条审核配置`)
    }
    dialogVisible.value = false
    await loadGrants()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '保存失败')
  } finally {
    saving.value = false
  }
}

async function onRevokeGroup(group: ReviewerGroup): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确认删除「${group.name}」的全部审核权限？`,
      '删除审核权限',
      { type: 'warning' },
    )
    await Promise.all(group.grants.map((item) => revokeReviewGrant(item.id)))
    ElMessage.success('已删除')
    await loadGrants()
  } catch (err) {
    if (err !== 'cancel' && err !== 'close') {
      notifyError(err instanceof Error ? err.message : '删除失败')
    }
  }
}

function scopeLabel(row: ReviewGrant): string {
  return row.scope_level ? SCOPE_LABELS[row.scope_level] : '历史配置'
}
</script>

<template>
  <el-card shadow="never" class="tams-card">
    <template #header>
      <div class="header-row">
        <span>审核配置</span>
        <el-button v-if="canManage" type="primary" size="small" @click="openCreate">新增配置</el-button>
      </div>
    </template>
    <el-alert
      type="info"
      :closable="false"
      show-icon
      title="学院配置只审教研室管理员；教研室配置审该室教师（该室未配置时教师提交上溯学院审核）。院系管理员与超管提交免审直通；未配置任何授权的范围直接归档、无需审核。同一条授权同时管：任务项、手动上传归档、档案修改、档案删除。"
      style="margin-bottom: 12px"
    />
    <div class="grant-toolbar">
      <el-input
        v-model="grantKeyword"
        clearable
        size="small"
        placeholder="搜索审核人"
        style="width: 220px"
      />
      <span class="grant-count">共 {{ filteredGrantGroups.length }} 人</span>
    </div>
    <el-table
      v-loading="loading"
      :data="grantPageRows"
      border
      size="small"
      @sort-change="onGrantSortChange"
    >
      <el-table-column prop="name" label="审核人" width="180" sortable="custom">
        <template #default="{ row }">
          <span class="person-cell">
            {{ row.name }}
            <RoleTag :role="row.role" />
          </span>
        </template>
      </el-table-column>
      <el-table-column label="审核范围" min-width="360">
        <template #default="{ row }">
          <div class="scope-tags">
            <el-tag
              v-for="tag in row.scopeTags"
              :key="tag.key"
              size="small"
              :type="tag.kind === 'college' ? 'success' : 'primary'"
            >
              {{ tag.text }}
            </el-tag>
            <span v-if="!row.scopeTags.length" class="scope-empty">
              （未配置具体范围，该院任何提交都走免审直通）
            </span>
          </div>
        </template>
      </el-table-column>
      <el-table-column prop="active" label="状态" width="90" sortable="custom">
        <template #default="{ row }">
          <el-tag size="small" :type="row.active ? 'success' : 'info'">
            {{ row.active ? '启用' : '停用' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column v-if="canManage" label="操作" width="140" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openEdit(row.grants[0])">编辑</el-button>
          <el-button link type="danger" @click="onRevokeGroup(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>
    <TablePager v-model:page="grantsPage" :total="filteredGrantGroups.length" />
  </el-card>

  <AppFormDialog v-model="dialogVisible" :title="editingId ? '编辑审核配置' : '新增审核配置'" width="640px">
    <el-form label-width="100px">
      <el-form-item label="审核人" required>
        <UserSelect
          v-if="!editingId"
          v-model="form.grantee_user_id"
          clearable
          org-first
          college-role-code="COLLEGE_ADMIN"
          department-role-code="DEPARTMENT_ADMIN"
          :exclude-ids="existingReviewerIds"
          style="width: 100%"
        />
        <div v-else class="edit-reviewer">
          <div v-if="editingUserOrg" class="hint">{{ editingUserOrg }}</div>
          <span class="person-cell">
            {{ editingUser?.name ?? form.grantee_user_id }}
            <RoleTag :role="editingUser?.role" />
          </span>
        </div>
        <span v-if="!editingId" class="hint">
          审核人只能是学院管理员或教研室管理员：只选学院时列出该学院管理员，选定教研室后列出该室教研室管理员。
        </span>
      </el-form-item>
      <el-divider content-position="left">审核范围（可配置多个学院）</el-divider>
      <div v-for="(block, index) in form.blocks" :key="block.key" class="college-block">
        <div class="college-block-head">
          <span class="college-block-title">学院 {{ index + 1 }}</span>
          <el-button
            v-if="form.blocks.length > 1"
            link
            type="danger"
            size="small"
            @click="removeBlock(index)"
          >
            删除本院配置
          </el-button>
        </div>
        <el-form-item label="学院" required>
          <el-select
            v-model="block.college_id"
            filterable
            placeholder="选择学院"
            style="width: 100%"
            @change="onBlockCollegeChange(block)"
          >
            <el-option v-for="item in colleges" :key="item.id" :label="item.name" :value="item.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="这个人审谁">
          <el-radio-group v-model="block.scope_mode">
            <el-radio value="COLLEGE">只审「{{ collegeNameOf(block.college_id) }}」的教研室管理员</el-radio>
            <el-radio value="ROOM">只审指定教研室的教师</el-radio>
            <el-radio value="BOTH">两者都审</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="block.scope_mode !== 'COLLEGE'" label="审核教研室">
          <el-select
            v-model="block.department_ids"
            multiple
            filterable
            placeholder="选择教研室（可多选）"
            style="width: 100%"
          >
            <el-option
              v-for="item in roomOptionsOf(block)"
              :key="item.id"
              :label="item.name"
              :value="item.id"
            />
          </el-select>
          <span v-if="block.department_ids.length === 0" class="hint">至少选择一个教研室</span>
        </el-form-item>
      </div>
      <el-form-item>
        <el-button type="primary" plain size="small" @click="addBlock">+ 新增学院</el-button>
        <span class="hint" style="margin-left: 8px">
          一位审核人可以同时挂多个学院，每个学院可分别设置「审教研室管理员 / 审指定教研室教师」。
        </span>
      </el-form-item>
      <el-form-item label="小结">
        <span class="hint">
          {{ scopeSummary ? `该审核人将审核：${scopeSummary}` : '请选择审核范围' }}
        </span>
      </el-form-item>
      <el-alert
        type="info"
        :closable="false"
        show-icon
        class="mb8"
        title="同一条授权同时管：任务项审核、手动上传归档审核、档案修改审核、档案删除审核。"
      />

      <el-divider content-position="left">规则</el-divider>
      <el-form-item label="可退回">
        <el-switch v-model="form.can_reject" />
        <span class="hint" style="margin-left: 8px">关闭后该审核人只能「通过」，不能退回</span>
      </el-form-item>
      <el-form-item label="生效期">
        <div class="date-range">
          <el-date-picker v-model="form.effective_from" type="date" value-format="YYYY-MM-DD" placeholder="起（不填=立即）" />
          <span class="hint">至</span>
          <el-date-picker v-model="form.effective_to" type="date" value-format="YYYY-MM-DD" placeholder="止（不填=长期）" />
        </div>
      </el-form-item>
      <el-form-item v-if="editingId" label="状态">
        <el-switch v-model="form.status" :active-value="1" :inactive-value="0" />
        <span class="hint" style="margin-left: 8px">关闭=暂停该审核权（不删除配置）</span>
      </el-form-item>
      <el-form-item label="备注">
        <el-input v-model="form.remark" type="textarea" :rows="2" placeholder="选填" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="dialogVisible = false">取消</el-button>
      <el-button type="primary" :loading="saving" @click="submit">保存</el-button>
    </template>
  </AppFormDialog>
</template>

<style scoped>
.college-block {
  margin-bottom: 6px;
  padding: 10px 12px 2px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  background: var(--el-fill-color-blank);
}

.college-block-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 6px;
}

.college-block-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-secondary);
}

.date-range {
  display: flex;
  align-items: center;
  gap: 8px;
}

.date-range :deep(.el-date-editor) {
  width: 190px;
}

.person-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.scope-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.scope-empty {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.header-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

/* Phase 348：审核授权表搜索条 */
.grant-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 10px;
}

.grant-count {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
</style>
