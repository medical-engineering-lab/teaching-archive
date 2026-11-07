# Phase 199：整档下载目录结构与重复文件整改

> 状态：方案，待实施。
> 面向对象：WorkBuddy。
> 本轮只修整档 ZIP 的目录语义和重复打包；不改档案内容、不改材料数据、不改下载权限。

## 一、问题现象

用户下载整档 ZIP 后，在：

```text
档案编号_档案名称/档案文件/
```

目录下只看到 **1 个 PDF**：

```text
2025-2026_全学年_81_发表科技论文、译文_王海峰.pdf
```

用户合理理解为“档案文件”应包含整个档案的档案文件，但实际只有一个。

## 二、代码事实

`preview_service.build_archive_bundle_zip()` 当前先逐材料打包，再追加：

```text
archive.current_version_id
→ archive_version
→ version.file_id
→ 1 个物理文件
→ 档案文件/{original_name}
```

因此 `档案文件/` 这个目录天然最多只有一个文件。

它不会遍历：

- 档案下的全部材料；
- 当前版本关联的全部文件；
- 其它历史版本。

## 三、生产数据证据

档案：

```text
id = 285
archive_no = P-C-JX-R-JX-RJ-S8-202500-T-1002
current_version_id = 18
```

当前版本：

```text
archive_version.id = 18
file_name = 2025-2026_全学年_81_发表科技论文、译文_王海峰.pdf
source_ref = {
  "form_pdf_id": 18,
  "form_instance_id": 415
}
```

材料 432：

```text
maintenance_item.id = 432
title = 发表科技论文、译文
user_id = 王海峰
form_instance_id = 415
status = archived
```

结论：

- `档案文件/` 里的这个 PDF **不是整档汇总 PDF**；
- 它是王海峰材料对应的单个表单 PDF；
- 同一份内容已经会在材料目录下生成；
- 当前打包结构实际产生了重复文件和错误目录名称。

## 四、当前 ZIP 结构的问题

当前结构近似：

```text
root/
├── manifest.json
├── 王海峰_协作人/
│   └── 发表科技论文、译文.pdf
├── 刘芳_协作人/
│   └── 材料375.pdf
├── 周海燕_协作人/
│   └── 材料376.pdf
└── 档案文件/
    └── 发表科技论文、译文_王海峰.pdf
```

问题：

1. `档案文件/` 名不副实；
2. 王海峰材料被重复打包；
3. 用户无法判断人员目录与 `档案文件/` 的区别；
4. 如果未来出现真正的整档汇总件，也会和材料副本混在同一目录语义里；
5. manifest 没有明确标记文件 scope。

## 五、整改目标

1. 每个有效材料在 ZIP 中只出现一次；
2. `档案文件/` 目录彻底下线；
3. 所有材料统一放入 `材料/` 根目录下的人员分组；
4. 只有**真正的整档汇总件**才放入 `整档归档件/`；
5. 如果当前版本只是某个材料 PDF，不得重复放入 `整档归档件/`；
6. 没有材料且存在档案主文件时，仍保证 ZIP 非空；
7. manifest 明确记录每个文件的 scope 与来源；
8. 不改变下载 API URL、权限和数据范围。

## 六、目标 ZIP 结构

```text
{archive_no}_{archive_name}/
├── manifest.json
├── 材料/
│   ├── 王海峰_协作人/
│   │   └── 发表科技论文、译文.pdf
│   ├── 刘芳_协作人/
│   │   └── 材料375.pdf
│   └── 周海燕_协作人/
│       └── 材料376.pdf
└── 整档归档件/                    ← 可选
    └── {archive_no}_{archive_name}_整档归档.pdf
```

### 档案 285 的目标结果

```text
P-C-JX-R-JX-RJ-S8-202500-T-1002_2025-2026学年软件工程科技成果论文培育/
├── manifest.json
├── 材料/
│   ├── 王海峰_协作人/
│   │   └── 发表科技论文、译文.pdf
│   ├── 刘芳_协作人/
│   │   └── 材料375.pdf
│   └── 周海燕_协作人/
│       └── 材料376.pdf
└── （没有 整档归档件/）
```

因为档案 285 的 `current_version` 已证明是材料 432 的 PDF，不是整档汇总件。

## 七、文件分类规则

### 7.1 材料文件

以下文件归入 `材料/`：

- 表格材料的最新可用 revision 渲染 PDF；
- 文件材料的有效原件；
- 表格材料历史挂接的有效附件；
- 其它明确归属于 `maintenance_item` 的文件。

每种材料只输出一次。

### 7.2 整档归档件

只有满足以下任一条件，才允许进入 `整档归档件/`：

1. `archive_version.source_ref.scope == "archive"`；
2. `source_ref` 没有 `form_instance_id`，且无法匹配任何材料；
3. 明确标记为整档汇总 PDF 的新版本。

如果 `source_ref.form_instance_id` 能匹配当前材料的 `form_instance_id`，则它是材料 PDF：

- 只在 `材料/` 输出；
- 不进入 `整档归档件/`；
- manifest 可标记：

```json
{
  "current_version_duplicate_of_material": 432,
  "current_version_omitted": true
}
```

### 7.3 历史 source_ref 兼容

当前库里的 `archive_version.source_ref` 常见形态：

```json
{"form_pdf_id": 18, "form_instance_id": 415}
```

没有 `scope` 字段。

兼容判定：

1. `form_instance_id` 匹配某个有效材料的 `form_instance_id` → `material_file`，去重；
2. `form_instance_id` 匹配某个已取消/删除材料 → `historical_material_file`，默认不重复打包，写入 manifest；
3. 无 `form_instance_id` → `legacy_archive_file`，可作为档案级文件；
4. `scope=archive` → `archive_summary`，可放入 `整档归档件/`。

## 八、后端实现方案

修改文件：

```text
backend/app/services/preview_service.py
```

### 8.1 材料打包主体

- 保留现有逐材料选择 revision / 附件 / 渲染 PDF 的逻辑；
- 人员分类目录改到根下 `材料/`；
- `entries` 的 arcname 统一从：

```text
{root}/{person_folder}/{file}
```

改为：

```text
{root}/材料/{person_folder}/{file}
```

### 8.2 当前版本去重

在追加 `archive.current_version_id` 之前：

1. 查询当前 `archive_version`；
2. 读取 `source_ref`；
3. 若 `form_instance_id` 命中本次 live materials：
   - 不追加；
   - manifest 记 `current_version_omitted`；
   - 记 `duplicate_material_id`；
4. 若 `scope == "archive"` 或无材料映射：
   - 追加到 `整档归档件/`；
5. 不生成任何 `档案文件/` 路径。

### 8.3 无材料档案的兜底

若：
- 没有任何有效材料；
- 但存在当前档案版本文件；

则允许将其作为唯一的档案主文件放入：

```text
整档归档件/
```

manifest 标记：

```json
{"role": "archive_fallback", "scope": "archive"}
```

这样既保证 ZIP 非空，也不会恢复误导性的 `档案文件/` 名称。

### 8.4 manifest v4

升级：

```text
BUNDLE_SCHEMA_VERSION = 4
```

建议结构：

```json
{
  "schema_version": 4,
  "groups": [
    {
      "folder": "王海峰_协作人",
      "role": "COLLABORATOR",
      "files": [
        {
          "material_id": 432,
          "file": "材料/王海峰_协作人/发表科技论文、译文.pdf",
          "scope": "material",
          "source": "rendered"
        }
      ]
    }
  ],
  "archive_files": [],
  "current_version_omitted": {
    "version_id": 18,
    "reason": "duplicate_material_file",
    "material_id": 432
  },
  "missing": []
}
```

要求：

- 每个 `file` 都带 `scope`：`material` / `archive`；
- 每个去重动作都可追溯；
- 不再出现路径 `档案文件/`。

## 九、前端

本轮不需要 UI 改版。

保持不变：

- 档案中心 / 教师端“下载”按钮；
- `GET /archives/{id}/bundle-download` 路径；
- ZIP 文件下载名称；
- 错误提示。

只更新前端 API 注释与使用说明：

- 整档 ZIP = 材料目录 + 可选整档归档件；
- 不再描述 `档案文件/`。

## 十、测试矩阵

### 后端

1. 档案 285 结构测试：
   - 存在 3 个有效材料；
   - 每份材料只有一个文件；
   - 没有 `档案文件/`；
   - 没有 `整档归档件/` 重复件；
2. `source_ref.form_instance_id` 命中有效材料 → current version 被去重；
3. `source_ref` 无实例且无材料 → 进入 `整档归档件/`；
4. 无材料档案 → current version 作为 fallback 进入 `整档归档件/`；
5. 文件材料原件仍保留原名与原格式；
6. 表格材料仍优先使用存量 PDF，否则实渲染；
7. 同名文件仍按材料 ID 去重；
8. manifest v4 字段完整；
9. ZIP 根目录只允许：
   - `manifest.json`
   - `材料/`
   - `整档归档件/`（可选）
10. 历史 `cancelled` 材料不进入 `材料/`。

### 回归测试

需要更新：

- `backend/tests/test_phase100_member_scope_and_bundle.py`
- `backend/tests/test_phase167_archive_bundle_layout.py`

重点检查旧断言中是否还要求：

```text
档案文件/
```

或把 current version 固定写进根目录。

### 前端

- 保持 `downloadArchiveBundle()` contract 不变；
- 更新 API 注释；
- 如有 zip 结构说明测试，同步为 `材料/` + `整档归档件/`。

## 十一、验收标准

使用档案 285 实际下载并解压：

```text
P-C-JX-R-JX-RJ-S8-202500-T-1002_2025-2026学年软件工程科技成果论文培育/
├── manifest.json
└── 材料/
    ├── 王海峰_协作人/
    │   └── 发表科技论文、译文.pdf
    ├── 刘芳_协作人/
    │   └── 材料375.pdf
    └── 周海燕_协作人/
        └── 材料376.pdf
```

必须满足：

1. 没有 `档案文件/`；
2. 没有 `整档归档件/` 重复件；
3. 王海峰材料只出现一次；
4. manifest 的 `current_version_omitted` 指向 version 18 / material 432；
5. 全档材料数量与页面有效材料数量一致；
6. 详情页面已有的下载 / 权限 / 错误提示不回归。

## 十二、实施顺序（WorkBuddy）

1. 先补 bundle 结构测试，固定档案 285 场景；
2. 调整材料目录到 `材料/{person}/`；
3. 增加 current version 与材料实例匹配/去重；
4. 新增 `整档归档件/` 的真实汇总判定；
5. 升级 manifest v4；
6. 更新 phase100 / phase167 断言；
7. 跑 backend ruff / 定向 pytest / 全量 pytest；
8. 只部署后端；无数据库迁移；
9. 生产下载档案 285 实际解压验收。

## 十三、明确禁止

1. 不允许继续把材料 PDF 复制到 `档案文件/`；
2. 不允许只改目录名、不解决重复；
3. 不允许把 `current_version_id` 一律当整档汇总件；
4. 不允许为了去重而漏掉任何有效材料；
5. 不允许删除文件材料原件或改变其格式；
6. 不允许改动下载权限和数据范围；
7. 不允许在没有 manifest 证据的情况下静默丢文件。

## 十四、一句话交付标准

**整档 ZIP 中每份材料只出现一次；`档案文件/` 彻底下线；只有真正的全档汇总 PDF 才能进入 `整档归档件/`，并在 manifest 中可追溯。**
