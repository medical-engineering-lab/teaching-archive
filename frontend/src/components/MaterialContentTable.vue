<script setup lang="ts">
/**
 * 「当前材料」的内容表（Phase 256）。
 *
 * 用户原话（截图是材料清单页）：
 * > 增加一个表格功能，显示填入的信息 + 佐证材料
 *
 * 为什么要它：材料清单只列元数据（编号 / 提交人 / 内容版本），想确认"这份材料到底填了什么"
 * 要么点「修改」进填报页、要么点「预览」等 soffice 渲染 PDF —— 都绕远。这里直接把
 * `content` 铺成一张只读表：**一行一条记录，一列一个字段，佐证字段出文件名（可点开预览）**。
 *
 * 口径：
 * - 行表（repeating / semester_table）→ `content.rows` 每行一条；
 * - 单行表（composite / doc）→ `content` 本身一条；
 * - 矩阵字段（`field_type='matrix'`）不进这张表（它是二维表，塞进单元格会糊）；
 * - 「序号」列不渲染（行号列已经表达了，与填报页同口径，Phase 253）。
 */
import { computed, ref, watch } from 'vue'

import { downloadFieldAttachment, fetchFieldAttachmentBlob, type FormInstance } from '@/api/forms'
import TablePager from '@/components/TablePager.vue'
import { clampPage, slicePage, useTablePageSize } from '@/utils/tablePager'
import { usePdfPreview } from '@/composables/usePdfPreview'
import { attachmentRefOf, attachmentSizeText } from '@/utils/fieldAttachment'
import { notifyError } from '@/utils/notify'

const props = defineProps<{ instance: FormInstance }>()

const pdfPreview = usePdfPreview()

const isRowTable = computed(() =>
  ['repeating', 'semester_table'].includes(String(props.instance.form?.form_type ?? '')),
)

/** 渲染哪些列：去掉矩阵与「序号」。 */
const columns = computed(() =>
  (props.instance.fields ?? []).filter(
    (f) => f.field_type !== 'matrix' && (f.label ?? '').replace(/\s+/g, '') !== '序号',
  ),
)

/** 渲染哪些行：行表取 `content.rows`，其余把 `content` 当一条。 */
const rows = computed<Record<string, unknown>[]>(() => {
  const content = (props.instance.content ?? {}) as Record<string, unknown>
  if (isRowTable.value) {
    const list = (content.rows as Record<string, unknown>[] | undefined) ?? []
    return Array.isArray(list) ? list : []
  }
  return Object.keys(content).length ? [content] : []
})

const isEmpty = computed(() => rows.value.length === 0)

/* 分页（Phase 264）：材料清单里这份内容表可能上百行（表 77 的图书目录 304 行），
   统一每页 20 行；换材料 / 换数据后页码夹回范围内。 */
const page = ref(1)
/** 每页条数全站共享（Phase 265）。 */
const { pageSize } = useTablePageSize()
const pageRows = computed(() => slicePage(rows.value, page.value, pageSize.value))
watch(
  () => rows.value.length,
  (total) => {
    page.value = clampPage(page.value, total, pageSize.value)
  },
)

/** 单元格文本：附件存的是 `{attachment_id,file_name,file_size}`，只出文件名。 */
function textOf(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'object') {
    const name = (value as { file_name?: string }).file_name
    return name ? String(name) : '—'
  }
  return String(value)
}

function isLongText(field: { field_type: string }): boolean {
  return field.field_type === 'textarea'
}

function refOf(row: Record<string, unknown>, key: string) {
  return attachmentRefOf(row, key)
}

/** 点佐证文件名 → 全站唯一的 PDF 预览弹窗（不新开标签）。 */
async function openAttachment(row: Record<string, unknown>, key: string): Promise<void> {
  const ref = attachmentRefOf(row, key)
  if (!ref) return
  try {
    await pdfPreview.openPdfPreview({
      title: ref.file_name,
      load: () => fetchFieldAttachmentBlob(ref.attachment_id),
      download: () => downloadFieldAttachment(ref.attachment_id, ref.file_name),
      downloadLabel: '下载佐证',
    })
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '打开佐证失败')
  }
}
</script>

<template>
  <div class="material-content">
    <p v-if="isEmpty" class="material-content-empty">这份材料还没有填写内容。</p>
    <el-table v-else :data="pageRows" size="small" border class="material-content-table">
      <!-- 序号跨页连续（Phase 264）：默认 `type="index"` 会在每页从 1 重新数 -->
      <el-table-column
        v-if="isRowTable"
        type="index"
        label="序号"
        width="60"
        align="center"
        :index="(i: number) => (page - 1) * pageSize + i + 1"
      />
      <el-table-column
        v-for="field in columns"
        :key="field.key"
        :label="field.label"
        :min-width="isLongText(field) ? 220 : 120"
      >
        <template #default="{ row }">
          <!-- 佐证材料：文件名可点，直接打开 PDF -->
          <el-button
            v-if="field.field_type === 'attachment' && refOf(row, field.key)"
            link
            type="primary"
            size="small"
            class="attach-name"
            :title="`${refOf(row, field.key)?.file_name}（${attachmentSizeText(refOf(row, field.key)!)}）`"
            @click.stop="openAttachment(row, field.key)"
          >
            {{ refOf(row, field.key)?.file_name }}
          </el-button>
          <span v-else-if="field.field_type === 'attachment'" class="muted-inline">—</span>
          <el-tooltip
            v-else-if="isLongText(field) && textOf(row[field.key]).length > 24"
            :content="textOf(row[field.key])"
            placement="top"
          >
            <span class="cell-clamp">{{ textOf(row[field.key]) }}</span>
          </el-tooltip>
          <span v-else>{{ textOf(row[field.key]) }}</span>
        </template>
      </el-table-column>
    </el-table>
    <TablePager v-if="!isEmpty" v-model:page="page" :total="rows.length" />
  </div>
</template>

<style scoped>
.material-content {
  margin-top: 8px;
}

.material-content-empty {
  margin: 8px 0 0;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.cell-clamp {
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: bottom;
}
</style>
