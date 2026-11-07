/**
 * Phase 114 · **准入门槛**：富文本 Markdown 往返保真（真 Editor + 逐字比对）。
 *
 * ## 为什么这是「门槛」而不是普通回归
 *
 * 换编辑器丢格式这件事是**沉默**的：不抛异常、不改类型、门禁不会红，
 * 只有**用户在界面上点一次保存**才发生。所以必须在切换之前，用**线上真实存量值**
 * 把「打开 → 保存」这个动作跑一遍，逐字比对。
 *
 * ## 判定（2026-10-14 用户裁决，见 `docs/decisions/DR-004`）
 *
 * 1. `serialize(parse(原文)) === 原文` 为**硬标准**，除下一条豁免外一律不许有差异。
 * 2. **豁免（已裁决）**：字段值的**尾随空行**不属于内容 → 首次往返允许归一
 *    （`"a\n"` → `"a"`；`"a\n\n"` **不**受影响，逐字保留）。这是 **DR-004** 的结论。
 * 3. **DR-004 的不适用栏 = 本文件第二组测试**：**段落之间**的空行（段落分隔）**不得被吞**
 *    —— 那是内容，不是格式冗余。
 * 4. 豁免的前提是**幂等**（已实测并写死）：1× = 2× = … = 5× 收敛到**同一个不动点**，
 *    否则「显示不变」就可能靠**逐次退化**实现。
 * 5. **多余空行**（≥2 个连续空行）已于 2026-10-14 裁决为 **C 档：归一到 1 个空行**
 *    —— 见 [`DR-005`](../../../docs/decisions/DR-005-rich-text-redundant-blank-lines.md)
 *    的「裁决补记①」，口径落 `docs/当前口径.md` §5.4。归一由产品出口
 *    `normalizeEditorMarkdown()` 落地，故它在本文件里**是硬标准**（「DR-005 归一」用例组）；
 *    另有一条**成因快照**台账锁定上游的 `&nbsp;` 注入机制 —— 它**不是**通过标准，
 *    是「为什么必须归一」的证据。
 *
 * ## 分层（不要合并）
 *
 * | 组 | 断言 | 语料 |
 * |---|---|---|
 * | 硬 · 逐字一致 | `out === text` | 全部 `strict: true` 条目 |
 * | 硬 · 零内容丢失 | `out === text.replace(/\n$/, '')`（只差那一个终止符） | 存量 `strict: false` 条目 |
 * | 硬 · 仅空白归一 | 去掉全部空白后严格相等 | 口径 `strict: false` 条目 |
 * | 硬 · 段落不被合并 | 非空块数不减少（DR-004 不适用栏） | **全部**语料 + 段落形态专测 |
 * | 硬 · 换行骨架不变 | 非换行段折叠成 `X` 后逐字相等（**双向**：合并与拆分都抓） | **全部**语料 + 段落形态专测 |
 * | 硬 · 幂等收敛 | 连续 5 次往返全部等于第 1 次输出 | **全部**语料 |
 * | 硬 · 空行归一到 1 个 | 归一后没有「≥2 连续空行」，也不含 `&nbsp;` | 阶梯档 k=2…12 + **全部**语料 |
 * | 硬 · 归一无损 / 零影响 | 归一不丢内容、不合并段落；现有 49 条语料归一前后**逐字不变** | **全部**语料 |
 * | 台账（锁定） | 差异清单**不得扩大** | 两个 `*_LEDGER` 常量 |
 *
 * ## 方法学坑（**踩过，别再踩**）
 *
 * 必须用**真 `Editor`** + `setContent(md, { contentType: 'markdown' })`。
 * 直接调 `MarkdownManager.parse()` 时行内 HTML 会被当**纯文本并转义**（`<u>` → `&lt;u&gt;`），
 * 于是会得出「Tiptap 不支持内联 HTML」的**错误结论**。见 `docs/phase114-tiptap-probe.md` §3。
 */
import { Editor } from '@tiptap/core'
import { describe, expect, it } from 'vitest'

import { CONFORMANCE_CORPUS, LEGACY_RICH_TEXT_CORPUS } from '../test-utils/legacyRichTextCorpus'
import {
  buildRichTextExtensions,
  HtmlTextStyle,
  HtmlUnderline,
  normalizeEditorMarkdown,
} from './tiptapRichText'

/** 开一个**真 Editor**（与线上组件同一条扩展链），载入 markdown 原文。 */
function openEditor(markdown: string): Editor {
  const element = document.createElement('div')
  document.body.appendChild(element)
  return new Editor({
    element,
    extensions: buildRichTextExtensions(),
    content: markdown,
    contentType: 'markdown',
  })
}

/** 「打开 → 保存」：原文 → 真 Editor → serialize。返回值即会被写回数据库的字符串。 */
function serializeAfterOpen(markdown: string): string {
  const editor = openEditor(markdown)
  try {
    return editor.getMarkdown()
  } finally {
    editor.destroy()
  }
}

/** 连续往返 `times` 次，逐次记录输出（用于「收敛到不动点」判定）。 */
function serializeChain(markdown: string, times: number): string[] {
  const out: string[] = []
  let current = markdown
  for (let i = 0; i < times; i += 1) {
    current = serializeAfterOpen(current)
    out.push(current)
  }
  return out
}

/** 「打开 → 保存」**归一后**的结果 —— 即 DR-005（C 档）下真正会写回数据库的字符串。 */
function normalizeAfterOpen(markdown: string): string {
  const editor = openEditor(markdown)
  try {
    return normalizeEditorMarkdown(editor)
  } finally {
    editor.destroy()
  }
}

/** 阶梯档：`甲` + k 个 `\n` + `乙`（DR-005 的 k 表）。 */
const staircase = (k: number): string => `甲${'\n'.repeat(k)}乙`

/** 把 `actual` 与 `expected` 的差异渲染成可读的定位串（首处差异 + 转义全文）。 */
function describeMismatch(label: string, expected: string, actual: string): string {
  let i = 0
  while (i < expected.length && i < actual.length && expected[i] === actual[i]) i += 1
  return [
    `${label}  首处差异 @${i}  len ${expected.length} → ${actual.length}`,
    `  expected=${JSON.stringify(expected)}`,
    `  actual  =${JSON.stringify(actual)}`,
  ].join('\n')
}

/** 去掉全部空白字符后的形态（用于「仅空白归一」这一层的比较）。 */
const withoutWhitespace = (s: string): string => s.replace(/\s+/g, '')

/**
 * 非空「块」数：按**连续空行**切分后去掉空白块。
 *
 * 用途 = DR-004「不适用」栏的机器判据：**段落分隔被吞**必然表现为
 * 两个块合并成一个 → 该数**减少**。它比钉具体字节形态稳（不会因为
 * 「末尾补一个空行」这类合法差异而误报）。
 */
const blockCount = (s: string): number =>
  s.split(/\n{2,}/).filter((block) => block.trim() !== '').length

/**
 * **换行骨架**：把每一段「非换行字符」折叠成 `X`，只留换行结构。
 *
 * 用途 = DR-004「不适用」栏的**真守卫**（比 `blockCount` 强，且**双向**）：
 * - `blockCount` 只断言「块数**不减少**」→ 抓得到**段落被合并**，
 *   但抓不到**段落被拆开**（凭空多一个空行让 1 块变 2 块 → 块数**增加**，照样过）；
 * - 骨架比对**同时**抓合并与拆分。
 *
 * 两处**刻意归一**（都属「首尾的换行不是内容」，见 DR-004 / DR-005）：
 * 1. 掐掉**首尾**换行 —— 行首/行末的空行不夹在两个内容块之间；
 * 2. `≥3` 个连续换行折叠成 2 —— 「多余空行的个数」属 **DR-005**，本守卫只管「分隔符还在不在」。
 */
const newlineSkeleton = (s: string): string =>
  s
    .replace(/[^\n]+/g, 'X')
    .replace(/\n{3,}/g, '\n\n')
    .replace(/^\n+|\n+$/g, '')

/** 两组语料合并（多处用同一份清单，别各写各的）。 */
const ALL_CORPUS: { label: string; text: string }[] = [
  ...LEGACY_RICH_TEXT_CORPUS.map((c) => ({ label: `[${c.source}]`, text: c.text })),
  ...CONFORMANCE_CORPUS.map((c) => ({ label: `[${c.name}]`, text: c.text })),
]

/** 段落形态专测（DR-004「不适用」栏的正例）。 */
const PARAGRAPH_SEPARATOR_CASES = [
  '甲\n\n乙',
  '甲\n\n乙\n\n丙',
  '甲\n\n乙\n\n丙\n\n丁',
  '甲\n\n乙\n\n',
  '第一段\n\n第二段',
]

/**
 * 台账 1：口径语料里**未达严格逐字一致**的条目（实测所得，**DR-004 已裁决接受**）。
 * 全部是空白 / 格式归一（末块补空行、表格列宽填充、属性值内空格规范化），逐一实测幂等。
 * 清单扩大 = 出现新差异 → 测试红（这就是台账的牙）。
 */
const PENDING_CONFORMANCE_NORMALIZATION = [
  '一级标题',
  '三级标题',
  '无序列表',
  '有序列表',
  '引用',
  '代码块',
  '表格',
  '块级混合',
  '颜色 rgb 含空格',
]

/**
 * 台账 2 · **上游空段落序列化器的成因快照**（`&nbsp;` 注入机制）。
 *
 * ⚠️ **这不是通过标准** —— 它锁定的是**上游 Tiptap 的行为**：空段落仅在
 * 「**前一个兄弟节点也是空段落**」时才产出 `&nbsp;`（`@tiptap/extension-paragraph`
 * 的 `EMPTY_PARAGRAPH_MARKDOWN`）。那是 DR-005「**为什么必须归一**」的证据。
 * 上游若改了这处机制，本条会红 —— 红的意思是「回来看一眼：归一还要不要留着」，
 * **不是**「实现坏了」。
 *
 * 实测（真 Editor；形态 `甲` + k 个 `\n` + `乙`）：
 *
 * | k | 产物 | 判定 |
 * |---|---|---|
 * | 2 | `甲\n\n乙` | 逐字保留 |
 * | 3 | `甲\n\n乙` | **掉 1 个空行** |
 * | 4 | `甲\n\n\n\n乙` | 逐字保留 |
 * | 5 | `甲\n\n\n\n乙` | **掉 1 个空行** |
 * | 6 | `甲\n\n\n\n&nbsp;\n\n乙` | **注入 `&nbsp;` 实体** |
 * | 8 | `甲\n\n\n\n&nbsp;\n\n&nbsp;\n\n乙` | 每多 2 个空行多一个 `&nbsp;` |
 *
 * 结论：**不是「奇偶」那么简单，而是一条阶梯** —— k 落到 3 / 5 / … 掉 1 个空行；
 * k ≥ 6 起还会写入 `&nbsp;`（后端白名单不认该实体 → 会按**字面文本**落到 PDF）。
 * 存量语料**不含**任何 k ≥ 3 的形态；**2026-10-14 裁决 C 档后**，上面的产物再经
 * `normalizeEditorMarkdown()` 归一即一律回到「1 个空行」、且 `&nbsp;` **不再出现**
 * （见下面「DR-005 归一」用例组）。本表**仍保留** —— 它解释了**为什么**要归一。
 */
const REDUNDANT_BLANK_LINE_CASES: [string, string][] = [
  ['甲\n\n\n乙', '甲\n\n乙'],
  ['甲\n\n\n', '甲\n\n'],
  ['甲\n\n\n\n乙', '甲\n\n\n\n乙'],
  ['甲\n\n\n\n\n乙', '甲\n\n\n\n乙'],
  ['甲\n\n\n\n\n\n乙', '甲\n\n\n\n&nbsp;\n\n乙'],
  ['甲\n\n\n\n\n\n\n\n乙', '甲\n\n\n\n&nbsp;\n\n&nbsp;\n\n乙'],
]

const legacyPending = LEGACY_RICH_TEXT_CORPUS.filter((c) => !c.strict)
const legacyStrict = LEGACY_RICH_TEXT_CORPUS.filter((c) => c.strict)
const conformanceStrict = CONFORMANCE_CORPUS.filter((c) => c.strict)
const conformancePending = CONFORMANCE_CORPUS.filter((c) => !c.strict)

describe('Phase 114 准入门槛 · 语料自检（防止语料被清空后测试变成空转）', () => {
  it('两组语料都非空、且 strict / 非 strict 两侧都有', () => {
    expect(LEGACY_RICH_TEXT_CORPUS.length).toBeGreaterThanOrEqual(20)
    expect(CONFORMANCE_CORPUS.length).toBeGreaterThanOrEqual(20)
    expect(legacyStrict.length).toBeGreaterThan(0)
    expect(legacyPending.length).toBeGreaterThan(0)
    expect(conformanceStrict.length).toBeGreaterThan(0)
    expect(conformancePending.length).toBeGreaterThan(0)
    for (const c of LEGACY_RICH_TEXT_CORPUS) {
      expect(c.source, 'source 必须形如 表号/字段key').toMatch(/^\d+(-\d+)?\/[A-Za-z0-9_]+$/)
    }
  })
})

describe('Phase 114 准入门槛 · 存量真实值（线上库实取）', () => {
  it('【硬】strict 条目：原文 → 真 Editor → getMarkdown() **逐字一致**', () => {
    const mismatches: string[] = []
    for (const c of legacyStrict) {
      const out = serializeAfterOpen(c.text)
      if (out !== c.text) mismatches.push(describeMismatch(`[${c.source}]`, c.text, out))
    }
    expect(
      mismatches,
      `有 ${mismatches.length}/${legacyStrict.length} 条 strict 存量值往返后字节不同:\n\n${mismatches.join('\n\n')}`,
    ).toEqual([])
  })

  it('【硬】非 strict 条目：唯一差异 = 尾随 `\\n`（DR-004 豁免），内容零丢失', () => {
    const mismatches: string[] = []
    for (const c of legacyPending) {
      // 语料侧先自证：这批**确实**以单个 \n 结尾（否则它不该在非 strict 组里）
      if (!c.text.endsWith('\n')) {
        mismatches.push(`[${c.source}] 语料分类错误：不以 \\n 结尾却被标为非 strict`)
        continue
      }
      const out = serializeAfterOpen(c.text)
      // 精确断言：就是「去掉那一个尾随换行」—— 不允许出现第二种差异
      if (out !== c.text.replace(/\n$/, '')) {
        mismatches.push(describeMismatch(`[${c.source}]`, c.text.replace(/\n$/, ''), out))
      }
    }
    expect(
      mismatches,
      `有 ${mismatches.length}/${legacyPending.length} 条非 strict 存量值的差异不止「尾随终止符」:\n\n${mismatches.join('\n\n')}`,
    ).toEqual([])
  })
})

describe('Phase 114 准入门槛 · 口径符合性（含裁决 1/2 的 <u> / <span style>）', () => {
  it('【硬】strict 条目：原文 → 真 Editor → getMarkdown() **逐字一致**', () => {
    const mismatches: string[] = []
    for (const c of conformanceStrict) {
      const out = serializeAfterOpen(c.text)
      if (out !== c.text) mismatches.push(describeMismatch(`[${c.name}]`, c.text, out))
    }
    expect(
      mismatches,
      `有 ${mismatches.length}/${conformanceStrict.length} 条 strict 口径形态往返后字节不同:\n\n${mismatches.join('\n\n')}`,
    ).toEqual([])
  })

  it('【硬】非 strict 条目：**仅空白归一**，不得有内容差异', () => {
    const mismatches: string[] = []
    for (const c of conformancePending) {
      const out = serializeAfterOpen(c.text)
      if (withoutWhitespace(out) !== withoutWhitespace(c.text)) {
        mismatches.push(describeMismatch(`[${c.name}]`, c.text, out))
      }
    }
    expect(
      mismatches,
      `有 ${mismatches.length}/${conformancePending.length} 条非 strict 口径形态出现**非空白**差异（真丢内容）:\n\n${mismatches.join('\n\n')}`,
    ).toEqual([])
  })

  it('下划线产出 `<u>`，**不是** Tiptap 默认的 `++…++`', () => {
    const editor = openEditor('<p>样例文本</p>')
    try {
      editor.commands.selectAll()
      editor.commands.setUnderline()
      const md = editor.getMarkdown()
      expect(md).toBe('<u>样例文本</u>')
      expect(md).not.toContain('++')
    } finally {
      editor.destroy()
    }
  })

  it('颜色 / 字号产出受控 `<span style>`（color 在前、font-size 在后）', () => {
    const editor = openEditor('<p>样例文本</p>')
    try {
      editor.commands.selectAll()
      editor.commands.setColor('#ff0000')
      editor.commands.setFontSize('20pt')
      expect(editor.getMarkdown()).toBe('<span style="color:#ff0000;font-size:20pt">样例文本</span>')
    } finally {
      editor.destroy()
    }
  })
})

describe('Phase 114 准入门槛 · 段落分隔不得被吞（DR-004「不适用」栏 · 独立守卫）', () => {
  it('【硬】段落形态专测：段与段之间的空行**逐字保留**', () => {
    const bad: string[] = []
    for (const text of PARAGRAPH_SEPARATOR_CASES) {
      const out = serializeAfterOpen(text)
      if (out !== text) bad.push(describeMismatch(`[${JSON.stringify(text)}]`, text, out))
    }
    expect(bad, `段落分隔被改写 ${bad.length} 条:\n\n${bad.join('\n\n')}`).toEqual([])
  })

  it('【硬】全语料：往返后**非空块数不减少**（= 段落没有被合并）', () => {
    const bad: string[] = []
    for (const c of ALL_CORPUS) {
      const out = serializeAfterOpen(c.text)
      const before = blockCount(c.text)
      const after = blockCount(out)
      if (after < before) {
        bad.push(`${c.label} 块数 ${before} → ${after}（段落被合并）: ${JSON.stringify(out)}`)
      }
    }
    expect(bad, `有 ${bad.length} 条出现段落合并:\n\n${bad.join('\n')}`).toEqual([])
  })

  it('【硬】全语料 **换行骨架不变**（DR-004「不适用」栏的真守卫：既不许合并、也不许拆分）', () => {
    // 为什么还要这一条：`blockCount` 只防「块数减少」= 只防**合并**。
    // 而「把 1 段拆成 2 段」会让块数**增加**，`blockCount` 放行 —— 骨架比对把它抓回来。
    const bad: string[] = []
    for (const c of ALL_CORPUS) {
      const out = serializeAfterOpen(c.text)
      const before = newlineSkeleton(c.text)
      const after = newlineSkeleton(out)
      if (before !== after) {
        bad.push(`${c.label} 骨架 ${JSON.stringify(before)} → ${JSON.stringify(after)}`)
      }
    }
    expect(bad, `有 ${bad.length} 条换行骨架变了:\n\n${bad.join('\n')}`).toEqual([])
  })
})

describe('Phase 114 准入门槛 · 幂等（收敛到不动点，全部语料）', () => {
  it('【硬】连续 5 次往返：第 1 次输出 == 第 2 次 == … == 第 5 次', () => {
    // 为什么是 5 次而不是 2 次：只比一次对不出「逐次退化」——
    // 每次掉一点点、每次都和前一次相等（如每轮吃掉一个空行）也能通过 1-vs-2。
    const unstable: string[] = []
    for (const c of ALL_CORPUS) {
      const seq = serializeChain(c.text, 5)
      if (!seq.every((s) => s === seq[0])) {
        unstable.push(`${c.label} 未收敛: ${JSON.stringify(seq)}`)
      }
    }
    expect(
      unstable,
      `非幂等/未收敛 ${unstable.length} 条:\n\n${unstable.join('\n')}`,
    ).toEqual([])
  })
})

describe('Phase 114 准入门槛 · 台账（清单锁定，扩大即红）', () => {
  it('口径侧差异清单 == 台账（清单扩大即出现新差异 → 红）', () => {
    const actual = conformancePending.map((c) => c.name).sort()
    expect(actual).toEqual([...PENDING_CONFORMANCE_NORMALIZATION].sort())
  })

  it('存量侧差异清单 == 台账（数字对不上即红）', () => {
    expect(legacyPending.length).toBe(10)
    for (const c of legacyPending) expect(c.text.endsWith('\n')).toBe(true)
  })

  it('【台账·成因快照】多余空行的折叠 / `&nbsp;` 注入（DR-005 已裁决 C 档，见下组）', () => {
    // 这条**不是通过标准**：它记录一组已实测、但尚未裁决的行为（见 DR-005）。
    // 若哪天行为变了，这条会红 —— 那是提醒「去把 DR-005 收口」，不是「实现坏了」。
    const actual = REDUNDANT_BLANK_LINE_CASES.map(([input]) => serializeAfterOpen(input))
    expect(actual).toEqual(REDUNDANT_BLANK_LINE_CASES.map(([, expected]) => expected))
    for (const [input, expected] of REDUNDANT_BLANK_LINE_CASES) {
      expect(blockCount(serializeAfterOpen(input)), `${JSON.stringify(input)} 段落数变了`).toBe(
        blockCount(expected),
      )
    }
  })
})

describe('Phase 114 准入门槛 · 边界与安全', () => {
  it('空串 → 空串（不产出占位内容）', () => {
    expect(serializeAfterOpen('')).toBe('')
  })

  it('钩子判空：空内容不产出 `<u></u>` / `<span style="">` 空壳', () => {
    // 直接调钩子，钉死「判空」这条硬约束（不依赖上层的空文档行为）
    const emptyChildren = { renderChildren: () => '' }
    expect(HtmlUnderline.config.renderMarkdown?.({ type: 'underline', attrs: {} }, emptyChildren)).toBe('')
    expect(HtmlTextStyle.config.renderMarkdown?.({ type: 'textStyle', attrs: {} }, emptyChildren)).toBe('')
  })

  it('白名单外 style 被安全丢弃（不落成任何标签）', () => {
    const out = serializeAfterOpen('前 <span style="position:absolute;top:0">怪东西</span> 后')
    expect(out).toBe('前 怪东西 后')
    expect(out).not.toContain('position')
  })

  it('未闭合 `<u>` 不产出半个标签（标签被吞，只剩文本）', () => {
    const out = serializeAfterOpen('前 <u>未闭合 后')
    expect(out).toBe('前 未闭合 后')
    expect(out).not.toContain('<u>')
  })
})

describe('Phase 114 准入门槛 · DR-005 归一（「≥2 个连续空行」→「1 个空行」，裁决 C 档）', () => {
  it('【硬】阶梯全档：k = 2…12 一律归一到「恰好 1 个空行」，且**不含 `&nbsp;`**', () => {
    // 依据：decisions/DR-005 裁决补记①（2026-10-14 用户裁决 C 档）+ 当前口径.md §5.4。
    // 「1 个空行」在 Markdown 里就是**段落分隔本身**（`甲\n\n乙`），所以 k ≥ 2 全部收敛到同一个值。
    const bad: string[] = []
    for (let k = 2; k <= 12; k += 1) {
      const out = normalizeAfterOpen(staircase(k))
      if (out !== '甲\n\n乙') bad.push(`k=${k} 得到 ${JSON.stringify(out)}（期望 ${JSON.stringify('甲\n\n乙')}）`)
      if (out.includes('&nbsp;')) bad.push(`k=${k} 归一后仍含 &nbsp;：${JSON.stringify(out)}`)
    }
    expect(bad, `阶梯档归一失败 ${bad.length} 处:\n\n${bad.join('\n')}`).toEqual([])
  })

  it('【硬】恰好 1 个空行 = 段落分隔 = **逐字不动**（行首 / 行中 / 行末三处）', () => {
    // 护栏 ①：这是本规则的**反面边界** —— 只要「恰好 1 个空行」，不论在文档哪一处都不许改。
    const cases = ['甲\n\n乙', '甲\n\n乙\n\n丙', '甲\n\n乙\n\n', '\n\n甲', '第一段\n\n第二段']
    const bad: string[] = []
    for (const text of cases) {
      const out = normalizeAfterOpen(text)
      if (out !== text) bad.push(describeMismatch(`[${JSON.stringify(text)}]`, text, out))
    }
    expect(bad, `恰好 1 个空行被改写 ${bad.length} 条:\n\n${bad.join('\n\n')}`).toEqual([])
  })

  it('【硬】全语料：归一后无 `&nbsp;`、无内容丢失、段落不合并、骨架不变', () => {
    const bad: string[] = []
    for (const c of ALL_CORPUS) {
      const raw = serializeAfterOpen(c.text)
      const out = normalizeAfterOpen(c.text)
      if (out.includes('&nbsp;')) bad.push(`${c.label} 归一后含 &nbsp;：${JSON.stringify(out)}`)
      if (withoutWhitespace(out) !== withoutWhitespace(c.text)) {
        bad.push(describeMismatch(`${c.label}（归一丢了内容）`, c.text, out))
      }
      if (blockCount(out) !== blockCount(raw)) {
        bad.push(`${c.label} 块数 ${blockCount(raw)} → ${blockCount(out)}（段落被合并）`)
      }
      if (newlineSkeleton(out) !== newlineSkeleton(raw)) {
        bad.push(
          `${c.label} 骨架 ${JSON.stringify(newlineSkeleton(raw))} → ${JSON.stringify(newlineSkeleton(out))}`,
        )
      }
    }
    expect(bad, `有 ${bad.length} 条归一后不合规:\n\n${bad.join('\n')}`).toEqual([])
  })

  it('【硬】归一是**幂等**的（全语料 + 阶梯档：归一两次 == 归一一次）', () => {
    // 护栏 ②：口径要能当「不动点」用 —— 否则反复「打开 → 保存」会逐次退化。
    const inputs = [
      ...ALL_CORPUS.map((c) => c.text),
      ...Array.from({ length: 11 }, (_, i) => staircase(i + 2)),
    ]
    const bad: string[] = []
    for (const text of inputs) {
      const once = normalizeAfterOpen(text)
      const twice = normalizeAfterOpen(once)
      if (twice !== once) bad.push(describeMismatch(`[${JSON.stringify(text)}]`, once, twice))
    }
    expect(bad, `非幂等 ${bad.length} 条:\n\n${bad.join('\n\n')}`).toEqual([])
  })

  it('【硬】零影响证明：**现有 49 条语料**归一前后**逐字不变**（语料不含 ≥2 连续空行）', () => {
    // 为什么值得单列：这条等于「本规则落地**改动不了任何现有数据**」的机器证明。
    // 哪天语料被加进一条含 ≥2 连续空行的条目，本条会红 —— 那时该做的是「显式确认它该被归一」。
    const bad: string[] = []
    for (const c of ALL_CORPUS) {
      const raw = serializeAfterOpen(c.text)
      const out = normalizeAfterOpen(c.text)
      if (out !== raw) bad.push(describeMismatch(c.label, raw, out))
    }
    expect(bad, `有 ${bad.length} 条语料被归一改动了:\n\n${bad.join('\n\n')}`).toEqual([])
  })
})
