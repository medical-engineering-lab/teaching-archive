import { defineStore } from 'pinia'
import { ref } from 'vue'

/** 全局 UI 状态：侧栏折叠、页面标题与全局加载。 */
export const useAppStore = defineStore('app', () => {
  const sidebarCollapsed = ref(false)
  const globalLoading = ref(false)
  const pageTitle = ref('首页')

  function toggleSidebar(): void {
    sidebarCollapsed.value = !sidebarCollapsed.value
  }

  return { sidebarCollapsed, globalLoading, pageTitle, toggleSidebar }
})
