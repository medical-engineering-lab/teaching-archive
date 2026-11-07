<script setup lang="ts">
/**
 * 档案详情「概览」页签（Phase 66 建立 → Phase 67 去授权、加「编辑信息」）。
 *
 * 只放**档案级只读信息**：编号 / 类型 / 栏目 / 学年 / 负责人 / 上传人 / 状态 / 最近更新 /
 * 主题 / 表格 / 截止日期 / 说明；
 * 全空显示「未设截止」）。
 *
 * 右上角仅在有元数据编辑权限时显示「编辑信息」；普通只读用户不显示旧的「查看信息」入口。
 *
 * 不放：附件（→ 附件页签）、内容版本（→ 历史记录页签）、文件 / PDF 版本（Phase 105 §三 起
 * 归**材料清单**展开行的「归档文件」块 —— 「归档文件」页签已退役，**不存在**该页签）。
 * Phase 67 起也**不再放授权块**（前端授权维护入口下线，后端 `/grants` 接口保留）。
 */
import type { ArchiveDetail } from '@/api/archives'
import RoleTag from '@/components/RoleTag.vue'
import {
  archiveStatusTagWithAmend,
  archiveStatusTextWithAmend,
  archiveTypeLabel,
} from '@/utils/archiveStatus'
import { conversionLabel, conversionTagType } from '@/utils/conversion'

const props = defineProps<{
  detail: ArchiveDetail
  /** 是否显示「编辑信息」（后端 `can_edit_metadata`）。 */
  canEditMetadata: boolean
  /** 归档档案「修改中」（后端 `review_kind`）—— 仅项目档案会用到。 */
  inAmendDraft?: boolean
}>()

const emit = defineEmits<{ 'edit-info': [] }>()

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

    <el-descriptions :column="2" border size="small">
      <el-descriptions-item label="档案编号">{{ detail.archive_no }}</el-descriptions-item>
      <el-descriptions-item label="档案类型">
        {{ archiveTypeLabel(detail.archive_type) }}
      </el-descriptions-item>
      <el-descriptions-item label="栏目">{{ detail.category_name ?? '—' }}</el-descriptions-item>
      <el-descriptions-item label="学年">{{ detail.year }}</el-descriptions-item>
      <el-descriptions-item label="负责人">
        <span class="person-cell">
          {{ detail.responsible_name ?? '—' }}
          <RoleTag :role="detail.responsible_role" />
        </span>
      </el-descriptions-item>
      <el-descriptions-item label="上传人">
        <span class="person-cell">
          {{ detail.uploader_name ?? '—' }}
          <RoleTag :role="detail.uploader_role" />
        </span>
      </el-descriptions-item>
      <el-descriptions-item label="档案状态">
        <!-- Phase 105 §八.2：维护档案 draft 也显示「草稿」（删掉「进行中」别名）；
             **Phase 130 §A5**：处于「修改中」时显式标注「已归档 · 修改中」。 -->
        <el-tag :type="archiveStatusTagWithAmend(detail.status, detail.review_kind)" size="small">
          {{ archiveStatusTextWithAmend(detail.status, detail.review_kind) }}
        </el-tag>
      </el-descriptions-item>
      <el-descriptions-item label="最近更新">{{ detail.updated_at ?? '—' }}</el-descriptions-item>
      <!-- Phase 74 §3.1：维护档案显示「截止日期」= 该档案下全部材料的 max(deadline)。
           后端在 `ArchiveDetail.deadline` 装配；全空 / 无材料 → 「未设截止」。
           项目档案没有这个概念，故不渲染该行。 -->
      <el-descriptions-item
        v-if="detail.archive_type === 'MAINTENANCE'"
        label="截止日期"
      >
        {{ detail.deadline || '未设截止' }}
      </el-descriptions-item>
      <el-descriptions-item label="说明" :span="2">
        {{ detail.description || '—' }}
      </el-descriptions-item>
    </el-descriptions>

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

.person-cell {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.amend-draft-tip {
  margin-top: 12px;
}
</style>
