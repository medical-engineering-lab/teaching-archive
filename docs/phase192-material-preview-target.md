# Phase 192 整改方案：新建材料预览串档

> 状态：已实施（见 §十 实施记录）；本方案由用户 2026-10-23 裁决给入，正文照录。

## 一、结论

这是**项目档案材料行把整档 PDF 当成材料 PDF** 使用导致的，不是浏览器缓存，也不是表格模板问题。

当前链路：

1. `backend/app/services/archive_entry_service.py` 的 `_entry_reads()`（符号名定位）：
   项目材料没有自己的 `pdf_version_id` 时，会回退成 `archive.current_version_id`，也就是整个项目档案的 PDF。

2. `frontend/src/components/ArchiveEntryContent.vue` 的 `previewRow()`：
   预览优先判断 `row.pdf_version_id`，因此新建材料直接被带到整档 PDF，看到其它材料内容。

必须同时满足以下条件才会出现：

- 是项目档案；
- 该档案已有整档 PDF，即 `current_version_id` 非空；
- 当前用户不是受限制的协作人；
- 新加材料还没有自己的材料级 PDF。

维护档案没有整档 PDF 回退，所以看起来正常。

## 二、整改目标

- 材料预览只能预览**当前材料自己的内容**；
- 新建但尚未填写的材料，显示"尚未填写"，不能拿整档 PDF 顶替；
- 已有材料 PDF 仍预览自己的归档 PDF；
- 整档 PDF/整档下载能力保持不变；
- 协作人的数据隔离规则不变；
- 维护档案行为不变；
- 不新增数据库字段，不做数据库迁移。

## 三、后端改造

文件：`backend/app/services/archive_entry_service.py`

### 1. 不再把整档 PDF 写进材料预览目标

在 `_entry_reads()` 中拆分语义：

| 字段 | 含义 |
|---|---|
| `entry_pdf_version_id` | 该材料自己的最新 PDF |
| `archive_pdf_version_id` | 项目整档 PDF |
| `preview_kind` | 当前材料应该走哪种预览 |
| `preview_target_id` | 对应目标 ID |
| `preview_blocked_reason` | 不能预览的原因 |
| `pdf_version_id` | 保留旧语义，仅供兼容下载，不再作为预览真源 |

`preview_kind` 只允许：

```text
entry_pdf
form_instance
material_file
none
```

判定顺序必须是：

1. 材料有 `entry_pdf_version_id` → `entry_pdf`
2. 材料有 `form_instance_id` → `form_instance`
3. 文件材料且 `attachment_count > 0` → `material_file`
4. 其余 → `none`

**禁止**：

- 材料预览回退到 `archive.current_version_id`；
- 用档案整档 PDF 填充材料的 `preview_target_id`；
- 为了让按钮出现而返回一个不属于当前材料的预览目标。

### 2. 能力位同步

`can_preview` 改为：

```text
can_preview = 有预览目标
              AND 当前用户有权读取该材料
              AND 不是协作人查看别人的材料
```

无目标时：

- `can_preview = false`
- `preview_blocked_reason = "该材料尚未填写内容"`
  或文件材料场景：`"该材料还没有上传文件"`

### 3. 下载能力不收缩

`pdf_version_id` 保持现状，继续支持项目负责人下载整档 PDF。
本次只修材料预览，不能顺手改动整档下载。

## 四、前端改造

文件：

- `frontend/src/api/archiveEntries.ts`
- `frontend/src/components/ArchiveEntryContent.vue`

### 1. 类型增加字段

`ArchiveEntry` 增加：

```text
entry_pdf_version_id
archive_pdf_version_id
preview_kind
preview_target_id
preview_blocked_reason
```

### 2. 预览函数改为按 `preview_kind` 分流

`previewRow()` 不再先判断 `row.pdf_version_id`，改成分支：

```text
entry_pdf
  → createVersionPreviewTicket(entry_pdf_version_id)

form_instance
  → fetchFormPdfBlob(form_instance_id)

material_file
  → previewMaterialPdf(entry_id)

none
  → notifyWarning(preview_blocked_reason)
```

### 3. 预览按钮

- `can_preview === false` 时不显示预览按钮；
- 或者置灰并显示 `preview_blocked_reason`；
- 不允许点击后打开任何一个"不是当前材料"的内容。

### 4. 新增材料后的正常行为

新加材料：

- 没有实例、没有 PDF → 不显示预览按钮，提示先点"修改"填写；
- 点"修改"并保存后 → 有了 `form_instance_id` → 预览自己的空表或已填写内容；
- 该材料提交并生成自己的 PDF 后 → 预览自己的归档 PDF。

## 五、明确禁止的做法

1. **只交换前端判断顺序**
   不够稳，因为新材料的 `pdf_version_id` 仍可能被后端错误回填。

2. **直接把 `pdf_version_id` 清空**
   会破坏项目负责人已有的整档 PDF 下载。

3. **按材料标题、表号、创建时间匹配 PDF**
   这是第二套脆弱口径，后续还会串档。

4. **把整档 PDF 拆页后猜哪一页属于当前材料**
   表格页数不固定，无法可靠定位。

5. **改 `archive.current_version_id` 或清理历史 PDF**
   本次不需要动存量数据。

6. **改 Phase 191 的撤销、材料权限逻辑**
   本次只修"材料预览目标选择"。

## 六、测试清单

### 后端

新增 `backend/tests/test_phase192_material_preview_target.py`：

1. 项目材料有自身 PDF → `preview_kind=entry_pdf`；
2. 项目材料只有 `form_instance_id` → `preview_kind=form_instance`；
3. 新建材料无 PDF、无实例 → `preview_kind=none`、`can_preview=false`；
4. 项目档案有整档 PDF、但当前材料没有自己的 PDF → 不进入 `entry_pdf`；
5. 文件材料有附件 → `preview_kind=material_file`；
6. 协作人看别人材料 → 无预览；
7. 维护档案原有预览逻辑不变；
8. `pdf_version_id` 的整档下载兼容行为不变。

### 前端

在 `frontend/src/components/ArchiveEntryContent.spec.ts` 增加：

1. `entry_pdf` 调用版本预览票据；
2. `form_instance` 调用当前实例渲染；
3. `material_file` 调用文件材料预览；
4. `none` 不发起任何预览请求；
5. `can_preview=false` 不显示预览按钮；
6. 整档下载仍使用原 `pdf_version_id`。

## 七、复现与验收场景

必须专门验证：

### 场景 A：复现 285

条件：

- 项目档案已有整档 PDF；
- 新加一个表格材料；
- 新材料没有自己的 PDF；
- 新材料已有自己的 `form_instance_id`。

期望：

- 打开"发表科技论文、译文"的预览；
- 显示它自己的空表或该材料当前内容；
- 不能出现表 81 的 `1221123` 或其它材料内容。

### 场景 B：新材料尚未填写

期望：

- 不显示预览按钮；
- 或提示"该材料尚未填写内容，请先修改并保存"。

### 场景 C：普通维护档案

期望：

- 新建、填写、预览行为完全不变。

### 场景 D：协作人

期望：

- 不能预览别的协作人的材料；
- 自己材料在允许状态仍可预览。

### 场景 E：整档下载

期望：

- 项目负责人下载整档 PDF 的结果不变；
- 不能因为本次修预览而破坏整档下载。

## 八、实施顺序

1. 先提交方案文档；
2. 后端增加 `preview_kind / preview_target_id`；
3. 后端测试；
4. 前端类型和预览分流；
5. 前端测试；
6. 全量门禁；
7. 后端先部署，前端后部署；
8. 上线后按场景 A-E 手工验收。

## 九、部署要求

- 无数据库迁移；
- 后端先部署，前端后部署；
- 不需要清 PDF 缓存；
- 不需要修改存量材料数据；
- 不改 Phase 188 表格模板，不改 Phase 191 档案撤销权限。

建议提交拆分：

```text
docs: Phase 192 material preview target plan
fix(archive): separate entry PDF from archive PDF preview target
fix(ui): route material preview by explicit preview kind
test: guard project material preview isolation
```

## 十、实施记录

（2026-10-23 实施完成；后端 + 前端 + 测试全落地，未部署。）

### 后端（`backend/app/services/archive_entry_service.py`，`_entry_reads()`）

- 新增下发字段：`entry_pdf_version_id` / `archive_pdf_version_id` / `preview_kind` /
  `preview_target_id` / `preview_blocked_reason`；
- 判定顺序严格按 §三：自身 PDF（`latest_pdf`）→ `form_instance_id` →
  附件计数 > 0（`material_file`，目标 = 材料 id）→ `none`；
- `preview_blocked_reason`：无权（协作人看别人材料）→「无权预览该材料内容」；
  有表没填 →「该材料尚未填写内容」；文件材料没传 →「该材料还没有上传文件」；
- `can_preview` = 可读 AND 非协作人看别人 AND `preview_kind != "none"`；
- `pdf_version_id` **逐字未动**（自身 PDF，项目档负责人回落整档）——下载兼容不收缩；
- `archive_pdf_version_id` 沿用旧回落的可见性口径（协作人受限视角仍为 None）；
- API 层 `ApiResponse[list]` 裸字典透传，新字段天然下发，无 schema 改动、无迁移。

### 前端

- `frontend/src/api/archiveEntries.ts`：`ArchiveEntry` 增加上述 5 字段（可选下发，
  `preview_kind` 联合类型四值）；`pdf_version_id` 注释标注「仅供下载兼容」；
- `frontend/src/components/ArchiveEntryContent.vue`：`previewRow()` 按 `preview_kind`
  四分支分流（entry_pdf → 票据 / form_instance → 即时渲染 / material_file →
  material-preview / none → 只提示原因，**不发任何请求**）；
  旧三分支保留为 `previewRowLegacy`，仅作「后端先、前端后」部署窗口回落；
- 预览按钮显隐仍只读 `can_preview`（`canPreviewRow`）——`none` 行按钮直接消失；
- 整档下载 `onDownloadRow` 未动（仍读 `pdf_version_id`）。

### 测试

- 后端新增 `tests/test_phase192_material_preview_target.py`（11 条，覆盖 §六 1–8 全部场景）；
- 前端 `ArchiveEntryContent.spec.ts` 新增 6 条（§六 前端 1–6 全部场景）。

### 门禁

- ruff（app/scripts/tests）：**0**；
- mypy app：**15 = 基线**（本次新增代码 0 错误；`row_entry_pdf` 取值改为 None 安全写法）；
- pytest 定向：phase192 11 条 + phase78/81/91/100 回归 **121 passed**；
- 全量 pytest 在 **codex 并发改码期间两轮均为 32/39 failed**，失败集两轮互不相同，
  逐条复跑全部通过——失败均为并发编辑导致的源码装配断言瞬时抖动
  （剩余 2 条 `test_phase98 can_add_entry` 属 codex 进行中的 Phase 195 改动，与本期无关）；
- vue-tsc：**0**；eslint：**0 error**（3 warning 在 `ArchiveOverviewTab.vue`，既有基线）；
- vitest 全量：**1418 passed**（含新增 6 条；期间修复 1 条 phase78 头注释锚点断言——
  `previewRow` 注释重写时丢了「Phase 78 §2.2：**真内联预览**」短语，已补回）。

### ⚠️ 环境事故（与本期代码无关，须单独裁决）

实施期间 `sandbox-cli-gc` 进程波及 `D:\work\jaioxuedangan\.git`：
`refs/`、`packed-refs`、pack 数据文件一度全部消失，对象库被清到 10 个；
随后大部分自动回归，但 **Phase 191 之前的历史提交对象已永久丢失**
（`8d3a922` 及更早不可读，`rev-list --count HEAD` 失败）。
现存：最近 5 笔提交（`182e21c` → `647e596`）+ 完整工作区 + HEAD 树完整可读。
处置中（用户答复「codex 在动」，git 由 codex 接管）。

### 部署（§九，未执行）

无迁移；后端先、前端后；无需清缓存、无需改存量数据。

### 终态（2026-10-23 18:00 更新：全量门禁达标，待提交、不部署）

codex 完成其 Phase 195 提交（`d6e6a7d`）后，本轮全量门禁复跑全部达标：

- pytest 全量：**2996 passed / 9 failed / 10 skipped**——9 条全是无 DB 的
  `ConnectionRefusedError`（与 HEAD 基线同批用例），**本期新增 0 失败**；
- vitest 全量：**1418 passed（122 文件）**；vue-tsc **0**；eslint **0 error**（3 既有 warning）；
- ruff **0** / mypy **15 = 基线**（同前）。

**待办（移交 codex 执行，建议提交拆分照 §八）**：

```text
1. fix(archive): separate entry PDF from archive PDF preview target
   —— backend/app/services/archive_entry_service.py
2. fix(ui): route material preview by explicit preview kind
   —— frontend/src/api/archiveEntries.ts + frontend/src/components/ArchiveEntryContent.vue
3. test: guard project material preview isolation
   —— backend/tests/test_phase192_material_preview_target.py
      + frontend/src/components/ArchiveEntryContent.spec.ts
      + docs/phase192-material-preview-target.md
```

⚠️ 提交前注意：`sandbox-cli-gc` 仍活跃，codex 最新提交 `d6e6a7d` 的 tree 对象已被吞
（`git show d6e6a7d` 报 unable to read tree）；提交后请立即 `git fsck --connectivity-only`
核对新提交对象齐全，且 Phase 191 之前的历史断链（`182e21c` 父提交不可读）仍未 graft。

**部署裁决（2026-10-23）：继续不部署**——生产会连带 Phase 188 第 5 批 + 189/190 +
术语统一 + codex 的 193–195，待 git 恢复健康后统一验收再上线。

