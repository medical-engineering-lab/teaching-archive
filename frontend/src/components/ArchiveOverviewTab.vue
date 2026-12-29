<script setup lang="ts">
/**
 * 档案详情「概览」页签（Phase 66 建立 → Phase 67 去授权、加「编辑信息」）。
 *
 * **2026-11-18 用户裁决：只放「档案名称 + 档案编号」两行**。
 * 原先是编号 / 类型 / 栏目 / 学年 / 负责人 / 上传人 / 状态 / 最近更新 / 主题 / 表格 /
 * 截止日期 / 说明 的九行属性表 —— 那等于把数据库字段竖着抄一遍，读者要的信息反而被埋掉。
 * 状态改由抽屉顶部标签承担；其余属性走「编辑信息」弹窗或材料清单 / 历史记录。
 *
 * 右上角仅在有元数据编辑权限时显示「编辑信息」；普通只读用户不显示旧的「查看信息」入口。
 *
 * 不放：附件（→ 附件页签）、内容版本（→ 历史记录页签）、文件 / PDF 版本（Phase 105 §三 起
 * 归**材料清单**展开行的「归档文件」块 —— 「归档文件」页签已退役，**不存在**该页签）。
 * Phase 67 起也**不再放授权块**（前端授权维护入口下线，后端 `/grants` 接口保留）。
 */
import { computed, onMounted, ref, watch } from 'vue'

import type { ArchiveDetail } from '@/api/archives'
import { listProjectMembers, type ProjectMember } from '@/api/maintenance'
import { usePagedRows } from '@/composables/usePagedRows'
import { orderFromElement, type SortChangeEvent } from '@/composables/useTableSort'
import TablePager from '@/components/TablePager.vue'

// 2026-11-19：概览里的「档案名称」与抽屉标题、列表卡片保持同一展示口径（去掉「台账-」）。
import { stripLedgerPrefix } from '@/utils/archiveName'

const props = defineProps<{
  detail: ArchiveDetail
  /** 是否显示「编辑信息」（后端 `can_edit_metadata`）。 */
  canEditMetadata: boolean
  /** 归档档案「修改中」（后端 `review_kind`）—— 仅项目档案会用到。 */
  inAmendDraft?: boolean
}>()

const emit = defineEmits<{ 'edit-info': [] }>()

/**
 * 成员确认状态（Phase 256：**从材料清单挪到概览**）。
 *
 * 用户截图里它原本挂在材料清单下方，但那是"档案级"的状态、和具体材料无关，
 * 摆在概览才对得上「一页看全貌」。口径原样沿用 Phase 92 §J / Phase 105 §四.6：
 * 只有**项目档案**、且档案**还没归档 / 作废**时才显示（确认阶段已过就没意义）。
 */
const members = ref<ProjectMember[]>([])
const membersLoading = ref(false)
/** Phase 348：成员确认状态表全量列排序后再分页切片。 */
/** Phase 348：成员确认状态表列头排序（表头按钮是 Element Plus 排序控件，非操作按钮）。 */
const memberSortProp = ref<string | null>(null)
const memberSortOrder = ref<'asc' | 'desc'>('asc')
function onMemberSortChange({ prop, order }: SortChangeEvent): void {
  const normalized = orderFromElement(order)
  memberSortProp.value = normalized ? prop : null
  if (normalized) memberSortOrder.value = normalized
}
const sortedMembers = computed<ProjectMember[]>(() => {
  if (!memberSortProp.value) return members.value
  const key = memberSortProp.value as keyof ProjectMember
  const dir = memberSortOrder.value === 'asc' ? 1 : -1
  return [...members.value].sort((a, b) => {
    const av = a[key]
    const bv = b[key]
    if (typeof av === 'number' && typeof bv === 'number') return (av - bv) * dir
    return String(av ?? '').localeCompare(String(bv ?? ''), 'zh-Hans-CN', { numeric: true }) * dir
  })
})
const { page: membersPage, pageRows: memberPageRows } = usePagedRows(() => sortedMembers.value)

const showMembers = computed(
  () =>
    String(props.detail.archive_type ?? '') === 'PROJECT' &&
    !['archived', 'void'].includes(String(props.detail.status ?? '')),
)

async function loadMembers(): Promise<void> {
  if (!showMembers.value) {
    members.value = []
    return
  }
  membersLoading.value = true
  try {
    members.value = await listProjectMembers(props.detail.id)
  } catch {
    // 取不到按空处理：概览的主体信息不受影响
    members.value = []
  } finally {
    membersLoading.value = false
  }
}

onMounted(() => {
  void loadMembers()
})

watch(
  () => props.detail.id,
  () => {
    void loadMembers()
  },
)

</script>

<template>
  <div class="overview">
    <div class="overview-head">
      <span class="hint">档案元数据（只读）</span>
      <el-button
        v-if="canEditMetadata"
        size="small"
        type="primary"
        plain
        @click="emit('edit-info')"
      >
        编辑信息
      </el-button>
    </div>

    <!--
      2026-11-18（用户裁决「这种页面都改为只显示档案标题和编号就可以」）：
      概览表**只留「档案名称 + 档案编号」两行** —— 档案类型 / 栏目 / 学年 / 负责人 /
      上传人 / 档案状态 / 最近更新 / 截止日期 / 说明 全部下线。
      状态改由抽屉顶部标签承担（`ArchiveDetailDrawer.vue` 的 `detail-head`，用户明确要求保留）；
      其余属性经「编辑信息」弹窗查看，或到材料清单 / 历史记录里对照。
      概览页不再复刻一张 9 行的属性表 —— 那是数据库字段清单，不是读者要的信息。
    -->
    <el-descriptions :column="2" border size="small">
      <el-descriptions-item label="档案名称">{{ stripLedgerPrefix(detail.name) }}</el-descriptions-item>
      <el-descriptions-item label="档案编号">{{ detail.archive_no }}</el-descriptions-item>
    </el-descriptions>

    <!-- Phase 256：成员确认状态（原在材料清单下方，用户要求挪到概览） -->
    <div v-if="showMembers && (members.length || membersLoading)" class="member-status-block">
      <div class="member-status-title">成员确认状态</div>
      <el-table
        v-loading="membersLoading"
        :data="memberPageRows"
        size="small"
        class="member-status-table"
        @sort-change="onMemberSortChange"
      >
        <el-table-column prop="name" label="成员" min-width="160" sortable="custom">
          <template #default="{ row }">{{ row.name ?? `#${row.user_id}` }}</template>
        </el-table-column>
        <el-table-column prop="role" label="角色" width="110" sortable="custom">
          <template #default="{ row }">{{ row.role === 'OWNER' ? '负责人' : '协作人' }}</template>
        </el-table-column>
        <el-table-column prop="status" label="状态" width="120" sortable="custom">
          <template #default="{ row }">
            <!-- Phase 105 §四.5：负责人不需要「确认」，其状态列不给「未确认」 -->
            <el-tag
              size="small"
              :type="row.status === 'ready' ? 'success' : 'info'"
              disable-transitions
            >
              {{ row.status === 'ready' ? '已确认' : '未确认' }}
            </el-tag>
          </template>
        </el-table-column>
      </el-table>
      <TablePager v-model:page="membersPage" :total="members.length" />
    </div>

    <!-- 项目档案「修改中」提示（维护档案不走审核，不会出现）
         Phase 83 §2.2：详情页不再提供「提交修改」——归档后修改的提交**只在填报页** -->
    <el-alert
      v-if="inAmendDraft"
      type="warning"
      :closable="false"
      show-icon
      title="该档案处于「修改中」：可继续编辑 / 上传新版本，完成后**在填报页**点「提交审核」（无审核人则直接生效）。详情页不提供提交入口。"
      class="amend-draft-tip"
    />
  </div>
</template>

<style scoped>
/* Phase 256：成员确认状态（从材料清单挪过来） */
.member-status-block {
  margin-top: 16px;
}

.member-status-title {
  font-weight: 600;
  margin-bottom: 8px;
}

.overview-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}

.hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.amend-draft-tip {
  margin-top: 12px;
}
</style>
