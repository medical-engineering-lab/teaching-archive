<script setup lang="ts">
/**
 * 通知列表（Phase 157）—— 铃铛 popover / 教师抽屉 / 通知中心**唯一**的列表实现。
 *
 * 只负责「有数据时怎么排」：空态文案、加载态由这里统一给，
 * 取数、标记已读、跳转都不在这里（父级各自处理副作用）。
 *
 * ⚠️ 不要给这里加 `max-height`：三处容器高度差很大（popover 420 / 抽屉全高 / 通知中心整页），
 * 高度限制归属容器（`NotificationBell` 给 popover 限高，抽屉与通知中心跟随外层滚动）。
 * Phase 157 之前抽屉里复用了 popover 的 `.bell-list { max-height: 380px }`，
 * 抽屉很高、列表却只占 380px，看着像被截断。
 */
import type { NotificationRow } from '@/api/notifications'
import NotificationItem from '@/components/NotificationItem.vue'

withDefaults(
  defineProps<{
    items: NotificationRow[]
    loading?: boolean
    emptyText?: string
  }>(),
  { loading: false, emptyText: '暂无通知' },
)

const emit = defineEmits<{ (e: 'read', item: NotificationRow): void }>()

function onRead(item: NotificationRow): void {
  emit('read', item)
}
</script>

<template>
  <div v-loading="loading" class="notification-list">
    <el-empty v-if="!loading && !items.length" :description="emptyText" :image-size="60" />
    <div v-else class="notification-rows">
      <NotificationItem v-for="item in items" :key="item.id" :item="item" @read="onRead" />
    </div>
  </div>
</template>

<style scoped>
.notification-list {
  min-height: 40px;
}
</style>
