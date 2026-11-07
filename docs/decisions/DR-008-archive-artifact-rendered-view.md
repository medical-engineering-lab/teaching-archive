# DR-008 · 归档件从「固定快照」改为「**按当前内容渲染的视图**」（+ 缓存 + 并发闸）

> **结论已于 2026-10-16 由用户裁决：全实时（不分档、不留后门）。** 并且用户在同一次确认里
> **明确「不需要归档件的不可重现性」**（唯一可能否掉本方案的合规前置）。
> 本文档是**落档**（把裁决写成一条可检索的规则），不是「提出方案」；
> 裁决现场、实测数据与门禁实值见
> [`../phase129-archive-artifact-rendered-view.md`](../phase129-archive-artifact-rendered-view.md)。
>
> 为什么非落档不可：本裁决**推翻** Phase 20 起就在的口径 ——「提交/审核通过 → 生成
> `archive_form_pdf`（+ `archive_file` / `archive_version`），`revision.pdf_version_id`
> 指向**那一版**的归档 PDF」。那是**定义型**的旧规则（写在多个 phase 文档与《当前口径》里、
> 带测试、带一整套幂等链）。不落档，后人看到 `record_entry_revision` 里
> `generate_pdf` 被降级成 no-op，只会当成 bug 改回去。

## 结论

1. **「归档件」= 按**当前内容**渲染的视图**，不再是「提交那一刻烙下的固定文件」：
   - 读路径新增 `form_pdf_service.render_instance_pdf()`：加载**全部渲染输入** → 构造
     缓存 key → 命中则直接返回 → 未命中则过**并发闸**渲染 → 回写缓存 → 返回
     `(pdf_bytes, 建议文件名, cache_hit)`；
   - 产物**只进 Redis**（TTL 24h），**不写** `archive_file` / `archive_version` /
     `archive_form_pdf`，**不写**存储对象。
2. **新提交不再产生任何 PDF 文件**：
   - `archive_entry_service.record_entry_revision()` 的 `generate_pdf` 参数**保留签名、
     语义降级为无操作** ⇒ 新数据 `archive_revision.pdf_version_id` **恒为 `None`**；
   - `task_service._generate_pdf_on_approve()` 降级为 **no-op**（保留返回形状
     `{"pdf_generated": None, "pdf_count": 0}, []`，使两个调用方零改动、便于回退）。
3. **留痕不变**：`archive_revision.content_json` 仍是**完整内容快照**（含附件清单
   `attachment_manifest_json`）—— 「当时填了什么」的真源**没有换**，换的只是「当时长什么样」
   这一层**不再预生成**。
4. **端点**（新增两条**按实例**的渲染路由，路径不撞名；老端点保留可回退）：

   | 方法 | 路径 | 语义 |
   |---|---|---|
   | GET | `/archive-forms/instances/{id}/pdf/render` | 预览：按当前内容渲染并**内联**返回（`inline`） |
   | GET | `/archive-forms/instances/{id}/pdf/download` | 下载：同源，`attachment`（落盘） |
   | GET | `/archive-forms/instances/{id}/pdf` | **列表改语义**：默认 1 条「虚拟视图项」（`virtual=true`、无 `pdf_no`、无存储）；`?include_history=1` 时**追加**存量成果 |
   | GET / POST | `/archive-forms/instances/{id}/pdf`（老语义） | **保留**（POST 生成 / GET 存量）—— 仅存量回溯与回退用 |

5. **两条兜底机制（本 DR 的组成部分，不是可选优化）**：
   - **缓存**：`app/services/pdf_render_cache.py`，Redis，key = `tams:pdfrender:v1:<sha256>`
     （见「不变式」），TTL **24h**，值 = **原始 PDF 字节**（必须走 bytes 模式客户端）；
   - **并发闸**：进程内 `asyncio.Semaphore`，`MAX_CONCURRENT_SOFFICE = 1`（理由见「依据 1」）。

## 适用范围

- **服务层（读路径）**：`form_pdf_service.render_instance_pdf` / `instance_render_view` /
  `list_pdfs` / `instance_render_key` / `load_instance_render_inputs` /
  `build_form_docx_bytes` / `render_docx_to_pdf_bytes`。
- **服务层（写路径降级）**：`archive_entry_service.record_entry_revision`、
  `task_service._generate_pdf_on_approve`。
- **端点**：上表四条（`forms.py`）。
- **前端**：`views/FormFillView.vue`（预览 / 下载 + 「查看历史成果」+ 行级 loading 防连点）、
  `components/ArchiveEntryContent.vue`（材料行「预览 / 下载」：有 `form_instance_id` 走即时渲染，
  存量 `pdf_version_id` 走原票据/直连）。
- **缓存与闸**：`app/services/pdf_render_cache.py` 全部；`app/core/redis.get_redis_bytes()`。
- **所有**「归档件」出口：任务项实例（`ArchiveFormInstance`）这一条链。

## 不适用

- **存量数据：只读保留，一个都不清理。** `archive_form_pdf`（149 条）、
  `archive_revision.pdf_version_id`（27 条）、`archive_file` 里的 pdf（118 条）
  继续**可读可下载**；列表默认不显示它们（`?include_history=1` 可查）。
  → 越界后果：谁要清存量，**先改本案**，否则等于删掉已归档的历史事实。
- **`archive_revision.content_json` 的快照逻辑**：一字不动（第 3 条）。它是回归项
  （`backend/tests/test_phase64_maintenance_archive.py::test_record_revision_keeps_full_content_snapshot`）。
- **`pdf_version_id` 的解链逻辑**：`archive_entry_service.hard_delete_version()` 里
  「删版本前先置 `pdf_version_id = NULL`」**保留不动**（存量版本链仍要能删干净）。
- **写路径三个函数**：`generate_pdf` / `generate_pdf_for_revision` /
  `generate_attachment_pdf_for_revision` **保留在册**（存量回溯、回退用），
  但**新数据不再有调用方**。删它们 = 越界。
- **附件型材料（无表单实例）的预览回落**：`ArchiveEntryContent.onPreview` 的
  「首个附件预览 / 无内容提示」分支**沿用**，不新写第二套。
- **「谁能加材料 / 谁能改归档件」**：本 DR **不碰**。见
  [DR-007](DR-007-admin-add-material-on-archived-archive.md)（+ 其裁决补记① Phase 128）。
- **项目档案主文件的 PDF 链**：不在本 DR 范围（仍走既有 archive version 通道）。

## 依据（逐条带锚点，2026-10-16 实测）

1. **不能"每次现算"，数字如下**（生产机实测）：DOCX 生成 **0.04s** ｜ soffice 转换
   **5.14s** ｜ 单次峰值 **221MB**；容器可用内存约 **505MB** + swap 2GB。
   ⇒ 缓存（省掉重复 5s）+ **并发闸 = 1**（221MB × 1 安全；取 2 需 442MB，余量过小）。
2. **uvicorn 是单 worker** —— 仓库权威配置 `docker-compose.prod.yml:47`：
   `command: ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]`
   **无 `--workers`**，且无 `deploy.replicas` ⇒ 进程内 `asyncio.Semaphore` 即全局闸
   （跨进程闸无必要）。**不变式**见文末第 4 条（加 worker 时的处置）。
   （本机无 docker，故以仓库权威配置替代 `docker exec … /proc/1/cmdline` 实测。）
3. **二进制缓存必须另开 Redis 客户端** —— `app/core/redis.get_redis()` 是
   `decode_responses=True`，PDF 字节会被按 utf-8 解码**损坏**；故新增
   `get_redis_bytes()`（`decode_responses=False`）。守卫
   `backend/tests/test_phase129_render_on_demand.py::test_redis_binary_client_is_used`。
4. **`convert_office` 是同步阻塞**（`subprocess.run`）—— 单 worker 下直接调用会**卡死事件循环
   5s**；故 `render_docx_to_pdf_bytes` 标注「同步阻塞」，调用侧一律 `asyncio.to_thread` 包。
5. **用户裁决（2026-10-16）**：① 归档件「全实时」；② **不要求不可重现性**（合规前置）；
   ③ 三处设计分叉均选 (a)：新增**按实例**端点（不叫 `/pdf`，用 `/pdf/render`）、
   列表**单条虚拟项**（存量靠 `?include_history=1` 可查）、材料行**也走按需渲染**（无第二选择）。
6. **缓存 key 已覆盖全部渲染输入**（源码契约 + 行为断言）：
   `build_render_key(kind, scope_id, version_id, content, meta, manifest)`，
   其中 `content` / `meta` / `manifest` 各取 `json(sort_keys=True)` 的 sha256。

## 推翻 / 部分取代

| 被取代的口径 | 出处 | 处置 |
|---|---|---|
| 「提交/审核通过 → 生成归档 PDF；`revision.pdf_version_id` 指向**该版**归档 PDF」 | Phase 20（PDF 引擎）/ Phase 21（审核通过自动生成）/ Phase 64 起（维护档案材料链） | **对新数据推翻**（`pdf_version_id` 恒 `null`）；**存量仍是历史事实**，不动、不删。测试侧：`backend/tests/test_phase88_attachment_only_material.py::test_form_less_revision_generates_no_pdf` / `backend/tests/test_phase88_attachment_only_material.py::test_form_revision_also_generates_no_pdf`、`backend/tests/test_tasks.py::test_review_approve_no_longer_generates_pdf` / `backend/tests/test_tasks.py::test_review_approve_has_no_pdf_step_to_fail`、`backend/tests/test_phase118b_submit_item.py::test_auto_approve_skips_pdf_and_survives_archive_failure`（**改名而非删除**，保留 grep 锚点） |
| 「Phase 88 §2.1：`form_id IS NULL` 的材料提交 → 生成**附件清单 PDF**」 | `docs/phase88-material-instance-link.md` §2.1 | **部分取代**：两类材料**一视同仁**，提交都不再产 PDF。原文档正文**就地加指针、不改写** |
| 「`GET /archive-forms/instances/{id}/pdf` = 该实例**已生成的成果列表**」 | `docs/api.md`（表单引擎 PDF 段） | **改语义**：默认 1 条**虚拟视图项**；存量改由 `?include_history=1` 提供。老 POST/GET 端点保留 |
| 「任务项审核通过 → 自动生成归档 PDF（`pdf_generated` / `pdf_nos` 进审计）」 | `docs/api.md` 任务审核段 + Phase 21 | **对新数据推翻**：`pdf_generated` 恒 `None`、不再有 `pdf_nos` / `pdf_error` |
| 《当前口径》里「提交 → 自动生成归档 PDF」的表格行与 `finalized` 说明 | `docs/当前口径.md` | **改指针**（现状文档，允许改写；本批只加 ⚠️ 指针，改写留待口径批） |

> 本 DR **不推翻** `docs/decisions/` 里任何既有 DR（DR-001…DR-007 全部不受影响）。

## 理由（为什么这个裁决是自洽的）

- **"每次现算"不可行，"存死文件"又不可接受** —— 实测 5.14s / 221MB 决定了必须有缓存；
  而"存死文件"的代价在维护档案链上很具体：内容改一次就多一份 PDF 版本（`archive_file`
  里 118 条 pdf、`archive_form_pdf` 149 条就是这么攒出来的），**改错一次就得留一辈子**，
  且"预览=旧内容"是线上真实误判源。
- **用户已排除唯一硬约束**：合规不要求归档件不可重现 ⇒ 实时渲染不违纪。
- **留痕责任没有转移**：`content_json` 完整快照仍在（第 3 条）。DR 的代价不是「丢历史」，
  而是「历史以数据形态存在、以渲染形态呈现」。
- **代价可控**：缓存命中即毫秒；未命中的 5s 由前端 loading 承接（首次慢、之后快）；
  内存风险由闸 = 1 兜住。

## 副作用清单

| 谁 | 发生了什么 |
|---|---|
| 用户改内容后看归档件 | **跟着变**（本 DR 的目的）；改前是"预览停在旧快照" |
| 首次点「预览归档 PDF」（本机/该实例该内容未渲染过） | 约 **5s**（`soffice`）；按钮有 loading + 防连点，文案「首次较慢，之后会快」 |
| 再次点（内容未变，24h 内） | 命中缓存，毫秒返回 |
| 提交材料 / 审核通过 | **不再产生** `archive_form_pdf` / `archive_version` / `archive_file` / 存储对象（少一次 5s 转换） |
| `archive_revision.pdf_version_id` | 新数据**本来就是 `NULL`** —— 存量 27 条照旧可读，**不需要**任何补数据 / 回填动作 |
| 「文件版本」列（材料清单） | **存量仍显示**（149 条还在）；新提交不再新增该列的数据 |
| 归档 PDF 列表（`FormFillView`） | 默认 1 条「当前内容」；存量收进「查看历史成果」 |
| 材料行「预览 / 下载」（`ArchiveEntryContent`） | 有表材料走即时渲染（不再 `emit('view-content')`、不再"无 PDF 就退化为只读预览"）；存量仍走票据/直连；仅附件材料沿用回落 |
| Redis | 多一个命名空间 `tams:pdfrender:v1:*`（TTL 24h，自动回收，**不需要清理任务**） |
| 内存 / CPU | 同时最多 1 个 soffice（221MB）；闸外请求排队等待 |
| 数据库 | **无迁移、无新列、无新表** |
| 存量数据 | **零改动、零清理**（149 / 27 / 118 全部只读保留） |

## 守卫测试（可跑、可证伪）

- **断言 a｜内容变了 → 预览跟着变（本批核心）**：
  - `backend/tests/test_phase129_render_on_demand.py::test_content_change_rerenders`
  - `backend/tests/test_phase129_render_on_demand.py::test_meta_and_manifest_changes_rerender`
- **断言 b｜内容没变 → 命中缓存（渲染器一次都不跑）**：
  - `backend/tests/test_phase129_render_on_demand.py::test_same_key_hits_cache`
- **断言 c｜并发闸生效**：
  - `backend/tests/test_phase129_render_on_demand.py::test_concurrency_gate_limits_simultaneous_renders`
  - `backend/tests/test_phase129_render_on_demand.py::test_semaphore_is_per_event_loop`
- **断言 d｜新提交不产生 pdf 文件**：
  - `backend/tests/test_phase129_render_on_demand.py::test_submit_no_longer_writes_pdf_version`
  - `backend/tests/test_phase129_render_on_demand.py::test_read_path_never_writes_archive_tables`
  - `backend/tests/test_phase129_render_on_demand.py::test_render_instance_pdf_returns_bytes_without_persisting`
  - `backend/tests/test_phase88_attachment_only_material.py::test_form_less_revision_generates_no_pdf`
  - `backend/tests/test_phase88_attachment_only_material.py::test_form_revision_also_generates_no_pdf`
  - `backend/tests/test_tasks.py::test_review_approve_no_longer_generates_pdf`
  - `backend/tests/test_tasks.py::test_review_approve_has_no_pdf_step_to_fail`
  - `backend/tests/test_phase118b_submit_item.py::test_auto_approve_skips_pdf_and_survives_archive_failure`
- **断言 e｜存量仍可读（且解链逻辑未动）**：
  - `backend/tests/test_phase129_render_on_demand.py::test_history_rows_still_readable`
  - `backend/tests/test_phase129_render_on_demand.py::test_legacy_unlink_logic_kept`
  - `backend/tests/test_phase129_render_on_demand.py::test_legacy_write_paths_still_present`
  - `backend/tests/test_phase129_render_on_demand.py::test_render_endpoints_registered_and_legacy_kept`
- **断言 f｜反向断言：key 必须包含 content 哈希**：
  - `backend/tests/test_phase129_render_on_demand.py::test_render_key_covers_all_inputs`
  - `backend/tests/test_phase129_render_on_demand.py::test_redis_binary_client_is_used`
- **端点契约**：
  - `backend/tests/test_phase129_render_on_demand.py::test_inline_and_download_endpoints_stream_same_bytes`
  - `backend/tests/test_phase129_render_on_demand.py::test_list_endpoint_exposes_include_history_flag`
  - `backend/tests/test_form_engine.py::test_form_routes_registered`（路由表逐条 + 新端点不撞名）
- **前端（即时渲染接线 + loading/防连点）**：
  - `frontend/src/components/ArchiveEntryContent.spec.ts::Phase 129：查看 = 无归档 PDF 但有表`
  - `frontend/src/components/ArchiveEntryContent.spec.ts::Phase 129：预览渲染中连点同一行`
  - `frontend/src/components/ArchiveEntryContent.spec.ts::Phase 129：无归档 PDF 但有表 → 材料行下载走即时渲染`
  - ~~`frontend/src/components/ArchiveEntryContent.spec.ts::Phase 129：无 PDF 且未绑在线表 → 材料行仍走附件打包`~~ —— **已被 Phase 154 取代**（材料模型收敛成「一份材料=一个文件」，不再有附件打包、也不再存在 `.zip` 下载）；改用例标题后锚点同步改为下一条。
  - `frontend/src/components/ArchiveEntryContent.spec.ts::Phase 129（Phase 154 取代）：无 PDF 且未绑在线表 → 文件材料走**单文件下载**`（替代锚点）
- **反向对照实验**（把两条核心不变式改坏 → 恰好 4 条转红，见 phase129 文档「先红后绿」）：
  把 `build_render_key` 的 content 摘要去掉 + 把 `MAX_CONCURRENT_SOFFICE` 改成 99 →
  `test_content_change_rerenders` / `test_concurrency_gate_limits_simultaneous_renders` /
  `test_render_key_covers_all_inputs` / `test_semaphore_is_per_event_loop` 转红，其余 12 条仍绿。

## 不变式

1. **缓存 key 必须覆盖全部渲染输入**（`kind` / `scope_id` / `version_id` / `content` /
   `meta` / `manifest`）。漏掉任一输入 = 「内容改了预览不变」= 本 DR 要消灭的那个错。
   新增任何影响渲染的输入 → **必须同时加进 key**。
2. **新提交不得产生 pdf 类型 `archive_file`**（等价：`archive_revision.pdf_version_id` 对新数据恒 `null`）。
3. **读路径只读** —— 不写 `archive_file` / `archive_version` / `archive_form_pdf`、不写存储对象。
4. **闸 = 进程内 1**（`MAX_CONCURRENT_SOFFICE = 1`）。**若将来给 uvicorn 加 `--workers` /
   replicas，闸按进程数倍增**（N 个进程 = 最多 N 个 soffice、N × 221MB）——
   届时应换**跨进程闸**（Redis 信号量）并同步改本条。
5. **缓存 key 前缀带口径版本号**（`tams:pdfrender:v1:`）：渲染口径变了，改前缀即整体失效。
