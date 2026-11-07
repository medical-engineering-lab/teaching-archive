<script setup lang="ts">
/**
 * 档案详情「流转记录」页签（Phase 66）。
 *
 * **自加载**（页签懒加载口径）：切到本页签才请求 `GET /archives/{id}/timeline`，
 * 打开详情时不拉。只保留：创建 / 编辑 / 删除 / 恢复 / 提交 / 审核 / 下载 / 预览 / 打印 / 上传；
 * 时间统一格式化为 `YYYY-MM-DD HH:mm`（不再直接平铺后端 ISO 串）。
 */
import { ref, watch } from 'vue'
import { getArchiveTimeline, type ArchiveTimelineEntry } from '@/api/archives'
import RoleTag from '@/components/RoleTag.vue'
import { notifyError } from '@/utils/notify'

const props = defineProps<{
  archiveId: number | null
  /** 外部刷新信号（详情保存 / 实时事件后重拉）。 */
  refreshToken?: number
}>()

const loading = ref(false)
const timeline = ref<ArchiveTimelineEntry[]>([])

const OPERATION_LABELS: Record<string, string> = {
  CREATE: '创建',
  UPDATE: '编辑',
  DELETE: '删除',
  RESTORE: '恢复',
  PURGE: '永久删除',
  SUBMIT: '提交',
  REVIEW: '审核',
  DOWNLOAD: '下载',
  PREVIEW: '预览',
  PRINT: '打印',
  UPLOAD: '上传',
}

function operationLabel(type: string): string {
  return OPERATION_LABELS[type] ?? type
}

function timelineText(entry: ArchiveTimelineEntry): string {
  const detail = (entry.detail ?? {}) as Record<string, unknown>
  if (entry.operation_type === 'REVIEW') {
    const base =
      detail.action === 'approve'
        ? '通过并归档'
        : detail.action === 'reject'
          ? '退回'
          : String(detail.action ?? '审核')
    const reason = detail.reject_reason ? `（原因：${String(detail.reject_reason)}）` : ''
    return `${base}${reason}`
  }
  if (entry.operation_type === 'SUBMIT') return '提交进入审核'
  if (Array.isArray(detail.fields)) return `修改字段：${detail.fields.join('、')}`
  if (detail.status) return `状态：${String(detail.status)}`
  return ''
}

function timelineTagType(entry: ArchiveTimelineEntry): string {
  if (entry.operation_type === 'REVIEW') {
    return entry.detail?.action === 'approve' ? 'success' : 'warning'
  }
  if (entry.operation_type === 'SUBMIT') return 'primary'
  if (entry.operation_type === 'PURGE' || entry.operation_type === 'DELETE') return 'danger'
  return 'info'
}

/** 时间统一到分钟（后端给 ISO 串，直接展示会带 `T` 与秒/毫秒）。 */
function formatTime(value: string | null | undefined): string {
  if (!value) return ''
  const text = String(value).replace('T', ' ')
  return text.length >= 16 ? text.slice(0, 16) : text
}

async function load(): Promise<void> {
  const archiveId = props.archiveId
  if (!archiveId) {
    timeline.value = []
    return
  }
  loading.value = true
  try {
    timeline.value = await getArchiveTimeline(archiveId)
  } catch (err) {
    timeline.value = []
    notifyError(err instanceof Error ? err.message : '加载流转记录失败')
  } finally {
    loading.value = false
  }
}

watch([() => props.archiveId, () => props.refreshToken], () => void load(), { immediate: true })
</script>

<template>
  <div v-loading="loading" class="timeline-tab">
    <el-timeline v-if="timeline.length">
      <el-timeline-item
        v-for="item in timeline"
        :key="item.id"
        :timestamp="formatTime(item.created_at)"
        :type="timelineTagType(item)"
      >
        <span class="timeline-op">{{ operationLabel(item.operation_type) }}</span>
        <span class="timeline-actor">
          {{ item.operator_name }}
          <RoleTag :role="item.operator_role" />
        </span>
        <span v-if="timelineText(item)" class="timeline-text">{{ timelineText(item) }}</span>
      </el-timeline-item>
    </el-timeline>
    <el-empty v-else description="暂无流转记录" :image-size="60" />
  </div>
</template>

<style scoped>
.timeline-actor {
  margin-left: 8px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.timeline-text {
  margin-left: 8px;
  color: var(--el-text-color-secondary);
}
</style>
