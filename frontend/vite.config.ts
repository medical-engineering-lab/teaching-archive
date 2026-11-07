import { fileURLToPath, URL } from 'node:url'
import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: process.env.VITE_PROXY_TARGET ?? 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    chunkSizeWarningLimit: 1500,
    /**
     * Phase 159：把图表库单独拆出去。
     *
     * ```text
     * echarts + zrender 只在统计分析页用到，之前被并进 StatisticsView 的 chunk
     * （约 1MB / gzip 348KB）。拆成独立 vendor 后：
     *   - 统计页 chunk 只剩业务代码；
     *   - 图表 chunk 只有真的渲染图表时才下载（StatisticsView 里 EChart 是
     *     defineAsyncComponent），首屏完全不碰。
     * ```
     * 只拆这两个：再细拆 vendor 会把「首屏必需的 vue/router/element-plus」
     * 也打散成一堆小请求，反而更慢。
     */
    rollupOptions: {
      output: {
        manualChunks(id: string) {
          if (id.includes('node_modules/echarts') || id.includes('node_modules/zrender')) {
            return 'vendor-echarts'
          }
          return undefined
        },
      },
    },
  },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.spec.ts'],
  },
})
