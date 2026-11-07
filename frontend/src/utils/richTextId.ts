/**
 * 富文本编辑器实例 id 兜底（Phase 84）。
 *
 * ⚠️ 为什么单独放模块级：`RichTextField` / `RichTextEditor` 原来的兜底计数器写在
 * `<script setup>` 里 —— 那段代码**每个组件实例都会跑一遍**，于是每次都从 1 开始，
 * 同页多个富文本字段会拿到**同一个 id**（线上因 `FormRenderer` 显式传了
 * `editor-id="rich-${field.key}"` 才没暴露）。序号必须是**模块级共享**的。
 *
 * 用法：在 `setup` 里**只调一次**并固定住（不要放进 `computed`，否则每次求值都自增、id 漂移）：
 * ```ts
 * const fallbackId = nextRichTextEditorId('rich-field')
 * const resolvedId = computed(() => props.editorId || fallbackId)
 * ```
 */
let seq = 0

export function nextRichTextEditorId(prefix: string): string {
  seq += 1
  return `${prefix}-${seq}`
}
