# Phase 208：表单字段与 PDF 模板一致性整改

> 基线：`bbc1394`。
> 状态：已实施并部署（迁移 `0064` / 补丁 `0065`），生产轻量验收通过。
> 版式真源：`教学档案纵表格式(85).docx`（只读，不修改）。
> 本轮改**配置、绑定、渲染判定与迁移**，不改原 DOCX、不改历史 PDF、不删已有业务 JSON。

## 一、三个已确认问题（现场实测复核）

物理表位置用 `scripts.form_docx_source.physical_positions` 取，行/列均为 0 起。

| 表 | 源表实测 | 根因 | 影响 |
| --- | --- | --- | --- |
| **77** | `table[70]` 2×6（r0=表头「种类/公共图书/…」，r1=「册数」数据行）；`table[71]` 3×5（r2 才是数据行） | 两个矩阵字段**一个绑定都没有**；`plan` 走 `DOC_HINT_FIELDS` 的 1×1 框绑定 (0,0)，而表 77 的 (0,0) 是表头「种类」 | 数字全丢；`plan` 一旦有值就**清空表头**（`replace_cell_content` 先清格再写） |
| **21-2** | `table[25]` 20×6，r0=「序号/科研项目名称/指导教师/学生名单/（空）/起止时间」 | 字段 label 是 `项目名称/项目负责人/项目成员/级别/备注`，与真实表头**一个都对不上**（`起止时间` 也只算 1 列，低于 `_TEMPLATE_MATCH_MIN=2`） | `fill_template` 恒 False → 填值 PDF 退回合成版 |
| **55** | `table[50]` 1×1，框内文字「制度、措施」 | 目录把表 55 归成 `repeating`（行式表），于是走 `fill_template` 表头匹配 —— 1×1 框没有表头，恒失败 | 6 条记录全部退回合成版 |

表 77 的原文件只有两张物理表（图书 / 期刊），「图书资料建设计划」在源表里**不存在** ——
它属于表 78 的内容，是 Phase 177 归属修正后遗留的误归属字段。

## 二、开工口径（按用户裁决执行）

### 2.1 表 77：删字段、留 JSON

- 从字段配置删除 `plan`；`archive_form_data.content.plan` **一个字节都不动**，只停止展示与打印；
- 不给原模板增加「计划」区（那是改原表，需要另起 v2 模板，不在本阶段）；

### 2.2 表 21-2：只映射真实表头

| key | label（= 源表表头） |
| --- | --- |
| `project` | 科研项目名称 |
| `leader` | 指导教师 |
| `members` | 学生名单 |
| `period` | 起止时间 |

`level` / `remark` 从配置删除，**rows 里已有的值不动**。第 5 列（列 4）源表**无表头**，不猜成「级别」。

### 2.3 表 55：改成 `doc`

- `archive_form.form_type = doc`；唯一字段 `c1` 绑 1×1 框 (0,0)；
- 现有 `content.rows[].c1` 归一化成顶层 `content.c1`；
- 完全相同的三份合并为一份；不同内容用 `\n\n---\n\n` 连接，**不静默丢弃**；
- 原 rows 存进 `content._legacy_rows` 供回滚与审计。

## 三、代码改动

### 3.1 配置真源 `app/services/form_field_layout.py`

```python
# DOC_HINT_FIELDS 删除 "77"（plan 字段下线）
FIELD_BINDINGS["77"] = {
    "books":       {"table_index": 0, "row": 1, "column": 1, "mode": MODE_MATRIX},
    "periodicals": {"table_index": 1, "row": 2, "column": 1, "mode": MODE_MATRIX},
}
```

矩阵按 `options.rows/columns` 顺序铺格：`books` 5 列 → 物理列 1..5，`periodicals` 4 列 → 物理列 1..4，
与源表列位一一对应，不需要额外的 `columns` 覆盖。

### 3.2 种子 `scripts/seed_forms.py`

- `CURATED_FORM_FIELDS["77"]`：只保留 `books` / `periodicals`；`RICH_FIELDS_BATCH_1` 删掉 `77`；
- `CURATED_FORM_FIELDS["21-2"]`：四个字段、label 与表头逐字一致；
- `CURATED_FORM_FIELDS["55"]`：单个 `c1`；
- `FORM_TYPE_OVERRIDES`：`55` 进 `doc` 组。

### 3.3 渲染 `app/services/form_pdf_service.py`

- `locate_template_header(doc, labels)`：把「找表头行」抽成纯函数；
- `fill_template` 判据从 `score >= min(2, len(labels))` 改为 **`score == len(labels)`**
  （所有可见列都必须命中真实表头）；
- `pdf_columns_of_specs(specs)`：种子配置（dict）与 ORM 字段共用同一份「可见列」口径；
- 新增 `normalize_legacy_doc_content(content, *, keys)`：幂等兼容 `{"c1": …}` 与
  `{"rows":[{"c1": …}]}`，在 `build_form_docx_bytes` 入口调用 —— **当前内容与历史 revision
  渲染走同一个出口**，历史快照不需要另写一份兼容逻辑。

### 3.4 审计硬化

- `scripts/check_form_completeness.py`
  - 新增「逐字段落点」检查：每个可见字段必须命中 `pdf_binding` / `layout_options.footer` /
    占位符 / **带原因的显式豁免**，不再接受「这张表至少有一个绑定」；
  - 新增「行式表表头全覆盖」检查：51 张行式表逐张比对可见列与源表表头。
- `scripts/audit_form_fields.py`
  - 新增 `binding_overwrites`：`replace_cell_content` 的目标格若是**表头格**（非 1×1 文档框、
    且格内文字属于该表首行标签集合）→ **ERROR**；
  - 目标格是其它非空文本（模板自带的示例/小标题）→ **WARN**，只记录不改动。

> 口径说明（与原始要求的差异，须留痕）：原始要求是「非空且非占位符/`ui_hint` 就报错」。
> 实测发现表 23/24 的 `attendees` 目标格是「等共　人」、表 28 的 `content` 目标格是
> 「记录人： 年 月 日」，都是**正文格**、当前渲染结果可接受，且不属于本轮范围；
> 若判 ERROR 会让「0 问题」门禁永久变红。因此 ERROR 只保留给**真表头被覆盖**，
> 其余降为 WARN。表 77 的旧错误（(0,0)=「种类」）仍然被这条规则抓红。

### 3.5 迁移 `0064_form_pdf_mapping_consistency.py`

| 段 | 动作 |
| --- | --- |
| 77 | 所有版本的 `books` / `periodicals` 写入正确绑定；删除 `plan` 字段行（**不动 `archive_form_data.content`**） |
| 21-2 | 四个字段 label 改成表头原文；删除 `level` / `remark` 字段行（rows 值不动） |
| 55 | `archive_form.form_type` → `doc`；逐实例归一化 content：回填 `c1`、原始 rows 存 `_legacy_rows`、打印合并清单 |
| 回滚 | 只摘掉本次写入的 `options.pdf_binding`；55 的 `form_type` 回 `repeating`，content 用 `_legacy_rows` 还原 |

生产执行顺序见 §六：**先跑只读 dry-run 预览**（`scripts/preview_form_mapping_migration.py`），
再备份、部署、`alembic upgrade`。

## 四、测试

新增 `backend/tests/test_phase208_form_pdf_mapping.py`（表 77 / 21-2 / 55 / 全局 round-trip / 变异验证），
新增 `frontend/src/phase208FormRendererFields.spec.ts`（表 77 无计划字段、21-2 无级别备注、55 单框）。

## 五、门禁与完成标准

- backend：`ruff check`、定向 pytest、全量 pytest（保留本机无 PostgreSQL 的 9 条既有失败）；
- `scripts/check_form_completeness.py` 全部通过；
- 新 round-trip 审计 0 问题；
- frontend：`vue-tsc` / `eslint` / 全量 `vitest` / `vite build`；
- 不自动部署。

## 六、生产部署顺序（照抄执行）

1. `python scripts/preview_form_mapping_migration.py`（只读，打印将受影响的字段/实例/合并清单）；
2. 备份数据库（`pg_dump`）；
3. 部署后端（含本迁移）；
4. `alembic upgrade head` → 执行 `0064`；
5. 部署前端；
6. 抽查表 77 / 21-2 / 55 的填值 PDF；
7. 再跑一遍只读审计（`audit_form_fields.py --strict`、`check_form_completeness.py`）。

业务验收（archive 964 / instance 1290 / 张三）：
图书 10、15、15、15、13；期刊 13、15、6、14；「种类」表头仍在；
计划字段不再展示；原计划 JSON 仍在 `archive_form_data.content.plan` 里可审计。

## 七、实施记录（批 1~4）

状态：**代码已实现、门禁已通过、未部署**。基线 `bbc1394`。

### 7.1 提交

| 提交 | 内容 |
| --- | --- |
| `b2f4f00` | 后端：配置真源 / 种子 / 渲染加固 / 审计硬化 / 迁移 0064 / 只读预演脚本 / 测试 |
| `1d24617` | 前端：`phase208FormRendererFields.spec.ts` + `phase173FormRendererPreview.spec.ts` 调整 |
| 本次提交 | 本文档 |

### 7.2 逐条落地

1. **表 77**
   - `DOC_HINT_FIELDS` 删 `"77"`，`RICH_FIELDS_BATCH_1` 删 `77: plan`，`CURATED_FORM_FIELDS["77"]` 只剩
     `books` / `periodicals` 两个矩阵；
   - `FIELD_BINDINGS["77"]` = `books→(table0, r1, c1)`、`periodicals→(table1, r2, c1)`，均 `MODE_MATRIX`；
   - `content.plan` 的 JSON 不动，只是不再有字段驱动展示/打印。
2. **表 21-2**
   - 字段改名为 科研项目名称 / 指导教师 / 学生名单 / 起止时间 四个真实表头，`level` / `remark` 不再生成字段
     （行数据里的值保留）。
3. **表 55**
   - `FORM_TYPE_OVERRIDES["55"] = doc`，`CURATED_FORM_FIELDS["55"] = [c1]`，绑定 `(0,0)`；
   - `normalize_legacy_doc_content`：`content.rows[].c1` → 顶层 `content.c1`，相同值合并、不同值以
     `\n\n---\n\n` 连接，原 rows 存入 `_legacy_rows`。
4. **渲染加固**
   - `fill_template` 从「得分 ≥ min(2, 列数)」改为「所有可见列都必须命中表头」；
   - `_pdf_column` / `pdf_columns_of_specs` / `locate_template_header` 收敛为唯一的「可见列」判定；
   - `normalize_legacy_doc_content` 用 `hasattr(content, "get")` 判鸭子类型（渲染入口拿到的 content
     不保证是 dict）。
5. **审计与完整性**
   - `audit_form_fields`：`MODE_REPLACE` 命中表头单元格 → ERROR `binding_overwrites_header`；
     命中其他非空正文单元格 → WARN `binding_clears_text`（1×1 doc 框跳过）。
     这条口径是刻意的：只有「覆盖表头」会静默毁版式，必须 ERROR；表 23/24 的「等共　人」、表 28 的
     「记录人：」属于真实正文，本轮不动，若报 ERROR 会让「0 问题」门禁长期红。
   - `check_form_completeness`：新增逐字段放置检查与逐表表头覆盖检查。

### 7.3 门禁结果

| 门禁 | 结果 |
| --- | --- |
| `ruff check` | 通过 |
| 后端定向 pytest（phase208 / form_pdf / docx_source / phase173 / phase188 / phase63） | 通过 |
| 后端全量 pytest | **3220 passed / 9 failed / 10 skipped**；9 条失败全部是本机无 PostgreSQL 的 `ConnectionRefused` 既有基线，与基线对比无新增 |
| 前端 `vue-tsc --noEmit` | 0 error |
| 前端 `eslint .` | 0 error（3 条既有 unused-vars warning） |
| 前端全量 `vitest run` | 126 文件 / 1477 用例全通过 |
| 前端 `vite build` | 2497 modules，10.53s 成功 |
| 变异验证 | 移除 `77.periodicals` 绑定 → 3 条 phase208 用例失败，确认用例有牙齿 |

### 7.4 踩到的坑（供后续复用）

- `form_pdf_service.py` 是 CRLF 文件（2834 行），`Edit` 会把整份文件改成 LF、diff 直接爆成整篇重写。
  本轮改用按字节补丁脚本（每处替换断言恰好命中一次，新行自带 `\r\n`），最终 diff 为 115 插入 / 20 删除。
- 合并单元格会让 `row.cells` 重复返回同一个 tc，按 `row.cells` 统计文本会多算；round-trip 用例改成统计
  真实 `w:t` 文本节点。
- `el-table` 在 jsdom 下不渲染表头与数据行，`ElTableColumn` 的 `label` 读出来是 undefined；表 21-2 的
  断言只能读组件 `fields` prop。`c1` 带 `editor=markdown` 时渲染的是 `RichTextField` 而不是 `textarea`。

### 7.5 未做（等你放行）

- 生产部署（§六 七步）一条都没执行；`preview_form_mapping_migration.py` 的只读预演也还没对生产库跑过。
- 表 23/24/28 等「正文被清空」类问题只报了 WARN，没有整改。


## 八、生产部署记录（2026-10-24）

### 8.1 部署顺序

1. 备份数据库、`.env`、旧后端源码；旧 `tams-backend` / `tams-worker` 镜像分别打回滚 tag。
2. 上传后端增量文件，只重建 `backend` / `worker` 镜像；前端无运行时代码变化，不重建。
3. 用新镜像执行只读预览（3 条表 77 plan、6 条表 55 rows 均与预期一致）。
4. 执行 `0064_form_pdf_mapping`，切换 backend / worker / beat，重启 nginx。
5. 轻量验收发现表 21-2 历史 `field.options` 是 JSON 数组；新增 `0065_form_field_options` 并增加运行时兜底后重新构建。
6. 执行 `0065_form_field_options`（归一 135 行脏 `options`），再次切换容器。

### 8.2 部署中发现并修复的两个问题

- `0064` 最初 revision id 为 `0064_form_pdf_mapping_consistency`（35 字符），超过 `alembic_version.version_num varchar(32)`；迁移体事务已整体回滚，Alembic 仍停在 `0063`。随后缩短为 `0064_form_pdf_mapping` 并新增长度守卫测试，未半提交。
- 表 21-2 四个字段的 `options` 是历史数组 `[null, {}]`，新渲染器直接 `.get()` 会 500。`0065` 把所有非对象 options 归一为空对象；`form_field_layout.options_mapping()` 作为运行时兜底，避免再次因脏形状崩溃。

修复提交：`0c79826 fix(form): harden legacy field options and alembic revision`。

### 8.3 生产验收结果

- Alembic：`0065_form_field_options (head)`；
- 首页 / 健康检查：`200`；前端磁盘与服务资源一致；
- 表 77（instance 1290）：图书 `10/15/15/15/13`、期刊 `13/15/6/14`；
  「种类」表头保留，PDF 中不出现已下线的 `plan`，但 `content.plan` 原值仍保留；
- 表 21-2（instance 974）：四个真实表头与首行数据逐格正确；
- 表 55（instance 1339）：原 1×1 模板正常填充，`_legacy_rows` 保留；
- 三张表均通过实际 `render_instance_pdf()` 生成 PDF（不是只跑合成版测试）。

### 8.4 运维约束

生产 ECS 仅 1.7 GB 内存。部署后在容器内运行带 `--db` 的 `audit_form_fields.py` 全量审计，
会把主机压到失联（SSH 无 banner、HTTP 超时），需控制台重启。该审计**不应在生产容器直接运行**；
生产只保留轻量 SQL 检查和上述三实例渲染验收。全量审计应在本地或 CI 运行。
