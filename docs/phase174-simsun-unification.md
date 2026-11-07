# Phase 174：宋体统一整改（填写页 + 实时 PDF）

> 日期：2026-10-21 ｜ 基线：`eb6bc3a`（Phase 173 收尾） ｜ 状态：**代码与模板已就绪，未部署**
> 一句话：学校要求档案「整份宋体」。本阶段把**字体**从「各处各写一遍」收成三条单点 ——
> **容器装字**（Dockerfile + fontconfig）、**DOCX 唯一出口**（保存前全量压宋体）、
> **前端一个作用域**（`.tams-simsun`）。

---

## 1. 目标与边界

| 要宋体 | 不要动 |
| --- | --- |
| 表单填写页 / 只读查看页 | 后台导航、列表、按钮等非档案页面（仍雅黑） |
| 表头、表格已有内容、字段名 | 用户上传的 Word / PDF / 图片（原样保留） |
| 输入框、文本域、富文本正文（含加粗/标题/列表/引用/表格/**代码块**） | 历史 PDF（不迁移、不回填） |
| 实时 PDF（模板填充版 + 合成版） | 权威源文件 `教学档案纵表格式(85).docx`（只读） |

**不做 PDF 二进制后处理**：字体在 DOCX 阶段定死，`soffice` 只是转格式。

---

## 2. 字体资源与容器（第 1 批）

### 2.1 文件

```text
backend/fonts/simsun.ttc    18 MB   常规宋体（含 NSimSun）
backend/fonts/simsunb.ttf   22 MB   宋体扩展（SimSun-ExtB，生僻字）
```

**不入 Git**（`.gitignore` 已忽略 `backend/fonts/*.tt[cf]`）：宋体是商业字体，
授权范围只在学校的构建环境内；两个文件 40 MB，随克隆下发也没有意义。
放置方式与授权说明见 `backend/fonts/README.md`。

> 后果是刻意的：**没有字体文件的机器构建会失败**（`COPY fonts/` 直接报错），
> 而不是悄悄用 Noto 顶上去产出一份「看着像宋体、`pdffonts` 却不是」的 PDF。

### 2.2 Dockerfile（worker 阶段）

```dockerfile
COPY fonts/ /usr/share/fonts/truetype/simsun/
COPY deploy/fonts/69-simsun-alias.conf /etc/fonts/conf.d/69-simsun-alias.conf
RUN fc-cache -fv \
    && for probe in SimSun 宋体; do \
         resolved="$(fc-match -f '%{file}\n' "$probe" | head -n 1)"; \
         echo "fc-match $probe -> $resolved"; \
         case "$resolved" in \
           */simsun.ttc|*/simsunb.ttf) ;; \
           *) echo "ERROR: $probe 未解析到宋体（得到 $resolved），拒绝构建" >&2; exit 1 ;; \
         esac; \
       done
```

三条要点：

1. 装在 **`COPY . .` 之前**（沿用层序约定：字体属于昂贵且不变的系统层，
   不能被一行代码改动击穿缓存）；
2. `fc-cache -fv` 必须跑，否则 `fc-match` 认不到新装的字体；
3. **构建期就断言** `fc-match SimSun` / `fc-match 宋体` 落在 `simsun.ttc` 上 ——
   这是唯一能在「还没生成任何 PDF」时发现字体缺失的位置。

`deploy/fonts/69-simsun-alias.conf` 做的是**强绑定**（只写 `alias/prefer` 不够稳）：

```xml
<match target="pattern">
  <test name="family"><string>宋体</string></test>
  <edit name="family" mode="assign" binding="strong"><string>SimSun</string></edit>
</match>
```

`fonts-noto-cjk` **保留**：用户上传的文档里可能引用 Noto，转换时要能显示；
我们的表单 PDF 因为每个 run 都显式写 SimSun，不会被它影响。

---

## 3. DOCX 侧：四件套 + 单出口（第 2/3 批）

### 3.1 为什么不能只写 `run.font.name`

`run.font.name = "宋体"` 只写 `w:ascii` 与 `w:hAnsi`（西文），中文走 `w:eastAsia`；
再叠一层 `w:asciiTheme="minorHAnsi"` 时，**主题字体会盖过显式字体**（Word 与
LibreOffice 同此行为）。所以每个 `w:rPr` 必须写齐四件套并**删掉主题属性**：

| 属性 | 值 |
| --- | --- |
| `w:ascii` | `SimSun` |
| `w:hAnsi` | `SimSun` |
| `w:eastAsia` | `宋体` |
| `w:cs` | `SimSun` |

### 3.2 三个踩过的坑（都写进了 `docx_font.py` 的注释与用例）

| 坑 | 现象 | 处置 |
| --- | --- | --- |
| **段落标记** 的 `w:pPr/w:rPr` 不在任何 `w:r` 里 | 只遍历 run 时，表 42 / 43 / 75 的模板仍残留 `w:eastAsia="楷体"`（源文档里写着「请用楷体书写」，属主属性留在了段落标记上） | `iter_paragraph_mark_rpr()` 单独扫一遍 |
| **新建的 run 没有 `w:rPr`** | 页眉 / 页脚 / 模板标题段落整批漏网（`add_paragraph` 出来的 run 是裸的） | 统一走「没有 rPr 就**新建**」，而不是「只改已存在的 rPr」 |
| **`fontTable.xml` / `theme1.xml` 天然带 Calibri** | 按字符串扫全文 → 每份文档假报 4 条 | 只扫 `document.xml` / `styles.xml` / `header*` / `footer*`，且只看 `w:rFonts` 的**属性值** |

第三个坑还有下半段：表 42 / 43 / 75 的**正文里就写着「楷体」两个字**（给学生看的
书写要求），按字符串匹配会把「内容」误判成「字体」。所以 `foreign_fonts_in_docx`
解析 XML 后只读 `w:rFonts` 的属性，正文文本一律不看。

### 3.3 单出口：`_save_docx_with_simsun`

动态内容有十来处入口（标题 / meta / 表头 / 矩阵 / 富文本 / 列表 / 页脚），模板路径
还有**模板自带的 run**（字段名、说明、落款）压根不在我们的代码里。所以不在每个
`add_run` 旁边写字体，而是收成一个出口：

```python
def _save_docx_with_simsun(doc, *, form_no=""):
    docx_font.normalize_document_fonts(doc)   # 全量压宋体（正文+表格+页眉页脚+段落标记+样式层）
    buffer = io.BytesIO(); doc.save(buffer)
    stray = docx_font.foreign_fonts_in_docx(buffer.getvalue())   # 字节级自检
    if stray: logger.warning("docx_foreign_fonts ...")
    return buffer.getvalue()
```

调用点四处：`render_docx_bytes`（合成版）、`build_form_docx_bytes` 的模板分支、
`render_attachment_list_docx`、`merge_docx_bytes`（合并件是新建 `Document()`，
样式层来自默认模板，必须再压一次）。

自检**只记日志不抛**：渲染在用户请求链路上，宁可交付一份有瑕疵的 PDF，也不能 500。

### 3.4 代码块：Consolas → 宋体

`_add_inline_runs`（行内 `` `code` ``）与 `_add_code_block`（围栏代码块）原来写死
`Consolas`。Consolas 没有中文，混排时中文会掉回主题字体 —— 一并改成宋体
（`docx_font.apply_run_font(run)`）。

### 3.5 缓存

`pdf_render_cache.CACHE_PREFIX`：`tams:pdfrender:v1:` → **`v2:`**。
旧 key 下的 PDF 是旧字体，改前缀让它们**整体不可达**，24h TTL 自然回收，
不需要任何清理任务。

---

## 4. 模板（第 2 批）

| 项 | 结果 |
| --- | --- |
| 生成期规范化 | `build_template_docx`（v1）/ `build_template_v2_docx`（v2）内部都调 `normalize_document_fonts` |
| 离线全量验证 | `python scripts/normalize_form_templates.py` → **77 张表，字体不合格 0 份** |
| 新对象路径 | `form-templates/{表号}/simsun/template.docx` |
| 旧对象 | **不覆盖**（v1 是历史归档件的版式凭据）；只把**当前生效版本**的 `template_path` 指过来 |
| v2 同键 | `v2_template_object_key()` 直接返回宋体路径 —— 避免「v2 路径里还是旧字体模板」 |

`scripts/normalize_form_templates.py`：

```bash
python scripts/normalize_form_templates.py                    # dry-run：逐表建模板 + 字体审计
python scripts/normalize_form_templates.py --write            # 写入 form-templates/{表号}/simsun/
python scripts/normalize_form_templates.py --write --register  # 再把生效版本指过去（需 DB）
```

有任一张表字体不合格 → **一份都不写**（先修再跑），避免「一半宋体一半不是」的中间态。

---

## 5. 前端（第 4 批）

作用域类 **`.tams-simsun`** 定义在 `src/styles/index.css`，只挂在四个地方：

| 挂载点 | 覆盖范围 |
| --- | --- |
| `FormFillView` 根 | 填写页整体 |
| `FormRenderer` 根 | 填写页与只读查看页共用（表头 / 表格 / 输入框） |
| `RichTextEditor` 的 `EditorContent` | 富文本正文（工具栏**不挂**，按钮保持原样） |
| 配置中心预览 `el-dialog` | 预览弹窗（teleport 到 body，靠自带类生效） |

字体串固定 `'SimSun', '宋体', serif`。必须点名覆盖的节点（它们自带 `font-family`，
父级继承打不过）：`.el-input__inner`、`.el-textarea__inner`、`.el-table th/td`、
`.el-form-item__label`、`[contenteditable]`、`.tiptap`、`pre`、`code`。

富文本正文那一条用 `!important`：历史粘贴内容可能带内联 `style="font-family:…"`，
学校口径是「整份档案统一宋体」，得压住。

**`body` 的 `Microsoft YaHei` 一个字没动** —— 有专门用例守着，防止宋体溢出到后台
其它页面。

---

## 6. 门禁实值（2026-10-21 本机）

| 门禁 | 结果 |
| --- | --- |
| `vue-tsc --noEmit` | exit 0 |
| `eslint src` | 0 error / 3 warning（`ArchiveOverviewTab.vue` 预存在） |
| `vitest run` | **111 文件 / 1278 例全过**（+1 文件 / +10 例） |
| `vite build` | ✓ built in 22.06s |
| `ruff check app scripts tests migrations` | All checks passed |
| `mypy app` | 15 errors / 6 files —— 与基线一致，全部落在未改文件 |
| `pytest -q`（全量） | **2675 passed / 9 failed / 10 skipped**；9 个失败均为 `ConnectionRefusedError`（沙箱无 PostgreSQL），无断言失败 |
| 模板离线审计 | **77 / 77 张表** 四件套齐全、无外来字体 |

新增用例：

- `backend/tests/test_phase174_simsun.py`（16 例）：四件套与主题属性、段落标记、
  页眉页脚、合成版 6 张重点表、代码块、模板路径、v1 模板、附件清单、合并件、缓存前缀；
- `frontend/src/phase174SimsunFont.spec.ts`（10 例）：作用域声明与选择器齐全、
  四个挂载点、`body` 未被改动、矩阵表与平铺字段渲染。

---

## 7. 验收清单（**待构建机 / 部署机执行**）

本机只有 Windows + 无 LibreOffice、无 DB、无 Redis，所以下面这些**没有实跑**，
清单留在这里，按顺序做：

```bash
# 1) 字体是否装进容器（必须都指向 simsun.ttc）
docker compose exec backend fc-match -f '%{file}\n' SimSun
docker compose exec backend fc-match -f '%{file}\n' 宋体
docker compose exec backend fc-list | grep -i simsun

# 2) 模板重做 + 生效版本指向（需 DB / 存储）
docker compose exec backend python scripts/normalize_form_templates.py --write --register

# 3) 真实 PDF 字体（必须含 SimSun，不许出现 NotoSansCJK / DejaVu）
docker compose exec backend pdffonts /tmp/预览.pdf
```

重点目检表（学校点名）：**表 1 发展史、表 10 培养博士研究生、表 18-1 教师任课情况、
表 23 新教师试讲记录、一个矩阵表（表 19）、一个综合表（表 77）**。
每张看四件事：标题 / 表头 / 表格已有内容 / 填写内容与落款是否同一字面；
再看有没有**文字溢出、串行、错位、多出一页空白**。

> 若 `pdffonts` 出现 `NotoSansCJK` / `DejaVu`：先查上面两条 `fc-match`（字体没装进容器），
> 再查 DOCX 是否残留别的字体（重跑 `normalize_form_templates.py`，它会打印不合格的表）。

---

## 8. 部署顺序（第 5 批）

1. 构建机放好 `backend/fonts/{simsun.ttc,simsunb.ttf}` → `docker compose build backend`；
   **构建日志里要看得到两条 `fc-match ... -> .../simsun.ttc`**；
2. 跑迁移（0060 / 0061 与本次无关，但需在同一窗口内完成）；
3. `normalize_form_templates.py --write --register`（模板重做 + 生效版本指向）；
4. 重启 backend / worker（缓存前缀已升 v2，旧 PDF 不再命中）；
5. 前端发布；
6. 按 §7 逐条验收。

---

## 9. 本轮明确没做

- **不改**权威源 `教学档案纵表格式(85).docx`（只读，只从它派生模板）；
- **不迁移**历史 PDF、不回填旧归档件（旧 PDF 保持旧字体，按现网口径仍可下载）；
- **不清理**旧模板对象（`v1/template.docx` 留着，历史可复现）；
- **不引 lxml 类型桩**：`docx_font` 解析 XML 用 `docx.oxml.parse_xml`，不直接
  `import lxml`，免得给 `mypy` 添一条 `import-untyped`；
- 未部署。
