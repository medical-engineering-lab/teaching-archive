<script setup lang="ts">
/**
 * 页签「新增」小圆点（Phase 158）。
 *
 * ```text
 * 用户口径：不再显示任何待办**数量**，只用一个小红点表示「这里有了你没看过的新东西」。
 * 所以全站页签统一走这个组件，而不是各处手写 <el-badge :value="n">。
 * ```
 *
 * - 只有 `show === true` 才渲染（`el-badge` 的 `is-dot` 模式不读 `value`，故**不能**靠
 *   `:hidden` 控制 —— 那会留一个空 badge 节点，`el-badge__content` 仍在 DOM 里）；
 * - `offset` 微调位置：页签标签内联时圆点贴文字右侧即可。
 */
withDefaults(defineProps<{ show: boolean }>(), { show: false })
</script>

<template>
  <el-badge v-if="show" is-dot class="tab-dot" />
</template>

<style scoped>
.tab-dot {
  vertical-align: middle;
}

/* 页签内联场景：圆点不要撑开行高 */
.tab-dot :deep(.el-badge__content.is-dot) {
  width: 8px;
  height: 8px;
  padding: 0;
}
</style>
