<script setup lang="ts">
/**
 * 表格分页条（Phase 264 建立 / **Phase 265 加「每页条数」入口**）。
 *
 * 全站同一套：**默认每页 20 行**，可选 20 / 50 / 100，超过当前每页条数才出现。
 *
 * 用户原话：Phase 264「所有有表格的地方实现分页每页默认显示 20 行」→
 * Phase 265「加个 page-size 的入口」。
 *
 * 用法（页面自己持有页码，本组件不碰数据）：
 *
 * ```vue
 * const { pageSize } = useTablePageSize()          // 全站共享，记住上次选择
 * const page = ref(1)
 * const pageRows = computed(() => slicePage(rows.value, page.value, pageSize.value))
 * watch(() => rows.value.length, (n) => { page.value = clampPage(page.value, n, pageSize.value) })
 *
 * <el-table :data="pageRows"> … </el-table>
 * <TablePager v-model:page="page" :total="rows.length" />
 * ```
 *
 * 为什么不做成"自动包住 el-table"的组件：每张表的行数据形状、是否可编辑、
 * 行内动作取的是 `row` 还是 `$index` 都不一样，包起来反而要传一堆插槽；
 * 统一「20 行 + 同一条样式」就够了。
 *
 * 换每页条数时本组件会**顺手把页码夹回范围内**（第 10 页切到 100 条/页只剩 4 页，
 * 不夹的话用户会看到一张空表）。
 */
import { computed, watch } from 'vue'

import { clampPage, useTablePageSize } from '@/utils/tablePager'

const props = withDefaults(
  defineProps<{
    /** 总行数（**未分页前**的条数）。 */
    total: number
    /** 当前页（v-model:page）。 */
    page: number
    /** 是否显示「共 N 条」；表格自己已经有合计时可关掉。 */
    showTotal?: boolean
    /**
     * Phase 289：**受控每页条数**。给了就用它（并抛 `update:pageSize`），不再读写全站那一份。
     * 「表格配置」按栏目组分页要默认 10 组，而全站口径是 20，所以需要这个口子。
     */
    pageSize?: number
    /** 受控模式下的可选条数；不给就用全站那套（20/50/100）。 */
    options?: readonly number[]
  }>(),
  { showTotal: true },
)

const emit = defineEmits<{
  (e: 'update:page', value: number): void
  (e: 'update:pageSize', value: number): void
}>()

const { pageSize: globalPageSize, options: globalOptions, setPageSize } = useTablePageSize()

const controlled = computed(() => typeof props.pageSize === 'number')
const pageSize = computed(() => (controlled.value ? (props.pageSize as number) : globalPageSize.value))
const options = computed(() => props.options ?? globalOptions)

/**
 * Phase 349（2026-12-23 用户口径）：「现在超过 20 条也没有显示分页？」
 *
 * 旧规则是 `props.total > pageSize.value`（不满一页就隐藏）—— 用户本地曾把每页条数
 * 记成 100，61 条被误判成"不满一页"，分页条直接消失。现在改为**有数据就显示分页条**：
 * 至少能看到「共 N 条」与「N 条/页」入口，随时切回 20 条/页；0 条才隐藏。
 */
const visible = computed(() => props.total > 0)

/**
 * 换每页条数。
 *
 * Phase 343：**非受控模式也抛 `update:pageSize`** —— 服务端分页的页面（人员 / 日志 /
 * 通知 / 档案中心）必须知道"条数变了要重查"，光靠 `update:page` 不行：页码没越界时那个
 * 事件压根不会发。为避免同一次切换触发两次请求：**只有页码需要夹回时才发 page**，
 * 否则只发 pageSize（两者都监听 `load`，一页只跑一次）。
 */
/** 本实例刚刚自己改过的条数（用来抑制 watch 里的重复通知）。 */
let localSizeChange: number | null = null

function onSizeChange(size: number): void {
  if (controlled.value) {
    emit('update:pageSize', size)
    emit('update:page', clampPage(props.page, props.total, size))
    return
  }
  const next = clampPage(props.page, props.total, size)
  // 标记「这次是本地这个下拉改的」：下面的 watch 会跟着触发，别重复通知一遍
  localSizeChange = size
  setPageSize(size)
  // 服务端分页的页面必须知道"条数变了要重查"：页码没越界时 `update:page` 不会发，只能靠这条
  emit('update:pageSize', size)
  if (next !== props.page) emit('update:page', next)
}


// 别处改了每页条数（另一个表的同一下拉）→ 这一页也要夹回范围 / 通知重查
watch(globalPageSize, (size) => {
  if (controlled.value) return
  if (localSizeChange === size) {
    localSizeChange = null
    return
  }
  const next = clampPage(props.page, props.total, size)
  if (next !== props.page) {
    emit('update:page', next)
    return
  }
  emit('update:pageSize', size)
})
</script>

<template>
  <div v-if="visible" class="table-pager">
    <el-pagination
      :current-page="page"
      :page-size="pageSize"
      :page-sizes="[...options]"
      :total="total"
      :layout="showTotal ? 'total, sizes, prev, pager, next' : 'sizes, prev, pager, next'"
      background
      small
      @update:current-page="emit('update:page', $event)"
      @size-change="onSizeChange"
    />
  </div>
</template>

<style scoped>
.table-pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}

/* 页码按钮矮一点：表格行本来就只有 32px 左右，分页条不该抢戏 */
.table-pager :deep(.el-pagination) {
  --el-pagination-button-height: 26px;
  --el-pagination-button-width: 26px;
  font-size: 12px;
}

/* 「20 条/页」下拉也跟着瘦一点，别比页码高一截 */
.table-pager :deep(.el-pagination .el-select) {
  width: 100px;
}

.table-pager :deep(.el-pagination .el-select__wrapper) {
  min-height: 26px;
  font-size: 12px;
}
</style>
