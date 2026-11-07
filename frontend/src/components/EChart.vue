<script setup lang="ts">
import { onMounted, onBeforeUnmount, ref, watch, shallowRef } from 'vue'
import * as echarts from 'echarts'
import type { EChartsOption } from 'echarts'

const props = withDefaults(
  defineProps<{
    option: EChartsOption
    height?: string
  }>(),
  { height: '320px' },
)

const el = ref<HTMLDivElement | null>(null)
const chart = shallowRef<echarts.ECharts | null>(null)

function render(): void {
  if (!el.value) return
  if (!chart.value) {
    chart.value = echarts.init(el.value)
  }
  // notMerge=true 确保切换维度时旧 series 被完全替换，避免残留
  chart.value.setOption(props.option, true)
}

function onResize(): void {
  chart.value?.resize()
}

onMounted(() => {
  render()
  window.addEventListener('resize', onResize)
})

watch(
  () => props.option,
  () => render(),
  { deep: true },
)

onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  chart.value?.dispose()
  chart.value = null
})
</script>

<template>
  <div ref="el" :style="{ width: '100%', height }" />
</template>
