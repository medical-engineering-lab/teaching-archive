<script setup lang="ts">
/**
 * 档案详情顶部**唯一**主操作（Phase 67，取代 Phase 66 的 `ArchiveActionBar`）。
 *
 * ```text
 * 档案类型 · 状态 · 编号                    [继续填写]
 * ```
 *
 * 刻意**没有**「更多 ▾」：一个状态只给一个主动作，其余读写入口各自归位到对应页签
 * （口径见 `docs/phase67-archive-detail-ia-v2.md` §3 / §4）。
 *
 * **本组件不含任何权限判断**：`action` 由 `utils/archiveActions.ts` 的
 * `resolvePrimaryAction` 解析后传入，这里只渲染一个按钮并转发 `action` 事件。
 *
 * Phase 107：置灰的主操作**外面包 `el-tooltip`**（内容 = `action.disabledReason`）——
 * 「入口常显 + 原因下发」的三处（协作人确认 / 取消确认 / 整档「提交」）
 * 都能说清「为什么点不了」，不再出现「按钮能点、一点就 400」。
 */
import { computed } from 'vue'
import type { ArchiveAction, ArchiveActionCode } from '@/utils/archiveActions'

const props = defineProps<{
  /** `null` = 当前状态没有合理的主操作 → 不渲染按钮。 */
  action: ArchiveAction | null
  /** 请求中（例如提交审核）—— 置灰防连点。 */
  busy?: boolean
}>()

const emit = defineEmits<{ action: [code: ArchiveActionCode] }>()

/**
 * Phase 107：置灰时**必须说明原因**（`action.disabledReason`）——「入口常显 + 原因下发」
 * （Phase 91b `confirm_blocked_reason` / Phase 100 `unconfirm_blocked_reason` /
 * Phase 107 `submit_maintenance_blocked_reason` 三处共用本渲染）。
 * 有原因 → 外面包 `el-tooltip`；没原因（如仅 `busy`）→ 不包，避免空提示。
 */
const disabled = computed(() => props.busy === true || props.action?.disabled === true)
const reason = computed(() => props.action?.disabledReason ?? null)
const showTooltip = computed(() => Boolean(reason.value))

function run(): void {
  if (props.action) emit('action', props.action.code)
}
</script>

<template>
  <el-tooltip
    v-if="action"
    :disabled="!showTooltip"
    :content="reason ?? ''"
    placement="bottom"
  >
    <span class="primary-action-slot">
      <el-button
        :type="action.type ?? 'primary'"
        :disabled="disabled"
        :loading="busy"
        :title="reason ?? undefined"
        class="primary-action"
        @click="run"
      >
        {{ action.label }}
      </el-button>
    </span>
  </el-tooltip>
</template>

<style scoped>
.primary-action-slot {
  display: inline-flex;
}

.primary-action {
  flex: none;
}
</style>
