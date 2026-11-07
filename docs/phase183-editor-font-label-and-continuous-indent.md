# Phase 183 富文本工具栏：字号只显示中文字号 + 缩进取消两档上限

> 状态：**已实施（本轮未部署）**（2026-10-22）
> 范围（只两点）：
> ① **字号菜单不再出现任何 `pt`** —— 面板每项、触发器当前值、`title` / `aria-label` 一律只写中文号（`小四`），存量档位写成 `自定义`；
> ② **首行缩进取消「两档上限」** —— 由 `0 / 1 / 2` 三档改为 `0 … 33` 连续档位（每档 12pt，33 档 = 396pt），**后端归档 PDF 同步改为按单步规则解析**。
> 明确不做：不改字号存储形态（仍是 `12pt`）、不改属性名（`firstLineIndent`）、不改 CSS 单位（`text-indent:<n×12>pt`）、不改字号 16 档表、不改图标、不做数据库迁移。

---

## 0. 为什么改（Phase 182 留下的两处不适）

| 现状 | 问题 |
|---|---|
| 面板右列仍写着 `12pt`，触发器写 `小四 12pt` | Phase 182 已经把「中文号」加进来了，但 `pt` 没退场。老师要的是「小四」，`12pt` 只是实现细节；一列数字既占宽又要现场换算，还把面板撑到 186px |
| 首行缩进只有 `0 / 1 / 2` 三档（`BLOCK_FIRST_LINE_INDENT_TOKENS = ['12pt','24pt']`） | 这是**枚举**而非**规则**：第 3 档以后即使数据里写了 `36pt`，前端读回 `0`（工具栏显示「不缩进」），后端 PDF 也不认 —— 一条「点了没用」的静默断层。中文排版「空 N 格」本质是**单步**规则，不该有 2 格上限 |

---

## 1. 字号：用户可见处一律不出现 `pt`

### 1.1 三处文案的统一口径

| 位置 | Phase 182 | Phase 183 |
|---|---|---|
| 面板每项 | `小四` + 右列 `12pt` | 只有 `小四`（`A` 标尺保留） |
| 触发器 | `小四 12pt` | 只有 `小四` |
| `title` / `aria-label` | `字号：小四（12pt）` | `字号：小四` |
| 存量/未知档位（如 `13pt`） | `13pt` / 回落「默认」 | `自定义` |
| 「默认」（清除）项 | `默认` | `默认`（不变） |

实现落点：

- `RICH_TOOLBAR_SIZES` 每项 `label: s.name`、`title: \`字号：${s.name}\``；
- `sizeMenuLabel(item)` 收口为**唯一**的显示函数，只读 `id`，返回 `默认` / `自定义` / 中文号三选一；
- 删除 `sizeNameLabel()` / `sizeValueLabel()` 两个只服务于「三段式」的辅助函数；
- 删除模板里的 `.rt-size-value` 节点（面板只剩 「`A` 标尺 + 中文号 + 勾选」三段）。

### 1.2 「默认」与「自定义」必须分得开

Phase 182 的 `activeSizeId` 找不到匹配项就回落 `size-default`，于是**明明是 `13pt`，触发器却写「默认」** —— 比不显示更难查。Phase 183 引入哨兵：

```ts
export const SIZE_CUSTOM_ID = 'size-custom'

// 组件内
const activeSizeId = computed(() => {
  const hit = RICH_TOOLBAR_SIZES.find((item) => item.isActive(editor.value!))
  if (hit) return hit.id
  return fontSize.value ? SIZE_CUSTOM_ID : 'size-default'
})
const activeSizeLabel = computed(() => sizeMenuLabel({ id: activeSizeId.value }))
```

- 没有 `fontSize` → `默认`；
- 有 `fontSize` 但不在 16 档里（历史数据 `13pt` / `99pt`）→ `自定义`；
- **仍然不暴露数值**（用户看到的是「自定义」，不是「13pt」）。

### 1.3 面板宽度

`min-width: 186px → 144px`（去掉右列后，`A` 标尺 28px + 中文号 + 勾选足够）。`.rt-size-name` 由固定 `44px` 改 `flex: 1`，`.rt-menu-value` 的 `max-width` 由 78px 收到 64px。

### 1.4 存储形态**没动**

`setFontSize('12pt')` → `<span style="font-size: 12pt">`，后端仍按 `_TEXT_SIZE_PT` 白名单取值。**显示层去掉 `pt`，不等于存储层换单位** —— 换单位会动到存量档案，属于不该动的层。

---

## 2. 缩进：枚举（0/1/2）→ 单步规则（0…33）

### 2.1 唯一真源：三个常量 + 两个函数

```ts
// frontend/src/utils/tiptapRichText.ts
export const BLOCK_FIRST_LINE_INDENT_STEP_PT = 12          // 1 字符 = 12pt
export const MAX_FIRST_LINE_INDENT_PT = 396                // 33 字符
export const FIRST_LINE_INDENT_MAX_LEVEL =
  MAX_FIRST_LINE_INDENT_PT / BLOCK_FIRST_LINE_INDENT_STEP_PT  // 33（派生，不另写 33）

firstLineIndentToken(level)          // 3 → '36pt'；0 / 越界 / 非整数 → null（不产出声明）
firstLineIndentLevelFromCss('36pt')  // → 3；'2em' / '40pt' / '420pt' / '0pt' → 0
```

**为什么上限是 396pt**：与后端字号上限 400pt 同量级，防误操作把版式撑爆；且 `33 × 12 = 396` 正好是 12 的整数倍，不会出现「上限不是整档」的边界。

**为什么解析只认 `pt`**：`em` 依赖字号基准，后端就得「猜基准」；`pt` 是绝对单位，两端能逐字对齐。

### 2.2 工具栏：34 项由规则生成，命令只有一份

```ts
export const RICH_TOOLBAR_PARAGRAPH_FIRST_LINE: RichToolbarItem[] = Array.from(
  { length: FIRST_LINE_INDENT_MAX_LEVEL + 1 },   // 0 … 33 = 34 项
  (_, level) => ({
    id: `firstLine-${level}`,
    label: level === 0 ? '不缩进' : `${level} 字符`,
    title: level === 0 ? '取消缩进' : `缩进 ${level} 字符（${level * 12}pt）`,
    run: (e) => setFirstLineIndent(e, level),
    isActive: (e) => firstLineIndentLevel(e) === level,
    can: (e) => canApplyBlockStyle(e),
  }),
)
```

- `id` 仍是 `firstLine-<n>`（Phase 176 的 `data-indent-level` 选择器、存量文档解析都依赖它）；
- 命令实现**收成一个** `setFirstLineIndent(editor, level)`（`Math.trunc` + 夹在 `0…33`），34 个档位只是换入参，避免 34 份 `focus() + currentBlockType()`；
- 图标不变（Phase 182 的 SVG 两个按钮）：`减少缩进` 在 `0` 置灰、`增加缩进` 在 `33` 置灰，中间档位**都可用**（`2` 不再置灰）。

### 2.3 属性名与 CSS 形态**没动**

`firstLineIndent: 3` → `<p style="text-indent: 36pt">`；`text-indent` 仍**追加在** `text-align` / `margin-left` / `line-height` 之后（顺序漂移 = 字节差异，往返会红）。

---

## 3. 后端 PDF 必须同步（否则 3 档以后静默丢失）

`backend/app/services/form_pdf_service.py` 原来是一张**两档枚举**：

```py
_BLOCK_FIRST_LINE_PT: dict[str, float] = {"12pt": 12.0, "24pt": 24.0}
```

前端放开到 33 档后，`36pt` 不在表里 → 归档 PDF **不缩进**，而工具栏显示「已缩进」—— 正是本轮要消灭的静默漂移。改为单步规则：

```py
_BLOCK_FIRST_LINE_STEP_PT = 12.0
_BLOCK_FIRST_LINE_MAX_PT = 396.0
_MD_PT_VALUE = re.compile(r"^(\d+(?:\.\d+)?)pt$")

def _first_line_indent_pt(token: str) -> float | None:
    match = _MD_PT_VALUE.match(token)
    if match is None:
        return None
    value = float(match.group(1))
    if value <= 0 or value > _BLOCK_FIRST_LINE_MAX_PT:      # 零档 / 超上限
        return None
    if abs(value / _BLOCK_FIRST_LINE_STEP_PT
           - round(value / _BLOCK_FIRST_LINE_STEP_PT)) > 1e-9:   # 非 12 的整数倍
        return None
    return value
```

`_apply_block_style()` 里 `text-indent` 分支改为 `first_line_pt = _first_line_indent_pt(token)` → `paragraph.paragraph_format.first_line_indent = Pt(first_line_pt)`。

**值域语义要分清**（同一函数里两种）：

| 维度 | 语义 | 判据 |
|---|---|---|
| `text-align` / `margin-left` / `line-height` | **枚举定值** | 键查表 |
| `text-indent` | **单步规则** | `> 0`、`≤ 396`、**12 的整数倍** |

折算（`python-docx` 的 `Pt(n).twips = n × 20`）：

| 档位 | CSS | `w:ind w:firstLine` |
|---|---|---|
| 1 | `12pt` | 240 |
| 2 | `24pt` | 480 |
| 3 | `36pt` | 720 |
| 5 | `60pt` | 1200 |
| 33 | `396pt` | 7920 |

**忽略项**：`2em`（非 pt）、`40pt`（非整档）、`420pt`（超上限）、`-12pt` / `0pt`（非正）—— 静默跳过，段落文字照常输出。与 `margin-left`（`w:ind w:left`）**共用同一个 `<w:ind>` 元素**，互不干扰。

---

## 4. 测试

### 4.1 前端

| 文件 | 覆盖 |
|---|---|
| `frontend/src/phase183FontLabelAndContinuousIndent.spec.ts`（**新增 9 例**） | 字号三处文案无 `pt` / 触发器只写中文号 / `title` 全是 `字号：X` / 16 档未减 / `36pt` 与 `42pt` 的 `A` 标尺可区分 / `13pt` → `自定义` / 缩进 `0→1→2→3→4→5` 连续 / `2` 不置灰 / `33` 置灰增加、`32` 仍可加 / `36pt`→3、`60pt`→5 / 图标仍是 SVG |
| `RichTextEditor.spec.ts`（55 例） | 缩进组 34 项、`firstLine-3`/`firstLine-5` 产出 `36pt`/`60pt`、`24pt` 不再是上限、存量 `60pt` 读回 5 档、字号面板无 `.rt-size-value` 且整面板不匹配 `/\d+(\.\d+)?pt/` |
| `phase176RichTextPdf.spec.ts`（21 例） | 面板/触发器/title 全中文号；`sizeMenuLabel` 输出全中文；`13pt`/`99pt` → `自定义` |

### 4.2 后端（`tests/test_phase114c_paragraph_layout.py`）

| 用例 | 断言 |
|---|---|
| `test_first_line_indent_accepts_any_multiple_of_12pt` | `12/24/36/60/396pt` → `240/480/720/1200/7920` twips（XML 字节 + 对象模型双验） |
| `test_first_line_indent_rejects_off_step_over_limit_and_negative` | `40pt` / `408pt` / `420pt` / `-12pt` / `0pt` 均被忽略 |
| `test_first_line_indent_parses_continuously_with_other_styles` | `36pt` 与 `text-align` / `margin-left` / `line-height` / `font-size` 共存于同一个 `<w:pPr>` |
| `test_out_of_whitelist_first_line_indent_is_ignored`（既有） | 白名单外声明静默丢弃的既有口径不回归 |

---

## 5. 门禁实值（2026-10-22）

| 门禁 | 命令 | 结果 |
|---|---|---|
| 类型 | `vue-tsc --noEmit` | ✅ 0 error |
| 风格 | `eslint`（6 个改动文件） | ✅ 0 warning / 0 error |
| 单元（定向） | `vitest run`（3 个相关 spec） | ✅ **85 passed**（55 + 21 + 9） |
| 单元（全量） | `vitest run` | ⚠️ **1418 passed / 2 failed**（120 文件 → 118 通过）；2 红均**既有**：`phase151MaintenanceCardLayout` / `phase153ListPagingAndStatus`（读 `MaintenanceConfigPanel.vue` 源码文本的断言，与本轮无关；`ProjectConfigPanel` 5s 超时本轮已绿） |
| 构建 | `vite build` | ✅ 23.89s / 2491 modules |
| 后端风格 | `ruff check app tests` | ✅ All checks passed |
| 后端类型 | `mypy app` | ⚠️ **15 errors / 6 files** = 存量基线（131→139 源文件口径不变），**改动文件零新增**（`form_pdf_service.py` 的 2 条在 1697/1701 行，属既有 `int(None)` / `Archive None` 旧债） |
| 后端测试（定向） | `pytest tests/test_phase114c_paragraph_layout.py` | ✅ 23 passed（含 3 个新用例） |
| 后端测试（全量） | `pytest -q` | ⚠️ **2856 passed / 9 failed / 10 skipped**（84.12s）；9 红全部是 `ConnectionRefusedError`（本机无 PostgreSQL 的既有基线） |

---

## 6. 提交

本轮两处改动 + 文档。原计划两笔 `feat(editor)` 分开提交（字号 / 缩进），因本机 `.git` 对象库损坏导致 **Phase 182 的 `tiptapToolbar.ts` 基线 blob 不可恢复**（无法生成只含字号的中间态 diff），故合并为一笔代码提交 + 一笔文档提交，内容零差异。详见 §7。

> **无数据库迁移**；`text-indent` 存储形态、`firstLineIndent` 属性名、`firstLine-<n>` 标识全部不变。

---

## 7. 附：本机 `.git` 对象库损坏事件（2026-10-22 21:47）

本轮收尾跑门禁时发现 `git` 报 `fatal: not a git repository`。定位与处置：

**现象**：`.git/refs/` 整个目录树与 `objects/pack/*.pack`、`*.idx` 在 21:47:46–47 被移入回收站；`objects/` 只剩 8 个松散对象。

**恢复动作**（全部为**增量复制**，未删除任何东西）：

1. 按 `.git/logs/refs/heads/main` 的 reflog 重建 `refs/heads/main` → `5f45f00`；
2. 从 D 盘回收站（`S-1-5-21-…-1001`）找回并复制回 **9 个 pack（含 2 个约 68MB 主包）+ 2006 个松散对象**；
3. 恢复后 `git status` / `git diff` / `git commit` 全部正常。

**仍缺损（不可恢复）**：

- 可回溯历史从 365 条降到 **16 条**（`bc193cdc` 往前到 `363c0881`）；更早的 commit / tree / blob 在本轮之前就已不在对象库（`refs/` 里也只有 `main`）；
- `5f45f00e`（Phase 182 文档提交）的父提交 `7e7e3779`、`9c6e2dbc` 丢失 → `git log` 会在该处报 `Failed to traverse parents`；
- 单个基线 blob：`frontend/src/utils/tiptapToolbar.ts` 的 Phase 182 版本（`66d01cd4`）。

**已做的保险**：`.git` 全量副本在 `D:\jaioxuedangan-git-backup-20261022`（224MB / 2070 文件）。

**待用户决定**（不在本轮代做）：

- 若有远端或其它机器上的副本，`git fetch` 可一次性补齐缺失对象（届时 `5f45f00e` 整条链恢复正常）；
- 若需让 `git log` 立刻可回溯，可用 `git replace --graft 5f45f00e bc193cdc`（跳过两个丢失的中间提交，**不改任何 SHA**，`git replace -d 5f45f00e` 可撤销）；
- 建议此后定期 `git bundle create …` 做单文件备份，避免单机对象库成为唯一副本。
