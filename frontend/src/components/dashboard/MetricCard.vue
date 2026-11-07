<script setup lang="ts">
/**
 * 工作台指标卡（Phase 159）。
 *
 * ```text
 * 88–96px 紧凑卡：label（12px 灰） / value（28px 600） / hint（12px 灰）
 * 整卡可点击 → 跳对应页签或筛选。
 * ```
 *
 * ⚠️ **未就绪时显示 `—`，不显示 0**：
 * 数字从 0 跳到真实值（3/8/1）是最刺眼的「页面在呼吸」——
 * 用户看到 0 会以为真的没有待办。所以 `pending` 为真时由父级直接渲染骨架，
 * 万一走到这里（数据缺字段）也显示 `—`。
 */

withDefaults(
  defineProps<{
    label: string
    /** 数值；字符串用于「5%（1/20）」这类带解释的口径。`null` / `undefined` → `—` */
    value: number | string | null | undefined
    /** 副信息：「查看」「去处理」「已完成 1 / 共 20」 */
    hint?: string
    /** 有 jump 才可点（渲染成按钮语义，键盘可达） */
    jump?: boolean
  }>(),
  { hint: '', jump: false },
)

const emit = defineEmits<{ (e: 'open'): void }>()

function onActivate(): void {
  emit('open')
}
</script>

<template>
  <div
    class="metric-card"
    :class="{ clickable: jump }"
    :role="jump ? 'button' : undefined"
    :tabindex="jump ? 0 : undefined"
    @click="jump && onActivate()"
    @keydown.enter="jump && onActivate()"
    @keydown.space.prevent="jump && onActivate()"
  >
    <div class="metric-label">{{ label }}</div>
    <div class="metric-value">{{ value ?? '—' }}</div>
    <div class="metric-hint">{{ hint }}</div>
  </div>
</template>

<style scoped>
.metric-card {
  flex: 1 1 160px;
  min-width: 0;
  /* 固定 92px：4 张 / 5 张同一行，绝不因数字长短跳动 */
  height: 92px;
  box-sizing: border-box;
  padding: 14px 16px;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  background: #fff;
  /* 不加 box-shadow（Phase 159 §3：去重阴影，只留 1px 边框） */
}

.metric-card.clickable {
  cursor: pointer;
  transition:
    border-color 120ms ease,
    background-color 120ms ease;
}

.metric-card.clickable:hover {
  border-color: var(--el-color-primary-light-7, #a0cfff);
  background: #fafcff;
}

.metric-card.clickable:active {
  background: #f2f7ff;
}

.metric-card.clickable:focus-visible {
  outline: 2px solid var(--el-color-primary, #409eff);
  outline-offset: 1px;
}

.metric-label {
  font-size: 12px;
  line-height: 16px;
  color: #909399;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.metric-value {
  margin-top: 4px;
  font-size: 28px;
  line-height: 36px;
  font-weight: 600;
  color: #303133;
  font-variant-numeric: tabular-nums;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.metric-hint {
  font-size: 12px;
  line-height: 16px;
  color: #b1b3b8;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
