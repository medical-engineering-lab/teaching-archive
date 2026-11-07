# Phase 185 原表样式还原：标题楷体、表头字体、表号独立成段、落款右对齐

> 状态：**已部署（后端-only，2026-10-23）**（实施 2026-10-22）
> 范围：字体资源（Dockerfile） + 模板构建（v1/v2） + 运行时字体规范 + 落款排版 + 测试/文档
> 无数据库迁移、无前端改动、无接口变更。
> 一句话结论：**只改 DOCX 里的字体名没用** —— 字体资源、模板生成、运行时规范、落款排版
> 四层必须同时改，否则最终 PDF 一定还是和原件对不上。

---

## 0. 为什么改

| 现象（对照 85 表原件） | 根因 |
|---|---|
| 标题不是楷体，是宋体 | Phase 174「全文压成宋体」：`normalize_document_fonts` 不看位置，一律 `SimSun / 宋体` |
| 标题与表号挤在一行 `表2 学院、教研室历届负责人` | 构建器一律 `out.add_paragraph(f"表{form_no} {name}")`，标题是**合成**的，不是源表结构 |
| 表头中文对、拉丁字不对 | 表头 run 没有单独的字体策略，跟着正文变成 `SimSun`（源表是 `宋体 + Times New Roman`） |
| 表头翻页就不见了 | 源 docx **一个 `w:tblHeader` 都没有**（实测 0 / 1061 行），模板也就没标 |
| `填表人` 与 `日期` 中间一长串空格、位置各表不同 | 落款用全角空格凑位（源表也是这么干的） |
| 容器里 `fc-match 楷体_GB2312` → `DejaVu Sans` | 镜像只装了宋体，楷体与 Times New Roman 都没装 |

三条根因合起来就是：**版式信息在「提取 → 构建 → 运行」链路上一路丢失**。

---

## 1. 最终样式规则（按区域，不再一刀切）

```text
区域              判定依据                        字体                    字号
----------------  ------------------------------  ----------------------  ----------------
标题段            pStyle = TamsSourceTitle        源表值（楷体_GB2312；   源表值
                                                  表8「博 」是黑体）      18pt 为主，表1 22pt
表号段            pStyle = TamsSourceLabel        宋体 + Times New Roman  12pt
表头行            w:trPr/w:tblHeader              宋体 + Times New Roman  源表值
正文 / 填写内容     其余                            宋体 SimSun（Phase 174 不变）
```

优先级 **标题 > 表号 > 表头 > 正文**（一个段落既是表头行又挂了标题样式时，按标题走）。
四个区域里只有「标题」是**跳过**（保留原值），其余三个是**主动写入**统一四件套 ——
因为空单元格的段落标记也要落字体，只扫 `w:r` 会漏。

---

## 2. 字体资源先补齐（否则后面全白改）

### 2.1 容器要装三样

`backend/Dockerfile`（worker 阶段，`COPY . .` 之前）：

```dockerfile
COPY fonts/ /usr/share/fonts/truetype/tams/
COPY deploy/fonts/69-simsun-alias.conf /etc/fonts/conf.d/69-simsun-alias.conf
COPY deploy/fonts/69-kaiti-alias.conf  /etc/fonts/conf.d/69-kaiti-alias.conf
RUN fc-cache -fv \
 && for probe in SimSun 宋体 NSimSun; do fc-match ... 必须落到 simsun.ttc，否则 exit 1; done \
 && for probe in 楷体_GB2312 KaiTi_GB2312 KaiTi 楷体; do fc-match ... 必须落到 simkai.ttf，否则 exit 1; done \
 && fc-match 'Times New Roman'   # 只 WARN（缺失由 Liberation Serif 度量顶替）
```

**为什么必须搞别名**：`simkai.ttf` 的内部族名是 `KaiTi` / `楷体`，
**不是** `楷体_GB2312`；而源 DOCX 写的就是 `楷体_GB2312`。
不建 pattern 级绑定的话，`fc-match 楷体_GB2312` 会静默落到 DejaVu Sans ——
DOCX 写得再对，PDF 里也不是楷体。

`backend/deploy/fonts/69-kaiti-alias.conf` 用 `match target="pattern"` 把
`楷体_GB2312` / `KaiTi_GB2312` / `楷体` 一起绑到 `KaiTi`。

`Times New Roman` 缺字体时**只 WARN 不失败**：容器里会由 Liberation Serif 度量顶替，
拉丁字形略有差异但不破版。要完全一致就把 `times*.ttf` 放进 `backend/fonts/`。

### 2.2 字体文件不入 Git

`backend/fonts/README.md` 已更新为四行清单（`simsun.ttc` / `simsunb.ttf` /
`simkai.ttf` / `times*.ttf`）与部署期自查命令。

---

## 3. 源表样式清单：提取而不是手写

`backend/scripts/source_template_style.py`（新）
→ 生成 `backend/scripts/source_template_styles_generated.py`（新，77 条，入库）

```bash
python scripts/source_template_style.py            # 打印提取结果
python scripts/source_template_style.py --write    # 重写生成文件
python scripts/source_template_style.py --check    # 与生成文件比对，不一致 exit 1
```

### 3.1 标题的两种排法（实测反推）

```text
① 分两段（多数）                     ② 挤在同一段（表 12 / 18-2 / 18-3）
   p: 表2                              p: 表12          教 师 人 员 简 况
   p: 学院、教研室历届负责人              （表号 + 空格 + 标题，字体从标题处起变楷体）
```

提取时统一切成「表号段 + 标题段」两段 —— 因为**最终模板一律两段**，
源表那种挤在一段是原件的历史遗留（后续 Word 编辑留下的），不必复刻。

### 3.2 真实字号分布（从源 docx 统计，不是估的）

| 值 | 出现次数 | 位置 |
|---|---|---|
| 楷体_GB2312 18pt | 77 | 各表标题（主体） |
| 楷体_GB2312 22pt | 1 | 表 1「发 展 史」 |
| 黑体 16pt | 1 | 表 8「博 」 |
| 楷体_GB2312 16pt | 1 | 表 60 第二个 run |
| 无显式字号 | 1 | 表 19 中间 run「（**系或**教研室）」（继承） |

**12pt 是表号段的字号**（77 张一致），不是标题字号 —— 这一点在实施中一度记错，
由 `test_label_size_is_12pt_everywhere` / `test_title_sizes_are_per_run_not_uniform`
两条测试钉死，避免以后再凭印象改。

### 3.3 标题里的排版空格必须保留

`发 展 史`、`学  术  骨  干`、`图 书 资 料` 里的空格是版式的一部分。
提取时按 run 原样搬，不做 `strip()` 归一（只对首尾做 `strip()` 比较时也用 `strip()`）。

### 3.4 标题里的杂色 run

表 19 的标题里混着一个 **宋体** run「（**系或**教研室）」（原件就是这么排的）。
标题段若保留它，`audit_title_fonts` 会判失败，PDF 里也会突兀。
处理：`_normalize_title_fonts()` 把标题段内**非允许字体**的 run 收敛到该段的主导字体
（楷体），并在提取结果里记 `title_font_normalized: true` 以便追溯。

### 3.5 表头行只能自己判

源 docx 一个 `w:tblHeader` 都没有（实测 0 / 1061 行）。自动判据只用两条**结构**信号：

1. 第 0 行「唯一单元格」全部有文字且**至少 2 列**（1×1 书写框不算表头，如 表 42/43）；
2. 第 0 行有 `vMerge=restart` → 顺着合并往下数，这就是**两层表头**
   （表 19 / 45 / 77）。

为什么不按「文字短不短」判：表 19 第 2 行 `理论课 / A / B / C` 也全是短词，
按长度判会把数据行当表头，跨页时反复重复 —— 比不标更糟。

两条规则判不出、但有实据的表**人工钉死并写明理由**（`HEADER_ROW_OVERRIDES`）：

- **表 23**：第 0 行是「姓 名 / 职 称 / 学 历」+ 若干空值格 → 有空单元格，规则判不出；
- **表 77 第 1 张物理表**：「种 类 / 公共图书…」+「册 数」是两层表头，但源文件没写 `vMerge`。

---

## 4. 模板构建：标题两段 + 表头打标

`backend/scripts/build_form_templates.py`（v1）与 `build_form_template_v2.py`（v2 样板表）：

```python
# ① 标题：表号段 + 标题段（找不到清单才退回旧的合成标题）
if not apply_source_title(out, form_no):
    out.add_paragraph(f"表{form_no} {name}")
# ② 复制物理表格（deepcopy，原版式不动）
# ③ 表头打 tblHeader（必须在 normalize 之前：normalize 靠它判区域）
apply_source_header_rows(out, form_no)
# ④ 页面整理（reserve 加大到 1.30in）
prepare_template_layout(out, src, positions, form_no=form_no,
                        reserve_in=SOURCE_STYLE_RESERVE_INCHES)
# ⑤ 分区字体统一
docx_font.normalize_document_fonts(out)
```

`SOURCE_STYLE_RESERVE_INCHES = 1.30`（`form_template_layout.py`）：
0.75（标题一行 + 落款一行 + 段距）+ 0.30（多出来的 12pt 表号行 + 行距）；
另外再预留 0.25（LibreOffice 换页安全余量）。1.05/1.20 会让表 1/23/77 的落款或表尾
单独落到第二页；1.25 已能单页但贴边风险高，因此取 1.30。

`ensure_source_styles(doc)` 建两条标记样式：

| 样式名 | 作用 |
|---|---|
| `TamsSourceTitle` | 段落样式 + 分区标记（字体楷体，`normalize` 跳过） |
| `TamsSourceLabel` | 段落样式 + 分区标记（宋体 + TNR） |

---

## 5. 字体统一改为分区（`docx_font.py` 重写）

```python
normalize_document_fonts(doc)  # 正文 → SimSun；表号/表头 → 宋体+TNR；标题 → 跳过
audit_document_fonts(doc)      # 逐 run + 段落标记，按区域校验（标题走 audit_title_fonts）
audit_title_fonts(doc)         # 标题 run 必须显式写原表字体，且不得残留 *Theme
foreign_fonts_in_docx(data)    # 字节级扫描，按区域放行
```

四个实现要点：

1. **标题「跳过」不是「不管」**：标题字体在构建期按 run 写死（表 8 有一个黑体 run），
   `normalize` 覆盖掉就等于抹平原表标题。
2. **表号/表头是「换一套四件套」**：主动写 `Times New Roman + 宋体`，
   这样空单元格的段落标记（`w:pPr/w:rPr`）也一起落字体。
3. **样式层跳过两个标记样式**：`TamsSourceTitle` / `TamsSourceLabel` 的 `w:rPr`
   就是字体声明，压成宋体等于自废；其余样式（含 `docDefaults`）照旧统一宋体。
4. **字节级审计分区**：标题里的楷体、表号/表头里的 Times New Roman 都是**要保留**的。
   `region_of()` 还识别 `w:style` 祖先 —— 否则标记样式自己的 rPr 会被判成正文违规。

---

## 6. 运行时 DOCX 出口

`_save_docx_with_simsun` 改名为 `_save_docx_with_policy`（旧名保留为别名）：

```python
def _save_docx_with_policy(doc, *, form_no="") -> bytes:
    docx_font.normalize_document_fonts(doc)   # 分区，不再全文宋体
    data = save(doc)
    if hits := docx_font.foreign_fonts_in_docx(data):
        logger.warning("docx_foreign_fonts form_no=%s fonts=%s", form_no, hits)
    return data
```

自检只记日志不抛：渲染在用户请求链路上，宁可交付也不炸请求。

---

## 7. 落款排版：制表位右对齐

`form_pdf_service._footer_paragraph()`：

```python
p = doc.add_paragraph()
p.add_run(f"填表人：{responsible or '—'}")
p.add_run("\t")
p.add_run(f"日期：{generated_at:%Y-%m-%d}")
p.paragraph_format.tab_stops.add_tab_stop(Inches(_text_width_inches(doc)), WD_TAB_ALIGNMENT.RIGHT)
```

`_text_width_inches(doc)` = 纸宽 − 左右页边距（读不出退 A4 纵向 6.27in）。

**与源表的差异（已核对原件，不装作一致）**：源表落款是「若干全角空格 + 段落缩进/右缩进」
把 `填表人： 年 月 日` 推到右侧，人名与日期**同处一行、紧挨着**，各表缩进值互不相同
（3200400 / 5400675 EMU…），个别表还右溢出折行。
这里刻意不照抄空格：空格凑出来的右对齐在不同页宽 / 不同字宽下必然歪，
改用右制表位后日期稳落在右边距上。**这是唯一一处「有意偏离原件」的排版**。

---

## 8. 模板对象与生效版本：新对象、不覆盖

| 对象键 | 阶段 | 说明 |
|---|---|---|
| `form-templates/{表号}/v1/template.docx` | Phase 17 | 历史归档件的版式凭据，**永不覆盖** |
| `form-templates/{表号}/simsun/template.docx` | Phase 174 | 「全文宋体」时期的模板，保留 |
| `form-templates/{表号}/source-style/template.docx` | **Phase 185** | 本次新增 |

落地命令（`normalize_form_templates.py` 新增 `--target`）：

```bash
python scripts/normalize_form_templates.py --target source-style                     # dry-run + 审计
python scripts/normalize_form_templates.py --target source-style --write            # 写对象
python scripts/normalize_form_templates.py --target source-style --write --register # 生效版本指过去（需 DB）
```

`--target` 只决定**写到哪个键**；两种 target 生成内容相同（模板内容自本轮起统一是原表样式），
保留开关的意义是**不覆盖** Phase 174 已落地的 `simsun/` 对象，历史 PDF 仍可复现。

---

## 9. 测试与验收

`backend/tests/test_phase185_source_style.py`（新，43 条）：

| 断言组 | 内容 |
|---|---|
| 清单同步 | `extract()` 与 `source_template_styles_generated` 逐表相等（防止生成文件过期） |
| 两段标题 | 77 张表都有且只有 1 个 `TamsSourceLabel` + 1 个 `TamsSourceTitle`，文本与清单一致，顺序「表号在前」 |
| 标题字体 | 每个 run 的 `w:eastAsia` / `w:ascii` / 字号与清单逐字段相等；无 `*Theme` 残留 |
| 标题空格 | `发 展 史` / `图 书 资 料` 原样保留 |
| 表头标记 | `tblHeader` 行数 = 清单 `header_rows` 合计（表 77 = 2+2+0，表 45 = 2，表 23 = 1，表 42 = 0） |
| 三项审计 | 正文 / 标题 / 外来字体审计全绿（样表 + 全量 77 张各一遍） |
| 分区优先级 | 标题 > 表号 > 表头 > 正文（同一段落挂多个标记时） |
| normalize 契约 | 标题楷体与字号不被覆盖，正文 Calibri → SimSun |
| 落款 | 两个 run + 制表符 + 单个 RIGHT 制表位，位置 = 版心宽；无全角空格凑位 |
| 对象键 | `source-style` 与 `simsun` 互不相同 |
| 只读性 | 源 85 表 docx 的 mtime 不被构建流程改动 |

本轮实测（本机）：

| 门禁 | 结果 |
|---|---|
| `ruff check app scripts tests` | All checks passed |
| `mypy app` | 15 errors（与基线一致，无新增） |
| `pytest tests/test_phase185_source_style.py` | 43 passed（11.7s） |
| `pytest tests/test_phase173_v2_template.py test_phase177_table_layout.py test_phase185_source_style.py` | 131 passed（14.0s） |
| `pytest`（全量） | **2899 passed / 9 failed / 10 skipped**（89s）——9 条全是无数据库环境的 `ConnectionRefusedError`，与基线一致 |
| `normalize_form_templates.py --target source-style`（77 张 dry-run） | 77 份，字体/版面不合格 **0** 份（21s） |

### 9.1 因本轮改动而调整的两条既有断言

版本升级会改「预期」，这两条不是绕过、而是把预期改成新规范：

| 测试 | 原断言 | 现断言 | 原因 |
|---|---|---|---|
| `test_phase173_v2_template.py::test_table1_renders_one_title_one_body_no_hint` | 文本含 `表1　发展史`（合成标题） | 文本以 `表1\n发 展 史` 开头 | 标题改成两段 + 源表排版空格 |
| `test_phase173_v2_template.py::test_all_sample_tables_have_single_title_and_no_placeholders` | 同上（循环 5 张） | 表号段 ≥1 次、标题段恰好 1 次 | 同上 |
| `test_phase177_table_layout.py::test_form_1_keeps_source_row_height` | 表 1 行高恒为 9.0in | 行高 = `available_height − 1.30`（约 8.583in）且 > 8.5in | 多了一行表号，预算从 0.75→1.30，9.0in 会与落款抢页 |

表 1 那条尤其值得记下来：**9.0in 的书写区并没有被「乱压」**，它被收到「两段标题 + 落款仍在一页」的最大值。
断言写的是「等于预算上限」，不是硬编码 8.583 —— 以后预算再调，测试跟着走，不会假绿。

### 9.2 尚未在本机验证的部分（部署后必做）

1. **容器字体**：`docker compose exec backend fc-match 楷体_GB2312` → 必须是 `simkai.ttf`；
2. **PDF 字体**：`pdffonts 预览.pdf` 必须出现 `SimSun` 与 `KaiTi`，不得有 `NotoSansCJK` / `DejaVu`；
3. **视觉抽查**：表 1（22pt）、表 8（黑体+楷体混排）、表 23（人工表头）、
   表 77（两层表头 + 3 张表）、表 19（标题含宋体 run 已收敛）；
4. **落款位置**：横向表（表 4/5/6/12/15…）与纵向表各抽一张，看日期是否贴右边距。

本机没有 LibreOffice、没有 simkai.ttf，这三项只能在部署机做。

### 9.3 部署实机验收（2026-10-23）

- 运行镜像内的 `SOURCE_STYLE_RESERVE_INCHES = 1.30`；
- 77 张表重新生成并注册到 `form-templates/<表号>/source-style/template.docx`；
- 表格库空白预览复用当前生效模板，表 1/4/23/77 实测均为单页 A4；
- PDF 内嵌字体为 `SimSun`、`KaiTi`、`TimesNewRoman`；
- 落款实测：填表人居左，日期贴右边距。

---

## 10. 改动清单

| 文件 | 动作 |
|---|---|
| `backend/app/services/docx_font.py` | 重写：分区策略（标题/表号/表头/正文）、标记样式、分区审计 |
| `backend/app/services/form_template_layout.py` | 新增 `SOURCE_STYLE_RESERVE_INCHES = 1.30` |
| `backend/app/services/form_field_layout.py` | 新增 `source_style_template_object_key()` |
| `backend/app/services/form_pdf_service.py` | `_save_docx_with_simsun` → `_save_docx_with_policy`；落款改制表位右对齐 |
| `backend/scripts/source_template_style.py` | 新增：源表样式提取 + 写入模板 |
| `backend/scripts/source_template_styles_generated.py` | 新增：77 条样式清单（生成物，入库） |
| `backend/scripts/build_form_templates.py` / `build_form_template_v2.py` | 标题两段 + 表头打标 + reserve |
| `backend/scripts/normalize_form_templates.py` | 新增 `--target {simsun,source-style}` |
| `backend/Dockerfile` | 装楷体 + TNR、加 fontconfig 别名、`fc-match` 硬断言 |
| `backend/deploy/fonts/69-kaiti-alias.conf` | 新增：`楷体_GB2312` → `KaiTi` 别名 |
| `backend/fonts/README.md` | 更新字体清单与自查命令 |
| `backend/tests/test_phase185_source_style.py` | 新增：43 条断言 |

---

## 11. 不做的事

- **不改前端**：填写页的字体由 Phase 182/183 的编辑器决定，本轮不碰。
- **不动 `v1/` 与 `simsun/` 对象**：历史归档件要能逐字节复现。
- **不照抄源表的落款空格**：见 §7 的偏离说明。
- **不延长/不改认证相关**：与 Phase 184 无关。
