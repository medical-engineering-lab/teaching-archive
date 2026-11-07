/**
 * Phase 174：宋体统一整改 —— 前端侧契约。
 *
 * 学校要求：填写页、表头、表格已有内容、输入内容、富文本正文全部宋体；
 * **后台导航等非档案区域不要求改变**。所以这套用例盯的是三件事：
 *
 * 1. 作用域存在且够宽（`el-input__inner` / `el-table th` / `[contenteditable]` 这些
 *    自带 font-family 的节点都必须点名，否则父级继承打不过它们）；
 * 2. 作用域**只挂在表单区**（FormFillView / FormRenderer / 富文本正文 / 配置中心预览弹窗）；
 * 3. 没有把全站 `body` 的字体一起换掉（否则导航、列表全变，属超范围改动）。
 */

import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import { describe, expect, it } from 'vitest'

import FormRenderer from '@/components/FormRenderer.vue'
import type { FormFieldDef } from '@/api/forms'

const HERE = dirname(fileURLToPath(import.meta.url))
const SRC = HERE
const read = (relative: string): string => readFileSync(resolve(SRC, relative), 'utf-8')

const GLOBAL_CSS = read('styles/index.css')
const FILL_VIEW = read('views/FormFillView.vue')
const RENDERER = read('components/FormRenderer.vue')
const RICH_EDITOR = read('components/RichTextEditor.vue')
const CONFIG_VIEW = read('views/ConfigCenterView.vue')

/** 宋体声明必须是「SimSun 在前、宋体兜底、serif 收尾」这一串（缺一档都会掉字）。 */
const SIMSUN_DECL = "'SimSun', '宋体', serif"

describe('Phase 174 · 宋体作用域（index.css）', () => {
  it('声明了 .tams-simsun 作用域，且字体串为 SimSun → 宋体 → serif', () => {
    expect(GLOBAL_CSS).toContain('.tams-simsun')
    expect(GLOBAL_CSS).toContain(SIMSUN_DECL)
  })

  it('点名覆盖 Element Plus 自带字体的节点与富文本/代码块', () => {
    for (const selector of [
      '.tams-simsun .el-input__inner',
      '.tams-simsun .el-textarea__inner',
      '.tams-simsun .el-table th',
      '.tams-simsun .el-table td',
      ".tams-simsun [contenteditable='true']",
      '.tams-simsun .tiptap',
      '.tams-simsun pre',
      '.tams-simsun code',
    ]) {
      expect(GLOBAL_CSS).toContain(selector)
    }
  })

  it('富文本正文用 !important 压住内联 font-family（历史粘贴内容）', () => {
    const richBlock = GLOBAL_CSS.slice(GLOBAL_CSS.indexOf('/* 富文本只读/编辑区'))
    expect(richBlock).toContain('!important')
    expect(richBlock).toContain(SIMSUN_DECL)
  })

  it('全站 body 仍是雅黑 —— 宋体不许溢出到后台其它页面', () => {
    const bodyRule = GLOBAL_CSS.slice(GLOBAL_CSS.indexOf('body {'), GLOBAL_CSS.indexOf('}', GLOBAL_CSS.indexOf('body {')))
    expect(bodyRule).toContain('Microsoft YaHei')
    expect(bodyRule).not.toContain('SimSun')
  })
})

describe('Phase 174 · 作用域挂载点', () => {
  it('FormFillView 根节点带 tams-simsun', () => {
    expect(FILL_VIEW).toContain('class="tams-page tams-simsun"')
  })

  it('FormRenderer 根节点带 tams-simsun（填写页与只读查看页共用）', () => {
    expect(RENDERER).toContain('class="form-renderer tams-simsun"')
  })

  it('富文本编辑区/只读区带 tams-simsun，工具栏不受影响', () => {
    expect(RICH_EDITOR).toContain('class="rich-text-body tams-simsun"')
    // 工具栏单独一层，没挂作用域 —— 图标按钮保持原样
    expect(RICH_EDITOR).toContain('class="rich-text-toolbar"')
  })

  it('配置中心预览弹窗带 tams-simsun（弹窗 teleport 到 body，靠自带类生效）', () => {
    expect(CONFIG_VIEW).toContain('class="tams-simsun"')
    expect(CONFIG_VIEW).toContain('v-model="previewVisible"')
  })
})

describe('Phase 174 · 渲染结果', () => {
  function def(
    key: string,
    label: string,
    field_type: string,
    options?: Record<string, unknown>,
  ): FormFieldDef {
    return { key, label, field_type, options: options ?? null, required: false, sort_order: 0 } as FormFieldDef
  }

  it('矩阵表的 el-table 落在宋体作用域里（表头/单元格随之继承）', () => {
    const wrapper = mount(FormRenderer, {
      props: {
        fields: [def('stats', '教师情况统计', 'matrix', { columns: ['合计'], rows: ['年龄构成'] })],
        modelValue: { cells: {} },
        formType: 'matrix',
        editable: false,
        preview: true,
      },
      global: { plugins: [ElementPlus] },
    })
    expect(wrapper.classes()).toContain('tams-simsun')
    expect(wrapper.find('.el-table').exists()).toBe(true)
  })

  it('平铺字段（doc）虽无 el-table，但输入框仍在作用域内', () => {
    const wrapper = mount(FormRenderer, {
      props: {
        fields: [def('history', '发展史内容', 'textarea'), def('plan', '计划', 'doc')],
        modelValue: {},
        formType: 'doc',
        editable: false,
        preview: true,
      },
      global: { plugins: [ElementPlus] },
    })
    expect(wrapper.classes()).toContain('tams-simsun')
    expect(wrapper.find('textarea').exists()).toBe(true)
  })
})
