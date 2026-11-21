/**
 * Phase 172：维护档案配置器的**状态语义**收口 —— 源码契约。
 *
 * 背景（2026-10-21 用户裁决）：配置器是**操作界面**，不是档案历史界面。
 * 用户只需要知道「现在能不能配」，不需要知道后端是 `ARCHIVED` 还是 `VOID`。
 * 后端六态继续保留（它承载判重），前端只做展示映射 —— 这个文件钉住映射本身。
 *
 * Phase 175 起，三栏选表器抽成 `MaintenanceFormPicker.vue`（管理端与「我维护的档案」
 * 共用），学年来源抽成 `useCurrentAcademicYear`。语义没变，只是**落点从一份文件
 * 变成三份**，所以这里按职责分别读源码，断言口径保持不变。
 *
 * 可证伪：
 * - 把 `ARCHIVED` 改回「已归档」→ 本文件红；
 * - 把「上一轮已归档，可开新周期」加回 `rowHint` → 本文件红；
 * - 把学年下拉加回配置器 → 本文件红；
 * - 把「仅附件档案」入口加回 footer → 本文件红。
 *
 * 行为级验证在 `components/MaintenanceConfigPanel.spec.ts` / `MaintenanceFormPicker.spec.ts`
 * （真挂载 + 真点），这里只钉「文案 / 结构 / 调用」。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
}

/** 去掉注释（块 / 行 / HTML），避免「只写在注释里」被当成渲染点。 */
function stripComments(text: string): string {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
    .replace(/<!--[\s\S]*?-->/g, '')
}

function sliceBetween(src: string, startMark: string, endMark: string): string {
  const start = src.indexOf(startMark)
  expect(start, `缺少 ${startMark}`).toBeGreaterThan(-1)
  const end = src.indexOf(endMark, start)
  return end < 0 ? src.slice(start) : src.slice(start, end)
}

/** 管理端配置器：外壳（顶部参数 / footer / 预览 / 提交）。 */
const PANEL = stripComments(source('./components/MaintenanceConfigPanel.vue'))
/** 三栏选表器：状态映射 / 中栏表格 / 已选清单（Phase 175 抽出，两处共用）。 */
const PICKER = stripComments(source('./components/MaintenanceFormPicker.vue'))
/** 当前学年来源（Phase 175 抽出，两个配置器共用）。 */
const YEAR = stripComments(source('./composables/useCurrentAcademicYear.ts'))

/** 状态映射表（script 区）。 */
const LABEL_BLOCK = sliceBetween(PICKER, 'const CONFIG_STATUS_LABELS', 'type ConfigStatusTag')
/** 管理端配置弹窗（顶部参数 + 选表器挂载 + footer）。 */
const CONFIG_TEMPLATE = sliceBetween(PANEL, 'v-model="createVisible"', 'title="提交前预览"')
/** 选表器模板（左主题 / 中表格 / 右已选）。 */
const PICKER_TEMPLATE = sliceBetween(PICKER, 'class="form-picker"', '<style scoped>')
/** 说明列函数。 */
const ROW_HINT = sliceBetween(PICKER, 'function rowHint(', 'function formRowClass')

function labelEntries(): Record<string, string> {
  const out: Record<string, string> = {}
  for (const match of LABEL_BLOCK.matchAll(/([A-Z_]+):\s*'([^']+)'/g)) {
    out[match[1]] = match[2]
  }
  return out
}

describe('Phase 172 §一：六态只在内部，界面只剩四态', () => {
  it('UNCONFIGURED / ARCHIVED / VOID 全部映射为「可配置」', () => {
    const labels = labelEntries()
    expect(labels.UNCONFIGURED).toBe('可配置')
    expect(labels.ARCHIVED).toBe('可配置')
    expect(labels.VOID).toBe('可配置')
  })

  it('维护中 / 待归档 / 不可配置 各自独立', () => {
    const labels = labelEntries()
    expect(labels.IN_PROGRESS).toBe('维护中')
    expect(labels.FINALIZED_NOT_ARCHIVED).toBe('待归档')
    expect(labels.BLOCKED_DATA).toBe('不可配置')
  })

  it('映射结果去重后正好四种，且不含旧说法', () => {
    const values = [...new Set(Object.values(labelEntries()))]
    expect(values.sort()).toEqual(['不可配置', '可配置', '待归档', '维护中'].sort())
    for (const legacy of ['未配置', '已归档', '已作废', '数据异常']) {
      expect(values, legacy).not.toContain(legacy)
    }
  })

  it('状态颜色：可配置 success / 维护中 warning / 待归档 primary / 不可配置 danger', () => {
    const tagBlock = sliceBetween(PICKER, 'const CONFIG_STATUS_TAGS', 'function configStatusLabel')
    const tags: Record<string, string> = {}
    for (const match of tagBlock.matchAll(/([A-Z_]+):\s*'([a-z]+)'/g)) {
      tags[match[1]] = match[2]
    }
    expect(tags.UNCONFIGURED).toBe('success')
    expect(tags.ARCHIVED).toBe('success')
    expect(tags.VOID).toBe('success')
    expect(tags.IN_PROGRESS).toBe('warning')
    expect(tags.FINALIZED_NOT_ARCHIVED).toBe('primary')
    expect(tags.BLOCKED_DATA).toBe('danger')
  })
})

describe('Phase 172 §一：说明列只说「现在能不能配」', () => {
  it('后端给了原因就原样透出', () => {
    expect(ROW_HINT).toContain('if (option.blocked_reason) return option.blocked_reason')
  })

  it('可配置一律「—」，不再解释上一轮怎么结束的', () => {
    expect(ROW_HINT).toContain("return '—'")
    expect(ROW_HINT).not.toContain('上一轮已归档')
    expect(ROW_HINT).not.toContain('上一轮已作废')
    expect(ROW_HINT).not.toContain('可开新周期')
    expect(ROW_HINT).not.toContain('可重新配置')
  })

  it('待归档单独给一句「归档后可配置新周期」', () => {
    expect(ROW_HINT).toContain("option.status === 'FINALIZED_NOT_ARCHIVED'")
    expect(ROW_HINT).toContain('已提交，归档后可配置新周期')
  })

  it('配置器渲染区不再出现「未配置 / 已归档 / 已作废」', () => {
    for (const legacy of ['未配置', '已归档', '已作废']) {
      expect(CONFIG_TEMPLATE, legacy).not.toContain(legacy)
      expect(PICKER_TEMPLATE, legacy).not.toContain(legacy)
    }
  })
})

describe('Phase 172 §二：主题计数加「可选」前缀', () => {
  it('左栏计数是「可选 X/Y」，不是光秃秃的 X/Y', () => {
    expect(PICKER_TEMPLATE).toContain('可选 {{ theme.total - theme.blocked }}/{{ theme.total }}')
  })
})

describe('Phase 172 §三：截止日期留空的兜底说明', () => {
  it('日期框 placeholder 说明「留空自动设置」', () => {
    expect(CONFIG_TEMPLATE).toContain('placeholder="留空则按学年或学期结束日自动设置"')
    expect(CONFIG_TEMPLATE).not.toContain('placeholder="截止日期（可空）"')
  })

  it('日期框下方三档说明与后端分档一一对应', () => {
    expect(CONFIG_TEMPLATE).toContain('全学年取学年结束日')
    expect(CONFIG_TEMPLATE).toContain('第一学期取第一学期结束日')
    expect(CONFIG_TEMPLATE).toContain('第二学期取第二学期结束日')
  })

  it('提交预览把「按学年周期」换成「按所选学年/学期结束日自动设置」', () => {
    const preview = sliceBetween(PANEL, 'title="提交前预览"', 'title="提交结果"')
    expect(preview).toContain('按所选学年/学期结束日自动设置')
  })
})

describe('Phase 172 §四：配置器只配当前学年', () => {
  it('学年来自 listAcademicYears + is_current，而不是前端按自然年造下拉', () => {
    expect(YEAR).toContain("import { listAcademicYears, type AcademicYear } from '@/api/admin'")
    expect(YEAR).toContain('listAcademicYears()')
    expect(YEAR).toContain('item.is_current && item.status === 1')
    // 旧写法：前端 [current, current-1, current-2, current-3] 下拉
    expect(PANEL).not.toContain('yearOptions')
    expect(CONFIG_TEMPLATE).not.toContain('v-for="year in yearOptions"')
  })

  it('顶部是只读文本「当前学年：…」，不是下拉', () => {
    expect(CONFIG_TEMPLATE).toContain('当前学年：')
    expect(CONFIG_TEMPLATE).toContain('{{ academicYearText }}')
    // 学年 select 已下线（学期仍保留 radio）
    expect(CONFIG_TEMPLATE).not.toContain('v-model="createForm.year"')
  })

  it('取不到当前学年时回退自然年，但不是重新给下拉', () => {
    expect(YEAR).toContain('const fallback = new Date().getFullYear()')
    expect(YEAR).toContain('${fallback}-${fallback + 1}')
  })
})

describe('Phase 172 §五：「仅附件档案」入口下线', () => {
  it('按钮 / 函数 / 汇总字段 / 文案全部移除', () => {
    for (const src of [PANEL, PICKER]) {
      expect(src).not.toContain('submitAttachmentOnly')
      expect(src).not.toContain('attachmentOnly')
      expect(src).not.toContain('仅附件档案')
    }
    expect(CONFIG_TEMPLATE).not.toContain('仅附件')
    expect(PICKER_TEMPLATE).not.toContain('仅附件')
  })

  it('footer 只剩「取消 / 预览并提交」，没有旁路入口', () => {
    const footer = sliceBetween(CONFIG_TEMPLATE, '<template #footer>', '</template>')
    expect(footer).toContain('createVisible = false')
    expect(footer).toContain('openPreview')
    expect(footer).not.toContain('createMaintenanceAssignments')
  })

  it('逐表提交仍走同一个接口（`form_id = null` 的兼容路径不在前端了）', () => {
    const submit = sliceBetween(PANEL, 'async function submitSelected(', 'function finishSubmit')
    expect(submit).toContain('form_id: form.form_id')
    expect(submit).not.toContain('form_id: null')
  })
})
