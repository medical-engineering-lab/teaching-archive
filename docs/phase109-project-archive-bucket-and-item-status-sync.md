# Phase 109 — 项目档案「已归档却出现在我维护中」修复

> 一句话：**项目档案的分桶判据与维护档案统一到「档案状态」**，并让归档后修改的三条终态路径
> 把材料状态同步回档案状态 —— 一处**数据漏同步**、一处**前端判据不对称**，两层叠加才成病。

本轮**无迁移、无表结构变更、无新端点、无权限口径变更**。改：后端 1 文件（同步点 + 注释）、
前端 1 文件（分桶判据）、新增 1 个**默认只读**的存量回填脚本。

> ⚠️ **编号更正（2026-10-13）**：本工作最初编为 **Phase 108**；同日「材料清单取消展开行」方案
> （`docs/phase108-flat-material-list.md`）经用户核准占用 **Phase 108**，故本工作**改号为 Phase 109**，
> 历史足迹（`test_phase109_*.py` / `phase109ProjectArchiveBucket.spec.ts` / 各处注释引用）已同步。

---

## 0. 现场

教师端「我的档案」（`TeacherArchiveTabs.vue`，三页签：我维护中的档案 / 已提交 / 已归档）里，
一条**明确已归档**的项目档案出现在**「我维护中的档案」**里，行内状态还是「填报中」；
点开详情抽屉头部却写着「项目档案 + **已归档**」、底部提示「材料已归档，不能直接修改」。

线上只读实证（`archive` / `maintenance_item` / `review_record`）：

| 事实 | 值 |
|---|---|
| 截图那条档案 | `archive.id = 519`（`P-C-JX-R-JX-RJ-S4-202700-1234567890`） |
| 档案类型 / 状态 | `archive_type = PROJECT`、`status = archived` |
| 其材料 | `maintenance_item` #755 / #756 / #757，`status` **三条全是 `draft`** |
| 登录人 | `sys_user.id = 3`（教师·计算机学院软件教研室），三份材料分属 3 / 19 / 20 |
| 519 的流转 | 10-12 一天内 **6 轮**「归档后修改」，最后两个动作是 `amend_discard`（12:11:49 / 12:58:37） |

> 顺带更正一个此前的误判：**维护档案（MAINTENANCE）材料的终态是 `finalized`，不是 `archived`**
> （`archive_entry_service._STATUS_ALIASES` 里 `archived → finalized` 是读时归一）。
> 所以库里「已归档档案 + `finalized` 材料」是**正常**数据，不是漂移。

---

## 1. 根因（两层叠加，缺一不成病）

### 1.1 数据层：归档后修改的三条终态路径**漏同步材料状态**

项目档案的 `maintenance_item.status` 是**档案状态的镜像**，靠
`archive_service._sync_project_items_status(session, *, archive)` 维护：
把 `archive.status` 映射成材料状态（`submitted → submitted` / `archived → archived` /
`rejected → rejected`）。

它此前**只被两处调用**：

| 调用点 | 位置 |
|---|---|
| 提交 | `archive_service.submit_archive`（末尾，注释「2026-10-05：项目档案状态同步到维护项」） |
| 审核 | `archive_service.review_archive`（状态落定后） |

而「归档后修改」的**三条终态路径全部漏了**（符号名，行号会被后续插入顶掉）：

| 终态路径 | 结果状态 | 是否调同步 |
|---|---|---|
| `archive_service._review_amend`（学院审核通过 / 退回） | `archived` | ❌ |
| `archive_service.submit_amend`（**无审核人免审直通**分支） | `archived` | ❌ |
| `archive_service.discard_amend_draft`（废弃本轮修改） | `archived` | ❌ |
| `archive_service.submit_amend`（**有审核人送审**分支） | `submitted` | ❌ |

同时，`archive_entry_service.save_archive_entry` 在保存**已归档档案**的内容时，
`if item.status not in (STATUS_DRAFT, STATUS_REJECTED): item.status = STATUS_DRAFT`
（Phase 68 / Phase 105 §六 口径：保存即回落草稿）。

于是链路闭合：**正常归档（材料 = `archived`）→ 教师直接改内容并保存（材料被打回 `draft`）
→ 走完 amend 终态（档案回到 `archived`，**没人把材料同步回去**）→ 材料永久停在 `draft`**。

### 1.2 前端层：两个分桶分支的**判据不对称**

`TeacherArchiveTabs.vue` 里两个页签用了**两套判据**：

| 位置 | 维护档案（MAINTENANCE） | 项目档案（PROJECT） |
|---|---|---|
| 「我维护中的档案」（`pendingRows`） | `item.archive_status === 'archived'` → 排除 | 只看材料 `item.status ∈ PROJECT_OPEN_STATUSES` |
| 「已归档」（`isArchivedRow`） | `item.archive_status === 'archived'` | `item.status === 'archived'` |

维护档案侧在 **Phase 78 §2.1** 就改成按**档案状态**判了（注释里写得很清楚），
项目档案侧没跟上 —— **所以只有项目档案会露这个 bug**。

两层叠加的后果：材料状态一旦漂到 `draft`，这条档案就会**同时**
①被「我维护中」收走、②从「已归档」漏掉，**哪怕 `archive.status` 明明是 `archived`**。

---

## 2. 改动

### 2.1 后端：三条 amend 终态路径补调 `_sync_project_items_status`

统一在**状态落定后的 `await session.flush()` 之后**调用（不能在 `_settle_amend_products` 里统一加：
该共享函数被调时 `submit_amend` / `_review_amend` 的 `archive.status` **还没写**，
此时读到的仍是 `submitted`，会把材料错同步成 `submitted`）：

| 函数 | 插入点（符号名） | 覆盖分支 |
|---|---|---|
| `submit_archive`（既有，不动） | 状态 set 后的 `flush` 之后 | 已提交 / 免审 |
| `review_archive`（既有，不动） | 状态 set 后的 `flush` 之后 | 通过 / 退回 |
| `submit_amend` | `archive.review_kind / status` 赋值后的 `flush` 之后 | 免审直通（`archived`）+ 送审（`submitted`） |
| `_review_amend` | `archive.prev_status = None` 之后的 `flush` 之后 | 通过 + **退回**（见 §3.1） |
| `discard_amend_draft` | `archive.prev_status = None` 之后的 `flush` 之后 | 废弃 |

实现形态（三处逐字相同，便于源码审查）：

```python
    await session.flush()
    # Phase 109：项目档案「归档后修改」的终态同样要同步材料状态 ——
    # 此前三条 amend 终态路径全部漏了（见 docs/phase109-*.md §1.1）。
    await _sync_project_items_status(session, archive=archive)
```

`_sync_project_items_status` **本体不改**：维护档案（`archive_type != PROJECT`）在函数开头直接
`return 0`，**一个查询都不发** —— 所以对维护档案是零成本的 no-op。

### 2.2 前端：PROJECT 分桶判据统一为 `archive_status`

`TeacherArchiveTabs.vue`：

1. `pendingRows` 的 PROJECT 分支**补上与维护档案同源的排除**：

```ts
    if (isProjectItem(item)) {
      // Phase 109：与维护档案同源 —— 以**档案状态**为准（不再只看材料状态）
      if (item.archive_status === 'archived') continue
      if (PROJECT_OPEN_STATUSES.includes(item.status) && item.archive_id !== null) { ... }
      continue
    }
```

2. `isArchivedRow` 去掉三元分支，**两个档案类型同一判据**：

```ts
function isArchivedRow(item: MaintenanceItem): boolean {
  if (item.archive_id === null) return false
  // Phase 109：项目档案与维护档案**同一判据** —— 档案状态是权威来源
  // （材料状态只是镜像，历史上漏同步过，不能作为分桶依据）。
  return item.archive_status === 'archived'
}
```

`archive_status` 由后端 `maintenance_chain_service._archive_statuses()` 批量下发
（按 `archive_id` 查 `archive.status`，**不按档案类型过滤**），项目档案本来就有值；
`MaintenanceItemRead.archive_status` / 前端 `api/maintenance.ts` 的
`archive_status?: string | null` 早已存在 —— **零 schema / 零类型改动**。

### 2.3 存量数据回填（**默认只读**）

新增 `backend/scripts/repair_project_archive_item_status.py`：

- **默认 dry-run**：只查只打印，逐条输出 `archive_id / archive_no / item_id / 旧状态 → 新状态 / 原因`，
  让人能对清单签字；结尾显式 `await session.rollback()`；
- `--apply` 才写库，且**逐条独立事务**（一条失败不拖垮整批）；
- 目标集：`archive.archive_type = 'PROJECT' AND archive.status = 'archived'
  AND item.status IN ('draft','pending','rejected','submitted','reviewing')` → 置 `'archived'`；
- 走**产品既有语义**（只改状态列），**不出现任何硬删**（脚本内无 `session.delete` / `DELETE`），
  并写 `operation_log`（自定义 `operation_type = 'repair_project_item_status'`）留痕。

> 线上只读清单（本轮**只跑 dry-run，不落库**）见 §6.2。

---

## 3. 口径决策（两个此前悬着的问题，本轮定死）

### 3.1 「退回」（`amend_reject`）分支**也同步**，不排除

此前存疑：退回后档案仍是 `archived`，但教师还要继续改；同步成 `archived` 会不会让它「立刻跳到已归档」？

**结论：同步，且不加特例。** 理由：

1. 退回**不改** `archive.status`（`_review_amend` 里 `status` 恒置 `archived`），
   所以「档案是已归档」这件事在**申请修改之前就已经成立**；
2. 申请修改前，材料状态本来就是 `archived`（初次归档时同步过）→ 那行**本来就待在「已归档」页签**；
   退回后同步回 `archived` 是**回到申请前的状态**，不是「跳过去」；
3. 修改入口不在列表里 —— 教师在**详情抽屉**里改（`can_edit_maintenance_material` 按
   `archive_is_archived(archive)` + `review_kind=ARCHIVE_AMEND_DRAFT` + 申请人 判，**完全不读 `item.status`**），
   所以同步不会把「改到一半」的入口关掉；
4. 反向验证：若给 `amend_reject` 开特例（材料留 `draft`），则「档案已归档 + 材料 draft」这个
   **病态组合**会被永久固化成正常态，前端就再也无法用单一判据分桶 —— 等于把 bug 制度化。

> ⚠️ **2026-10-13 · Phase 110 部分推翻本节（amend 链路）**
>
> 上面的结论（「退回也同步、不加特例」）**已不再适用于 amend 链路**。Phase 110 给
> `_sync_project_items_status` 加了豁免：`archive.review_kind ∈ {ARCHIVE_AMEND, ARCHIVE_AMEND_DRAFT}`
> 时**直接返回 0、不覆盖材料状态**。理由是**冲突实证** ——
> `archive_entry_service.save_archive_entry:3492`（归档后保存 → 材料打回 `draft`，属**材料自身动作**）
> 与「按 `archive.status` 批量同步」直接对撞，谁后跑谁说了算。
>
> **影响**：`submit_amend` 送审 / `_review_amend` 退回两条 amend 路径，材料**不再被同步**成
> `submitted` / `archived`，**保持动作路径写下的值**（`draft`）。本节 4 条理由随之失效；
> 其中第 4 条「不给特例以免固化病态组合」被 Phase 110 反过来接受 —— 因为「材料修改态」本就**独立于**
> `archive.status`，病态组合的前提（材料状态 = 档案状态的镜像）在 amend 期间不成立。
>
> **不受影响**：本节 **§2.2** 的前端分桶判据（`isArchivedRow` 读 `archive_status`）**照旧有效** ——
> 它读的是**权威来源**，与材料状态是否被同步无关。
>
> **测试同步**：`tests/test_phase109_project_item_status_sync.py` 两条 amend 用例已改判
> （材料不再被同步，`scalars_calls == 0`）。详见 `docs/phase110-material-status-single-writer.md` §7。

### 3.2 后端已修，**前端也要改**

后端修好是「恢复不变量」，前端改判据是「不依赖不变量」。理由：

1. 存量数据**已经漂移**（线上 3 个档案 / 6 份材料），且回填要等单独确认；
   前端判据不换，用户在回填前看到的仍是错的；
2. 该不变量**历史上已经破过一次**（本次），未来任何新增的「改档案状态但忘了同步」路径都会复发；
   分桶读**权威来源**（`archive.status`）而不是**派生镜像**（`item.status`）才根治；
3. 与 Phase 78 §2.1 的维护档案判据**同源**，消掉文件里同时存在的两套口径
   （这正是本次 bug 的结构性成因）。

---

## 4. 测试

### 4.1 后端（`tests/test_phase109_project_item_status_sync.py`，新建）

| # | 用例 | 断言要点 |
|---|---|---|
| 1 | 源码审查：三条 amend 终态都调同步 | `inspect.getsource` + `_sync_project_items_status(session, archive=archive)` 命中 |
| 2 | `discard_amend_draft`（PROJECT）**真同步** | 假 session `scalars` 吐两条材料 → 断言 `status == 'archived'` × 2 |
| 3 | `submit_amend` 免审直通（PROJECT）**真同步** | 同上（走 `approved=True` 分支） |
| 4 | `submit_amend` 送审（PROJECT）→ 材料同步为 `submitted` | 映 `archive.status = submitted` |
| 5 | `_review_amend` 通过 → 材料 `archived` | 状态矩阵 |
| 6 | `_review_amend` **退回** → 材料仍 `archived`（§3.1 口径钉死） | 防止后人给它加特例 |
| 7 | **MAINTENANCE 零查询**（no-op） | 假 session 的 `scalars` 一旦被调即抛错 → 断言不抛 |
| 8 | `_sync_project_items_status` 纯语义回归 | 已作废（`cancelled`）材料**不被改写**、`draft` 档案（无映射）返回 0 |

### 4.2 后端（既有文件，受影响需同批改）

| 文件 | 处置 | 原因 |
|---|---|---|
| `tests/test_phase102_delete_amend_workflow.py` | `_DetailSession` 补 `scalars`（返回 `.all() -> []`） | 该文件有 `archive_type="PROJECT"` 的 `discard_amend_draft` 用例，新同步会走一次 `scalars` |
| `tests/test_project_assignment_fix.py` | 扩 `test_archive_status_syncs_to_maintenance_items`：加三条 amend 路径的源码断言 | 该测试是「同步点清单」的契约，清单变了必须同批更新 |
| `tests/test_phase83_amend_submit.py` | **不改** | 其 `_archive()` 是 `MAINTENANCE` → 同步函数开头早退，`_FakeSession` 不碰 `scalars` |

### 4.3 前端（`src/phase109ProjectArchiveBucket.spec.ts`，新建 + 既有 spec 调整）

| # | 用例 | 断言要点 |
|---|---|---|
| 1 | 源码审查：两个分桶分支判据已同源 | `pendingRows` 内含 `if (item.archive_status === 'archived') continue`；`isArchivedRow` 内 `return item.archive_status === 'archived'`；且**不含**旧写法 `item.status === 'archived'` |
| 2 | 行为：**漂移数据**（`archive_type='PROJECT'` + `archive_status='archived'` + `item.status='draft'`） | `pendingRows` 里没有该行；`archivedRows` 里有该行 |
| 3 | 行为：回归 —— 真正在改的项目档案（`archive_status='draft'` + `item.status='draft'`）仍在我维护中 | `pendingRows` 命中、`archivedRows` 不命中 |
| 4 | 行为：`archive_status` 缺失时回落旧行为（不炸、不误判归档） | `pendingRows` 命中 |

`src/components/TeacherArchiveTabs.spec.ts`：`archivedItem()` 夹具补 `archive_status: 'archived'`
（原夹具只给了 `status:'archived'`，属旧口径的建模，**行为有意变更 → 显式补字段**，不改断言方向）。

---

## 5. 门禁

后端（`backend`，托管 venv）：

```bash
ruff check app tests scripts
mypy app                 # 基线：16 条 / 6 文件，只看本次改动文件零新增
pytest -q -p no:cacheprovider   # 基线：9 failed（WinError 1225，本机无 PG）+ passed
```

前端（`fe_gate.cjs`，直调二进制）：

```bash
node fe_gate.cjs tsc
node fe_gate.cjs lint
node fe_gate.cjs vitest
```

判绿口径：**FAILED 清单逐条对基线**（不是只看 passed 计数）；新增/删除测试文件后**重跑一次全量**。

---

## 6. 实施记录

### 6.1 改动文件

后端：

| 文件 | 改动 |
|---|---|
| `backend/app/services/archive_service.py` | 三条 amend 终态路径补调 `_sync_project_items_status`：`submit_amend`（免审直通 + 送审**两支**）、`_review_amend`（通过 + 退回）、`discard_amend_draft`。同步函数 docstring 补全调用点清单。改动后全仓该调用共 **5 处**（`submit_archive` / `review_archive` 既有 + 本轮 3 处）。 |
| `backend/scripts/repair_project_archive_item_status.py` | **新建**存量回填脚本：默认 dry-run、`--apply` 显式、逐行独立事务、写 `operation_log`（`operation_type='repair_project_item_status'`）、**绝不硬删**。 |
| `backend/tests/test_phase109_project_item_status_sync.py` | **新建**，10 例（三条 amend 路径真同步 / MAINTENANCE 零查询 / 同步函数纯语义）。 |
| `backend/tests/test_phase109_repair_script.py` | **新建**，15 例（脚本纯函数 / build_plans / dry-run 不落库 / apply+审计 / 幂等 / 档案不再归档则跳过 / **单行失败不回滚整批** / AST 审查无 `del` 与 `.delete()`）。 |
| `backend/tests/test_project_assignment_fix.py` | 扩同步点契约：加三条 amend 路径的 `inspect.getsource` 断言。 |
| `backend/tests/test_phase102_delete_amend_workflow.py` | `_DetailSession` 补 `scalars`（新同步在 PROJECT 分支会走一次查询）。 |

前端：

| 文件 | 改动 |
|---|---|
| `frontend/src/components/TeacherArchiveTabs.vue` | `pendingRows` 的 PROJECT 分支补 `if (item.archive_status === 'archived') continue`；`isArchivedRow()` 去掉三元、两档案类型统一为 `archive_status`（零 schema / 零类型改动）。 |
| `frontend/src/components/TeacherArchiveTabs.spec.ts` | `archivedItem()` 夹具补 `archive_status: 'archived'`（行为有意变更 → 显式补字段，不改断言方向）。 |
| `frontend/src/phase109ProjectArchiveBucket.spec.ts` | **新建**，6 例（源码审查 + 漂移数据 / 真在改的项目档案 / `archive_status` 缺失回落三种行为）。 |

文档：

| 文件 | 改动 |
|---|---|
| `docs/phase109-project-archive-bucket-and-item-status-sync.md` | 本文（新建）。 |
| `docs/frontend.md` | Phase 78 §2.1 条目加 ⚠️「PROJECT 侧旧口径已被 Phase 109 推翻」标注；文末新增「Phase 109 增量」小节。 |

### 6.2 线上存量只读清单

线上只读盘点（`112.124.62.53`，**只读、未落库**）：**3 个档案 / 6 份材料**，材料状态**全是 `draft`**，
与 §1.2 判断一致。

| archive_id | archive_no | 漂移材料 item_id（user_id） | 该档案材料总数（漂移 / 已归档 / 作废） |
|---|---|---|---|
| 491 | `P-C-JX-R-JX-RJ-S3-202500-1234567890` | 699（u3） | 1 / 2 / 0 |
| 505 | `P-C-JX-R-JX-RJ-S4-202600-1234567890` | 727（u3）、729（u20） | 2 / 1 / 0 |
| 519 | `P-C-JX-R-JX-RJ-S4-202700-1234567890` | 755（u3）、756（u19）、757（u20） | 3 / 0 / 0 |

总量对照：全库 `PROJECT + archived` 档案 **15** 个，其中漂移 **3** 个、漂移材料 **6** 条；
命中的档案均**未软删**。① 519 正是截图那条（3 份材料分属 u3 / u19 / u20），清单与 §0 现场吻合。

> ⚠️ 本轮**只跑只读清单**（等效目标集 SQL），**未**在线上部署脚本、**未**执行 `--apply`。
> 回填落库待用户确认后另行执行（先 `pg_dump`）。

### 6.3 偏差与待办

**门禁实测**（后端托管 venv / 前端 `fe_gate.cjs` 直调二进制）：

| 检查 | 结果 | 对基线 |
|---|---|---|
| `ruff check app tests scripts` | All checks passed | ✅ |
| `mypy app` | 14 条 / 5 文件 | 文档 §5 记基线 16；差额 2 条为更早会话已修。**本轮改动文件零新增**（`scripts/` 不在 `mypy app` 范围内） |
| `pytest -q` | **1803 passed / 13 failed / 10 skipped** | 13 红 = 9 条 `ConnectionRefusedError [WinError 1225]`（本机无 PG）+ 4 条存量（`test_phase92` ×1、`test_phase99` ×3），已用**还原对照实验**证明 4 条非本轮引入；本轮到基线 1788 → 1803 = **+15（即新增脚本用例）** |
| `vue-tsc --noEmit` | exit 0 | ✅ |
| `eslint .` | 0 error / 14 warning（存量） | ✅ |
| `vitest run`（全量） | **655 passed / 14 failed（6 文件）** | 14 红经**全量还原对照实验**（还原 `TeacherArchiveTabs.vue` 后同跑 6 个 spec → **同样 14 红、同样 6 文件**）证明**均为存量**，非本轮引入 |

**偏差**：

1. **线上清单取证方式**：以与脚本目标集**逐字一致**的只读 SQL 经只读通道取得（未部署脚本、未跑线上 dry-run），
   以遵守「先开发、别部署」。
2. **前端 `TeacherArchiveTabs.spec.ts` 的 4 条红**：初判疑似本轮引入，经还原对照实验（sha `67fdaf48…`）
   证明改动前后**完全同 4 红**，属存量（根因是 spec 与组件现状的既有漂移，与本 Phase 无关）。
3. **前端其余 10 条红**（phase101 / phase105 / phase87 / phase98 / ArchiveOverviewTab）：同样经全量还原
   对照实验证明为存量；其中 `phase87` 的 2 条虽在同一 spec 文件，但断言读的是 `MyMaintenancePanel.vue`
   （**本轮未触碰**），非本组件。

**待办**（均待用户确认，本轮不做）：

1. 后端 / 前端改动**部署**（用户明确「先开发、别着急部署」）。
2. 线上存量回填：`repair_project_archive_item_status.py --apply`（先 `pg_dump` 备份）→ 回填 §6.2 的 6 条。
3. （可选）`mypy app` 基线由 16 订正为 14。
