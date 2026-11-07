# Phase 204：剩余档案整改执行方案

> 状态：方案，待实施。
> 面向对象：WorkBuddy。
> 用途：把当前剩余工作拆成独立批次，按优先级实施、分别提交、分别验收。
> 本方案依赖并引用 Phase 201 / 202 / 203，不重复复制其全部细节。

## 〇、审阅修正（2026-10-23 21:20，用户逐条确认）

实施前对方案做的四处口径修正，**以下文修正后的写法为准**：

| # | 原写法 | 修正后 | 依据 |
|---|---|---|---|
| 1 | A：`archive.status = archived`（硬编码） | `archive.status = str(archive.prev_status or ArchiveStatus.ARCHIVED)`，且必须在 `_sync_project_items_status()` **之前** | 申请删除时 `prev_status` 冻结的是「申请前状态」（`archive_service.py:4399`）；草稿申请删除时硬编码 `archived` 会把档案写错 |
| 2 | B：新建「整档至少留一份」守卫 | **不新建**，直接复用 `_ensure_not_last_material()`（它本来就是整档口径：`archive_id = X AND status != 'cancelled'`） | `archive_entry_service.py:2239`；它已被 `maintenance_chain_service:1294` 当单一真源复用 |
| 3 | D：`DELETED` 只在「归档后修改」轮次成立 | `cancelled + prev_status 非空` 的判定**提到 `round_id is None` 之前**；非 amend 审核也返回 `change_type=DELETED`；前端删除块对所有审核类型生效 | `classify_review_change` 现状 `round_id is None` 直接返回 `UNCHANGED`（`:5460`）；B 落地后「非修改轮次删材料」会变成常态 |
| 4 | E：档案 284 由审核人重点「退回」 | **284 已不是待审核状态**（11:46:57 已 `approve` 并软删除），改为由 A 的修复脚本直接修 `status`，不再等人工退回 | 线上审计 |

其余不变：C 的能力下线范围已确认（文件版本预览 / 下载 / 删除 / 转换重试一起退出 UI，验收必须显式写明「此后没有 UI 入口」）。

## 一、当前基线

已完成并部署：

- Phase 198：来源筛选统一；
- Phase 200 第 1 步：审核退回状态机；
- Phase 200 2A：取消 `rejected` 档案状态、通知文案分流；
- Phase 200 2B：新标签页认证启动顺序；
- Phase 200 2C / 2C.1：整档 ZIP 目录与 current_version 去重。

当前工作区干净。

尚未完成：

1. 删除审核通过后档案状态未改成 `archived`；
2. Phase 203：材料删除改为整档保留；
3. Phase 201：历史记录内容版本 PDF 对比；
4. Phase 202：审核弹窗明确标识被删除材料；
5. 线上人工验收与存量数据修复。

## 二、批次 A（P0）：修复删除审核通过后的状态不一致

### 2.1 现象

线上档案 284：

```text
status = submitted
review_kind = 空
deleted_at = 非空
prev_status = archived
```

说明删除审核已经通过并软删除，但状态仍停在 `submitted`。

当前 `review_archive()` 的删除通过分支只清了 `review_kind` / `review_submitter_id`，随后直接 soft delete，没有先把 `status` 设为 `archived`。

### 2.2 代码修正

在删除审核通过分支（`archive_service.py:3821` 起）：

```python
archive.status = str(archive.prev_status or ArchiveStatus.ARCHIVED)
archive.review_kind = None
archive.review_submitter_id = None
archive.updated_at = now
await session.flush()
await archive_repository.soft_delete(session, archive, when=now)
```

三条约束：

1. **不用硬编码 `archived`** —— 用 `prev_status`，草稿 / 待提交状态下申请删除也能落对；
2. **必须在 `_sync_project_items_status()` 之前**（该调用在同函数 `:3846`）：它的映射是
   `SUBMITTED → "submitted"`、`ARCHIVED → "archived"`，现在因为档案停在 `submitted`，
   **材料也被一起同步成 `submitted`** —— 现象是「档案已删除、材料却显示审核中」。
   状态提前落对，材料就跟着落对，不需要在同步器里加特判；
3. `prev_status` **不清空**（`restore_archive` 靠它还原，见 `archive_service.py:4550`）。

同时确认：

- 恢复后状态回到 `archived`（既有 `restore` 已按 `prev_status` 还原，无需改动）；
- 审计 detail 的 `status`（`:3908`）与 `to_status`（`:3897`）都取 `archive.status`，
  状态改对即自动对齐，**不需要额外改审计代码**。

### 2.3 测试

新增：

1. 删除申请 approve 后：
   - `deleted_at` 非空；
   - `status = prev_status`（本例 `archived`）；
   - `review_kind=None`；
   - `review_submitter_id=None`；
   - `prev_status` 仍为 `archived`（供恢复用，**不清空**）；
2. `prev_status='draft'` 的档案被 approve 删除后 `status='draft'`（证明没有硬编码）；
3. `prev_status` 为空时回落 `archived`；
4. 项目档案 approve 删除后，其材料状态被同步为 `archived`（不再停在 `submitted`）；
5. restore 后：`deleted_at=None`、`status=archived`；
6. 审核审计中 `status` / `to_status` 为 `archived`。

### 2.4 存量修复脚本

> **档案 284 现状（2026-10-23 21:46 审计确认）**：`status=submitted`、`review_kind=空`、
> `deleted_at=非空`、`prev_status=archived`，11:46:57 已 `approve` 并软删除。
> **它已不是待审核状态，不能再点「退回」** —— 由本脚本直接修成
> `status=archived`（`deleted_at` 保持非空）。

新增：

```text
backend/scripts/repair_inconsistent_soft_deleted_archives.py
```

参数：

```text
--dry-run            # 默认：只打印 id / status / prev_status / deleted_at
--write              # 真写库
--archive-id ...     # 可重复；限定范围（如 --archive-id 284）
--backup ...         # 可选：本次备份路径，写进审计便于追溯
```

只处理：

```text
deleted_at IS NOT NULL
AND status = 'submitted'
AND review_kind IS NULL
AND prev_status IS NOT NULL
```

行为：

- `status = prev_status`；
- 不恢复 `deleted_at`；
- 不修改材料、文件、配置；
- 写审计 `soft_deleted_archive_status_repaired`（detail 含 before/after 与 backup）。

先 `--dry-run --archive-id 284` 核对 `id/status/prev_status/deleted_at`，再 `--write`。

## 三、批次 B（P0）：Phase 203 材料删除改为整档保留

按 `docs/phase203-material-delete-global-retention.md` 实施。

### 3.1 唯一保留规则

```text
同一档案删除后至少剩 1 份 status != cancelled 的材料
```

负责人、协作人、用户 ID、form_id 不参与保留判断。

> ⚠️ **本规则已经实现，不要新建第二份守卫**：`_ensure_not_last_material()`
> （`archive_entry_service.py:2239`）统计的就是 `archive_id = X AND status != 'cancelled'`，
> 且已被 `maintenance_chain_service:1294` 当**单一真源**复用。B 批次**只改**
> 维护配置承载逻辑，判据一行都不动。

### 3.2 维护配置

删除材料时：

```text
有 assignment_id
→ 有同人同表 successor：转移配置（_transfer_assignment_to_successor 保留现有转移段）
→ 无 successor：assignment.status = 'cancelled' + 审计 assignment_cancelled_material_deleted
→ 然后删除材料
```

不允许再以“唯一承载”为由阻断删除。

改动点（`_transfer_assignment_to_successor`，`archive_entry_service.py:652`）：

- 删掉 `:694-698` 的 `raise bad_request("该材料是维护配置的唯一承载…")`；
- 改为：锁配置行（`with_for_update`）→ `status='cancelled'` → flush →
  审计 `assignment_cancelled_material_deleted` → 返回 `None`；
- 审计 detail 六项：`assignment_id` / `material_id` / `archive_id` /
  `owner_user_id` / `owner_name` / `form_id`，外加 `reason="material_deleted_without_successor"`；
- 转移分支（唯一键先释放再占用）**原样保留**，不要动顺序 —— 那是 Phase 99 §10 的契约。

### 3.3 最后一份

只剩一份有效材料时：

- 删除材料接口返回 400（复用既有守卫，文案统一为
  `该档案只剩一份材料，不能删除；如需清空，请删除整个档案`）；
- 前端按钮提前置灰并显示原因。

> 现有文案是「…如需清空，请先作废/停用整个档案」。本次统一为「请删除整个档案」，
> 与产品口径一致；注意该守卫被 `maintenance_chain_service` 的「撤销配置」复用，
> 若要保留两套文案必须加参数，**不要复制判据**。

### 3.4 审核通过 purge

- 无 successor 时取消配置并继续真删（改完 `_transfer_assignment_to_successor` 后自动成立）；
- 不得再出现 `amend_purge_material_skipped` 后仍返回成功；
- 若因最后一份被阻断，必须回传 blocked，不得假成功。

落地方式（`purge_amend_cancelled_materials`，`archive_entry_service.py:2420`）：
返回值仍是 `int`（不破坏既有调用方与测试），新增**可选出参**
`blocked: list[dict[str, Any]] | None = None`：单条 `BusinessError` →
`blocked.append({"entry_id": …, "reason": …})` + 日志 `amend_purge_material_blocked`。
两个调用方（`archive_service.py:3414` / `:3431`）传入列表，并写进
`sync_detail["entries_purge_blocked"]`，审核响应里能直接看到「哪条没删掉、为什么」。

### 3.5 存量卡住材料

当前：

```text
archive 263 / item 308
archive 284 / item 372
archive 285 / item 374
```

修复脚本：

```text
backend/scripts/repair_stuck_cancelled_materials.py
```

要求：

- 先算档案有效材料数，至少留 1 份才允许清理；
- 无 successor 的 assignment 置 cancelled；
- 真删 cancelled 材料；
- 写审计；
- 默认 dry-run。

## 四、批次 C（P1）：Phase 201 历史记录内容版本 PDF 对比

按 `docs/phase201-history-content-version-pdf-compare.md` 实施。

核心：

- 删除“管理文件版本”；
- 删除文件版本对比；
- 历史记录对比改为内容版本；
- A/B 分别取 `revision_id`；
- 调 `fetchRevisionPdfBlob(revisionId)`；
- 双栏 PDF；
- 删除字段差异表。

新增：

```text
frontend/src/components/RevisionPdfCompareDialog.vue
```

不新增后端接口（`GET /archive-forms/revisions/{revision_id}/pdf/render` 与
`fetchRevisionPdfBlob` 均已存在）。

> ⚠️ **能力回收要说清**：`ArchiveHistoryTab.vue:683-778` 那个「管理文件版本」弹窗同时挂着
> 文件版本**预览 / 下载 / 删除 / 转换重试**四个能力（`:752-769`），本次一并退出 UI。
> 上线验收必须显式写明：「此后删错归档版本没有 UI 入口，只能走脚本/运维」，
> 避免上线后被当成 bug 报回来。

## 五、批次 D（P1）：Phase 202 审核弹窗标识被删除材料

按 `docs/phase202-review-deleted-material-identification.md` 实施。

### 5.1 判定放宽（本轮修正）

现状：`classify_review_change()`（`archive_entry_service.py:5444`）在 `round_id is None`
时**直接返回 `UNCHANGED`**，即 `DELETED` 只在「归档后修改」轮次成立。
但 B 批次落地后，「非修改轮次删材料」会变成常态（先删再提交），
此时被删材料会以「`UNCHANGED` + `cancelled`」混在正常材料里 —— 审核人照样看不出。

改为：

```text
1. cancelled + prev_status 非空 → DELETED     ← 提到最前，不再依赖 round_id
2. item.amend_round_id == round_id → ADDED
3. 最后一条 revision 晚于本轮起点 → MODIFIED
4. 其余 → UNCHANGED
```

`DELETED` 判定必须放在 `round_id is None` 那个早退**之前**（早退只拦 ADDED / MODIFIED）。
既有测试里「非 amend 轮次一律 `UNCHANGED`」的断言要按新口径改写。

### 5.2 前端

- 删除材料区块对**所有审核类型**生效，不再只受 `isAmendReview` 控制
  （`TaskCenterView.vue:1107` 的 `v-if="isAmendReview && …"` 要拆）；
- 单独显示「本次删除材料（N）」；
- 展示材料名、编号、归属人、原表、版本；
- 表单名只放「原表」字段；
- 摘要中的删除数量可定位到删除块。

### 5.3 后端 DTO

后端 DTO 新增：

```text
entry_no
owner_user_id
owner_name
owner_role
prev_status
material_display_name
```

均在 `list_review_materials()`（`archive_entry_service.py:5473`）的返回字典里补；
`entry_no` / `prev_status` 模型已有 → **零数据库迁移**。
`material_display_name` = `title → 原表名 → 文件名 → 材料#id` 的**后端**判定结果，
前端不再自己拼兜底串（`TaskCenterView.vue:659` 那句 `title || form_name || …` 退役）。

## 六、批次 E：线上人工验收

### 6.1 删除审核状态

> **284 不再走人工退回**：它已在 11:46:57 被 approve 并软删除，只剩状态写错。

- 档案 284 由 A 的修复脚本修完后：
  - 软删除保留（`deleted_at` 非空）；
  - `status=archived`；
  - 不再显示「审核中」。
- 新建一个删除申请并 approve：
  - 同样落到 `prev_status + deleted_at`（本例 `archived`）。
- 抽查：该档案下的材料状态是 `archived`，不是 `submitted`。

### 6.2 材料删除

- 263 / 284 / 285 卡住材料被清理；
- 每个档案至少保留 1 份有效材料；
- 不再出现“审核通过但材料仍显示已删除”。

### 6.3 新标签页

- 点击“查看档案”直接进入材料清单；
- 不跳登录；
- Refresh Cookie 失效时才跳登录。

### 6.4 来源筛选

- 手工上传 → 0；
- 维护生成 → 实际维护档案数；
- 项目生成 → 实际项目档案数；
- 导出与列表一致。

### 6.5 整档 ZIP

档案 285：

- 三份材料 PDF；
- `manifest.json`；
- 没有第二份王海峰 PDF；
- 没有 `档案文件/`。

## 七、提交拆分

```text
fix(archive): persist pre-delete status before approved deletion      ← A 代码
chore(scripts): repair soft-deleted archives stuck in submitted        ← A 修复脚本（可并入 A）
fix(archive): cancel assignment instead of blocking material deletion  ← B 代码
chore(scripts): purge stuck cancelled materials                        ← B 修复脚本（可并入 B）
feat(ui): compare content-revision PDFs in archive history             ← C
feat(ui): identify deleted materials in review dialog                  ← D
```

每一批：

1. 先补失败测试；
2. 改代码；
3. 跑定向测试；
4. 跑全量对应侧门禁；
5. 单独提交；
6. 停下汇报，不擅自部署。

## 八、实施顺序

1. **A：删除审核状态修复**（含 284 修复脚本）；
2. **B：Phase 203 材料删除规则 + 存量卡住修复**；
3. **C：Phase 201 内容版本 PDF 对比**；
4. **D：Phase 202 审核被删材料标识**（判定放宽见 §5.1，依赖 B 已上线）；
5. **E：统一部署与人工验收**。

A、B 是后端 P0，应优先。
C、D 是前端体验，可并行开发但分别提交。
**D 建议排在 B 之后**：B 让「非修改轮次删材料」成为常态，D 的放宽判定才有真实场景可验。

## 九、明确禁止

1. 不允许把 `deleted_at` 非空当作可以忽略 `status` 的理由；
2. 不允许删除最后一份有效材料；
3. 不允许保留“同人同表必须有接棒材料”的硬阻断；
4. 不允许继续静默跳过配置取消；
5. 不允许历史对比继续使用文件版本；
6. 不允许审核弹窗继续用表单名代替材料名；
7. 不允许把 A/B/C/D 混成一个提交；
8. 不允许未经人工验收直接部署；
9. 不允许在 A 里硬编码 `status=archived`（必须走 `prev_status`）；
10. 不允许为 B 新建第二份「至少留一份」守卫（复用 `_ensure_not_last_material`）；
11. 不允许 D 只在 `ARCHIVE_AMEND` 轮次识别删除材料。

## 十、完成标准

- 删除审核通过后状态一致（`status = prev_status`，材料同步为 `archived`）；
- 任何档案至少保留 1 份有效材料；
- 负责人或协作人可以一份材料都不剩；
- 无接棒维护配置随材料删除一起取消，且写审计 `assignment_cancelled_material_deleted`；
- 历史记录对比的是内容版本 PDF（文件版本四个能力明示退出 UI）；
- 审核弹窗能唯一识别被删除材料（任何审核类型）；
- 263 / 284 / 285 的存量异常清理完成（284 由脚本修状态，不等人工退回）；
- 工作区干净、门禁通过、部署后人工验收通过。

## 十一、实施记录（2026-10-23）

### 11.1 批次 A —— 已完成，两个提交

| 提交 | 内容 |
|---|---|
| `aa6e99f` | `fix(archive): persist pre-delete status before approved deletion` —— 删除通过分支先落 `prev_status` 再软删除（+ 7 条测试） |
| `47e03fc` | `chore(scripts): repair soft-deleted archives stuck in submitted` —— 284 存量修复脚本（+ 17 条测试） |

- 口径完全按 §〇 / §2.2：**用 `prev_status`**、状态写在 `_sync_project_items_status()` 之前、
  `prev_status` 不清空；
- 测试覆盖 §2.3 六条，含**恢复链**（approve 删除 → restore 后 `deleted_at=None`、
  `status=prev_status`、`prev_status` 清空）；
- 反向验证：去掉那一行修复后**恰好 4 条测试转红**，不是「恒绿空测试」。

### 11.2 批次 B —— 已完成，两个提交

| 提交 | 内容 |
|---|---|
| `a805be2` | `fix(archive): cancel assignment instead of blocking material deletion` —— 服务层 + 决策 + 3 条旧守卫改判 |
| `156d84d` | `chore(scripts): purge stuck cancelled materials` —— 263/284/285 存量清理脚本（+ 12 条测试） |

落地细节（与方案逐条对齐）：

- `_transfer_assignment_to_successor`：无 successor → 锁配置行 → `cancelled` → flush →
  审计六字段 + `reason`，**返回 `None`**；接棒分支（先释放唯一键再占用）**一行未动**；
- 新增 `_cancel_assignment_for_deleted_material()` + `# cross-entity:…（见 DR-015）`；
  姓名查询失败**降级为 `None`**，绝不阻断删除；
- `_ensure_not_last_material` 文案统一；判据**未新增第二份**，`maintenance_chain_service`
  继续复用（按 `"只剩一份材料"` 子串改写自己文案）；
- `purge_amend_cancelled_materials` 新增 `blocked` 出参；两个审核调用方写进
  `sync_detail["entries_purge_blocked"]`；
- 决策：[DR-015](../docs/decisions/DR-015-material-delete-cancels-orphan-assignment.md)
  取代 DR-001（旧 DR 就地加指针，原文不删）；`docs/当前口径.md` 三档判据的 A 档实例与
  副作用表同步改写（A 档现在有两种「显式」：拒绝 / 留痕后继续）。

### 11.3 与方案的两处偏离（都是「发现现场与方案描述不符」）

1. **额外改判了 `test_concurrent_loser_gets_400_when_candidate_taken`**：
   方案只提三条守卫，实际并发败者那条也断言 400。改成
   `test_concurrent_loser_does_not_double_transfer` —— 断言的**真正不变量不变**
   （绝不对同一配置做第二次转移，唯一索引不可能被踩）。
2. **顺带修出一个真问题**：旧用例写 `BusinessError("文案", ErrorCode.X)`，而签名是
   `BusinessError(code, message)` —— 参数写反直接 TypeError，被 `except Exception`
   吃掉，**`except BusinessError` 分支从来没被测试覆盖**。
   B 的 `blocked` 回传测试因此先红后绿，这条分支现在真的有守卫。

### 11.4 门禁

```text
ruff check app tests scripts          → All checks passed
_check_cross_entity.py                → 标记 2 条，全部合法（DR-001 接棒 / DR-015 取消配置）
_check_dr_anchors.py                  → 142 个锚点全部可达
后端全量 pytest                        → 3174 passed / 9 failed / 10 skipped
                                        （9 条全是 WinError 1225：本机无 PostgreSQL 的基线失败）
```

### 11.5 未开工 / 待办

- **C（Phase 201 内容版本 PDF 对比）**：已完成并提交：`0d019c7` / `25369a6`。
- **D（Phase 202 审核弹窗材料身份）**：已完成并提交：`09a8164` / `e2c7f9e` / `260f09f`。⚠️ 2026-10-23 用户已把 Phase 202 方案
  扩写为「按 `entry_no` / 归属人 / `material_display_name` / 按实例精确绑定」
  （`efcaa9b`），**批次 D 实施时以该文档为准**，本节 §五 只保留架构口径。
- **部署**：A / B / C / D 已于 2026-10-23 22:26 一次部署，详见 §12。
- **一处需要用户拍板的结构性问题**：`docs/decisions/README.md` §5 自己写着
  「若再有一条 DR 落进『材料删除』域，就该做结构性梳理」—— DR-015 正好落进来了
  （该域已 5 条：DR-001/002/009/013/015，且 DR-001 与 DR-015 直接互推）。
  已在 README 登记「⚠️ 待办」，建议下一轮**先写一节「材料删除副作用矩阵」**再裁细节。

## 十二、部署记录与存量脚本 dry-run（2026-10-23 22:26）

### 12.1 发布信息

- 发布代码：HEAD `25369a6`（包含 A / B / C / D）；
- 后端镜像：`tams-backend:phase204-20261023_222555`；
- Worker / Beat 镜像：`tams-worker:phase204-20261023_222555`；
- 前端镜像：`tams-frontend:phase204-20261023_222555`；
- 回滚镜像：`tams-backend:pre-phase204-20261023_222555`、`tams-worker:pre-phase204-20261023_222555`、`tams-frontend:pre-phase204-20261023_222555`；
- 数据库快照：`/root/tams-pre-phase204-20261023_222555.dump`；
- `.env` 备份：`/root/tams-env-pre-phase204-20261023_222555.bak`；
- 部署包 SHA256：`2f4e4e33ad752e8f56508d524ac259374f1b94a90ed8ca18efc016cabe604d33`；
- 无数据库迁移，`alembic current` 保持 `0063_pdf_bindings (head)`。

验收：

- 首页 `200`，健康检查 `status=ready`，PostgreSQL / Redis / storage 均为 `true`；
- frontend 容器 `healthy`；
- 前端入口 `index-Dm1mtQ14.js`，磁盘与服务资源一致；
- 前端体检产物包含 `内容版本对比`；
- 后端包含 `assignment_cancelled_material_deleted`、`entries_purge_blocked`；
- 容器内 `BUNDLE_SCHEMA_VERSION=4`；
- backend 启动完成，worker 已连接 Redis。

### 12.2 A 脚本 dry-run

```text
archive=284 status=submitted prev_status=archived
action=repair
deleted_at 保持非空
```

结果：将修复 1 条，跳过 0 条。未写库。

### 12.3 B 脚本 dry-run

```text
entry=308 archive=263 live=2 action=repair
entry=372 archive=284 live=2 action=repair
entry=374 archive=285 live=3 action=repair
```

结果：将清理 3 条，被阻断 0 条。未写库。

### 12.4 待人工确认

两个脚本都还没有执行 `--write`。需要维护窗口确认后再：

1. 跑 A 脚本 `--write --backup <dump>` 修复 284 状态；
2. 跑 B 脚本 `--write --backup <dump>` 清理 263 / 284 / 285 的卡住材料；
3. 复查档案有效材料数与恢复能力。
