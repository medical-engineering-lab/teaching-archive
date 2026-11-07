<script setup lang="ts">
/**
 * 结构化富文本字段（Phase 63；Phase 84 换 Vditor；**Phase 114 换 Tiptap**）。
 *
 * 用途：在**平铺字段**（doc / rich / composite 的非矩阵、非附件字段）里承载大段叙述，
 * 由字段配置 `options.editor === 'markdown'` 启用；重复表行内、矩阵单元格一律不用它。
 *
 * 共识（方案见 `docs/phase63-rich-text-fields.md`、`docs/phase84-vditor-swap.md`、
 * `docs/phase114-tiptap-probe.md`）：
 * - 内容仍是**字符串**（Markdown 源文本），不新增 `field_type=rich`，不动数据库字段类型约束，
 *   老数据（历史纯文本）直接当普通段落显示，无需迁移；
 * - 编辑态 = `RichTextEditor` 的 `wysiwyg`（单栏所见即所得）；
 * - 只读态 = `RichTextEditor` 的 `preview`（Tiptap 只读实例，**不**渲染工具栏）；
 * - 扩展链 / 工具栏白名单 / 只读实现**全部收在 `RichTextEditor`**（本组件不自己建编辑器）。
 *
 * ⚠️ Phase 114 切换时本组件**代码零改动**（只改注释）—— 这是「对外契约不变」的验收点之一。
 */
import { computed, ref } from 'vue'
import RichTextEditor from '@/components/RichTextEditor.vue'
import { nextRichTextEditorId } from '@/utils/richTextId'

const props = withDefaults(
  defineProps<{
    modelValue: string | null | undefined
    editable: boolean
    /** 编辑区高度，默认 480px（Phase 118 由 360px 加高：480px ≈ 18–20 行中文，够写「大事记 / 教学计划」不用一直滚）。 */
    height?: string
    /** 编辑器唯一 id：同页多个富文本字段必须不同，默认按序号兜底。 */
    editorId?: string
  }>(),
  { height: '480px', editorId: '' },
)

const emit = defineEmits<{ (e: 'update:modelValue', value: string): void }>()

const editorRef = ref<InstanceType<typeof RichTextEditor> | null>(null)
const text = computed<string>(() => props.modelValue ?? '')

/** 同页多字段时保证 `editorId` 唯一（序号跨实例共享，见 `@/utils/richTextId`）。 */
const fallbackId = nextRichTextEditorId('rich-field')
const resolvedId = computed(() => props.editorId || fallbackId)

function onUpdate(value: string): void {
  emit('update:modelValue', value)
}

/** 透传强制刷值，供表单保存前调用。 */
function flush(): void {
  editorRef.value?.flush()
}

defineExpose({ flush })
</script>

<template>
  <div class="rich-field">
    <RichTextEditor
      v-if="!editable"
      ref="editorRef"
      :editor-id="resolvedId"
      mode="preview"
      :model-value="text"
      @update:model-value="onUpdate"
    />
    <RichTextEditor
      v-else
      ref="editorRef"
      :editor-id="resolvedId"
      :height="height"
      :model-value="text"
      @update:model-value="onUpdate"
    />
  </div>
</template>

<style scoped>
.rich-field {
  width: 100%;
}
</style>
