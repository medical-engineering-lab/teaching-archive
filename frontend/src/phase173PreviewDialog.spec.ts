import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

/**
 * Phase 173：配置中心「预览」弹窗可读化。
 *
 * 用户反馈的原文是"弹窗里的字段标识、配置说明、必填，看着像给技术人员看的"，
 * 所以这里钉死三件**不该再出现**的东西 + 三件**必须出现**的东西。
 */

const mocks = vi.hoisted(() => ({
  listForms: vi.fn(async () => [
    {
      id: 23,
      form_no: '23',
      name: '新教师试讲记录',
      form_type: 'rich',
      form_frequency: 'semester',
      theme_code: 'S4',
      theme_seq: 2,
      display_no: 'S4-2',
      status: 1,
      remark: null,
      category_id: null,
      topics: [{ id: 4, code: 'S4', name: '教学建设' }],
    },
  ]),
  fetchFormDetail: vi.fn(async () => ({
    id: 23,
    form_no: '23',
    name: '新教师试讲记录',
    form_type: 'rich',
    form_frequency: 'semester',
    theme_code: 'S4',
    theme_seq: 2,
    display_no: 'S4-2',
    status: 1,
    remark: null,
    category_id: null,
    topics: [{ id: 4, code: 'S4', name: '教学建设' }],
    version: { id: 9, version_no: 2, status: 1, effective_year: null, template_path: null },
    fields: [
      {
        id: 1,
        key: 'name',
        label: '姓名',
        field_type: 'text',
        required: true,
        options: null,
        sort_order: 1,
      },
      {
        id: 2,
        key: 'record',
        label: '试讲内容与记录',
        field_type: 'textarea',
        required: false,
        options: { editor: 'markdown', ui_hint: '记录试讲过程与评议意见' },
        sort_order: 2,
      },
    ],
  })),
  fetchFormEmptyPdf: vi.fn(async () => new Blob(['%PDF'], { type: 'application/pdf' })),
  replaceFormTopics: vi.fn(async () => undefined),
  fetchCategoryTree: vi.fn(async () => []),
}))

vi.mock('@/api/forms', () => ({
  listForms: mocks.listForms,
  fetchFormDetail: mocks.fetchFormDetail,
  fetchFormEmptyPdf: mocks.fetchFormEmptyPdf,
  replaceFormTopics: mocks.replaceFormTopics,
}))

vi.mock('@/api/business', () => ({ fetchCategoryTree: mocks.fetchCategoryTree }))

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ hasPermission: () => true }),
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {}, params: {}, name: 'config' }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}))

import ConfigCenterView from '@/views/ConfigCenterView.vue'

const STUBS = {
  AcademicYearsView: true,
  RolesView: true,
  ReviewGrantsView: true,
}

async function openDialog() {
  const wrapper = mount(ConfigCenterView, {
    global: { plugins: [ElementPlus], stubs: STUBS },
  })
  await flushPromises()
  const previewButton = wrapper.findAll('button').find((item) => item.text() === '预览')
  expect(previewButton).toBeTruthy()
  await previewButton!.trigger('click')
  await flushPromises()
  return wrapper
}

describe('ConfigCenterView 预览弹窗（Phase 173）', () => {
  beforeEach(() => {
    vi.stubGlobal('URL', {
      createObjectURL: () => 'blob:mock',
      revokeObjectURL: () => undefined,
    })
  })

  it('标题是表名，不再是固定的「表格预览」', async () => {
    const wrapper = await openDialog()
    expect(wrapper.text()).toContain('新教师试讲记录')
    expect(wrapper.text()).not.toContain('表格预览')
  })

  it('顶部用一行说清「表号 · 主题 · 普通类型说明」', async () => {
    const wrapper = await openDialog()
    expect(wrapper.text()).toContain('表 S4-2')
    expect(wrapper.text()).toContain('S4 教学建设')
    expect(wrapper.text()).toContain('固定信息 + 大段文字记录')
    // 不再有 el-descriptions 的四个技术字段
    expect(wrapper.text()).not.toContain('结构类型')
    expect(wrapper.text()).not.toContain('当前版本')
  })

  it('不出现字段标识 / 配置说明 / 必填', async () => {
    const wrapper = await openDialog()
    const text_value = wrapper.text()
    expect(text_value).not.toContain('字段标识')
    expect(text_value).not.toContain('配置说明')
    expect(text_value).not.toContain('必填')
    expect(text_value).not.toContain('{"editor"')
  })

  it('列出「需要填写的内容」并用提示列展示 ui_hint', async () => {
    const wrapper = await openDialog()
    expect(wrapper.text()).toContain('空白表样式')
    expect(wrapper.text()).toContain('A4 纸')
    expect(wrapper.text()).toContain('需要填写的内容')
    expect(wrapper.text()).toContain('试讲内容与记录')
    expect(wrapper.text()).toContain('记录试讲过程与评议意见')
  })

  it('空白表 PDF 拿不到时给中性说明，不给红条', async () => {
    mocks.fetchFormEmptyPdf.mockRejectedValueOnce(new Error('LibreOffice 未安装'))
    const wrapper = await openDialog()
    expect(wrapper.text()).toContain('暂时无法生成空白表 PDF')
    expect(wrapper.find('.el-alert--error').exists()).toBe(false)
  })

  it('弹窗里以只读预览渲染在线表单', async () => {
    const wrapper = await openDialog()
    expect(wrapper.text()).toContain('在线表单')
    expect(wrapper.find('.form-renderer').exists()).toBe(true)
    expect(wrapper.find('.flat-wide').exists()).toBe(true)
  })
})
