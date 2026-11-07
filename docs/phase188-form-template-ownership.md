# Phase 188：原表模板整改（物理表归属 → 80 份模板）

日期：2026-10-23
状态：**代码完成、门禁通过、未部署**

## 一、问题（用户实测）

| 现象 | 实际 |
| --- | --- |
| 表 21-2 / 40 / 78 没有自己的模板 | 它们在源文件里**都有物理表格**，只是表号写法异常，被解析器并进了前一张表 |
| 21-1 / 38 / 77 的模板「多出来一张表」 | 21-1 夹带 21-2 的表、38 夹带 40 的表、77 夹带 78 的表 |
| 在线表库 81 项 / docx 物理表 82 张 / 模板只有 77 份 | 口径错位：77 = 80 − 3，缺的正是上面三张 |

**根因**：`scripts/form_docx_source.iter_tables()` 只认「段落开头的 `表N`」作为表号标签。
三处异常分别是「缺『表』字」「表号在别人句子里且是错的」「表号粘在段尾」，正则全部认不到，
于是 `current` 沿用上一条标签 —— **认错的不是表号，是整张表的身份**。

## 二、唯一真源与强制映射

权威文件（只读，永不修改）：`D:\work\jaioxuedangan\教学档案纵表格式(85).docx`
（容器内 `/app/教学档案纵表格式(85).docx`）

判定方法：`python-docx` 的 `doc.tables` 顺序（0 基）＋ body 顺序（`w:p` / `w:tbl` 混排），
**不看页码、不看截图**。以下是人工核对后的**强制映射**（写进代码，不靠自动识别）：

| 表号 | 物理表序号 | 原文件写法（实据） | 标题来源 |
| --- | --- | --- | --- |
| 21-1 | 24 | `表21-1` + 下一段标题 | 正常 |
| **21-2** | **25** | `21-2                  大学生创新基地科研项目一览`（**同一段、缺「表」字**） | 同段切片 |
| 38 | 41 | `表38` + 标题 | 正常 |
| **40** | **42** | 前一段是 `注：附教学任务书表39 `（**全文没有「表40」**），标题段 `同行专家评价制度` | 下一段 |
| 77 | 70, 71 | `表77` + `图 书 资 料` | 正常（2 张） |
| **78** | **72** | `填表人：       年   月   日表78`（**编号挂在段尾**）+ 标题段 `教学改革规划` | 下一段 |
| **39** | — | 38 的续页只有一句「注：附教学任务书表39」；第 55 页那张物理表实为 **40** | 逻辑表（合成版式） |

**硬约束**（由 `validate_physical_ownership()` 在构建时强制）：21-1 只 #24、21-2 只 #25、
38 只 #41、40 只 #42、77 只 #70+#71、78 只 #72、39 无物理表；**任何物理表不得被两个表号引用**。

## 三、口径（改完后的账）

```text
85（原文编号）
 └─ 82 张物理表格（docx 实际 w:tbl 数）
     └─ 80 个「有物理表的表号」（19、77 各 2 张，其余 78 个各 1 张）
         └─ 80 份模板（v1 / simsun / source-style 三套对象键）
81 个目录项 = 80（有物理表）+ 1（39：附件型逻辑表，PDF 走合成版式）
```

## 四、改动（四批）

### 第 1 批：物理表归属真源 `backend/scripts/form_docx_source.py`

```python
SOURCE_TABLE_BINDINGS  = {"21-2": (25,), "40": (42,), "78": (72,)}
SOURCE_TABLE_EXCLUSIONS = {25: "21-1", 42: "38", 72: "77"}   # 从宿主里摘掉
LOGICAL_ONLY_FORMS      = {"39": "…原因…"}
NO_TABLE_FORM_NOS       = tuple(LOGICAL_ONLY_FORMS)          # 只剩 ("39",)
```

- `build_positions()` = 标签聚合 → 摘除迁移项 → 写入显式归属；
- `physical_positions()` 只做**结构性**校验（同一物理表不得归两个表号），
  对现场构造的小 docx 也成立；
- 新增 `validate_physical_ownership()` / `assert_physical_ownership()`：
  漏归属、重复归属、逻辑表其实有表、逻辑表没写原因 —— 四类问题都变成硬失败；
- `build_form_templates.py` 的 `main()` **启动即校验**（先过闸门再落任何对象）。

### 第 2 批：样式提取支持异常表号 `backend/scripts/source_template_style.py`

- 新增 `TitleAnomaly` + `TITLE_ANOMALIES`（3 条，逐条写实据与原因）：

  | 表号 | 定位正则 | 表号文本 | 额外修正 |
  | --- | --- | --- | --- |
  | 21-2 | `^\s*21\s*-\s*2(?![0-9])` | 原文 `21-2`（不补「表」字） | 该段整段是 12pt 宋体（编号写坏时的残留）→ 收敛为楷体_GB2312 18pt 粗；原表靠 18 个空格视觉居中，拆段后显式居中 |
  | 40 | `^\s*注\s*[:：]\s*附教学任务书\s*表\s*39\s*$` | 改写为 `表40` | 标题取下一段「同行专家评价制度」 |
  | 78 | `^.*表\s*78\s*$` | `表78` | 表号字号钉死 12pt（段首 run 没写字号） |

- `HEADER_ROW_OVERRIDES`：新增 `21-2: [[0]]`（第 0 行「学生名单」后有空单元格，规则判不出）；
  `77` 由 3 组改为 **2 组**（第 3 张表已归 78）；
- `extract()` 提不到样式时**不再静默跳过**（打印 `[WARN]`），`main()` 直接报错退出 —— 否则「80 张」会悄悄少一张；
- 重新生成 `source_template_styles_generated.py`：**77 → 80 条**，
  `template_tables` 合计 **82**（一张不漏、一张不重），异常表带 `title_anomaly` 说明。

### 第 3 批：构建范围与版面 `build_form_templates.py` / `form_template_layout.py` / `normalize_form_templates.py`

- `plan()` 自动由归属推出来：**80 条**（原 77 条），无需改逻辑；
- `TABLE_LAYOUTS`（高风险版面清单）按实测数据重排 —— **24 → 25 张**：
  - `38`：`{0:(0,), 1:(0,)}` → `{0:(0,)}`（只剩 #41 一张）；
  - 新增 `40`、`78`：`{0:(0,)}`（单张 1×1 书写框，单行 9.006 / 9.114in）；
  - **移除 `77`**：只剩 #70+#71 两张小表，合计 **2.12in**，没有任何需要收的行；
- `BATCHES` 同步（samples 5 + boxes 11 + rest 9 = 25）。

> **顺带纠正 Phase 177 的一个前提**：当年「表 38 是 2 张表合计 17.93in」「表 77 是 3 张 11.24in」
> 本身就是误归属的产物（第二张是 40、第三张是 78）。修正后三张表各自都只是**单行超高**，
> 逐表总预算的判据**仍然保留**（19/77 仍各有 2 张物理表，源文件再变也兜得住），
> 但「多表叠加超页」的真实样本已不存在，相应回归用例改用合成文档。

### 第 4 批：审计口径同步

| 文件 | 改动 |
| --- | --- |
| `check_form_completeness.py` | 豁免清单 → `{"39"}`；`with_table == 80`；**新增检查项「物理表归属唯一（每张恰好一次）」**（比「零孤儿」更强）；对账说明重写 |
| `audit_form_fields.py` | `NO_TABLE_FORMS = frozenset(NO_TABLE_FORM_NOS)` → 只剩 39 |
| `extract_form_fields.py` | 文案；重生成 `form_fields_generated.py`（数据零变化，46 张 / 195 字段） |
| `gen_form_checklist.py` | 口径文案；PDF 列对「有物理表」的表改记「✅（原表版式）」；重新生成 `docs/form-catalog-checklist.md` |
| `seed_forms.py` / `verify_pdf_layouts.py` | 注释与「77 张」表述 → 80 |

## 五、标题差异核查（方案 §五）

逐条比对 `SOURCE_STYLES` 的 `title_text`，**这三项在 Phase 185 的提取结果里本来就是完整的**，
本轮无需再改（保留记录，避免下一轮重复排查）：

| 表号 | `title_text`（原文，空格保留） |
| --- | --- |
| 18-1 | `年  月—   年  月 教师任课情况` |
| 18-2 | `年  月—   年  月 教师双语授课情况` |
| 18-3 | `年  月—   年  月 教师多媒体授课情况` |
| 18-4 | `年  月—   年  月 外聘教师任课情况` |
| 19 | `年  月—   年  月       （**系或**教研室）教师授课情况` |
| 75 | `现代教育技术（CAI、模型等）开发应用情况` |

21-2 的表号段按原文呈现 `21-2`（**没有替它补「表」字**）；如需统一成「表21-2」，
改 `TITLE_ANOMALIES["21-2"].label_text = "表21-2"` 一处即可。

## 六、测试与门禁

新增 `backend/tests/test_phase188_table_ownership.py`（15 例）：

1. 6 组强制映射逐一对上；2. 绑定与摘除成对；3. 21-1/38/77 不再含下一张表；
4. 82 张物理表各归属一次（`unassigned`/`duplicated` 双空）；5. **把摘除拿掉就复现旧 bug** → 闸门报红；
6. 只有 39 是逻辑表且写了原因；7. `plan()` = 80 条 / 82 张；
8. `SOURCE_STYLES` = 80 条且与 plan 同集；9. 三条 `TITLE_ANOMALIES` 有正则、有原因、表号文本符合口径；
10. 21-2/40/78 模板各只含 **1 张表**；11. 21-1/38/77 的表数 1/1/2；
12. 三张表都带自己的表号段 + 标题段，标题字体审计通过；13. 字体审计（四件套 + 外来字体）；
14. 38/40/78 单框被压到单页上限；15. 77 已无版面清单、行高原样保留。

同步修正的既有用例：`test_form_docx_source`（豁免集 → `{39}`）、`test_phase185_source_style`（77 → 80、
77 表头 2 组、1×1 框断言扩到 38/40/78）、`test_phase177_table_layout`（RISKY_FORMS → 25、
表 38 单框断言、表 77 用例改向、审计回归改用表 78）、`test_phase176_template_layout`
（跨表共享预算改合成用例）。

| 门禁 | 结果 |
| --- | --- |
| `ruff check app scripts tests` | **All checks passed** |
| `mypy app` | 15 个既有错误（与 Phase 186 基线一致，`scripts/` 按配置排除） |
| `pytest`（全量） | **2937 passed / 9 failed / 10 skipped** —— 9 个失败全是本机无 PostgreSQL 的既有基线（ConnectionRefused） |
| `check_form_completeness.py` | **17 项全通过**（82 张物理表 / 豁免 1 张 / 80 张可抽取；新增「物理表归属唯一」一项） |
| 全量 dry-run（`normalize_form_templates.py --target source-style`） | **80 份全部 [OK]，字体/版面不合格 0 份** |
| 单表体检（21-1/21-2/38/40/77/78） | 6 份全 OK；38/40/78 行高收到 8.583in |

## 七、部署顺序（**无 DB 迁移**）

```bash
cd /app/backend     # 容器内

# 1. 归属闸门（只读）
python scripts/check_form_completeness.py

# 2. 分批生成 source-style 模板（先样板，再单框类，再剩余）
python scripts/normalize_form_templates.py --target source-style --batch samples
python scripts/normalize_form_templates.py --target source-style --batch boxes
python scripts/normalize_form_templates.py --target source-style --batch rest

# 3. 全量生成（80 份，含新增的 21-2 / 40 / 78）
python scripts/normalize_form_templates.py --target source-style --write

# 4. 回填生效版本 template_path
python scripts/normalize_form_templates.py --target source-style --write --register

# 5. 重启后端（清模板/PDF 内存缓存）
# 6. 清 PDF 缓存前缀（v3）
```

验收：配置中心空白预览 **21-2 / 40 / 78** 三张（各自标题 + 自己的表），
抽查 21-1 / 38 / 77 不再夹带下一张表；1 / 19 抽查主题与表头未受影响。

## 八、已知限制 / 后续

1. **doc 型表填值仍走合成版**：`fill_template_by_bindings()` 要求「至少一个字段能落到
   占位符或 `pdf_binding`」，否则 `ok=False` → 调用方丢弃模板。38 / 40 / 78 / 42 / 43 / 11 / 19 / 79-1 / 79-2
   目前都没有 `pdf_binding`，所以**空白预览用新模板、填值 PDF 仍回退合成版**。
   要给这三张配上 `pdf_binding`（`{table_index:0,row:0,column:0}`）需要动种子数据并重灌，本轮不做。
2. `audit_form_fields.py` 因此多出 2 条 WARN（表 40 / 78 的 `no_binding`），与既有的
   表 11/19/42/43/79-1/79-2 同类，不是本轮引入的新问题。
3. `docs/README.md` 的文档索引表目前停在 phase176（phase177～187 也未登记），
   本轮不单独插入（该文件为 CRLF，需按字节插入），下次统一整理时一起补。
## 六、第 5 批（2026-10-23）：pdf_binding —— 填值 PDF 回到原表

用户裁决：**不接受「空白预览是原表、填值 PDF 回退合成版」**。第 1~4 批只解决了
模板归属（空白预览），填值 PDF 仍会因为 `bound=0` 而 `ok=False`、整张退回合成版。
本批把用户点名的 9 张表全部绑上，验收标准逐条落实：

| 验收标准 | 落实 |
|---|---|
| 1. 真实非空内容填充必须成功 | `tests/test_phase188_pdf_binding.py` 每张表断言 `ok=True`、`missing=[]` |
| 2. 不得静默回退合成版 | `check_form_completeness.py` 新增第 18 项门禁「非行式表均已配 pdf_binding」 |
| 3. 保留标题/边框/表头/字体/位置 | 测试断言：表格外段落逐字不变、表格骨架与 `tblBorders` 不变、`foreign_fonts_in_docx` 为空、值落格坐标逐格核对 |
| 4. 每张表至少一条「有内容填值 PDF」测试 | 49 条用例（9 张表参数化） |
| 5. 无法绑定的表单独列出 | **无豁免**：9 张全部绑定成功 |

### 改动

- `app/services/form_field_layout.py`
  - `DOC_HINT_FIELDS` 增加 **40 / 78**（1×1 框内写着提示语，与 Phase 173 那批同病）；
  - 新增 **`FIELD_BINDINGS`**（42/43 空书写框、11/19 矩阵、79-1/79-2 单元格清单）与
    `field_bindings()`（把 1×1 框 + 补充绑定合成一张视图，种子/迁移/测试共用）；
  - 坐标全部按源 docx 实测：11 是 22×8（表体 r2，列 1=合计、2/4/6=三档人数，
    显式 `columns:[1,2,4,6]` 避免密排把人数写进 % 列）；19 是 5×10×2 张
    （r2 起 3 行 9 列密排，表 0 人数版、表 1 学时版）；79-1/79-2 是 20×6（数据落 r1 的 1..5 列）。
- `app/services/form_pdf_service.py`：`_fill_matrix_cells` 支持 `binding.columns`
  显式物理列映射；**空值不覆写** —— 表 19 表体首行的示例字母 A–E 在没给值时原样保留
  （真实链路里 `compute_matrix_cells` 会在保存草稿时算出 合计/%，届时照样落格）。
- `scripts/seed_forms.py`：新增 `apply_field_bindings` 应用批次（v2 样板表跳过，v1 不动）。
- `migrations/versions/0063_pdf_bindings.py`：给**所有版本**的这 8 张表字段合并 options
  （40/78 连 label 一起修；label 本来就是正式名，实际只动 options），downgrade 只摘 `pdf_binding`。
- `scripts/check_form_completeness.py`：新增第 18 项检查（见验收表 2）。
- `scripts/verify_pdf_layouts.py`：PDF 层不再只认 5 张 v2 表 —— 凡字段带
  `pdf_binding` 的表都走真实填充路径（默认目标 5 → 14 张）；字体白名单从
  Phase 174 的「只认宋体」更新为 Phase 185 的分区口径（楷体标题 / Times New Roman 表头）。
- `tests/test_phase188_pdf_binding.py`（新）：49 条；另反转 Phase 173 的两条旧断言
  （11/19 的 no_binding WARN 从「应存在」改为「应清零」，42 从 blank 分支改为填充分支）。

### 门禁结果（2026-10-23）

- ruff：通过；`check_form_completeness.py`：18/18；`audit_form_fields.py`：0 ERROR / 0 WARN（此前 8 条 WARN）。
- pytest：本批相关 242 条全绿（`test_phase188_pdf_binding` 49 + 相邻 193）。
- **全量 pytest / mypy app 当时被外部阻断**：工作区里另有 Phase 191 的进行中改动，
  `app/services/maintenance_chain_service.py` 处于编辑到一半的状态（docstring 断裂，语法错误），
  conftest 导入 `app.main` 即失败 —— 与本批无关，等该文件恢复可导入后重跑全量即可。
- PDF 层（`--pdf`）本机无 LibreOffice，docx 层已覆盖结构与字体断言，部署机有 soffice 时可补跑。

### 9 张表绑定坐标（源 docx 实测）

| 表 | 类型 | 源表 | 绑定 |
|---|---|---|---|
| 38 | doc | 1×1 | 沿用 Phase 173 的 `TEXT_BOX_BINDING` |
| 40 / 78 | doc | 1×1（框内提示语）| 同上 + 正式字段名 / `ui_hint` |
| 42 / 43 | doc | 1×1（空框）| 同上（文案不动）|
| 11 | matrix | 22×8 | `matrix_cell` r2c1，列映射 [1,2,4,6]，% 列留空 |
| 19 | matrix | 5×10 ×2 | `matrix_cell` r2c1 密排 9 列，两张表各绑一个字段 |
| 79-1 / 79-2 | composite | 20×6 | 5 字段 → r1 的 1..5 列（序号列留空）|
