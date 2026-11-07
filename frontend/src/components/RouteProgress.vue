<script setup lang="ts">
/**
 * 顶部路由进度条（Phase 159）。
 *
 * 2px 品牌色细条，贴在布局最顶部（`position: fixed`，`pointer-events: none`），
 * **不推动也不遮挡内容**。状态来自 `router/progress.ts`，由 `router/index.ts`
 * 的 `afterEach` / `onError` 收尾。
 *
 * 为什么不用 `nprogress`：它自带 spinner 且默认行为是「开始即显示」，
 * 而这里需要「延迟 80ms 才露面」（预取过的页面 100ms 内就切完，早显示反而是噪音）。
 */
import { progressValue, progressVisible } from '@/router/progress'
</script>

<template>
  <Transition name="route-progress-fade">
    <div v-if="progressVisible" class="route-progress" role="progressbar" aria-label="页面加载中">
      <div class="route-progress__bar" :style="{ transform: `scaleX(${progressValue})` }" />
    </div>
  </Transition>
</template>

<style scoped>
.route-progress {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  height: 2px;
  z-index: 3000;
  pointer-events: none;
  background: transparent;
}

.route-progress__bar {
  height: 100%;
  width: 100%;
  transform-origin: left center;
  background: var(--el-color-primary, #409eff);
  /* 只有横向伸缩，不做位移 —— 避免任何布局抖动 */
  transition: transform 160ms ease-out;
}

.route-progress-fade-leave-active {
  transition: opacity 120ms ease;
}

.route-progress-fade-leave-to {
  opacity: 0;
}
</style>
