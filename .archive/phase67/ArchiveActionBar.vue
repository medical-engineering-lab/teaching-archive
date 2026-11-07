<script setup lang="ts">
/**
 * 档案详情顶部操作条（Phase 66）。
 *
 * ```text
 * [主操作]  [更多 ▾]
 *            查看详情 / 附件 / 历史版本 / 成果 / 下载最新 PDF / 打印 / 对比版本
 *            ──────────
 *            作废档案 / 恢复档案        ← 危险动作：红字、置底、二次确认（由父组件负责）
 * ```
 *
 * **本组件不含任何权限判断**：`primary` / `more` 由 `utils/archiveActions.ts` 纯函数解析后传入
 * （口径见 `docs/phase66-archive-detail-ia-rework.md` §5.4），这里只负责渲染与转发 `action` 事件。
 */
import { computed } from 'vue'
import { ArrowDown } from '@element-plus/icons-vue'
import type { ArchiveAction } from '@/utils/archiveActions'

const props = defineProps<{
  primary: ArchiveAction | null
  more: ArchiveAction[]
  /** 请求中（例如预览票据加载）—— 置灰防连点。 */
  busy?: boolean
}>()

const emit = defineEmits<{ action: [code: string] }>()

/** 安全动作（导航 / 只读）与危险动作（需二次确认）分开渲染。 */
const safeItems = computed(() => props.more.filter((item) => !item.danger))
const dangerItems = computed(() => props.more.filter((item) => item.danger))

function run(code: string): void {
  emit('action', code)
}
</script>

<template>
  <div class="action-bar">
    <el-button
      v-if="primary"
      :type="primary.type ?? 'primary'"
      :disabled="busy"
      @click="run(primary.code)"
    >
      {{ primary.label }}
    </el-button>

    <el-dropdown v-if="more.length" trigger="click" @command="run">
      <el-button :disabled="busy">
        更多
        <el-icon class="el-icon--right"><ArrowDown /></el-icon>
      </el-button>
      <template #dropdown>
        <el-dropdown-menu>
          <el-dropdown-item v-for="item in safeItems" :key="item.code" :command="item.code">
            {{ item.label }}
          </el-dropdown-item>
          <el-dropdown-item
            v-for="(item, index) in dangerItems"
            :key="item.code"
            :command="item.code"
            :divided="index === 0 && safeItems.length > 0"
            class="danger-item"
          >
            {{ item.label }}
          </el-dropdown-item>
        </el-dropdown-menu>
      </template>
    </el-dropdown>
  </div>
</template>

<style scoped>
.action-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

/* 危险动作在菜单里用主题色标红（不写死色值，跟随 Element Plus 主题） */
:deep(.danger-item) {
  color: var(--el-color-danger);
}
</style>
