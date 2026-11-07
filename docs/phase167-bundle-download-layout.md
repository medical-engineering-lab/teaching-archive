# Phase 167：整档 ZIP 平铺 + manifest v3 + Blob 下载错误解包

> 2026-10-20。一次收掉「下载」这一族的四类问题：整档 ZIP 的目录结构、表格材料取 PDF 的顺序、
> 「只有表格没有附件」的档案整档 404、以及所有 `responseType: 'blob'` 请求只能显示「请求失败」。

## 1. 最终口径

| 场景 | 下载内容 |
|---|---|
| 表格材料 · 行内下载 | 归档版本 PDF；没有存量 PDF 时按该版本内容**即时渲染** |
| 文件材料 · 行内下载 | 原始上传文件，保留原格式 |
| 表格材料 · 预览 | PDF |
| 文件材料 · 预览 | 原件转 PDF 预览，下载仍拿原件 |
| 整档下载 | 当前归档这一轮的**全部材料**：表格给 PDF，文件给原始文件 |
| 整档下载 · 历史版本 | 不包含（以后要「含历史版本」另开） |

## 2. 整档 ZIP 新结构

```text
M-C-..._学院、教研室历届负责人/
├─ manifest.json
├─ 张三_负责人/
│  ├─ 发展史.pdf
│  └─ 项目说明.docx
└─ 1_协作人/
   ├─ 学院、教研室历届负责人.pdf
   └─ 屏幕截图 2026-10-04 222021.png
```

规则：

- **不再有 `{材料id}_{材料名}/` 材料目录**；
- **不再有 `attachments/`**（历史数据里表格材料的附件也平铺成 `{材料名}_附件_{原名}`）；
- 组目录 = `用户名_负责人` / `用户名_协作人`；一份材料 = 组目录下一个文件；
- 表格材料 → PDF；文件材料 → 原始文件；
- 同名冲突 → `_材料{id}` 后缀；
- 档案级文件（项目档案 / 无材料的档）仍在 `档案文件/` 下 —— 本单只取消「材料目录」与
  `attachments/`，没有要求连它一起干掉（去掉会让项目档案整档变空）。

### 2.1 组目录命名

```text
真实姓名 → 用户名 → #用户ID
张三_负责人
李四_协作人
1_协作人
```

同名用户（**按人去重，不按「名字_角色」**）：

```text
张三_负责人
张三_10086_协作人
```

`sanitize_zip_name()` 可能把两个不同名字折叠成同一个目录名，所以另有一个已用目录集合兜底
（撞了补序号）。

### 2.2 文件命名

```text
发展史.pdf                    ← 表格材料：材料标题就是文件名
屏幕截图 2026-10-04 222021.png ← 文件材料：原始文件名
发展史_材料1105.pdf            ← 同名冲突：加 `_材料{id}`
```

## 3. 表格材料怎么取 PDF

**不能**再用 `archive_revision.pdf_version_id` 当唯一判据 —— Phase 154 之后新数据该列恒为 NULL，
所以「只有表格、没有附件」的档案（archive 704 那类）会整档 404。

按以下顺序（`pick_form_revision()` + 服务层）：

1. 取该材料**最新 `submit` revision**（按 `revision_no` 最大）；
2. 该 revision 的 `pdf_version_id` 有值**且**存储对象还在 → 直接用（`source: LEGACY_PDF`）；
3. 否则调 `form_pdf_service.render_revision_pdf(session, principal=..., revision_id=...)`
   按该版本**内容快照**渲染（`source: RENDERED_PDF`）；
4. 没有 `submit` revision → 回退最新 `save` revision，manifest 标 `fallback_save: true`；
5. 完全没有 revision → 记 `missing`（不阻断其它材料）。

archive 704 现场：`revision 1396 = submit v4` → `1_协作人/学院、教研室历届负责人.pdf`，不再 404。

## 4. 文件材料怎么取原件

`archive_form_attachment` 里 `maintenance_item_id = 材料 id` 且 `deleted_at IS NULL` 的行，
直接写入 ZIP（原始文件名 + 扩展名，不转 PDF）；索引 0 用原名，多出来的按
`{材料名}_附件_{原名}` 平铺。

## 5. manifest.json（schema_version 3）

```json
{
  "schema_version": 3,
  "archive_id": 704,
  "archive_no": "M-C-...",
  "archive_name": "学院、教研室历届负责人",
  "archive_type": "MAINTENANCE",
  "status": "archived",
  "generated_at": "2026-10-20T...",
  "groups": [
    {
      "user_id": 1,
      "user_name": "1",
      "role": "COLLABORATOR",
      "folder": "1_协作人",
      "materials": [
        {
          "material_id": 1103,
          "title": "学院、教研室历届负责人",
          "kind": "FORM",
          "revision_id": 1396,
          "revision_no": 4,
          "file": "1_协作人/学院、教研室历届负责人.pdf",
          "source": "RENDERED_PDF"
        },
        {
          "material_id": 1106,
          "title": "屏幕截图 2026-10-04 222021",
          "kind": "FILE",
          "attachment_id": 123,
          "file": "1_协作人/屏幕截图 2026-10-04 222021.png",
          "source": "ORIGINAL_FILE"
        }
      ]
    }
  ],
  "current_archive_file": null,
  "missing": []
}
```

- `kind`：`FORM` / `FILE`；
- `source`：`RENDERED_PDF` / `LEGACY_PDF` / `ORIGINAL_FILE`（回退 save 另加 `fallback_save: true`）；
- `file`：**相对 ZIP 根**的路径（含组目录），与 ZIP 条目逐条一致；
- `missing` 单条形状：`{"material_id", "kind", "reason"}`（附件缺失另带 `attachment_id`）。

**全部缺失**才抛业务错误（`404` + `40400`，`message` 带具体原因）：

```
该档案没有可下载的归档材料：材料 1105 无 submit/save revision，无法渲染 PDF
```

> 为什么用 `40400` 而不是 `41005 FILE_NOT_FOUND`：前端 `messageForCode()` 对 41005 有固定
> 文案「文件不存在或已被清理」，会把上面这句详细原因覆盖掉；这里的语义也不是「文件被清理」。

## 6. 前端：所有 Blob 下载错误解包

新增 `frontend/src/api/blobError.ts`（`rethrowBlobError()`，从 `archiveEntries.ts` 的本地副本
提取成共用实现）。五个入口统一 `silent: true` + 解包：

| 函数 | 端点 |
|---|---|
| `downloadArchiveBundle` | `GET /archives/{id}/bundle-download` |
| `downloadMaterialFile` | `GET /archive-entries/{id}/material-file` |
| `downloadArchiveVersion` | `GET /archive-versions/{id}/download` |
| `downloadFormPdfRendered` | `GET /archive-forms/instances/{id}/pdf/download` |
| `fetchRevisionPdfBlob` | `GET /archive-forms/revisions/{id}/pdf/render` |
| `fetchFormPdfBlob`（同族，一并收） | `GET /archive-forms/instances/{id}/pdf/render` |

效果：页面 catch 到的 `err.message` 是**后端原文**（经同一个 `messageForCode` 换中文），

```text
该档案没有可下载的归档材料：材料 1105 无非空版本
```

而不是：

```text
请求失败
```

`silent: true` 之后拦截器不再弹全局 toast，所以由**调用方**负责上屏：页面各自
`notifyError(err.message)`；预览弹窗的「下载」按钮走 `usePdfPreview.runDownload()`，
本单在里面补了 `catch → notifyError(err.message, { force: true })`（否则下载失败会一声不响）。

## 7. 测试

后端 `backend/tests/test_phase167_archive_bundle_layout.py`（17 例）：

- 只有表格、无存量 PDF → 用 revision 1396 现渲染（不再 404）；
- 只有文件 → 原始文件名 / 原格式，不渲染；
- 表格 + 文件混合；负责人第一组、协作人其后；
- 材料标题就是文件名；同名 → `_材料{id}`；同名第三次 → 再补序号；
- 无 `submit` → 回退 `save`，manifest `fallback_save: true`；
- 存量 PDF 优先（不打渲染）；
- 单条无 revision / 附件对象丢失 / 渲染抛错 → 只进 `missing`，其它照常；
- 全部缺失 → 明确业务错误（含「材料 1105」）；
- manifest 的 `file` 与 ZIP 条目逐条一致；
- 新数据不出现 `1103_材料名/`、不出现 `attachments/`。

既有 `test_phase100_member_scope_and_bundle.py::test_build_archive_bundle_zip_structure`
按新结构改向（不是删）：组目录 `王老师_负责人`、附件平铺 `材料A_附件_附件一.pdf`、
`source: LEGACY_PDF`。

前端 `frontend/src/phase167BlobDownloadErrors.spec.ts`（14 例）：五个入口的后端原文、
非 JSON 错误体原样抛、成功路径的文件名 / blob 不变、预览弹窗下载失败上屏、
「解包只实现一次」的源码守卫。

## 8. 不要做

- 不恢复 `attachments/` 目录；
- 不用当前表单内容冒充归档内容（渲染只读 `archive_revision.content_json`）；
- 不只认 `pdf_version_id`；
- 不默认打包历史版本；
- 不因为单条材料缺失就让整档 404；
- 不改档案状态 / 审核 / 权限逻辑；
- 不在 Blob 请求上继续只显示「请求失败」。

## 9. 验收

1. archive 704 整档下载成功；
2. ZIP 内只有：

   ```text
   manifest.json
   1_协作人/学院、教研室历届负责人.pdf
   ```

3. 不再出现材料目录与 `attachments/`；
4. 整档失败时页面显示后端原文（不是「请求失败」）。
