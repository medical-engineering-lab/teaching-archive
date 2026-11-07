# Phase 129 · 归档件从「固定快照」改为「按当前内容渲染的视图」

- 状态：**已实施 · 门禁全绿 · 未部署**（等用户授权）
- 前置：Phase 128（管理员可为已归档项目档案补材料）—— 已落地（HEAD `809688c`）
- 裁决：**2026-10-16 用户裁决** → 规则落档见 [decisions/DR-008](decisions/DR-008-archive-artifact-rendered-view.md)
- 仓库：`D:\work\jaioxuedangan`
- 铁律：先文档后代码；改源码走**字节级读写** + 精确锚点 `count == 1`；改完换进程复核；
  `app/` 只动列出的落点；**不部署**。

---

## 0. 一句话

「归档件」不再是「提交那一刻烙下的**固定 PDF 文件**」，而是**按当前内容即时渲染的视图**：
读路径渲染（Redis 缓存 24h + 进程内并发闸 = 1），**提交与审核都不再产生 PDF 文件**。
**留痕没有丢** —— 真身在 `archive_revision.content_json`（完整内容快照），一字不动。

> 完整规则、适用范围 / 不适用、副作用清单、不变式 →
> **[decisions/DR-008](decisions/DR-008-archive-artifact-rendered-view.md)**。
> 本文只记「这一批**改了什么、怎么验的、门禁实值**」。

## 1. 改了什么

### 1.1 新增读路径缓存 + 并发闸模块

`backend/app/services/pdf_render_cache.py`（**新增**，与「表单/材料」语义无关）：

| 能力 | 实现 | 依据 |
|---|---|---|
| 缓存 | Redis，key = `tams:pdfrender:v1:<sha256>`，TTL **24h**，值 = **原始 PDF 字节** | 实测 `soffice` 单次 **5.14s** / 峰值 **221MB** ⇒ 不能"每次现算" |
| 并发闸 | 进程内 `asyncio.Semaphore`，`MAX_CONCURRENT_SOFFICE = 1` | 可用内存约 **505MB**；取 2 需 442MB，余量过小 |
| key 构造 | `build_render_key(kind, scope_id, version_id, content, meta, manifest)` | **不变式**：漏掉任一渲染输入 = "内容改了预览不变" = 本批要消灭的那个错 |

**每个事件循环一份信号量**（`_semaphores: dict[int, Semaphore]`）—— 生产单 loop 下等价于全局 1；
pytest 每用例一个 loop，跨 loop 复用会误判（`reset_render_state()` 供测试清空）。

**回写在闸内**：等闸后**再查一次**缓存，命中就直接返回 —— 否则同 key 的并发请求会各跑一遍
`soffice`（5s / 221MB 一次，代价不可接受）。

### 1.2 `form_pdf_service` 新增**读路径**（与既有写路径并列）

`backend/app/services/form_pdf_service.py`（**CRLF 文件**）：

| 新函数 | 作用 |
|---|---|
| `build_form_docx_bytes(...)` | 纯函数：`content -> DOCX 字节`（模板优先、填充失败则合成标准版式） |
| `render_docx_to_pdf_bytes(...)` | 纯函数（**同步阻塞**）：`DOCX -> soffice -> validate -> PDF 字节` |
| `load_instance_render_inputs(...)` | 加载**全部渲染输入** + 可见性校验（预览 / 下载 / 列表共用一条路） |
| `instance_render_key(...)` | 实例渲染缓存 key（覆盖 content / meta / 附件清单 / 版本） |
| `render_instance_pdf(...)` | **按当前内容**渲染：`(pdf_bytes, 建议文件名, cache_hit)`；**只读**，不落任何表 |
| `instance_render_view(...)` | 「归档件」列表：默认 1 条**虚拟视图项**；`include_history=True` 追加存量 |
| `_instance_attachment_manifest(...)` | 实例未删除附件清单（进 key —— 附件变了预览也应失效） |

⚠️ **渲染段与 `generate_pdf` 同源但故意不复用同一函数**：写路径一旦被改坏会污染存量回溯；
本批以"复制一份只读版本"换取**写路径零回归风险**。
⚠️ **`convert_office` 是同步阻塞**（`subprocess.run`）→ 调用侧一律 `asyncio.to_thread` 包，
否则**阻塞单 worker 的事件循环 5 秒**（闸也失效）。

### 1.3 端点：新增两条**按实例**的渲染路由（老端点保留可回退）

`backend/app/api/v1/endpoints/forms.py`：

| 方法 | 路径 | 语义 | 说明 |
|---|---|---|---|
| GET | `/archive-forms/instances/{instance_id}/pdf/render` | 预览：按当前内容渲染并**内联**返回 | 新增 |
| GET | `/archive-forms/instances/{instance_id}/pdf/download` | 下载：同源，`Content-Disposition: attachment` | 新增 |
| GET | `/archive-forms/instances/{instance_id}/pdf` | **列表改语义**：默认 1 条虚拟视图项（`virtual=true`）；`?include_history=1` **追加**存量 | 加 `include_history` 查询参数 |
| GET / POST | `/archive-forms/instances/{instance_id}/pdf`（老语义） | **保留**（POST 生成 / GET 存量）—— 仅存量回溯与回退用 | 未动 |

**为什么用 `/pdf/render` 而不是 `/pdf`**：与既有老端点**撞名**，路由匹配顺序决定行为太脆
（裁决时明确避开）。新端点路径与老端点**不重叠**，`test_form_engine.py::test_form_routes_registered`
的路由表逐条断言已同步（`methods[i]` 下标整体前移 2）。

### 1.4 写路径降级为**无操作**（保留签名与返回形状）

| 文件 | 位置 | 改法 |
|---|---|---|
| `archive_entry_service.py` | `record_entry_revision(..., generate_pdf=)` | 参数**保留**、语义降级为 no-op（`_ = generate_pdf`）；`revision.pdf_version_id` 对新数据**恒为 None** |
| `task_service.py` | `_generate_pdf_on_approve(...)` | 降级为 no-op，返回形状**保留** `{"pdf_generated": None, "pdf_count": 0}, []`（两个调用方零改动、便于回退） |

**为什么保留签名**：调用方（`submit_item` 免审直通 / `review_item` / `_archive_on_approve`）零改动；
删函数 = 越界（存量回溯、回退还要用）。

### 1.5 `core/redis.py`：新增 bytes 模式客户端

`get_redis()` 是 `decode_responses=True` → PDF 字节会被按 utf-8 解码**损坏**（不可逆）。
新增 `get_redis_bytes()`（`decode_responses=False`）+ `reset_redis_clients()`（测试用）。
守卫：`test_phase129_render_on_demand.py::test_redis_binary_client_is_used`。

### 1.6 前端（3 处）

| 文件 | 改动 |
|---|---|
| `api/forms.ts` | `listFormPdfs(instanceId, includeHistory=false)`（**无参时保持单参调用形态**，被契约测试锁定）；新增 `previewFormPdf` / `downloadFormPdfRendered`（均走 Blob，保证鉴权同源）；新增 `FormPdfViewRecord` |
| `components/ArchiveEntryContent.vue` | 材料行「预览 / 下载」：**存量**（`pdf_version_id` 非空）走原票据 / 直连；**有表材料**走即时渲染；**仅附件材料沿用既有回落**（首个附件预览 / `downloadEntryAttachments`）；行级 `pdfBusyEntryId` → loading + **防连点** |
| `views/FormFillView.vue` | 去掉「生成归档 PDF」按钮 → 改「预览归档 PDF」+「下载」；新增「查看历史成果（固定快照）」开关（默认不显示存量 149 条） |

## 2. 裁决现场（2026-10-16）

用户裁决「全实时（不分档、不留后门）」，并**明确「不需要归档件的不可重现性」**（唯一可能否掉本方案的合规前置）。
三条设计分叉均选 (a)：

| 分叉 | 选项 (a) ✅ | 被否的选项 |
|---|---|---|
| 端点 | 新增**按实例**端点，路径 `/pdf/render` + `/pdf/download`（避开 `/pdf` 撞名） | 复用老 `/pdf`（撞名）/ 加 `?disposition=inline` |
| 存量成果 | 列表返回**单条虚拟视图项**；存量靠 `?include_history=1` 按需查（**不默认显示、但不丢**） | 直接清掉存量 / 与虚拟项混排 |
| 材料行「查看 / 下载」 | **也走按需渲染**（否则新数据 `pdf_version_id=null` 会全都没法看） | 只改填报页、材料行留旧路（会半死） |

## 3. 三条硬约束（重申，务必守）

1. **缓存 key 必须含 `hash(content)`** —— 漏了就是"加了材料、预览还是旧的"，**那正是本批要解决的问题**。
   → 行为断言（`test_content_change_rerenders`）+ 源码契约（`test_render_key_covers_all_inputs` ⑤）。
2. **并发闸不能省** —— 实测 `soffice` 单次 **5.14s / 峰值 221MB**，而机器可用内存只有 **505MB**。
   → `MAX_CONCURRENT_SOFFICE = 1`；`test_concurrency_gate_limits_simultaneous_renders`。
3. **复用既有回落路径，别新写** ——
   预览：`pdf_version_id` 非空 → 票据内联；为空 → 有附件预览首附件，否则 `emit('view-content')`
   → **本批把「为空」的最后一档改成即时渲染**；下载：非空 → `downloadArchiveVersion`；
   为空 → `downloadEntryAttachments(entry_id)`（**沿用**，不新写）。

## 4. 测试清单（a–f，逐条对应交办）

新增 `backend/tests/test_phase129_render_on_demand.py`（**16 例**，打桩 session + monkeypatch，
**不碰真 soffice** —— 只验编排：key / 缓存 / 闸 / 不落库）：

| 断言 | 用例 |
|---|---|
| **a** 内容变 → 预览跟着变（**本批核心**） | `::test_content_change_rerenders` / `::test_meta_and_manifest_changes_rerender` |
| **b** 内容没变 → 命中缓存（runner **没被调**） | `::test_same_key_hits_cache` |
| **c** 并发闸生效 | `::test_concurrency_gate_limits_simultaneous_renders` / `::test_semaphore_is_per_event_loop` |
| **d** 新提交**不产生 pdf 文件** | `::test_submit_no_longer_writes_pdf_version` / `::test_read_path_never_writes_archive_tables` / `::test_render_instance_pdf_returns_bytes_without_persisting` |
| **e** 存量仍可读 | `::test_history_rows_still_readable` / `::test_legacy_unlink_logic_kept` / `::test_legacy_write_paths_still_present` / `::test_render_endpoints_registered_and_legacy_kept` |
| **f** 反向：key 必须含 content 哈希 | `::test_render_key_covers_all_inputs` / `::test_redis_binary_client_is_used` |
| 端点契约 | `::test_inline_and_download_endpoints_stream_same_bytes` / `::test_list_endpoint_exposes_include_history_flag` |

**契约变更用例（改名而非删除，保留 grep 锚点）**：

| 旧契约（断言"提交/审核生成 PDF"） | 新契约 |
|---|---|
| `test_phase88_attachment_only_material.py::test_form_less_revision_generates_attachment_list_pdf` | `::test_form_less_revision_generates_no_pdf` |
| `...::test_form_revision_still_uses_form_pdf` | `::test_form_revision_also_generates_no_pdf` |
| `test_tasks.py::test_review_approve_auto_generates_pdf` | `::test_review_approve_no_longer_generates_pdf` |
| `...::test_review_approve_survives_pdf_failure` | `::test_review_approve_has_no_pdf_step_to_fail` |
| `test_phase118b_submit_item.py::test_auto_approve_survives_pdf_failure` | `::test_auto_approve_skips_pdf_and_survives_archive_failure` |
| `test_phase64_maintenance_archive.py::test_record_revision_keeps_full_content_snapshot` | 同**名**、断言改（`seen` 不再被调 + `pdf_version_id is None`；**`content_json` 快照仍钉住**） |
| `test_form_engine.py::test_form_routes_registered` | 路由表加 2 条新端点 + `methods[i]` 下标 +2 |

**前端**（`frontend/src/components/ArchiveEntryContent.spec.ts`，46 → **48** 例，净 +2）：

- 改写：`Phase 129：查看 = 无归档 PDF 但有表 → 按当前内容即时渲染（不再上抛 view-content）`
- 新增：`Phase 129：预览渲染中连点同一行 → 只进一次渲染（防连点）`
- 改写：`Phase 129：无归档 PDF 但有表 → 材料行下载走即时渲染（不再打包附件）`
- 新增：`Phase 129：无 PDF 且未绑在线表 → 材料行仍走附件打包（回落不变）`

## 5. 门禁实值（2026-10-16，本机）

| 门禁 | 结果 | 与基线对比 |
|---|---|---|
| `ruff check app tests scripts` | **All checks passed** | — |
| `mypy app` | **14 errors / 5 files** | 与基线 `809688c` **差集为空**（零新增） |
| `pytest -q`（全量） | **9 failed / 2156 passed / 10 skipped** | 9 条失败**全部** `ConnectionRefusedError [WinError 1225]`（本机无 PostgreSQL）＝ 基线 |
| `fe_gate.cjs tsc` | **exit 0** | — |
| `fe_gate.cjs lint` | **0 errors / 3 warnings** | 3 条 warning 全在 `ArchiveOverviewTab.vue`（存量） |
| `fe_gate.cjs vitest` | **82 files / 769 tests 全过** | 用例数 46 → 48（净 +2，未减） |
| `vite build` | **`✓ built in 18.09s`** | 入口 chunk `index-BTMWmhCK.js` |

**收口时修掉的一条真回归**：上一任留下的 `DR-008` 是**裸文件名锚点**（漏 `backend/tests/` 前缀，
7 处）→ `test_check_dr_anchors.py::test_真实DR的锚点全部可达` **红**。本批把 7 处补齐全路径
（字节级补丁 + 换进程复核行尾 `CRLF == 0`），`scripts/_check_dr_anchors.py` **exit 0**。

**另一条收口修正**：新增读路径里 `responsible_id = int(...)` 触发 1 条**新增** mypy 错
（`int | None`）→ 收窄为 `getattr(instance, "member_user_id", None) or (...) or 0`
（语义等价，静默兜底）→ mypy 回到 14 条。

## 6. 改动文件清单

| 类型 | 文件 |
|---|---|
| 新增实现 | `backend/app/services/pdf_render_cache.py` |
| 实现 | `backend/app/services/form_pdf_service.py`（读路径 7 个函数）、`backend/app/api/v1/endpoints/forms.py`（2 新端点 + list 加参）、`backend/app/core/redis.py`（`get_redis_bytes`）、`backend/app/services/archive_entry_service.py`（降级）、`backend/app/services/task_service.py`（降级） |
| 新增测试 | `backend/tests/test_phase129_render_on_demand.py`（16 例） |
| 改写测试 | `test_form_engine.py` / `test_phase118b_submit_item.py` / `test_phase64_maintenance_archive.py` / `test_phase88_attachment_only_material.py` / `test_tasks.py` |
| 前端实现 | `frontend/src/api/forms.ts` / `frontend/src/components/ArchiveEntryContent.vue` / `frontend/src/views/FormFillView.vue` |
| 前端测试 | `frontend/src/components/ArchiveEntryContent.spec.ts` |
| 决策 | `docs/decisions/DR-008-archive-artifact-rendered-view.md` |
| 文档同步 | 本文、`docs/decisions/README.md`、`docs/README.md`、`docs/api.md`、`docs/frontend.md`、`docs/当前口径.md`、`docs/phase88-material-instance-link.md` |
| **未改** | 数据库（**无迁移、无新列、无新表**）、权限口径、`content_json` 快照逻辑、存量解链逻辑、`generate_pdf` / `generate_pdf_for_revision` / `generate_attachment_pdf_for_revision` / `pdf_for_download` / `render_empty_pdf`（保留在册） |

## 7. 遗留 / 未做

1. **部署未做** —— 等用户授权（`DEPLOY_PWD`）。部署前先打镜像 tag `before-<日期>`；验收只认 `ASSET_MATCH`。
2. **存量只读保留，一个都不清理** —— `archive_form_pdf`（149 条）、`archive_revision.pdf_version_id`（27 条）、
   `archive_file` 里的 pdf（118 条）继续可读可下载；列表默认不显示（`?include_history=1` 可查）。
   谁要清存量，**先改 DR-008**，否则等于删掉已归档的历史事实。
3. **单 worker 前提** —— 并发闸是**进程内**的；`docker-compose.prod.yml` 目前**无 `--workers`**（单进程）。
   将来加 worker / replicas → 闸按进程数倍增，届时应换**跨进程闸**（Redis 信号量）并同步改 DR-008 不变式 4。
4. **首次渲染约 5s** —— 前端以 loading 承接（「首次较慢，之后会快」）；命中缓存毫秒返回。
5. **`generateFormPdf` 前端函数仍在 `api/forms.ts` 里**（后端 POST 端点也保留）—— 仅回退用，当前无调用方。
