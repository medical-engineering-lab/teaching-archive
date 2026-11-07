/**
 * Phase 114 · 准入门槛语料 —— **唯一真源 = `richMarkdownSamples.json`**。
 *
 * ## 为什么数据在 JSON 里，这里只做类型化再导出
 *
 * Step 5「逐项对版」要求把**前端产出**喂给**后端**去验产物 —— 前提是两边读**同一份**语料，
 * 否则就是「前置测一半、后置测一半、中间靠猜」。TS 模块 Python 读不了，所以语料落成
 * 跨栈可读的 JSON，本文件只负责类型化，**导出 API 与搬动前逐字一致**（调用方零改动）。
 *
 * 消费方（成对出现，缺一半就等于没焊）：
 * - 前端：（本文件）`src/utils/tiptapRichText.roundtrip.spec.ts`、
 *   `src/utils/richCorpusContract.spec.ts`（读同一份 JSON 的**落库值**契约）；
 * - 后端：`backend/tests/test_phase114_rich_text_parity.py`（读**同一路径**逐条 render 断言 XML）。
 *
 * ## 来源与口径
 *
 * `legacy` 是**线上库真实存量值**：生产库 `archive_form_data.content`，
 * 2026-10-14 只读 SELECT 实取（`docker exec … psql`，SQL 见 `D:/work/_diag/q_rich3.sql`），
 * 只取 `archive_form_field.options->>'editor' = 'markdown'` 的字段，按原文去重。
 *
 * 实测画像（**别被这份文件误导**）：
 * - 全库 123 行 / 54 个字符串值，**零内联 HTML**（`<u>` / `<span>` 一处都没有）、
 *   **零 Markdown 标记**（无 `**` / `~~` / `# ` / `- `），中位长度 **10** 字符 —— 全是联调模拟数据。
 * - 唯一非平凡形态：**`\n\n` 分段**，其中 **10 条以单个 `\n` 结尾**。
 * - ⇒ 它证明「换编辑器**不会弄坏已有数据**」，但**证不了** `<u>` / `<span>`（存量里没有）；
 *   后者是前瞻性契约，由 `conformance` 覆盖。两者都要过，门才成立。
 *
 * ## `strict` 的含义（**分层，不要合并**）
 *
 * - `strict: true` → 要求 `serialize(parse(text)) === text` **逐字一致**（硬）。
 * - `strict: false` → 允许**仅空白归一**（`re.sub(r'\s+', '', …)` 后必须一致），
 *   且归一化规则必须逐条列进 `roundtrip.spec.ts` 的**台账**并**保持不扩大**。
 *   这些都是**实测所得、尚未裁决**的差异，不得据以依赖。
 *
 * ## `expected` 与第三组 `normalization`（Phase 114-C Step D）
 *
 * `normalization` 不是「保真语料」，语义是**「非 canonical 输入 → canonical 输出」**：
 *
 * - `expected` **缺省 = `text`**；
 * - 前端断言 `serialize(parse(text)) === (expected ?? text)`；
 * - 后端渲染 `(expected ?? text)` —— 后端只该吃**落库值**（线上存的就是落库值），
 *   故本组的**原始非规范写法永不进渲染链**。
 *
 * 为什么单独成组、而不并进 `conformance`：`conformance` 是「值域允许的 canonical 形态」
 * （逐字保真），`normalization` 是「值域里写着、落库却被归一删除的形态」。
 * 合并会让「值域允许」与「落库被归一删除」在同一份清单里自相矛盾 —— 见
 * `docs/当前口径.md` §5.5「非 canonical 形态」。**`strict` 两档的既有语义不因本组而变。**
 */
import corpus from './richMarkdownSamples.json'

/** 线上存量富文本字段值。`source` = `表号/字段key`，仅作溯源。 */
export const LEGACY_RICH_TEXT_CORPUS: { source: string; text: string; strict: boolean }[] =
  corpus.legacy

/**
 * 口径符合性语料：`docs/当前口径.md` §5「Markdown 骨架 + 受控内联」的**全部形态**。
 *
 * 与存量语料的区别：存量证明「不会弄坏已有数据」，本组证明「**新能力集自身**逐字稳定」
 * —— 含 2026-10-14 裁决 1/2 新增的 `<u>` 与 `<span style="color:…;font-size:…">`。
 */
export const CONFORMANCE_CORPUS: { name: string; text: string; strict: boolean }[] =
  corpus.conformance

/**
 * 归一语料：**非 canonical 输入 → canonical 输出**（Phase 114-C Step D）。
 *
 * 每条带 `expected`（缺省即 `text`）＝该形态**落库后**的正确值。测试侧断言
 * `serialize(parse(text)) === (expected ?? text)`，后端则**只渲染** `expected ?? text`。
 *
 * 目前五条：三个维度的**零档**（`text-align:left` / `margin-left:0pt` / `line-height:1`）、
 * **三维全零**（整条 `<p style>` 不产出），以及**跨行写法** `'<p style="…">\n甲\n</p>'`
 * → 单行（前端 `renderMarkdown` 的规范产出就是单行；跨行只是**消费侧**要宽容的存量写法）。
 */
export const NORMALIZATION_CORPUS: { name: string; text: string; expected?: string }[] =
  corpus.normalization
