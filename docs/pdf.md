# TAMS PDF 转换、预览与打印设计

> 文档状态：Phase 0 评审基线  
> 转换引擎：LibreOffice headless；图片：Pillow/img2pdf 类库  
> 队列：Redis + Celery；用户请求不同步等待转换

## 1. 目标

- Office 文档（doc/docx/xls/xlsx/ppt/pptx）统一转换为 PDF。
- JPG/JPEG/PNG/GIF 直接预览，并支持生成 PDF。
- 已上传 PDF 不重复转换，直接纳入版本和预览体系。
- 转换异步、可重试、可观测、幂等。
- 转换失败不删除原文件，不破坏档案和版本记录。
- 打印统一经 PDF，禁止将 Office 原文件直接交给浏览器打印。

## 2. 转换矩阵

| 原文件 | 直接预览 | 转换动作 | PDF 存储 |
|---|---|---|---|
| `.doc/.docx` | 否 | LibreOffice `--headless --convert-to pdf` | `pdf/` |
| `.xls/.xlsx` | 否 | LibreOffice，设置适合打印的页范围/纸张参数 | `pdf/` |
| `.ppt/.pptx` | 否 | LibreOffice，保持每页/幻灯片边界 | `pdf/` |
| `.pdf` | 是 | 校验后直接引用或复制 | 原始 PDF 可作为版本 PDF |
| `.jpg/.jpeg/.png/.gif` | 是 | 图片转单页/多页 PDF | `pdf/` |
| `.txt` | 受限 | 安全文本转 PDF | `pdf/` |
| `.zip` | 否 | 默认不转换，仅下载 | 不生成 |

允许类型由全局配置和栏目配置共同决定；栏目配置不能超过全局白名单。

## 3. 状态机

```text
not_required
   └──> success

pending -> processing -> success
                    └──> failed -> pending（重试）
```

- `pending`：数据库记录/版本已提交，任务尚未开始。
- `processing`：Worker 已获取任务并写入租约/开始时间。
- `success`：PDF 已写入存储且版本 `pdf_file_id` 已更新。
- `failed`：有稳定错误码、错误摘要、尝试次数和下一次重试时间。
- `not_required`：PDF 本身、暂不转换的 ZIP 或明确关闭转换的档案类型。
- Worker 崩溃后的 `processing` 任务由超时回收到 `pending`。

## 4. 任务设计

任务载荷：

```json
{
  "file_id": 123,
  "archive_id": 456,
  "version_id": 789,
  "source_object_key": "original/2026/07/uuid.docx",
  "source_sha256": "***",
  "target_format": "pdf",
  "attempt": 1
}
```

队列：

- `document.default`：普通文档转换。
- `document.office`：LibreOffice 任务。
- `document.image`：图片转 PDF。
- `document.cleanup`：孤儿文件、过期票据、过期任务清理。
- `reports.export`：统计/批量导出。
- `archive.batch`：批量 ZIP 下载。

任务幂等键：`file_id + target_format + source_sha256`。如果同一源文件已有成功 PDF，Worker直接确认成功，不重复创建对象；重试使用相同源哈希。

## 5. Worker 流程

1. 从队列读取任务，检查源文件记录、版本、状态和哈希。
2. 使用原子更新把状态置为 `processing`，写入 Worker、租约和开始时间。
3. 创建独立的临时工作目录和 LibreOffice 用户配置目录。
4. 将源文件复制/下载到临时目录，使用 UUID 和受控扩展名命名。
5. 调用 LibreOffice headless；设置隔离进程、超时、低权限用户和资源限制。
6. 校验输出文件存在、是 PDF、大小合理、能被解析且页数大于 0。
7. 生成 PDF 对象键，流式写入存储，计算校验值。
8. 在同一事务中创建 PDF `archive_file`，更新原文件转换状态和 `archive_version.pdf_file_id`。
9. 写操作日志并清理临时目录。
10. 失败时发布重试或写入 `failed`，保留诊断元数据但不保存敏感完整日志。

## 6. LibreOffice 约束

- 每次转换使用独立 `UserInstallation` 临时 profile，避免并发共享导致锁冲突。
- Worker 使用非 root 容器用户；关闭宏和不必要扩展。
- 设置 `HOME`、缓存目录到临时目录，任务完成即清理。
- 每任务设置硬超时，建议 120-300 秒，可配置。
- 并发度由 CPU、内存和 LibreOffice 稳定性决定，默认 1-2 个 Slots，通过配置压测后调整。
- 不执行文档中的宏、外部链接和嵌入脚本。
- 文件名只允许 UUID + 规范扩展名，避免参数注入、空格和路径穿越。
- 命令行调用使用参数数组而非 shell 字符串拼接。

## 7. 图片转 PDF

- JPG/JPEG/PNG/GIF 先验证图片解码尺寸和像素上限。
- GIF 多帧处理策略在 Phase 10 固定：默认取第一帧用于 PDF，原 GIF 保留用于动态预览。
- 控制最大像素数，防止解压炸弹。
- 保持合理 DPI/页面尺寸，图片过大时缩放但保留可读性。
- 生成 PDF 后走相同 PDF 校验和版本更新流程。
- 原图片始终保留，可独立下载和预览。

## 8. PDF 校验

成功前必须满足：

- 文件头为 `%PDF-`。
- 文件可被 PDF 解析器打开。
- 页数至少为 1。
- 文件大小大于最小阈值且不超过转换输出上限。
- PDF 内容哈希可计算。
- 不包含需要执行脚本才能显示的业务内容；首版不执行 PDF JavaScript。

校验失败视为 `FILE_CONVERSION_FAILED`，不能将该对象设为可预览 PDF。

## 9. 重试与失败策略

| 错误 | 处理 |
|---|---|
| 临时存储/网络错误 | 指数退避重试，最多 N 次 |
| Worker 被杀/超时 | 标记可回收，进入重试 |
| LibreOffice 非零退出 | 记录退出码和摘要，有限重试 |
| 源文件损坏 | 直接 `failed`，提示重新上传 |
| 输出无页/非法 PDF | `failed`，保留原文件 |
| 存储写入成功但数据库失败 | 删除新 PDF 对象，重试任务 |
| PDF 校验失败 | 删除非法 PDF，标记失败 |

默认重试次数和退避通过系统配置/环境变量管理。达到上限后不再自动重试，但管理员可以手动重试。

## 10. 预览设计

- 前端 `PDF.js` 通过 `/files/{file_id}/content?ticket=...` 分段读取。
- API 在请求内容时重新校验票据和档案状态。
- 预览票据仅用于预览/打印，不替代下载权限。
- 未转换完成时，前端展示状态和预计处理信息，不请求原 Office 文件。
- 图片使用专门预览组件；图片 PDF 仅在用户请求转换/打印时生成。
- PDF.js 工具栏至少包含：首页、上一页、下一页、页码、放大、缩小、适应页面、全屏、下载、打印。
- 预览页刷新或续期票据时保持当前页码、缩放比例和侧栏状态。

## 11. 打印设计

流程：

```text
有打印权限的用户 -> 打印审计接口 -> 预览/打印票据
-> PDF.js 渲染 -> 浏览器打印 -> 返回预览/详情
```

- 打印接口只记录和签发票据，不在服务器端直接控制打印机。
- Office 原文件没有 PDF 时不返回可打印内容。
- 打印票据绑定用户、档案、版本、动作和过期时间。
- 打印日志包含用户、档案、版本、时间、IP、User-Agent、结果；不记录 PDF 正文。
- 批量打印由前端逐份或由受控批处理生成合并 PDF，必须经过权限和审计检查。

## 12. 队列可靠性

- Celery 使用 Redis 持久化消息，任务确认后才删除。
- `acks_late` 与幂等任务配合，防止 Worker 崩溃导致任务丢失。
- 设置任务软/硬超时、最大重试和死信/失败队列。
- Worker 定期清理超时 `processing` 任务，触发重算。
- 队列延迟、成功率、平均耗时、失败原因按小时聚合监控。
- Redis 不可用时要明确返回“转换暂不可用”，不能阻塞上传数据库事务。

## 13. 安全要求

- LibreOffice/转换进程运行在受限容器或独立低权限用户下。
- 禁止直接把用户文件名传给 shell、路径或 LibreOffice 参数。
- 临时目录使用随机路径并设置严格权限。
- 图片解析限制像素、帧数、文件大小和解码时间。
- 不执行宏、嵌入对象、外部链接和 PDF JavaScript。
- 转换错误信息返回稳定错误码和友好摘要，不暴露服务器路径。
- 可选 ClamAV 扫描未通过的文件不得进入预览/转换队列。

## 14. PDF 阶段验收

1. `.doc`、`.docx`、`.xls`、`.xlsx`、`.ppt`、`.pptx` 各类型至少有一套真实样本转换测试。
2. 上传接口在 1 秒级返回 `pending`，不等待转换完成。
3. Worker 成功后版本包含原文件 ID 和 PDF 文件 ID。
4. 转换失败时原文件仍可下载，错误状态和重试入口可见。
5. 重复投递同一任务不会生成多个逻辑 PDF 版本。
6. PDF.js 支持分页、缩放、适应、全屏、下载和打印。
7. 历史版本和当前版本分别预览，不能互相覆盖。
8. 未完成转换时无法访问 Office 原文件内容接口。
9. 服务重启后待处理任务可继续处理，超时 processing 可恢复。
10. 中文文件名、中文正文和常见字体在 PDF 中可读。

## 15. Phase 10 落地说明

本节记录 Phase 10 的实现与第 1-14 节的对应关系。

### 15.1 队列与排程

- `app/core/celery_app.py`：Redis 作为 broker；队列 `document.default` / `document.office` / `document.image` / `document.cleanup`；`task_acks_late=True`、`task_reject_on_worker_lost=True`、`worker_prefetch_multiplier=1`；软/硬超时基于 `CONVERSION_TIMEOUT`。
- Beat 排程（周期任务）：
  - `dispatch_pending_conversions`：把仍处于 `pending` 的文件重新投递（**兜底**：upload 时投递失败或 Redis 短暂不可用也不会丢转换）。
  - `reclaim_stale_processing`：把超过 `conversion.processing_reclaim_seconds` 仍在 `processing` 的任务回收到 `pending`（Worker 崩溃/被杀）。
  - `cleanup_orphans`：复用 Phase 9 的孤儿对象与临时残留清理。
- 上传接口只把状态置为 `pending` 并**尽力投递**；投递失败仅记日志，不阻塞、不回滚上传事务。

### 15.2 状态机与租约

状态仍为 `not_required / pending / processing / success / failed`。为使 Worker 崩溃可回收、失败可观测：

- 租约与尝试次数写入 `archive_file.metadata_json.conversion`（见 `database.md` §3.15），**不新增列**：
  `{"attempt": 2, "worker": "celery@host", "started_at": "...", "next_retry_at": "...", "error_code": 41008}`。
- 申领使用**原子更新**：`UPDATE archive_file SET conversion_status='processing' WHERE id=? AND conversion_status IN ('pending','failed') RETURNING ...`，避免多 Worker 重复处理同一文件。
- 失败时保留 `conversion_error`（稳定错误码 + 友好摘要，不含服务器路径）并保留原文件。

### 15.3 幂等

- 幂等键 `file_id + target_format + source_sha256`：任务开始时先查同源是否已有成功 PDF（`archive_file.source_file_id = 原文件 AND file_kind='pdf' AND conversion_status='success'`），命中则直接确认成功并补齐 `archive_version.pdf_file_id`，**不重复创建对象**。
- 重复投递同一任务不会产生多个逻辑 PDF。

### 15.4 转换引擎

| 类型 | 实现 | 本地可验证性 |
|---|---|---|
| Office（`.doc/.docx/.xls/.xlsx/.ppt/.pptx`） | LibreOffice headless，参数数组调用、独立 `UserInstallation` 临时 profile、`HOME`/缓存指向临时目录、硬超时、非零退出记退出码 | **本机未安装 LibreOffice**，测试用注入 runner；真实样本转换在容器/CI（`office` 标签）验证 |
| 图片（`.jpg/.jpeg/.png/.gif`） | Pillow 转单页 PDF，GIF 取首帧，最大像素与缩放控制 | 已实现并可本地真实跑通 |
| 文本（`.txt`） | Pillow 文本渲染转 PDF；字体探测（常见中文字体 → 系统字体 → PIL 默认字体） | 已实现；字体缺失时可能无法渲染中文，属已知限制 |
| `.pdf` | 不重复转换，直接引用为版本 PDF | 已实现 |
| `.zip` | 不转换，仅下载 | 已实现 |

### 15.5 PDF 校验

`validate_pdf` 校验：文件头 `%PDF-`、可被解析器打开、页数 ≥ 1、大小在阈值区间。解析器优先使用 PyMuPDF，缺失时退化为文件头 + 结构关键字探测（记录降级原因）。校验失败即 `FILE_CONVERSION_FAILED`，**删除非法对象**并保留原文件。

### 15.6 未交付部分

- `GET /files/{file_id}/content`（票据 + Range）→ Phase 11。
- 预览票据、打印审计接口 → Phase 11。
- ClamAV 扫描仍未接入（`upload.scan_enabled` 保留），扫描未通过的文件不得进入转换队列这一约束在接入后生效。
