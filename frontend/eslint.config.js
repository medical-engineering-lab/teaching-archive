import js from '@eslint/js'
import pluginVue from 'eslint-plugin-vue'
import tseslint from 'typescript-eslint'

export default [
  {
    ignores: [
      'dist/**',
      'node_modules/**',
      'coverage/**',
      // 自托管的第三方运行时资源（如 pdfjs），非本项目源码，不参与 lint
      'public/**',
      // E2E 用例依赖 @playwright/test（Phase 15 部署环境安装），本地不参与 lint
      'e2e/**',
      'playwright-report/**',
      'test-results/**',
      // vite 加载 vite.config.ts 时落下的临时 bundle（`vite.config.ts.timestamp-*.mjs`）：
      // 属构建残留，不是源码；留着会把 `eslint .` 打成红（`process is not defined`）。
      'vite.config.ts.timestamp-*.mjs',
    ],
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  ...pluginVue.configs['flat/essential'],
  {
    files: ['**/*.vue'],
    languageOptions: { parserOptions: { parser: tseslint.parser } },
  },
  {
    rules: {
      'vue/multi-word-component-names': 'off',
      '@typescript-eslint/no-unused-vars': ['warn', { argsIgnorePattern: '^_' }],
    },
  },
]
