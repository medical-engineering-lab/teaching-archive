# Phase 100：协作人确认 / 取消确认、填报中下载限制、材料可见性、整档 ZIP

> 状态：**已实施 · 门禁全绿 · 未部署**（无新增迁移、未执行任何 `--apply` / `--cleanup`、未改生产数据）
> 前置：Phase 99 §10（assignment 接棒唯一约束热修）—— **本轮已复核在场，未重做**，见 §0.1。

本阶段把「项目档案协作人」这条线收成一个闭环：**确认 → 锁自己 → 整档提交**，
并给出唯一一条退路 **取消确认**（回收自己材料的编辑 / 删除权）。
同时补齐两件一直缺失的档案级能力：**填报中禁止整档下载**、**整档打包下载（ZIP）**。

---

## §0 口径总表

### §0.1 前置复核：assignment 接棒唯一约束（Phase 99 §10，本轮**未改**）

删「挂着配置的材料」时，先 `_find_assignment_successor` 找接棒材料 →
**捕获局部 `assignment_id`** → `with_for_update` 锁原材料行与配置行 →
**先把原材料 `assignment_id` 置 `None` 并 `flush()` 释放唯一键** →
再给后继材料占用 + 同步 `year` / `term` / `deadline` → 二次 `flush()`；审计用局部变量。
拆两步 `flush` 是硬约束（同一 flush 里两行同值会撞 `uq_maintenance_item_assignment`）。
回归在 `tests/test_phase99_assignment_transfer_hotfix.py`（12 条，本轮复跑仍绿）。

### §0.2 权限口径（本轮最终版）

| 场景 | 自己的材料 | 别人的材料 |
| --- | --- | --- |
| 项目档案 · 协作人**未确认** | 可编辑 / 可删除；可预览 / 可下载 | 只显示**材料名 / 编号 / 状态**（能力位全 false，实例 403） |
| 项目档案 · 协作人**已确认** | **不可编辑 / 不可删除**（`readonly_reason=member_confirmed`）；**仍可预览 / 可下载** | 同上（只显示三列） |
| 项目档案 · **取消确认后** | 回到「未确认」档：`member.status=draft`，自己的 `ready` 材料回 `draft`，编辑 / 删除恢复 | 同上 |
| 项目档案 · **负责人** | 可预览 / 可下载协作人材料；**不可编辑 / 不可删除**；**不参与确认**（无「确认 / 取消确认」入口） | — |
| 维护档案 · `draft` / `rejected` | 本人材料可编辑 / 可删除（**不看材料自身 status**，只读档案状态 + `item.user_id`） | — |
| 维护档案 · 已归档 | 走 amend 两段式（Phase 78 / 97 / 98 口径不变） | — |

整档下载（列表行「下载」/ 批量 / 详情）：

| 档案状态 | 整档下载 |
| --- | --- |
| `draft` / `rejected`（填报中 / 已退回） | **禁止**（403 + 「档案处于填报中…」） |
| `submitted` / `archived` / `void` | 放行（再由 `can_download()` 判数据范围） |

> ⚠️ 「整档下载」被禁 **不等于** 逐材料预览 / 下载被禁：协作人在填报中仍可下载**自己**的材料。

---

## §1 取消确认（协作人）

### §1.1 服务层

`maintenance_chain_service.unconfirm_project_member(session, *, principal, archive_id, member_id, meta)`
—— 与 `mark_member_ready()` **严格对称**（同样是「本人对自己那部分」的操作）：

1. 成员必须存在、属于本档案、`role == "CONTRIBUTOR"`、`user_id == 当前人`（否则 404 / 403 / 400）；
2. 档案必须 `draft` / `rejected`（`submitted` / `archived` 后不可自行取消）→ 400；
3. 成员必须 `ready`（没确认过就没有可取消的东西）→ 400；
4. 自己名下、`assigned_scope` 覆盖、`status == "ready"` 的材料 → 退回 `draft` + 清 `submitted_at`；
5. `member.status = "draft"`；
6. 审计 `member_unconfirm`（`detail.item_count` = 回退条数）+ 推任务中心事件（`action="draft"`）。

返回 `{archive_id, member_id, status, item_count}`。

### §1.2 端点

`POST /maintenance/projects/{archive_id}/members/{member_id}/unconfirm`
（`app/api/v1/endpoints/maintenance.py`，依赖 `_self_edit`）。

### §1.3 能力位（与 §1.1 同源，堵「按钮能点、一点 400」）

`_archive_capabilities()` 新增：

- `can_unconfirm_member: bool` —— 项目档案 + 本人是 CONTRIBUTOR + 成员 `ready` + 档案 `draft` / `rejected`；
- `unconfirm_member_id: int | None` —— 后端下发，前端**禁止**自己拼；
- `unconfirm_blocked_reason: str | None` —— 只在「已确认但状态不允许」时下发（前端置灰 + tooltip）。

实现用 **`session.scalar`**（不是 `session.execute`）—— 与既有 `confirm_member_id` 同款，
保持与「只实现 `scalar`」的轻量假 session 单测兼容。

---

## §2 确认后锁自己

`archive_entry_service` 新增**唯一身份读数**：

```python
async def project_member_read_scope(session, principal, archive) -> tuple[str | None, bool]
```

- `member_role`：`"OWNER"` / `"CONTRIBUTOR"` / `None`（非成员或非项目档案）；
- `member_confirmed`：**仅** `CONTRIBUTOR` 且 `status == "ready"` 时为真；
- **非项目档案零查询早退**（维护档案没有 `archive_member`）；**手工建档**自 Phase 136 起是真 `PROJECT` 且有 OWNER 行，走本查询（见 [phase136-manual-archive-owner-member.md](phase136-manual-archive-owner-member.md)）。

该读数下传（关键字参数 `member_confirmed=`）到三处：

| 函数 | 已确认 + 自己材料 |
| --- | --- |
| `can_edit_maintenance_material` | `(False, READONLY_MEMBER_CONFIRMED)`（`"member_confirmed"`） |
| `material_delete_mode` / `delete_mode_for_entry` | `deny` |
| `can_delete_maintenance_material` / `_delete_capability` | `False` |

闸门位置：`is_super` **之后**、各管理档**之前** —— 超管不受限；
且都带 `is_project_archive(archive)` 与 `item.user_id == principal.user_id` 两个限定，
**不会**误伤维护档案与别人的材料。

---

## §3 协作人不得看别人的材料

### §3.1 材料清单（`_entry_reads`）

一次 `project_member_read_scope()` 查询，循环内复用：

```python
_row_readable          = can_read_entry(...) or _member_role is not None
_other_member_material = _is_contributor and item.user_id != principal.user_id

"can_edit":   False if _other_member_material else can_edit_entry(item) and writable and state_editable
"can_delete": False if _other_member_material else _delete_capability(..., member_confirmed=...)
"delete_mode":MATERIAL_DELETE_DENY if _other_member_material else delete_mode_for_entry(...)
"can_preview": bool(_row_readable and not _other_member_material)
"can_download":bool(_row_readable and not _other_member_material)
"readonly_reason": "member_scope"（别人）/ "member_confirmed"（自己已确认）
```

**列表行照常返回**（材料名 / 编号 / 状态 / 归属人三列仍在），只是内容类能力位全关。

### §3.2 表格实例 / 预览 / 版本

- `form_service._assert_instance_visible`（PROJECT 分支、**读路径**）：
  协作人 + `instance.member_user_id != 当前人` → **403**（「协作人只能查看自己负责的表格」）；
- `preview_service._assert_member_can_see_version` / `_assert_file_not_other_material`：
  协作人看别人材料的版本 / 附件（ticket 或直连）→ 403；
  `_archive_and_version()` 与 `stream_content()` 非 inline 路径都接了这道闸。

> **推翻 Phase 82**：旧口径「协作人可读别人的表」作废（`test_phase82` 已改写为断言 403）。

### §3.3 负责人

负责人（OWNER）**不受** §3.1 短路影响：`_is_contributor` 为 False →
协作人的材料对负责人照常 `can_preview` / `can_download` 为真；
但 `can_delete` / `delete_mode` 仍由 `_delete_capability` / `material_delete_mode` 裁决
（负责人**不能**删协作人材料，Phase 99 §3 口径不动）。

---

## §4 填报中禁止整档下载

`archive_service` 新增：

```python
_DOWNLOAD_BLOCKED_STATUSES = (DRAFT, REJECTED)
def download_blocked_reason(archive) -> str | None      # 纯函数，被挡返回 "download_while_filling"
async def can_download_archive(session, *, principal, archive) -> tuple[bool, str | None]
```

`can_download_archive()` = **状态闸**（`draft` / `rejected` → 「档案处于填报中，暂不可整档下载；请等提交归档后再下载」）
+ `can_download()` 数据范围闸（不通过 → 「无权下载该档案」）。

三处**同源**：

1. `GET /archives/{id}/download`（`download_target`）；
2. `POST /archives/batch-download`（`build_batch_zip`，被挡的档案进 `skipped` 并带原因）；
3. `GET /archives/{archive_id}/bundle-download`（§5）。

`_archive_capabilities()` 下发的 `can_download` / `download_blocked_reason` **复用已装配的 `ctx`**
（**不**二次调用 `_context_for()`）—— 否则会把大量「轻量假 session」的档案级能力位单测一次性打挂。

前端：列表行「下载」按钮 `:disabled="archiveDownloadBlocked(row)"` + `onDownload` 内再兜底一次
（`draft` / `rejected` → 提示并 return）。

---

## §5 整档打包下载（ZIP）

`preview_service.build_archive_bundle_zip(session, *, principal, archive_id) -> (bytes, filename)`，
端点 `GET /archives/{archive_id}/bundle-download`（`application/zip` + RFC 5987 文件名）。

目录结构：

```
{archive_no}_{archive_name}/
  manifest.json
  负责人_{姓名}/{材料名}/current.pdf, attachments/{附件名}
  协作人_{姓名}/{材料名}/current.pdf, attachments/{附件名}
```

- **负责人第一组**，协作人按姓名（`zh` 无关，用 `localeCompare` 无关的字符串序）排序，
  同组内按材料 `id` 升序；
- **只含当前归档版本**（每条材料最新 `submit` 版本的 PDF）与**当前附件**
  （`archive_form_attachment.deleted_at IS NULL`）；历史版本一律排除；
- 缺失文件写进 `manifest.missing[]`（`{material_id, kind, reason}`），**不阻断**其它文件；
- 名字冲突用 `_unique()` 加 `_1` / `_2` 后缀；
- 第 1 关 = `can_download_archive()`（§4 同源）；写 `OperationType.DOWNLOAD` 审计
  （`target_type="archive_bundle"`，`detail = {action, files, missing, groups}`）。

`manifest.json` 字段：`archive_id / archive_no / archive_name / archive_type / status /
generated_at / groups[] / missing[]`；
`groups[] = {member_user_id, group, materials[]}`，
`materials[] = {material_id, title, entry_no, status, current_pdf, attachments[]}`。

前端 `api/archives.downloadArchiveBundle(archiveId, fallbackName)`（`responseType: 'blob'`，
文件名取 `Content-Disposition`，回退 `archive-{id}.zip`）。
**旧的下单个当前版本文件**（`downloadArchive`）在列表行已不再使用。

---

## §6 材料清单按提交人分组

`ArchiveEntryContent.vue` 的表格数据源由 `entries` 改为 `displayEntries`：

- 非项目档案（无 `archive_member`）→ **原样返回**后端顺序（学年 / 学期 / id），不引入排序抖动；
- 项目档案 → 负责人（`role === 'OWNER'` 的成员）第一组 → 同组按姓名 → 组内按 `entry_id`。

行级按钮改读后端能力位（未下发按 `true` 兜底，兼容旧响应 / 维护档案）：

```ts
function canPreviewRow(row) { return row.can_preview !== false }
function canDownloadRow(row) { return row.can_download !== false }
```

---

## §7 测试

后端新增 `backend/tests/test_phase100_member_scope_and_bundle.py`（**41 条**）：

- §1 身份读数矩阵（6 组参数化）+ 非项目档案零查询；
- §2 已确认锁编辑 / 锁删除 / 超管豁免 / 维护档案不生效 / 别人材料不变；
- §3 `_entry_reads` 两行能力位（自己：锁编辑删除但可预览下载；别人：只留元数据）
  + `_assert_instance_visible` 读路径 403；
- §1 取消确认服务层 6 组（正例 / 非本人 403 / 负责人 400 / 状态 400 ×2 / 成员 400 / 不存在 404）
  + 能力位 3 组；
- §4 `download_blocked_reason` 状态矩阵 + `can_download_archive` 三态 + 能力位同源；
- §5 ZIP 结构（分组顺序、只含当前版本 / 当前附件、缺失进 manifest 不阻断）+ 填报中 403；
- §7 端点装配（源码级）。

**改写（因 Phase 100 口径推进）**：

| 文件 | 改动 |
| --- | --- |
| `test_phase82_project_archive_parity.py` | `test_contributor_can_read_other_members_instance` → 改名 `..._cannot_...` 并断言 403 |
| `test_phase83_amend_submit.py` | 能力位用例的 `ctx` 换成**真实** `ArchiveAccessContext`（下载位要看 uploader / responsible） |
| `test_phase90_delete_and_review_scope.py` | `can_delete` 装配 needle 随 `_other_member_material` 短路更新 |
| `test_phase91_submit_gate_and_member_columns.py` | `_entry_reads_session` 队列前置一格「成员身份」 |
| `test_phase92_material_instance_message.py` | `_QueueSession` scalar 队列 +1（取消确认入口） |
| `test_phase92_project_form_entries.py` | 同上，且维护档案用例用 `with_member_scope=False`（该查询只对项目档案发生） |
| `test_phase97_material_delete_review.py` | `delete_mode` 装配 needle 同上更新 |

前端新增 `frontend/src/phase100MemberScopeAndBundle.spec.ts`（14 条）。

---

## §8 门禁实值（2026-10-09）

| 门禁 | 实值 |
| --- | --- |
| `ruff check app tests scripts` | 全绿 |
| `mypy app` | **16 errors / 6 files**（与基线一致，**零新增**） |
| `pytest -q -p no:warnings` | **1634 passed · 9 环境红 · 10 skipped**（9 条全是 `ConnectionRefusedError` / `WinError 1225`） |
| `node fe_gate.cjs tsc` | exit 0 |
| `node fe_gate.cjs lint` | exit 0 |
| `node fe_gate.cjs vitest` | **71 files · 600 passed** |
| Vite `build` | OK（`emptyOutDir:false` 临时脚本，用完即删） |

`alembic` 单头仍为 **0056**（本阶段无迁移）。

---

## §9 未做 / 边界

- **未部署**：本轮只到「门禁全绿 + 停下汇报」。
- 未执行任何 `scripts/*.py --apply` / `--cleanup`，未改任何生产数据。
- 未新增迁移（无需改 `bootstrap_data` 权限面）。
- **负责人编辑协作人材料仍未收窄**（Phase 99 §9.1 的已知边界延续，本轮未动）。
- `ArchiveFileVersions.vue`（Phase 92 §2）的下载入口**未**接 §3.2 的协作人版本闸；
  协作人目前仍可经该只读区块下载**自己**材料的版本（预期行为），
  但**别人**材料的版本入口依赖 `getArchive().versions` 的内容过滤，属后续收口项。
- 「整档下载」的**列表页之外**入口（若有第三方页面直接调旧 `downloadArchive`）未全部排查。
- 归档后「取消确认」不可用（设计如此）：档案已提交 / 已归档后，协作人的编辑权由 amend 链管理。
