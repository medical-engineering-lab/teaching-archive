import js from '@eslint/js'
import pluginVue from 'eslint-plugin-vue'
import tseslint from 'typescript-eslint'

export default [
  {
    ignores: [
      // 构建产物：`dist` 是默认目录，历史上有 `dist-new`，2026-11-19 起因沙箱
      // 批量删除守卫改为每次输出 `dist-<时间戳>` —— 用通配一次性覆盖，别再逐个补。
      // 漏一个就会让 `eslint .` 报上万条假 error（见体检报告 P1-07）。
      'dist*/**',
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
    // Node 端 CommonJS 脚本（`scripts/*.cjs`）：跑在 Node 里，不是浏览器 / ESM 源码。
    // 不声明这几个全局，`eslint .` 就会甩出 `'require' is not defined` 之类
    // 的假 error（体检报告 P1-07 同源问题），让 lint 结果不可信。
    files: ['**/*.cjs'],
    languageOptions: {
      sourceType: 'commonjs',
      globals: {
        require: 'readonly',
        module: 'writable',
        exports: 'writable',
        process: 'readonly',
        __dirname: 'readonly',
        __filename: 'readonly',
        console: 'readonly',
      },
    },
    rules: { '@typescript-eslint/no-require-imports': 'off' },
  },
  {
    rules: {
      'vue/multi-word-component-names': 'off',
      '@typescript-eslint/no-unused-vars': ['warn', { argsIgnorePattern: '^_' }],
    },
  },
]
