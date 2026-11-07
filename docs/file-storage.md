# TAMS 文件存储与上传设计

> 文档状态：Phase 0 评审基线  
> 默认后端：本地受控卷；生产推荐：MinIO/S3 兼容存储  
> 约束：数据库不保存大文件二进制，用户不能提供服务器路径

## 1. 存储抽象

File Service 通过统一接口读写文件，业务层不感知本地盘或对象存储：

- `put_stream(temp_path, object_key, metadata)`：流式写入。
- `open_stream(object_key, offset, length)`：支持 Range 的流式读取。
- `move(temp_key, final_key)`：同后端原子移动；跨后端时使用复制后删除。
- `exists(object_key)`：对象存在性校验。
- `delete(object_key)`：幂等删除。
- `generate_download_url(object_key, expires_in)`：仅 MinIO/S3 使用。
- `stat_size(object_key)`：校验大小。

本地驱动和 MinIO 驱动必须通过同一套集成测试。

## 2. 目录结构

```text
storage/
├── original/
│   └── 2026/
│       └── 07/
│           └── a3c9c0e5-xxxx-xxxx-xxxx.docx
├── pdf/
│   └── 2026/
│       └── 07/
│           └── 8f2d1a6c-xxxx-xxxx-xxxx.pdf
├── temp/
│   └── upload-<request_id>.part
├── quarantine/
│   └── <scan-id>/
└── trash/
    └── <retention-date>/
```

对象键只允许服务端生成，格式为：

`{kind}/{year}/{month}/{uuid}.{normalized_extension}`

数据库保存相对对象键，不保存绝对服务器路径。日期目录只用于分散对象数量，不用于权限判断。

## 3. 文件元数据

`archive_file` 保存：

- 原始文件名 `original_name`。
- 存储名 `storage_name`。
- 相对对象键 `storage_path`。
- 存储后端 `storage_backend`。
- 文件类型、MIME、大小。
- MD5、SHA-256。
- 原文件/PDF/图片转换类型。
- 转换状态和错误摘要。
- 上传人、创建时间、软删除时间。

禁止保存：可执行脚本、绝对盘符、用户可操控的目录片段、未经校验的 MIME。

## 4. 允许的文件类型

首版至少支持：

| 规范扩展名 | 场景 | 预览策略 |
|---|---|---|
| `.doc` | Word | LibreOffice -> PDF |
| `.docx` | Word | LibreOffice -> PDF |
| `.xls` | Excel | LibreOffice -> PDF |
| `.xlsx` | Excel | LibreOffice -> PDF |
| `.ppt` | PowerPoint | LibreOffice -> PDF |
| `.pptx` | PowerPoint | LibreOffice -> PDF |
| `.pdf` | PDF | 原生流式预览 |
| `.jpg` / `.jpeg` | 图片 | 原生预览，可生成 PDF |
| `.png` | 图片 | 原生预览，可生成 PDF |
| `.gif` | 图片 | 原生预览，可生成 PDF |
| `.txt` | 文本 | PDF 或受控文本预览 |
| `.zip` | 压缩包 | 下载，不解压；可生成清单或转换任务 |

全局扩展名来自系统配置；栏目 `allowed_extensions` 可进一步收窄，不允许扩大到全局白名单之外。扩展名统一转小写、去除空格和尾部点。

## 5. 上传校验流程

```text
客户端预检查
  -> 后端请求大小限制
  -> 流式写临时文件
  -> 规范化扩展名
  -> 全局/栏目白名单
  -> MIME 校验
  -> 文件头魔数校验
  -> 文件大小与末尾内容检查
  -> MD5/SHA-256
  -> 可选 ClamAV 扫描
  -> 写入最终对象
  -> 数据库事务提交
  -> 投递转换任务
```

### 5.1 大小校验

- Nginx `client_max_body_size`、FastAPI body limit 和 Service 层均校验。
- `MAX_FILE_SIZE` 为字节值，默认建议 100 MiB，管理员可在安全上限内调整。
- 流式读取时累计字节数，超过限制立即停止并删除临时文件。
- 不使用 `await file.read()` 一次性读取完整文件。

### 5.2 扩展名和 MIME

- 只接受规范扩展名映射表中的值。
- 客户端声明的 Content-Type 不作为可信依据。
- 服务端使用文件头与扩展名映射并检查 MIME 兼容性。
- `.zip` 仅作为存储对象，绝不在上传路径自动解压，避免 Zip Slip。

### 5.3 文件头策略

| 类型 | 允许的魔数/结构 |
|---|---|
| PDF | `%PDF-` |
| JPG/JPEG | `FF D8 FF` |
| PNG | `89 50 4E 47 0D 0A 1A 0A` |
| GIF | `GIF87a` 或 `GIF89a` |
| DOC/XLS/PPT | OLE CFBF 头 `D0 CF 11 E0 A1 B1 1A E1` |
| DOCX/XLSX/PPTX | ZIP 头 `PK` 且检查 OOXML 内容结构 |
| TXT | 无固定魔数，限制编码/控制字符并使用文本解码探测 |
| ZIP | `PK 03 04` 等合法 ZIP 头 |

Office 的 OLE 和 ZIP 容器需要二级检查，不能仅凭 `PK` 判定为合法 OOXML。

### 5.4 哈希与重复

- 流式同时计算 MD5 和 SHA-256。
- MD5 用于兼容索引和快速重复提示，安全判断使用 SHA-256。
- 首版每个上传版本保存独立对象，避免复杂引用计数；重复哈希可记录提示和优化指标。
- 若未来启用去重，删除前必须检查所有 `archive_file` 引用。

## 6. 事务和一致性

### 6.1 新建档案

1. 生成临时对象键，完成校验和哈希。
2. 开始数据库事务，创建 `archive_file`、`archive`、`archive_version`。
3. 将临时对象移动到正式对象键。
4. 更新版本/文件路径并提交事务。
5. 提交后投递转换任务。
6. 如果步骤 3 或 4 失败，回滚数据库并删除临时/正式对象。

### 6.2 上传新版本

1. 按 `archive_id` 加行锁，计算下一个 `version_no`。
2. 创建新文件对象，不覆盖旧文件。
3. 创建 `archive_version`，更新 `current_version_id`。
4. 提交后投递转换任务。
5. 并发版本号冲突时返回 409，由客户端刷新后重试。

### 6.3 数据库失败补偿

- 记录 `request_id` 与临时对象键，确保补偿任务可定位。
- 数据库回滚后执行同请求路径的删除；删除失败写入清理队列。
- 清理任务定期扫描 `temp/` 和数据库无引用对象，并告警而不是静默无限重试。

## 7. 下载与预览

### 7.1 权限链

下载/预览前依次验证：

1. Access Token 或短时票据。
2. `archive:download`/`archive:preview`/`archive:print` 权限。
3. 档案数据范围和 grant。
4. 版本属于档案。
5. 文件存在、未删除、哈希校验状态正常。

### 7.2 流式响应

- PDF/图片支持 `Range`、`If-Range` 和 `ETag`，便于 PDF.js 分段加载。
- 下载响应使用安全文件名，设置 `Content-Disposition: attachment` 或 `inline`。
- 对可执行扩展名禁止 `inline`；首版白名单中不包含可执行格式。
- 不将真实服务器路径返回给客户端。

### 7.3 短期票据

预览票据内容至少包含：

`file_id + archive_id + version_id + user_id + action + exp + nonce`

- 票据只在 HTTPS 下传输。
- 默认有效期 60-300 秒，使用后不延长。
- 票据只允许读取指定文件，不能访问其他 API。
- 服务端在每次内容请求时重新检查档案未删除，避免授权撤销后继续访问。

**Phase 11 实现**（`app/core/tickets.py`）：

- 载荷为紧凑 JSON（键 `act/aid/exp/fid/n/uid/vid`），`HMAC-SHA256(JWT_SECRET)` 签名，
  `base64url(payload).base64url(signature)` 两段式令牌；校验使用 `hmac.compare_digest`。
- TTL 取系统配置 `security.preview_ticket_ttl`（默认 120 秒），签发即固定，使用后不延长。
- 票据**绑定单文件**：`content` 接口校验 `fid` 匹配且 `act` 匹配，跨文件/跨动作一律拒绝。
- 撤销策略：依赖短 TTL 自然失效（撤销授权后旧票据最多在 TTL 内有效）；高风险部署可后续增加
  nonce 黑名单（预留 `n` 字段）。
- content 接口每次请求重查：档案未删除、文件记录未删除；票据路径不携带 Access Token。

### 7.4 Phase 11 Range 流式

- `parse_range(header, size)` 纯函数：支持 `bytes=start-end`、`bytes=start-`、`bytes=-suffix`；
  起止越界或不可解析返回「不可满足」，接口回 **416**（带 `Content-Range: bytes */size`）。
- 命中时回 **206**，带 `Content-Range`、`Accept-Ranges: bytes` 与 `ETag`（对象键 + 大小摘要）。
- 下载路径（无票据）使用 `attachment`；票据预览/打印路径使用 `inline`。

## 8. 文件生命周期

| 阶段 | 处理 |
|---|---|
| 上传中 | `temp/`，只允许服务端访问 |
| 已提交 | `original/` 或 MinIO `original/` 对象 |
| 转换成功 | `pdf/` 对象，与版本关联 |
| 转换失败 | 原文件保留，记录失败并允许重试 |
| 软删除档案 | 默认保留对象，隐藏业务访问 |
| 永久删除 | 先验证引用，删除 PDF 后删除原文件，再删数据库记录 |
| 回收/保留 | 可先移入 `trash/`，保留期后执行不可逆删除并审计 |

## 9. 安全控制

- 受控根目录在应用启动时解析为绝对路径，所有对象键必须经过规范化和根目录包含性检查。
- 拒绝 `..`、空字节、反斜杠绕过、绝对路径和 URL 编码路径穿越。
- 上传目录不配置 Web 服务器静态执行权限。
- 文件下载接口不使用用户提供的 `path` 参数。
- MinIO 使用独立桶、最小权限访问密钥和私有策略；不将桶公开。
- 可选 ClamAV 扫描在写正式对象前异步或同步执行，失败文件进入 quarantine。
- 文件内容型 XSS 通过 MIME、`X-Content-Type-Options: nosniff` 和 `Content-Disposition` 控制。

## 10. 备份与恢复

- PostgreSQL 备份与对象存储备份应在同一时间窗口执行。
- 本地存储备份必须保留相对对象键；MinIO 使用版本化桶和跨区域复制。
- 数据库恢复时需要校验对象存在性和哈希，生成缺失对象报告。
- 备份恢复演练至少验证：数据库、原文件、PDF、文件记录、版本引用、审计日志一致。

## 11. 文件验收用例

1. 上传超过限制的文件被拒绝，临时文件删除。
2. 将 `.exe` 改名为 `.pdf` 上传时必须拒绝。
3. 伪造 ZIP 头但不具备 OOXML 结构时拒绝。
4. 上传路径包含 `../`、`%2e%2e%2f`、绝对路径或空字节时拒绝。
5. 同一档案上传第二版不会覆盖 v1。
6. 数据库失败时无正式孤儿对象。
7. PDF 转换失败时原文件仍可下载。
8. 无下载权限用户无法通过 file_id、票据或路径猜测下载。
9. Range 请求能正常返回部分内容，范围不合法返回 416。
10. 永久删除有完整审计、版本引用检查和对象清理记录。

## 12. Phase 9 落地说明

本节记录 Phase 9 实际实现与第 1-11 节的对应关系，未实现部分明确标注归属阶段。

### 12.1 存储驱动

- `app/core/storage_drivers.py` 提供 `StorageDriver` 协议：`put_stream`、`open_stream(object_key, offset, length)`、`move`、`exists`、`delete`、`stat_size`、`generate_download_url`；`get_storage_driver()` 按 `STORAGE_BACKEND` 选择驱动。
- `LocalStorageDriver`：对象键经 `resolve_object_key` 规范化，拒绝 `..`、绝对路径与越出受控根目录；`generate_download_url` 明确抛错（本地盘不签发外部 URL）。
- `MinioStorageDriver`：**延迟导入** `minio` SDK（未安装时仅在选用 minio 后端时报错，不影响本地部署），私有桶、`generate_download_url` 使用预签名 URL；构造函数可注入 client 便于单测。
- 业务层（`services/file_service.py`）不感知后端差异。

### 12.2 上传校验的落地程度

| 校验 | 状态 |
|---|---|
| 请求体大小 / 流式累计大小上限 | 已实现（超限立即停止并删除临时文件） |
| 扩展名规范化 + 全局白名单 ∩ 栏目白名单 | 已实现（栏目只能收窄） |
| 文件头魔数（PDF/JPG/PNG/GIF/OLE/OOXML/ZIP/文本探测） | 已实现 |
| OLE / OOXML **二级结构检查** | Phase 9 新增：`zipfile` 校验 `[Content_Types].xml` 与 `word/`、`xl/`、`ppt/` 之一；仅凭 `PK` 判定合法 OOXML 即视为失败 |
| MIME 兼容性 | 已实现为**尽力而为**：libmagic 可用时做二次校验并记录结果，不可用（无 libmagic DLL）时降级不阻断，以魔数与扩展名映射为准 |
| 病毒扫描 | **未接入**：`upload.scan_enabled` 为预留开关，当前不调用 ClamAV；接入后失败文件进 `quarantine` |

### 12.3 quarantine 用法

- 触发条件：魔数通过但二级结构检查失败（伪造 `PK` 头的伪 OOXML）等「内容可疑但已完整落盘」的情况。
- 处理：对象移入 `quarantine/<scan-id>/<storage_name>`，**不写数据库、不向客户端暴露路径**，接口返回 `41004 FILE_HEADER_INVALID`，并写告警日志。
- 清理：由第 12.6 节清理任务按保留期处理，不自动恢复。

### 12.4 去重提示

- 上传完成计算 SHA-256 后查询既有 `archive_file`（未删除）同哈希记录，命中时在响应中返回 `duplicate_hint`（既有 `file_id`、`archive_id`、`archive_no`）。
- **仅提示不阻断**，每次上传仍保存独立对象；首版不做引用计数与共享存储（与第 5.4 节一致）。

### 12.5 版本链

- 新增版本按 `archive_id` 加行锁（`SELECT ... FOR UPDATE`）后取 `max(version_no) + 1`；唯一键 `(archive_id, version_no)` 兜底，冲突返回 409 `VERSION_CONFLICT`。
- 新版本**不覆盖**任何既有对象；`current_version_id` 更新为新版本；历史版本可列表、详情、下载。
- 版本列表与详情过滤 `deleted_at`；`purge` 时版本软删除后随档案一并物理清理。
- 上传新版本属档案侧变更，**必须**触发任务重算（`testing.md` §14.3）。

### 12.6 孤儿对象清理

- `services/maintenance_service.py` 提供两个扫描器（均支持 `dry_run`）：
  - `scan_temp`：`temp/` 下超过 `--temp-age-minutes` 的残留（进程中断遗留）。
  - `scan_orphan_objects`：`original/`、`pdf/` 下没有任何 `archive_file` 记录引用的对象。
- `scripts/cleanup_orphans.py` 为 CLI 入口，默认 dry-run，需显式 `--execute` 才删除；只从受控根目录枚举，不触碰数据库行。
- 排程归属：Phase 10 接入 Celery 后改为周期任务，Phase 15 写入运维文档。
