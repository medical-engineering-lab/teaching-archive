<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{ role?: string | null }>()

const roleMap: Record<
  string,
  { label: string; type: 'danger' | 'primary' | 'success' | 'warning' | 'info' }
> = {
  SUPER_ADMIN: { label: '超管', type: 'danger' },
  COLLEGE_ADMIN: { label: '学院', type: 'primary' },
  // Phase 346：档案检查（只读 + 打分，数据范围同学院）
  ARCHIVE_INSPECTOR: { label: '检查', type: 'info' },
  DEPARTMENT_ADMIN: { label: '教研', type: 'success' },
  TEACHER: { label: '教师', type: 'warning' },
}

const item = computed(() => (props.role ? roleMap[props.role] ?? null : null))
</script>

<template>
  <el-tag v-if="item" size="small" :type="item.type" effect="plain">{{ item.label }}</el-tag>
</template>
