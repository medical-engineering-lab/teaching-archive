<script setup lang="ts">
/**
 * 表单类弹窗外壳（Phase 79）。
 *
 * 固定 `close-on-click-modal = false` / `close-on-press-escape = false` —— 表单填一半时
 * 点遮罩 / 按 ESC 不再误关（Element Plus `el-dialog` 两者默认都是 `true`，项目里绝大多数
 * 弹窗又都没显式关掉，这是 Phase 79 要收敛的根因）。
 *
 * 用法与 `el-dialog` 一致：把标签名替换成 `AppFormDialog` 即可；其余 props / events / slots
 * 全透传（`v-bind="$attrs"`）。**需要「点遮罩可关」的场景**显式传 `:close-on-click-modal="true"`。
 */
defineOptions({ inheritAttrs: false })

withDefaults(
  defineProps<{
    modelValue: boolean
    title?: string
    width?: string | number
    /** 需要「点遮罩可关」的场景显式传 true（默认一律不关）。 */
    closeOnClickModal?: boolean
    closeOnPressEscape?: boolean
  }>(),
  {
    width: '560px',
    closeOnClickModal: false,
    closeOnPressEscape: false,
  },
)

const emit = defineEmits<{ 'update:modelValue': [value: boolean] }>()
</script>

<template>
  <el-dialog
    v-bind="$attrs"
    :model-value="modelValue"
    :title="title"
    :width="width"
    :close-on-click-modal="closeOnClickModal"
    :close-on-press-escape="closeOnPressEscape"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <slot />
    <template v-if="$slots.header" #header><slot name="header" /></template>
    <template v-if="$slots.footer" #footer><slot name="footer" /></template>
  </el-dialog>
</template>
