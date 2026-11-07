# Phase 134 · 历史版本预览改为「按该版本内容实时渲染 PDF」

- 状态：**已实施**（2026-10-16；门禁实值与文档同步见 §12，实施期口径更正见 §8.3）
- 提出：**2026-10-16 用户**（附截图）：「历史版本的预览很奇怪，改成实时生成的PDF是不是要好点」
- 前置：**Phase 129 / DR-008**（归档件从「固定快照」改为「按当前内容渲染的视图」）—— 本批是它的**自然延伸**

---

## 0. 一句话

档案详情「历史版本」页签的「预览」，现在把 `archive_revision.content_json` **按字段铺成两列**
（表格型内容被 JSON 化成一坨）；改成**按该版本的内容实时渲染 PDF**并内联打开 —— 与「当前内容预览」
（Phase 129）**同一条路**，观感一致。

---

## 0.1 ⚠️ 2026-10-16 追加：**这不只是体验问题 —— 审核比对左栏（原件）已失效**

**用户实测反馈**：「有个是修改过的，但是他没显示原件」。查证如下（**全部实测，非推断**）：

| 事实 | 证据 |
|---|---|
| 前端「原件」的**配对键 = `archive_version.form_instance_id`**（取该实例 `version_no` 最大的一版） | `frontend/src/views/TaskCenterView.vue` 的 `buildOriginalMap()` 与 `original: originals.get(Number(row.id))` |
| 而 `archive_version`（**文件版本**）只在**两个时刻**产生 | ① `archive_service.submit_archive`：**仅免审直通**（`auto_approved`）且 `review_kind ∈ {EDIT, AMEND}` 且 `edit_pdf_dirty`；② `archive_service.review_archive`：**仅「审核通过」之后**（`action == "approve" and was_edit and edit_pdf_dirty`） |
| ⇒ **审核人打开比对的那一刻**，被审的这次修改**必然还没有**任何 `archive_version` | **结构性失效**，不是偶发 |
| 生产实测：**archive 602**（全库唯一在审：`MAINTENANCE` / `submitted` / `review_kind=ARCHIVE_AMEND`） | `archive_version` = **0 行**；其材料 **item 864 有 `submit` 版本**（rev1311，快照在 `content_json`）⇒ **原件（内容）在，只是查错了地方** |
| 同档 **item 1097**（`amend_round_id=121` ≠ NULL）= **本轮新增** | 它显示「无原件（新增）」是**对的** |

**结论**：「原件」必须从 **`archive_revision`（内容快照）** 取，**不再**从 `archive_version`（文件版本）取 ——
正是本文 §3 要做的事。**⇒ 本交办单优先级从「体验优化」升为「修回归」。**

**新增验收判据（必过）**：
7. **改过的材料**：左栏必须显示**本轮修改之前的最后一份内容快照**（即时渲染成 PDF），
   **不得**再显示「无原件（新增）」；
8. **本轮新增的材料**（`amend_round_id` = 当前轮）：左栏**保持**「无原件（新增）」——别把它也"修出"一个原件。

---

## 1. 现状（含证据锚点，别照估算改）

| 事实 | 锚点 |
|---|---|
| 历史预览 = **字段级渲染**（字段 / 内容 两列） | `frontend/src/components/ArchiveHistoryTab.vue`（文件头 §5 注释明写 PROJECT 分支「**不走** preview-ticket」） |
| 该渲染器**只认扁平 `{key: value}`** | 于是 `{"rows":[…]}` 整段 JSON 塞进一格（用户截图：字段 `rows`、内容 `[{…}]`）；`{"cells":{…}}` 同理 |
| 「当前内容预览」已走**实时渲染** | `GET /archive-forms/instances/{id}/pdf/render` → `form_pdf_service.render_instance_pdf()` |
| 渲染积木**已存在** | `build_form_docx_bytes(fields, content, meta, …)`（**直接收 content**）、`render_docx_to_pdf_bytes`、`pdf_render_cache`（key 覆盖 content / meta / manifest） |
| **档案级** revision 是聚合内容 | `{"<instance_id>": {…}}`；老提交路径的现成口径见 `form_pdf_service.generate_pdf_for_revision()`（`form_pdf_service.py:1306`） |

---

## 2. 目标

点「历史版本」里某个版本的「预览」→ 服务端按**该版本的 `content_json`** 渲染 PDF → 前端内联打开
（新标签 / 内联预览，二者取与 Phase 129 当前内容预览**同一种**交互，别自创第二种）。

---

## 3. 实施方案

### 3.1 后端（`backend/app/`）

1. **服务层**（`form_pdf_service.py`）新增：
   ```python
   async def render_revision_pdf(
       session: AsyncSession, *, principal: Principal, revision_id: int
   ) -> tuple[bytes, str, bool]      # (pdf_bytes, file_name, cache_hit)
   ```
   - 取 `ArchiveRevision` → 解析出 (archive / item / instance / form version)；
   - `fields` 用 `form_service._fields_of(session, version.id)`（**与 `load_instance_render_inputs` 同源**）；
   - `content` 用 **`revision.content_json`**（**快照**，不是 `data.content`）；
   - `meta` 与 `build_pdf_file_name` **复用** `load_instance_render_inputs` 的算法（**别抄第二份**；
     建议把该函数抽出一个「按 (instance, version, content) 组装 inputs」的内部函数，两处共用）；
   - 渲染走同一套：`build_form_docx_bytes` → `render_docx_to_pdf_bytes`，缓存走 `pdf_render_cache`
     （**新增 `RENDER_KIND_REVISION`**，key 至少覆盖 `revision_id` + `version_id` + `content` + `meta` + `manifest`）。
2. **`revision.content_json` 是聚合形态时**（`maintenance_item_id IS NULL` 的档案级 revision，PROJECT）：
   按实例分段渲染后再合并 —— **复用 `generate_pdf_for_revision` 的既有口径**，不要另写一套分段规则。
3. **端点**（`api/v1/endpoints/forms.py`，与既有 `/pdf/render` 并列）：
   ```text
   GET /archive-forms/revisions/{revision_id}/pdf/render    # inline
   ```
   （如需下载再加 `/pdf/download`，形态照抄 Phase 129 的两个端点。）
4. **权限**：复用**既有一族判据** —— 材料级 revision 走 `_assert_instance_visible` 同族；
   档案级走「本人 / 协作人 / 管理员」既有可见性。**不新造权限码**；前端只读后端下发的
   `can_preview`（Phase 100 §3 行级能力位），**不在前端重算**。

> ⚠️ **【实施定稿·更正】§3.1 第 2 条**：档案级聚合改为 **DOCX 级合并**，且**不复用** `generate_pdf_for_revision`（实测该函数是单材料写路径、无聚合逻辑）—— 理由与实现见 **§8.1**。

### 3.2 前端（`frontend/src/`）

- ⚠️ **`views/TaskCenterView.vue`（审核比对左栏）也要改数据源**：`buildOriginalMap()` 现在按
  `archive_version.form_instance_id` 配对 —— 改成**按材料/实例取「本轮修改之前的最后一份内容快照」**
  （后端应在比对接口里**直接下发**「原件 revision id」，别让前端自己猜）；左栏渲染改走同一个
  `render_revision_pdf`。判据见 §0.1 的验收 7/8。
- `components/ArchiveHistoryTab.vue`：把「预览」从「拉内容 → 字段级渲染」改为
  「调新端点 → 拿 PDF blob → 内联打开（`window.open(URL.createObjectURL(blob))`；参照
  `RichTextEditor`/`ArchiveEntryContent` 既有预览写法，别新造工具函数）」；
  带 **loading + 防连点**（并发闸在服务端，前端也要防重复点，形态照 Phase 129）。
- `api/forms.ts`：新增 `renderRevisionPdf(revisionId)`（`responseType: 'blob'`）。
- **按钮置灰判据不新造**：沿用现有 `has_content`（"有没有内容"）—— 没内容的版本仍然不给预览入口。

> ⚠️ **【实施定稿】本批不做** —— 与 §3.2 **互斥**（预览改成 PDF 后，字段级渲染器在预览路径上不再有消费者），理由与「未拍板的岔路」见 **§8.2**。

### 3.3 可选（**建议先做，或同批做**）

纯前端把**字段级渲染**做对：`rows` 渲染成**表格**（表头取 `archive_form_field.label`）、
`cells` 渲染成**矩阵表**、其余扁平字段照旧。零后端、**秒开**；解决「看不懂」，PDF 解决「看最终版式」。

---

## 4. 验收判据

1. **材料级** revision（维护档案 / 项目档案材料）：点预览 → 打开 **PDF**，是**表格**形态，不再是 `rows` 一坨；
2. **档案级**（聚合）revision：PDF 含**全部实例**分段（⚠️ **【实施定稿】更正**：老提交路径的产物是**每实例各一份 PDF**，不存在「一份含全部分段」的形态 —— 本判据只钉「分段齐全」）；
3. **权限**：协作人看**别人**的材料（`can_preview=false`）→ 预览按钮**不出**（现状不变），直调端点 → 403/404；
4. **不写存储**：新端点与 Phase 129 同款 —— **不落** `archive_file` / `archive_version` / `archive_form_pdf`，
   也不写存储对象，只进 Redis 缓存（用 `select count(*)` 前后比对证明）；
5. **缓存**：同版本连点第二次 → `cache_hit=true`（毫秒）；
6. **口径**：`docs/当前口径.md` / DR 体系按需补「历史版本渲染是**视图**、不是快照」的一句。

---

## 5. 边界（不做）

- **不改** `archive_revision` 的存储形态（`content_json` 仍是唯一真源）；
- **不重新引入**提交时生成 PDF（Phase 129 / DR-008 已废）；
- **不动** 材料清单里的「归档文件」链（`archive_version` 那条是另一条链）；
- 不做「历史版本 PDF 下载」除非用户点名要（先只做预览）。

---

## 6. 风险 / 注意

| 风险 | 说明 |
|---|---|
| **首次渲染 ~5s** | 历史版本往往连看好几个 → 前几次都要等；缓存命中后毫秒。前端**必须有 loading**，否则像卡死 |
| 渲染**很老**的版本 | 老版本可能对应的 **form version 已换代** → 字段规格与内容不匹配；`fields` 要按 **revision 当时的 form version** 取（⚠️ **【实施定稿】更正**：`ArchiveRevision` **无** `form_version_id` 列，且新数据 `pdf_version_id` 恒 `None`；口径 = `item.form_version_id` 优先 → 否则 `_active_version`，**并记 warn**） |
| 档案级聚合内容 | 分段规则**必须复用** `generate_pdf_for_revision`，别新写 |
| 端点命名 | 与既有 `/archive-forms/pdfs/{pdf_id}/download`、`/instances/{id}/pdf/render` 并存，注意路由顺序（静态段在前，见 `forms.py` 顶部注释） |

---

## 7. 铁律（本仓通用，照旧）

先文档后代码；改源码走**字节级/精确锚点** + `count == 1`；改完**换进程复核行尾**；
门禁 `node fe_gate.cjs`（前端四项，`vite build` **前台裸跑**）+ 后端 `ruff` / `pytest`；
**不擅自部署**；每批一个 commit，信息尾 `Agent: workbuddy`。

---

## 8. 开工前核对（交办断言 vs 实测，逐条）

> 交办单里的**结论**一律先回代码验一遍（不照抄）。实测 7 条：**4 条属实、1 条被证伪、2 条半对** ——
> 差异处**当场更正交办文本**，更正指针已就地插在 §3.1 / §3.3 / §4 / §6。

| # | 交办断言 | 实测 | 处置 |
|---|---|---|---|
| 1 | §1 历史预览 = **字段级渲染**（字段 / 内容两列），PROJECT 分支**不走** preview-ticket | ✅ 属实（`ArchiveHistoryTab.vue` 文件头 §5 注释亦写明） | — |
| 2 | §1 渲染积木已存在 | ✅ 全在：`build_form_docx_bytes` / `render_docx_to_pdf_bytes` / `pdf_render_cache` / `RENDER_KIND_INSTANCE` | — |
| 3 | §3.1.2 档案级聚合内容 → 「**复用 `generate_pdf_for_revision` 的既有口径**」分段后再合并 | ❌ **证伪**：该函数是**单材料写路径**（吃 `item` + `content`），**没有任何聚合 / 合并逻辑**；Phase 129 后**已无调用方**（保留在册仅供存量回溯）。本仓**不存在**「多实例合并成一份 PDF」的既有实现 —— 老提交路径 `_sync_form_pdf_to_archive` 对多实例是**每实例各出一份 `archive_version`** | 见 **§8.1**：改为 **DOCX 级合并**（零新依赖）；并删除「复用该函数」的措辞 |
| 4 | §4.2 档案级 PDF「含全部实例分段（**与老提交路径的产物形态一致**）」 | ❌ 后半句不成立：老路径产物是 **N 份独立 PDF**，从来没有「一份含全部分段」这种形态 | 判据收窄为「**分段齐全**」，不再声称与老路径同形 |
| 5 | §6 风险「`fields` 按 revision **当时的 form version** 取（revision 上有 `pdf_version_id` / 关联实例）」 | ⚠️ **半对**：`ArchiveRevision` **没有** `form_version_id` 列；且新数据 `pdf_version_id` **恒为 None**（Phase 129 / DR-008） | 沿用 `generate_pdf_for_revision` 既有口径：`item.form_version_id` 优先 → 否则 `_active_version`，**并记 warn**（不静默） |
| 6 | §3.1.3 端点落在 `forms.py`，路径 `/archive-forms/revisions/{revision_id}/pdf/render` | ✅ 可行：与**单段** catch-all `/archive-forms/{form_id}` **不冲突**（段数不同）；但该文件有「路由清单即契约」的测试 | 同批同步 `tests/test_form_engine.py::test_form_routes_registered`（paths 增 1 条 + `methods[i]` 下标整体后移） |
| 7 | §3.1.4 权限「复用**既有一族**判据，**不新造权限码**」 | ✅ `form:view` 四角色齐备（`bootstrap_data.py` 实测）；终判在服务层 | 路由层 `form:view`；服务层终判：材料级 `form_service._assert_instance_visible`、档案级 `archive_entry_service._archive_revision_read_ok`（**均为既有单一真源**） |

### 8.1 【实施定稿】§3.1.2 更正 —— 合并发生在 **DOCX** 层，不是 PDF 层

**为什么不走 PDF 层合并**（原交办的隐含方向）：
- `PyMuPDF(fitz)` **本机未安装、且不在 `requirements.txt`** —— 它是**可选**依赖
  （`conversion_engine.count_pages` 里 `ImportError` 降级）。走 fitz 合并 = 给生产镜像**新增依赖**；
  本批**不部署**（用户硬要求），新依赖**无法验证**，风险不可接受。
- DOCX 层合并**零新依赖**（`python-docx` 是硬依赖），且**只跑 1 次 `soffice`**（N 段先合并、后一次转换）；
  按 PDF 层合并要跑 **N 次** —— 每次 5.14s / 峰值 221MB（DR-008 实测），内存与耗时都不可接受。

**实现**：每段走**同一条** `build_form_docx_bytes(...)` 出 DOCX 字节 → 纯函数
`merge_docx_bytes(parts)`（深拷贝 body 元素、段间插分页符、跳过 `sectPr`）→ **一次**
`render_docx_to_pdf_bytes`。

### 8.2 【实施定稿】§3.3（纯前端把字段级渲染做对）**本批不做**

原因**不是**排期，而是**与 §3.2 互斥**：§3.2 把「预览」整条从「拉内容 → 字段级渲染（弹窗）」
改成「取 PDF → 新标签打开」⇒ **字段级渲染器在预览路径上不再有消费者**，改对它没有落点。

⚠️ 由此带出一个**交办单没拍板的岔路**（不自行选，收口时抛给用户）：

- **甲（本批落地）**：预览 = PDF（新标签打开）；字段级弹窗**整块退役**（连带「版本附件快照」文本一起消失）。
- **乙（未选）**：保留弹窗形态，**在弹窗内嵌 PDF** —— 那 §3.2 的交互要与 Phase 129 的
  `window.open` **不一致**（交办单 §2 明确要求「二者取与 Phase 129 **同一种**交互，别自创第二种」），
  且要新引一个内联 PDF 承载件。**两者不可同时满足**。

### 8.3 【实施更正】三处口径按实测钉死

1. **字段规格取"实例自己的 version"**（更正 §6 风险行）：材料级 revision 走
   `form_service._load_instance(instance_id)` → `fields = _fields_of(instance.version_id)`。
   理由：**内容快照与字段规格同源于该实例**（`instance.version_id` 自创建起不变），
   这是最不易错配的一对；`item.form_version_id` 只作**观测**，两者不一致时记
   `revision_render_version_warn`（不静默 —— 不一致往往意味着数据被人工改过）。
2. **路由层不加权限依赖**（更正 §8 第 7 条的"路由层 `form:view`"）：与**并列的既有端点**
   `GET /archive-forms/instances/{id}/pdf/render` 同款 —— 只挂 `get_current_principal`，
   **判定全在服务层**（材料级 `can_read_entry`、档案级 `_archive_revision_read_ok`）。
   理由：这两个判据是**数据范围**判据，不是"表格库读取"（`form:view`）语义；
   沿用既有一族、不新造权限码（与 §3.1.4 同题）。
3. **§3.2 的「`TaskCenterView.vue` 审核比对左栏也改数据源」本批未做**（用户裁决：
   "只做 PDF（§3.1+§3.2）"）：该项需要后端**新下发**「原件 revision id」契约
   （左栏现在按 `archive_version.form_instance_id` 配对，与 §0.1 实测的失效同因），
   属于一个新契约 + 一处新端点，**不属于"范围小"**，另起一批（134-B）单独立项核对。
   ⇒ 本批交付的是 §3.1 + §3.2 的 `ArchiveHistoryTab` 部分。

## 9. 落点（本批实际改动）

| 层 | 文件 | 改动 |
|---|---|---|
| 后端 | `app/services/form_pdf_service.py`（**CRLF**） | 新增 `RENDER_KIND_REVISION`；抽 `assemble_render_inputs`（`load_instance_render_inputs` 与 revision 渲染**共用**，单一真源）；新增 `merge_docx_bytes` / `revision_render_key` / `render_revision_pdf` |
| 后端 | `app/api/v1/endpoints/forms.py` | 新增 `GET /archive-forms/revisions/{revision_id}/pdf/render`（inline，StreamingResponse） |
| 后端 | `tests/test_form_engine.py` | 路由清单契约同步（+1 条路径、`methods[i]` 下标后移） |
| 后端 | `tests/test_phase134_revision_render.py`（新增） | a–f 断言（见 §10） |
| 前端 | `api/forms.ts`（**CRLF**） | 新增 `previewRevisionPdf(revisionId)`（Blob，形态照抄 `previewFormPdf`） |
| 前端 | `components/ArchiveHistoryTab.vue` | 「预览」改走新端点 → blob 内联打开；行级 loading + **防连点**；**退役**字段级预览弹窗及其专属状态 |
| 前端 | `components/ArchiveHistoryTab.spec.ts` | 预览类用例改写（弹窗 → PDF 通道） |
| 前端 | `phase87MaintenanceListParity.spec.ts` | 源码契约**反转**：`getArchiveRevision(...)` → `previewRevisionPdf(row.revision_id)` |
| 文档 | 本文、`docs/api.md`、`docs/frontend.md`、`docs/当前口径.md` | 见 §12 |

**明确不改**：`archive_revision` 存储形态 / 提交期 PDF（DR-008 已废）/ `archive_version` 归档文件链 /
权限码 / 数据库（**无迁移、无新列**）。

## 10. 测试清单（a–f，正反成对）

| 断言 | 内容 |
|---|---|
| **a** 材料级 revision → 单段渲染，内容取自 **revision 自己的** `content_json`（不是当前 `archive_form_data`） | 反例：内容与当前数据不同时，产物必须跟着 revision 变 |
| **b** 档案级（聚合）revision → **分段齐全**且**顺序与 `archive_aggregate_content` 同序** | 正：N 段都在；反：段数 == key 数 |
| **c** 缓存：同 revision 第二次 → `cache_hit=True`、**不再跑转换** | 反：改了 content / version / meta / manifest → **必须重渲**（key 覆盖齐全） |
| **d** **不写任何表**：`archive_file` / `archive_version` / `archive_form_pdf` 前后 count 不变；不写存储对象 | — |
| **e** 权限：材料级不可读 → 403；档案级超出范围 → 403；revision 不存在 / 不属于该类型 → 404 | 反：可读 → 200（不误拒） |
| **f** 反向守卫：新的读路径**不得**复用写路径（源码审查：`render_revision_pdf` 里不出现 `archive_version` 落库调用） | — |

**前端**：预览 → 调 `previewRevisionPdf(revision_id)`（行为）；渲染中连点 → 只调一次（防连点）；
`has_content=false` → 按钮仍禁用、**不发请求**；源码审查：**不再**出现字段级渲染器与 `/revisions` 详情拉取。

## 11. 与 DR-008 的关系（**不新开 DR**）

本批与 Phase 129 / DR-008 是**同一条原则**（「归档件」= 渲染出来的**视图**，不是落库的快照文件），
区别只在**内容来源**：DR-008 用「当前内容」，本批用「**该版本的内容快照**（`archive_revision.content_json`）」。
**无契约冲突** ⇒ 不写新 DR；只在《当前口径》补一句（见 §12），并把不变式继续沿用（缓存 key 覆盖全部渲染输入）。

## 12. 门禁实值 / 文档同步（收口实填）

- **后端**：`ruff check app tests` → **All checks passed**；`mypy app` → **14 errors（与基线逐条一致，
  全在未改动的旧代码行：`task_service` 5 / `archive_entry_service` 1 / `archive_service` 2 /
  `form_pdf_service` 3（第 1200、1204 行的旧 `generate_pdf` 段）/ `review_grants` 3）** → 零新增；
  全量 `pytest` → **9 failed / 2209 passed / 10 skipped**（9 条全为 `ConnectionRefused`：本机无 PostgreSQL，
  与基线同；passed 由基线 2195 **+14** = 本批新增文件 `tests/test_phase134_revision_render.py` **14 passed**）。
- **前端**：`node fe_gate.cjs` → `tsc exit=0` / `lint exit=0`（3 条**存量** warning，均在
  `ArchiveOverviewTab.vue`）；本批两个 spec 单独跑 **2 文件全过**（`ArchiveHistoryTab.spec.ts` 20 例 +
  `phase87MaintenanceListParity.spec.ts` 18 例）。
- **`vite build`**：✓ **2453 modules · 17.88s**（`--outDir ../.tams_build134`，产物用后即删）。
  ⚠️ 跑法说明：直接 `vite build` 会卡在 `rendering chunks`（`frontend/dist` 目录锁 → **已知间歇**，
  见 `phase130 §275`），**换 `--outDir` 即通**；临时 outDir 必须放在 `frontend/` **之外**，
  否则会被 `eslint .` 当源码扫（本轮踩过：放 `frontend/.build134` → `lint exit=1`）。
- **vitest 全量**：83 文件 / 799 例 → **798 passed / 1 failed**。唯一失败
  `src/components/RichTextEditor.spec.ts:447`（期望段落组 `['align','indent','lineHeight']`）
  **非本批文件**：根因是工作区里**未提交**的工具栏改动（`utils/tiptapToolbar.ts` 多出 `firstLine` 段）
  与旧 spec 不同步 —— 本批**未触碰**这三个文件，也未把它们纳入提交。
- **行尾复核**（改完换进程按字节核）：`form_pdf_service.py` CRLF（2292 CRLF / 0 bareLF）、
  `api/forms.ts` CRLF（458 / 0）、`api.md`/`frontend.md`/`README.md` **CRLF+BOM**、
  其余改动文件 LF（`forms.py` / `test_form_engine.py` / `ArchiveHistoryTab.vue` / 两个 spec /
  `当前口径.md` / 本文）。
- **文档**：`docs/api.md`（新端点行 + 计数 `archive-forms 23 → 24`、`合计 275 → 276`）、
  `docs/frontend.md`（§9.1 追加 Phase 134 增量）、`docs/当前口径.md`（一句口径：
  历史版本预览**同样是视图**）、`docs/README.md`（索引状态 交办·待实施 → **已实施**）。
- **不新开 DR**（见 §11）：本批与 DR-008 同一条原则，只补一句口径。
