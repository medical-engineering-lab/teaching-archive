/**
 * Phase 114 · Step 5「逐项对版」的**前端半边**：共享语料就是「落库值」。
 *
 * 这条 spec 与 `backend/tests/test_phase114_rich_text_parity.py` 是**一对**，读**同一份**
 * `src/test-utils/richMarkdownSamples.json`：
 *
 * - 这里证明「前端 打开 → 归一 的**落库值** == 语料里的字符串」（strict 条目）；
 * - 后端那边证明「把语料里的字符串喂进去，产出的 DOCX 正确」。
 *
 * ⇒ 两半合起来才是 Step 5 要焊的那个**接头**：**前端产出 == 后端消费**。
 *
 * ## 为什么不能只测一半
 *
 * 前端原有用例测的是「导出字符串 = 输入」，后端原有用例测的是「给定输入 → DOCX run 正确」
 * —— **两边各测自己的样例，接头没人验**。而接头（`<u>` /
 * `<span style="color:…;font-size:…">` 这个字符串约定）正是本次改动的核心。
 *
 * ## 本文件与 `roundtrip.spec.ts` 的分工
 *
 * `roundtrip.spec.ts` 管「**打开 → 保存** 这一动作本身的保真与幂等」；
 * 本文件管「**语料文件**这层契约」：它的结构 / 计数 / 标记与「落库值 == 语料」这条焊点。
 * 非 strict 条目的归一差异由 `roundtrip.spec.ts` 的**台账**锁定，本文件不重复登记。
 *
 * ## 第三组 `normalization`（Phase 114-C Step D）
 *
 * `legacy` / `conformance` 是**保真**语料（canonical）；`normalization` 是
 * **「非 canonical 输入 → canonical 输出」**：每条带 `expected`（缺省 = `text`），
 * 断言 `normalizeAfterOpen(text) === (expected ?? text)`。
 * 三段段落默认值（`text-align:left` / `margin-left:0pt` / `line-height:1`）、
 * 三维全零、以及**跨行写法**都属这一组 —— 它们的正确行为是**归一**，不是保真。
 */
import { existsSync, readFileSync } from 'node:fs'

import { Editor } from '@tiptap/core'
import { describe, expect, it } from 'vitest'

import corpus from '../test-utils/richMarkdownSamples.json'
import { buildRichTextExtensions, normalizeEditorMarkdown } from './tiptapRichText'

const FIXTURE_REL = 'src/test-utils/richMarkdownSamples.json'
const BACKEND_TEST_REL = '../backend/tests/test_phase114_rich_text_parity.py'

type Entry = {
  text: string
  /** canonical 条目：`true` = 逐字保真（硬），`false` = 允许仅空白归一。`normalization` 组不带该字段。 */
  strict?: boolean
  name?: string
  source?: string
  /** 仅 `normalization` 组：该形态**落库后**的正确值（缺省 = `text`）。 */
  expected?: string
}

const ALL_ENTRIES: Entry[] = [...corpus.legacy, ...corpus.conformance, ...corpus.normalization]

const label = (entry: Entry): string => entry.name ?? entry.source ?? '?'

/** 「打开 → 归一」的产物 —— 即 DR-005（C 档）下真正会写回数据库的字符串。 */
function normalizeAfterOpen(markdown: string): string {
  const element = document.createElement('div')
  document.body.appendChild(element)
  const editor = new Editor({
    element,
    extensions: buildRichTextExtensions(),
    content: markdown,
    contentType: 'markdown',
  })
  try {
    return normalizeEditorMarkdown(editor)
  } finally {
    editor.destroy()
  }
}

describe('Phase 114 Step 5 · 共享语料（前后端唯一真源）', () => {
  it('语料文件存在，且就是后端测试读的那一条路径', () => {
    expect(existsSync(FIXTURE_REL)).toBe(true)
    expect(existsSync(BACKEND_TEST_REL)).toBe(true)
    expect(readFileSync(BACKEND_TEST_REL, 'utf8')).toContain('richMarkdownSamples.json')
  })

  it('结构：legacy 26 / conformance 32 / normalization 5，每条 text 非空', () => {
    expect(corpus.legacy).toHaveLength(26)
    expect(corpus.conformance).toHaveLength(34)
    expect(corpus.normalization).toHaveLength(5)
    for (const entry of ALL_ENTRIES) {
      expect(entry.text, `${label(entry)} 的 text 为空`).not.toBe('')
    }
  })

  it('语料不含 `&nbsp;`（DR-005 归一后不该再有该实体）', () => {
    const bad = ALL_ENTRIES.filter((e) => e.text.includes('&nbsp;')).map(label)
    expect(bad).toEqual([])
  })

  it('含行内白名单的条目：字节稳定，或被**登记**为非 strict（清单扩大即红）', () => {
    // 这两条非 strict 的差异**不在行内标签本身**，而在别处：
    //   · 块级混合        → 列表 / 引用等块级语法归一；
    //   · 颜色 rgb 含空格 → style 属性值里的空格被规范化。
    // 后端对这两种形态都认（见 backend 那份的 test_unit_color_tolerates_*）。
    const NON_STRICT_INLINE = ['块级混合', '颜色 rgb 含空格']
    const inline = corpus.conformance.filter(
      (e) => e.text.includes('<u>') || e.text.includes('<span'),
    )
    expect(inline.length).toBeGreaterThan(0)
    expect(inline.filter((e) => e.strict !== true).map(label).sort()).toEqual(NON_STRICT_INLINE)
    // 纯行内形态（不含块级语法 / 非规范属性值）必须字节稳定
    expect(inline.filter((e) => e.strict === true).length).toBeGreaterThanOrEqual(6)
  })

  it('conformance 覆盖全部新形态：下划线 / 颜色 / 字号 / 合并 / 嵌套', () => {
    const texts = corpus.conformance.map((e) => e.text)
    expect(texts.some((t) => t.includes('<u>'))).toBe(true)
    expect(texts.some((t) => t.includes('color'))).toBe(true)
    expect(texts.some((t) => t.includes('font-size'))).toBe(true)
    expect(texts.some((t) => t.includes('color') && t.includes('font-size'))).toBe(true)
    expect(texts.some((t) => t.includes('**') && t.includes('<u>'))).toBe(true)
  })

  it('语料覆盖段落级全部新形态：`<p style=` / 四维声明 / 组合 / 跨行写法', () => {
    // Phase 114-C：对齐 / 缩进 / 行距三项能力此前在共享语料里**零命中** —— 这条补上覆盖性。
    // 2026-10-16：再加**首行缩进**（`text-indent`）—— 与 `margin-left`（整段）是两种能力，
    // 语料里必须各有一条，否则「两端焊点」只焊住了整段那一半。
    const texts = ALL_ENTRIES.map((e) => e.text)
    expect(texts.some((t) => t.includes('<p style=')), '没有块级 `<p style=` 条目').toBe(true)
    expect(texts.some((t) => t.includes('text-align'))).toBe(true)
    expect(texts.some((t) => t.includes('margin-left'))).toBe(true)
    expect(texts.some((t) => t.includes('line-height'))).toBe(true)
    expect(texts.some((t) => t.includes('text-indent'))).toBe(true)
    // 组合形态：**一个**标签里同时含三个声明
    expect(
      texts.some(
        (t) => t.includes('text-align') && t.includes('margin-left') && t.includes('line-height'),
      ),
    ).toBe(true)
    // 跨行写法（`<p style=` 与 `</p>` 分行）—— Step A 唯一动过的架构点，必须留一条
    expect(texts.some((t) => t.includes('<p style=') && t.includes('\n'))).toBe(true)
  })

  it('normalization：非 canonical 输入 → canonical 输出（前端落库值 == expected）', () => {
    // 本组**不是保真语料**：它的正确行为是**归一**（见文件头「expected 与第三组」）。
    const bad: string[] = []
    for (const entry of corpus.normalization) {
      const want = entry.expected ?? entry.text
      if (want === entry.text) {
        bad.push(`[${entry.name}] expected 与 text 相同（应属 conformance，不该在归一组）`)
      }
      const out = normalizeAfterOpen(entry.text)
      if (out !== want) {
        bad.push(`[${entry.name}] 落库值 ${JSON.stringify(out)} != expected ${JSON.stringify(want)}`)
      }
    }
    expect(bad, `有 ${bad.length} 条归一语料对不上:\n${bad.join('\n')}`).toEqual([])
  })
})

describe('Phase 114 Step 5 · 焊点：前端落库值 == 语料字符串（= 后端消费的那串）', () => {
  it('【硬】strict 条目：打开 → 归一 的落库值**逐字等于**语料字符串', () => {
    // 这条 + 后端 test_every_corpus_entry_renders_without_markup_leak 配对，
    // 才是「前端产出 == 后端消费」。任一端改了行为，必有一端先红。
    const bad: string[] = []
    for (const entry of ALL_ENTRIES.filter((e) => e.strict)) {
      const out = normalizeAfterOpen(entry.text)
      if (out !== entry.text) {
        bad.push(
          `${label(entry)} 落库值 ${JSON.stringify(out)} != 语料 ${JSON.stringify(entry.text)}`,
        )
      }
    }
    expect(bad, `有 ${bad.length} 条 strict 语料的落库值对不上:\n${bad.join('\n')}`).toEqual([])
  })
})
