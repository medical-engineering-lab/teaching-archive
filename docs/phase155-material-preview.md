# Phase 155 · 文件材料在线预览（Office → PDF）

> 状态：**已实施**（2026-10-18）
> 基线：`main`（Phase 154 已落地）
> 现行口径：[`当前口径.md`](当前口径.md) §7「材料模型：两类材料」
> 前置：Phase 154（`docs/phase154-material-model-convergence.md`）、DR-008（渲染 key 不变式）

---

## 0. 一句话

文件材料（Word / Excel / PPT / 图片 / 文本 / PDF）在**材料清单**与**审核弹窗**里点「预览」，
后端把原件转成 PDF 返回，前端统一用 `PdfViewer` 在弹窗里看；**下载**仍下载**原始文件**，
**不产生任何持久化 PDF**。

---

## 1. 为什么不做「浏览器内转换」

| 方案 | 问题 |
|---|---|
| 前端 `docx-preview` / `SheetJS` 渲染 | 只覆盖部分格式、版式失真、每个格式一套解析器；PPT 基本无解 |
| `window.open(blob)` 交给浏览器 | Word / Excel 浏览器**不能**内联渲染 → 直接下载；文件名还是 UUID |
| **后端 LibreOffice → PDF**（本方案） | 一套管线覆盖 Office / 图片 / 文本；PDF 统一交给已有的 `PdfViewer` |

生产 backend 镜像本就是 `target: worker`（含 LibreOffice 25.2.3.2），
渲染能力与归档件渲染（DR-008）**同一条 `conversion_engine` + `pdf_render_cache`**，不新造轮子。

---

## 2. 端点契约

`GET /archive-entries/{entry_id}/material-preview`

| 项 | 值 |
|---|---|
| 权限 | `can_read_entry`（与 `get_material_file` **完全同源**，只读不判写） |
| 服务对象 | 只服务**文件材料**（`form_id IS NULL`）；在线表格材料 → 400 |
| 成功响应 | `application/pdf`，`Content-Disposition: inline; filename*=UTF-8''<材料名>.pdf` |
| 原始 PDF | `validate_pdf` 后**直接返回**，不做二次转换 |
| Office | `conversion_engine.convert_office` |
| 图片 | `conversion_engine.convert_image`（`CONVERSION_MAX_PIXELS` / `CONVERSION_IMAGE_MAX_EDGE`） |
| 文本 | `conversion_engine.convert_text` |
| 其它类型 | **415** `FILE_TYPE_NOT_ALLOWED`「该文件类型不支持在线预览，请下载原件」 |
| 页数超限 | **422** `PREVIEW_TOO_MANY_PAGES`「文件页数过多，请下载原件」（`MATERIAL_PREVIEW_MAX_PAGES`，默认 200） |

### 2.1 与下载端点的分工

`GET /archive-entries/{id}/material-file` **保持原样**：`application/octet-stream` +
`attachment` + 原文件名。**不要把下载端点改成预览端点** —— 下载链路一旦回归，
用户拿到的就不是原件了。

---

## 3. 缓存（必须）

走 `pdf_render_cache.get_or_render`，**不在闸外直接调 `convert_office`**：

```python
key = pdf_render_cache.build_render_key(
    kind="material-preview",
    scope_id=attachment.id,
    version_id=None,
    content={
        "storage_path": attachment.storage_path,
        "file_size": attachment.file_size,
        "uploaded_at": str(attachment.uploaded_at),
        "ext": Path(attachment.file_name).suffix.lower(),
    },
    meta={"converter": "libreoffice", "version": PREVIEW_CONVERTER_VERSION},
)
data, hit = await pdf_render_cache.get_or_render(key=key, render=..., log_extra={...})
```

- **替换文件 → 新 `attachment.id` → 新 key**，旧缓存 24h 后自然过期（验收第 9 条）；
- `meta.version` 留给「转换口径变化」时整体失效；
- Redis 不可用 → `get_or_render` 内部已降级为每次现算，**预览不阻断**；
- 失败**不写缓存**（`get_or_render` 只在 `render()` 正常返回后才 `cache_set`）。

`kind` 与 `form-instance` / `entry-attachment` 区分开，防止不同渲染串味。

---

## 4. 临时文件与不变式

- 全部落在 `tempfile.TemporaryDirectory`（`prefix="tams-preview-"`），**请求结束即删**；
- **不写** `archive_file` / `archive_version` / `archive_form_pdf`，不写存储对象；
- **不改**原件、附件行、历史 `attachment_manifest_json`；
- 不接收 `.docm / .xlsm / .pptm` 等宏格式（`conversion_engine` 的扩展名集合本就不含它们，
  于是自然落到 415）。

---

## 5. 日志与错误映射

| 场景 | 事件 | 字段 |
|---|---|---|
| 成功 | `material_preview_rendered` | `entry_id / attachment_id / ext / bytes / pages / cache_hit / duration_ms` |
| 失败 | `material_preview_failed` | **只记错误类型**，不记文件内容 / 存储路径 |

错误映射：

| 情况 | HTTP | 错误码 |
|---|---|---|
| 材料没有文件 / 文件不存在 | 404 | `FILE_NOT_FOUND` |
| 在线表格材料 | 400 | `INVALID_PARAMETER` |
| 无数据范围 | 403 | `DATA_SCOPE_DENIED` |
| 不支持的类型 | 415 | `FILE_TYPE_NOT_ALLOWED` |
| 转换失败 / 超时 | 422 | `FILE_CONVERSION_FAILED` |
| 输出过大 | 413 | `FILE_TOO_LARGE` |
| 页数过多 | 422 | `PREVIEW_TOO_MANY_PAGES` |

> `FILE_NOT_FOUND`（404）有**两种来源**：材料行没有附件行；**或者**有附件行但存储对象已丢失。
> 后者在 `_render()` 里先 `driver.exists(row.storage_path)` 判一次再抛 —— 不判会掉进通用
> `except` 变成含糊的 422「预览生成失败」，用户会以为是转换坏了而反复重试。

---

## 6. 前端

### 6.1 一处实现，两处接入

`MaterialPreviewDialog.vue`（唯一预览弹窗）：

- 标题 = 材料名；内容 = `PdfViewer`（blob URL，70vh）；
- loading「正在生成预览…（首次约 5 秒）」；
- footer「下载原件」「关闭」；错误时显示后端稳定文案 + 「下载原件」；
- `@closed` 里 `URL.revokeObjectURL`；**同一时间只允许一个预览弹窗**；
- 由宿主组件持有实例并传进入口，**不要在对话框内部再发请求**（便于两处复用同一份 loading 状态）。

### 6.1.1 错误路径：blob 请求失败必须自己解包（§1 P1 修复）

`responseType: 'blob'` 有个坑：**失败响应也会被包成 Blob**，于是 `http.ts` 的拦截器读到
`error.response.data` 是 `Blob` 而不是对象信封，`envelope?.code` 恒为 `undefined`，
最终 `messageForCode(0, undefined)` 落成一句「请求失败」—— 后端写的
「该文件类型不支持在线预览，请下载原件」被吞掉，用户看不出是「类型不支持」还是「文件没了」。

所以 `previewMaterialPdf` 自己收拾残局：

1. 请求带 `silent: true` —— 错误由弹窗内的 `el-result` 呈现，不再让拦截器弹一次转瞬即逝的全局 toast；
2. `catch` 里若 `err.response.data instanceof Blob`，读出文本（`blob.text()`，老环境/测试环境退回
   `FileReader`）、`JSON.parse` 出信封，用同一个 `messageForCode(code, message)` 换文案；
3. 把结果写回**原错误对象的 `message`** 再 `throw`（保留 stack / config / response，调用方照常
   `catch (err) { err.message }`）；
4. 解析不出来（502 HTML 错误页 / 空 blob）→ 原样抛出，不制造二次异常。

`FILE_MESSAGES` 顺带补 `41010: '文件页数过多，请下载原件'`（`PREVIEW_TOO_MANY_PAGES`）。

> **不要**为了错误提示把 `responseType` 改成 `'json'` —— 那会让成功时的 PDF 变成 JSON 解析失败。
> 也**不要**改回 `window.open(blob)`。

### 6.1.2 竞态：只认最后一次请求（§3 P3 修复）

`GET /material-preview` 很贵（首次约 5 秒），用户完全可能在转圈时关掉弹窗，或快速切到另一份材料。
组件里用 `requestSeq` 计数器挡住两种迟到响应：

- 每次 `load()` 开头 `const seq = ++requestSeq`；`await` 回来先判 `seq !== requestSeq || !props.visible`
  → 直接丢弃（不 `createObjectURL`、不改 UI）；
- `finally` 里只有 `seq === requestSeq` 才 `loading.value = false`（否则旧请求结束会把新请求的转圈关掉）；
- `onClosed()` 与 watch 的「关闭 / 切空」分支都 `requestSeq += 1`（`@closed` 比 `visible=false` 更晚，
  两道都要有）；`onBeforeUnmount` 也作废一次。

接入点：

1. `views/TaskCenterView.vue` → 审核弹窗文件材料行的「预览」；
2. `components/ArchiveEntryContent.vue` → 材料清单文件材料行的「预览」。

两处**同一套实现**，不复制第二份。

### 6.2 `preview_available`

`list_review_materials` 的 `preview_available` 由后端按扩展名给：

```python
ext = Path(attachment.file_name).suffix.lower()
preview_available = ext == ".pdf" or conversion_engine.supports_conversion(ext)
```

不支持的类型前端「预览」置灰，tooltip「该类型不支持在线预览，请下载」。

### 6.3 审核弹窗顺带修空白

- 「查看本次提交的材料」只在**有 FORM 材料**时出现（`hasFormMaterial`），
  文案改为「查看表格材料」；
- 对比弹窗标题按 `review_kind` 动态：「本次提交的表格材料」/「原件与本次修改」/「档案材料」；
- 文件-only 提交不再弹「没有可展示的表格内容」。

---

## 7. 测试

后端 `backend/tests/test_phase155_material_preview.py`（16 条）：
PDF 直传不转 / DOCX 转换 / 缓存命中 / XLSX·PPTX / PNG / TXT / ZIP→415 / 在线表格→400 /
无权限→403 / 转换失败→422 且不写缓存 / 页数超限→422 / 并发只跑一次 /
key 覆盖全部输入 / 替换后 key 变化 / 下载端点未被改动 / 宏格式被拒。

前端：`TaskCenterView.spec.ts`（文件-only 无按钮 / 有 FORM 时按钮文案 / 预览进弹窗 /
失败不 `window.open`）、`ArchiveEntryContent.spec.ts`（预览走同一弹窗、下载仍走
`downloadMaterialFile`）。

反向守卫：`not.toContain('window.open')`（预览路径）、`previewMaterialFile` 已删除。

---

## 8. 部署 / 运维

- **生产无需改镜像**（backend 已是 worker target + LibreOffice 25.2.3.2）；
- **开发环境**：`docker-compose.yml` 的 backend 默认 `api` target，**没有 LibreOffice** →
  本地点 Office 预览会报「转换服务不可用（未安装 LibreOffice）」。要把 dev backend 改为
  `target: worker`，或接受「非 Office 类型可预览」的开发体验；
- **无数据库迁移**；
- Redis 必须可用（缓存）；不可用时降级为每次现算，功能不阻断；
- 资源：单次 soffice 峰值约 221MB，`MAX_CONCURRENT_SOFFICE=1`，`CONVERSION_TIMEOUT=180`；
- 监控：`material_preview_rendered` 的 `duration_ms` / `cache_hit`，失败率与超时数。

---

## 9. 验收对照

| # | 验收项 | 落点 |
|---|---|---|
| 1 | 不再出现 UUID 下载 | `archiveEntries.ts::previewMaterialPdf`（不再 `window.open(blob)`）；`phase155MaterialPreview.spec.ts` 反向守卫 |
| 2 | 首次约 5 秒 / 二次 < 1 秒 | `pdf_render_cache.get_or_render`；`test_docx_converts_once_then_hits_cache` |
| 3 | Excel / PPT 可看 | `_convert_to_pdf` 的 `OFFICE_EXTENSIONS` 分支；参数化用例覆盖 `.xlsx/.pptx/.doc/.xls/.ppt` |
| 4 | PDF / 图片直读 | `.pdf` 走 `validate_pdf` 原样返回；图片走 `convert_image` |
| 5 | ZIP 明确提示 | 415 +「该文件类型不支持在线预览，请下载原件」；`test_unsupported_type_returns_415` |
| 6 | 下载仍下原件且文件名正确 | `get_material_file` 未改动；`test_download_endpoint_is_unchanged` |
| 7 | 文件-only 审核不再弹空 | `hasFormMaterial` 控制「查看表格材料」；`phase155MaterialPreview.spec.ts` §4 |
| 8 | 混合材料审核只展示表格对比 | `listArchiveReviewFormInstances(onlyChanged)` 只返回 FORM 块（未改） |
| 9 | 替换文件后预览显示新文件 | key 含 `attachment.id` + 内容快照；`test_replacing_file_changes_key_and_rerenders` |
| 10 | 不产生任何新持久化 PDF | 只走 `pdf_render_cache`；`test_preview_writes_nothing_persistent` + 源码级守卫 |

---

## 10. 实施记录（2026-10-18）

### 10.1 改动清单

**后端**

| 文件 | 改动 |
|---|---|
| `app/services/material_preview_service.py` | **新增**：`render_material_preview_pdf` / `build_preview_key` / `preview_available_for`；**§10.5**：`_render()` 先判 `driver.exists()` → 404 |
| `app/api/v1/endpoints/archive_entries.py` | 新增 `GET /archive-entries/{entry_id}/material-preview`（原 `material-file` 未动） |
| `app/core/errors.py` | 新增 `FILE_CONVERSION_FAILED=41008` / `PREVIEW_TICKET_INVALID_OR_EXPIRED=41009` / `PREVIEW_TOO_MANY_PAGES=41010` |
| `app/core/config.py` | 新增 `MATERIAL_PREVIEW_MAX_PAGES`（默认 200，1–5000） |
| `app/services/archive_entry_service.py` | `list_review_materials` 的 `preview_available` 改按扩展名判（`preview_available_for`） |
| `tests/test_phase155_material_preview.py` | **新增** 50 个用例（§10.5 后 52：补「存储对象丢失」两条） |

**前端**

| 文件 | 改动 |
|---|---|
| `api/archiveEntries.ts` | 新增 `previewMaterialPdf`；**删除** `previewMaterialFile`（含 `window.open`）；**§10.5**：加 `silent: true` + `rethrowBlobError` / `readBlobText` 解包 blob 错误信封 |
| `components/MaterialPreviewDialog.vue` | **新增**：唯一预览实现（`PdfViewer` 70vh / loading / [下载原件][关闭] / 错误文案 / blob 回收）；**§10.5**：加 `requestSeq` 竞态守卫 |
| `views/TaskCenterView.vue` | `onPreviewReviewFile` 改开弹窗；`hasFormMaterial` + 「查看表格材料」；`compareDialogTitle` 按 `review_kind`；预览置灰 + tooltip |
| `components/ArchiveEntryContent.vue` | 文件材料行「预览」改开同一弹窗 |
| `phase155MaterialPreview.spec.ts` | **新增** 20 个用例（§10.5 后扩到 38） |

### 10.2 实施中发现并修掉的两处坑

1. **`pages` 不能用模块级变量**：初版用模块级 `_last_pages` 在闭包里写、闭包外读，
   并发请求会互相看见对方的页数。已改为**闭包内 `pages_holder`**。
2. **`v-model:visible` 的 `watch` 必须 `immediate: true`**：`MaterialPreviewDialog`
   在弹窗打开前就已挂载（`el-dialog` 只切显隐，组件实例不重建），默认 watch 首帧不触发
   → 弹窗空白、不发请求。测试 `打开即请求预览 PDF` 逮到的正是这个。

### 10.3 门禁实值（本地，实施完成时）

```text
ruff         exit=0   All checks passed!
mypy         exit=1   Found 15 errors in 6 files (checked 135 source files)  ← 基线不变，零新增
pytest(155)  exit=0   50 passed
vue-tsc      exit=0
eslint       exit=0   0 errors, 3 warnings（均为 ArchiveOverviewTab.vue 存量）
vitest       exit=0   93 files / 907 passed
```

### 10.4 已知限制

- **跨 worker 的并发闸**：`MAX_CONCURRENT_SOFFICE` 是**进程内**信号量（DR-008 既有口径）。
  多副本部署时实际并发 = 副本数；届时需换 Redis 信号量。
- **页数上限依赖 PyMuPDF**：`fitz` 缺失时 `count_pages` 降级为「数 `/Type /Page`」，
  再失败则返回 `None` → **不拦**（交给 `CONVERSION_PDF_MAX_SIZE` 兜底）。
  生产镜像已装 PyMuPDF，属开发环境降级路径。

### 10.5 修复记录（2026-10-18 晚，错误路径 + 本地环境）

主链路交付后，真实点击验收暴露了三个**只在失败路径 / 并发路径上**的缺陷，以及一个本地环境缺口：

| # | 级别 | 现象 | 根因 | 修法 |
|---|---|---|---|---|
| 1 | P1 | 预览失败只看到「请求失败」 | `responseType: 'blob'` 把错误信封也包成 Blob，拦截器读不到 `code` | `previewMaterialPdf` 加 `silent: true` + 手工解包 Blob（见 §6.1.1） |
| 2 | P2 | 存储对象丢失显示 422「预览生成失败」 | `_render()` 直接 `open_stream`，异常掉进通用 catch | 先 `driver.exists()` → `404 FILE_NOT_FOUND` |
| 3 | P3 | 加载中关闭后 blob 泄漏 / 旧响应覆盖新响应 | `await` 后没有校验「还是不是当前这次请求」 | `requestSeq` 计数器（见 §6.1.2） |
| 4 | env | 本地点 Office 文件报「未安装 LibreOffice」 | `docker-compose.yml` 的 backend 用了 `api` stage | **只把本机 compose 改 `target: worker`**（生产镜像不动） |

测试补强：后端 `test_storage_object_lost_is_404_not_422` / `test_storage_object_lost_does_not_run_soffice`；
前端 `phase155MaterialPreview.spec.ts` 从 20 条扩到 38 条（错误路径 11 条 + 竞态 5 条 + 反向守卫）。

> **`test_missing_file_is_404` 不算覆盖**：它测的是 service 层 `get_material_file` 抛 404，
> 走的是「没有附件行」这条路；「有行、对象丢了」是另一条路，必须单独测。

### 10.6 实施过程踩的坑（前端测试）

- **jsdom 的 `Blob` 没有 `text()` 方法**（`typeof blob.text === 'undefined'`）。实现里只写
  `await data.text()` 会在测试环境抛 TypeError，被 `catch` 吞掉 → 又变回「请求失败」，
  而这恰恰是**错误路径的静默失败**。已改为 `readBlobText()`：优先 `text()`，否则退回 `FileReader`。
- 因此 `FileReader` 的 `onload` 是**宏任务**，`flushPromises()` 等不到 —— 测试里要用轮询
  （`waitForText`），别写成「跑得快才过」的脆弱用例。
- 想验证「拦截器的真实行为」时，不要 mock `@/api/http`（mock 掉的是不含拦截器的空壳，
  `use()` 里的回调永远不执行）；正确做法是 **mock `axios`**，让真 `http.ts` 装到桩实例上。

