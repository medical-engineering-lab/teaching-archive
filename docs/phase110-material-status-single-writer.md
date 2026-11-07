# Phase 110 — 材料状态单写者

> 一句话：**把「材料状态」的写入收敛到单一裁决点** —— 现在是两条通道并行，同一语义两处写，谁后跑谁说了算。
> 性质：纯结构重构，**不改行为契约**（改了就是 bug）。
> 上位：[roadmap-110-117.md](roadmap-110-117.md) §3。前置：Phase 108 / Phase 109 均已收口入库。
> **编号说明**：本工作曾编为 `112a`（当时视作「结构债拆分的第一刀」），按统一重排后定为 **110**；详见路线图 §13。

## 1. 动因（实测；交办单四条说法已逐条核）

### 1.1 双写通道 —— 交办单说「比预想更严重」，**实测成立**

**通道 A · 同步函数**：`backend/app/services/archive_service.py:3590 _sync_project_items_status()`，
5 个调用点：`:2943`（`submit_archive`）／`:3317`（`submit_amend`）／`:3433`（`discard_amend_draft`）／
`:3534`（`review_archive`）／`:3672`（`_review_amend`）。

**通道 B · 直接赋值**：`backend/app/services/archive_entry_service.py` 里 **10 处**直写 `item.status`：

| 行 | 写入值 |
|---|---|
| `:2199` | `STATUS_CANCELLED` |
| `:2378` | `prev`（还原） |
| `:3492` | `STATUS_DRAFT` |
| `:3573` | `STATUS_FINALIZED` |
| `:3810` | `STATUS_FINALIZED` |
| `:3924` | `STATUS_FINALIZED` |
| `:3974` | `STATUS_DRAFT` |
| `:4047` | `STATUS_CANCELLED` |
| `:4388` | `STATUS_DRAFT` |
| `:4784` | `STATUS_DRAFT` |

（同文件另有 `:673 assignment.status`／`:2729 member.status`／`:3832 archive.status` —— 那是**别的实体**，不在本批。）

**病根**：同一个语义（「这条项目材料现在处于什么状态」）被**两条通道**写。
A 是**批量同步**（按档案状态推导全档材料）；B 是**逐条直写**（按当次业务动作决定单条）。
两条都在，最终值就取决于**哪条后跑**。

### 1.2 这不是洁癖 —— 它已经出过线上问题

Phase 109 修的是「**已归档的项目档案错位到教师端『我维护中的档案』**」，
根因正是**通道 B 写完、通道 A 没跟上**（反之亦然）。所以本批是在**还一个已经产生过线上缺陷的债**。

### 1.3 交办单另四条说法的核对结果

| # | 交办单说法 | 实测 | 结论 |
|---|---|---|---|
| ① | 字段写入锁闸门「只有 L5540 一处」 | `_assert_field_writable` **定义**在 `maintenance_chain_service.py:5540`，但有 **6 个调用点**：`:5778`／`:5850`／`:5866`／`:5876`／`:5902`／`:6008` | **与实测不符**（交办单列了 5 个，漏了 `:5778`） |
| ①′ | 「`college_locked`（L5864）是并行的第二套锁」 | `college_locked` 在 `:5864`，调用点 `:5930`；`:5862-5863` 注释自述「**只保留给下方的『主题范围校验』**；锁定判断统一走**字段级来源**」 | **残留一致，但已是有意为之**（Phase 69 已收敛过一次），不是失控的第二套 |
| ② | 状态双写两条通道 | 5（通道 A） + **10**（通道 B） | **成立**，且比交办单说的「5 + 若干」更全 |
| ③ | 「11 处『幂等』注释，判重实际靠 DB 约束」 | `幂等` 在 `app/services` 下共 **58 处**（10 个文件，最多是 `archive_entry_service.py` 23 处）；唯一性确由 DB 约束兜底（`maintenance.py:194 uq_department_task`、`:260 uq_maintenance_assignment`） | **部分成立**：DB 约束那半对；「11 处」低估（实测 58 处） |
| ④ | 收敛先例 `_deadline_default`（L969）／`_notify_deadline_changed`（L1054） | `_deadline_default` 定义 `maintenance_chain_service.py:969`，**6 个调用点**（`:650`／`:1134`／`:4265`／`:5990`／`:7069`／`:7363`）；`_notify_deadline_changed` 定义 `:1054`，调用点 `:1166`／`:6189` | **成立** |
| ④′ | （交办单未提） | **还有第二个死线函数**：`archive_entry_service.py:1407 _entry_deadline_default`（4 个调用点）—— 同一语义两个实现；`maintenance_chain_service.py:960-961` 有注释说明两者**故意**不同口径 | **新发现**：收敛时**必须一并处理**，不然会踩回同一个坑 |

## 2. 目标

**「材料状态」只有一个写入口。**

1. 把「**档案状态 → 材料状态**」的映射提炼成**一个纯函数**（现状在 `_sync_project_items_status()` 里，已是正确雏形）；
2. 通道 B 的 10 处改为**调用它**（按单条材料算）；
3. 通道 A 继续做批量，但**内部调同一个函数**。

做完后：`item.status` 的赋值语句只应剩下**那个纯函数里的唯一一处**。

## 3. 边界

- **不改行为契约**：改的是「谁来写」，不是「写成什么」。同一输入必须得到同一结果。
- **不改**端点、表结构、迁移、权限、前端。
- 判据：`pytest` 通过数**不变**、`mypy` **不新增**、`ruff` **干净**。

## 4. 不做（防范围蔓延）

- **不破环** —— 实测顶层 import 图本就 **0 环**（见 roadmap §4.1），没有环可破。
- **不拆文件**（属 112c）。
- **不碰前端**（112d）。
- **不顺手改** ①／①′／③ 的其余项 —— 只登记进候选清单，本批不碰。

## 5. 验收

1. **直接赋值收敛**：`grep -c 'item\.status = ' backend/app/services/archive_entry_service.py`
   从 **10 处**降到**白名单内的 N 处**；白名单里每一处**必须带注释**说明「为什么不能走统一裁决」。
   （「全部为 0」是理想目标，不作硬判据 —— `cancelled` 这类单条语义本就与档案状态无关。）
2. **顺序无关性测试（参数化）**：五条路径各跑一遍「通道 B 先写 → 通道 A 同步」与「通道 A 同步 → 通道 B 写」，
   断言两种顺序**结果一致**：
   - 新建材料
   - 提交（`finalized`）
   - 退回（`draft`）
   - 作废（`cancelled`）
   - 归档后修改（`ARCHIVE_AMEND` 链路）

   这一条直接钉住 Phase 109 那类错位。
3. **强制收敛副本**：某条路径若仍需直写，测试必须**显式列出它**并断言那行注释存在 ——
   不然「白名单」会慢慢长回原样。
4. 门禁对基线通过（`pytest` 通过数不变、`mypy` 不新增、`ruff` 干净）。

## 6. 需你裁决的阻断项（定完才动手）

**「材料状态的唯一真源」取哪条口径？**

- **甲：档案状态推导**（即通道 A 的口径）—— 覆盖全档，天然一致；但会**覆盖**业务动作的个别差异
  （例如「作废单条材料」在只按档案推导时表达不出来）。
- **乙：业务动作直给**（即通道 B 的口径）—— 单条语义准；但与档案状态可能长期不一致。

两者在 `draft` ／ `finalized` 上一致，**分歧点在「已 `archived` 档案里的材料」**：
甲会让全档材料保持同一态，乙允许单条独立。

实测倾向：**以甲为基、把乙的例外显式列出来**（`cancelled` 显然必须归乙）。
但这是业务口径，**必须你定**，我不替你选。

## 7. 实施记录（2026-10-13 收口）

### 7.0 目标修正（**推翻本文 §1–§2 的原目标**）

⚠️ 交办修正：**本批目标不是「把 10 处直写收敛掉」**。实测复核后确认，`archive_entry_service.py`
里那 10 处 `item.status =` **全部是材料自身动作**（作废单条／归档后保存打回／保存／提交／回退），
**本来就该由动作路径写**，不属「双写通道」的病。原 §2 「做完后只剩纯函数里一处赋值」是**错误目标**，
`§5.1`「10 处降到白名单内 N 处」随之修正为「**10 处保留 + 逐处标注归属**」。

本批真正做的是**定交界规则**：

1. **材料自身动作 → 动作路径写（权威）**；
2. **档案状态变化 → `_sync_project_items_status` 写**，但加**两个豁免**：
   - `cancelled` **粘性**（原有：SQL `status != 'cancelled'`，别丢）；
   - **`archive.review_kind` 非空（`ARCHIVE_AMEND` / `ARCHIVE_AMEND_DRAFT`）时不覆盖**
     —— 保住材料「修改中 / 修改审核中」态。

### 7.1 冲突实证（为什么必须加豁免 2）

`archive_entry_service.save_archive_entry:3492`：**归档后保存** → 把材料打回 `STATUS_DRAFT`（材料自身动作）；
而同步器把 `archived` 档下所有非 `cancelled` 材料写成 `archived`。两条**直接对撞**，
最终值取决于谁后跑。豁免 2 让 amend 两态下同步器**直接返回 0**，把裁决权交还动作路径。

> 守卫：豁免**只覆盖 amend 两态**（白名单枚举），**不是**「`review_kind` 非空即跳过」——
> 后者会把 2026-10-05 打回的老 bug 复活。

### 7.2 变更文件清单

| 文件 | 变更 |
|---|---|
| `backend/app/services/archive_service.py` | `_sync_project_items_status`（:3590）加 amend 两态豁免 + 冲突实证注释 |
| `backend/app/services/archive_entry_service.py` | 10 处 `item.status =` 插入「归属分类」标注注释；`_entry_deadline_default` doc 更新（同源同一实现 + `strict` 由调用方定） |
| `backend/app/services/maintenance_chain_service.py` | `resolve_deadline(session, year, term, *, strict=False)` 收为**唯一实现**；`_deadline_default` 降为薄封装（`strict=True`，不可达防护保留） |
| `backend/tests/test_phase110_sync_amend_exemption.py` | **新建**，5 例（3 红 → 绿 + 2 绿守卫） |
| `backend/tests/test_phase109_project_item_status_sync.py` | 4 例改判（amend 送审/退回材料**不再被同步**，`scalars_calls == 0`；同步器本体用例显式 `review_kind=None`） |
| `docs/phase109-project-archive-bucket-and-item-status-sync.md` | §3.1 就地登记被本批部分推翻（见该文件 §3.1 的 ⚠️ 注） |

### 7.3 工序 3：先写红用例（**已执行**）

`test_phase110_sync_amend_exemption.py` 先红后绿（红了才改实现）：

- 红（3）：`test_amend_draft_material_not_overwritten_by_sync` / `test_amend_pending_material_not_overwritten_by_sync` / `test_amend_draft_keeps_cancelled_sticky`；
- 绿守卫（2）：`test_submit_flow_still_syncs_materials` / `test_archived_without_review_kind_still_syncs_materials`（**确保豁免不外溢**到 `ARCHIVE_SUBMIT` 等非 amend 路径）。

### 7.4 门禁实测（对基线 `673bb58`）

| 门禁 | 基线 673bb58 | 本批 | 结论 |
|---|---|---|---|
| `pytest` | 13 failed / **1803 passed** / 10 skipped | 13 failed / **1812 passed** / 10 skipped | **失败集完全相同**（`set` 差为空），通过 **+9** |
| `mypy app` | 14 errors / 5 files | 14 errors / 5 files | **不新增**：同 14 条，仅 2 条**行号位移**（`archive_entry_service.py:3135→3139`、`archive_service.py:3804→3829`，加注释所致） |
| `ruff check .` | — | `All checks passed!` | 干净 |

> 基线对比方法（保持）：`git worktree add D:/work/_diag/base673bb58 673bb58` → 用主仓 `.venv` 的
> python 以**绝对路径**在基线目录跑 `mypy` / `pytest`，再逐行 `set` 对比，**不去猜哪条是新的**。
> 13 条 failed 中 **9 条是 `ConnectionRefusedError`（本机无 PostgreSQL，环境失败）**，
> 另 **4 条为基线既有的真失败**，逐条定性见 `docs/phase118-backend-coverage-closure.md` §2。

### 7.5 偏差与待办

- **§6 阻断项（甲/乙口径）本轮仍未裁决**。本批按「只定交界规则、10 处直写不动」执行，
  **未触碰**该决策 —— 换言之，豁免 2 是「在不选甲/乙的前提下，把已实证的对撞点隔离掉」，
  不等于选了乙。后续若要彻底收敛，仍需先定甲/乙。
- `_deadline_default` 与 `_entry_deadline_default` 的差异**未并掉**（有意）：收敛成**一处实现 + 一个 `strict` 参数**，
  派发严格 400 / 补建宽松放行，差异保留。
