# Phase 118 · 后端覆盖率盲区收敛（**只加测试，不改实现**）

> 一句话：**用覆盖率实测（而不是「被测试引用次数」）排优先级，补真正没被走过的路径。**
> 性质：**只加测试**。测试暴露的 bug **单独立项**报告，**不混进本批 commit**，也**不顺手改实现**。
> 上位：[roadmap-110-117.md](roadmap-110-117.md) §13（编号说明）。前置：Phase 110 已收口（commit `d28be49`）。
> 排序判据：**绝对缺口**（`missing_lines`）——**不是**百分比、**不是**被引用次数。

---

## 0. 为什么改目标（代理判断被实测推翻）

上一轮按「**被测试引用次数**」排优先级，得出 `maintenance_chain_service.py`「被 31 个测试引用、覆盖良好」。

`pytest --cov` 实测**推翻**该结论：

| 模块 | 被测试引用（文件数） | 实测覆盖率 | 绝对缺口 |
|---|---:|---:|---:|
| `archive_entry_service.py` | 45 | 88.9% | 182 |
| `archive_service.py` | 44 | 55.4% | 731 |
| **`maintenance_chain_service.py`** | **31** | **34.6%** | **1610** |
| `form_service.py` | 26 | 65.8% | 271 |
| `task_service.py` | 10 | 30.9% | 697 |
| `user_service.py` | 3 | 46.6% | 296 |
| `organization_service.py` | 3 | 43.9% | 128 |
| `statistics_service.py` | 2 | 33.7% | 120 |
| `conversion_service.py` | 1 | 28.5% | 223 |
| `category_service.py` | 1 | 25.9% | 163 |
| `academic_year_service.py` | 1 | 19.8% | 101 |
| `role_service.py` | 1 | 28.3% | 66 |

> **教训**：「被几个测试引用」数的是测试的**名字**，「多少行被执行」数的是代码的**命运**。
> 前者完全不保证后者 —— `maintenance_chain_service.py` 被 31 个文件引用，却是**全后端最大盲区**。

---

## 1. 冻结基线（P0-1）

**命令**（在 `backend/` 下）：

```
.\.venv\Scripts\python.exe -m pytest -q --cov=app --cov-report=json:coverage.json
```

**冻结产物**：

| 产物 | 位置 | 用途 |
|---|---|---|
| 冻结基线数据 | `backend/tests/coverage_baseline.json` | 总量 + 129 个文件逐条 `covered/stmts/missing/pct` |
| 前后对比工具 | `backend/scripts/coverage_delta.py` | 读新 `coverage.json` 与基线逐文件对比；覆盖率**下降**的文件标 `⚠`；总 `covered_lines` 下降 → **退出码 1** |

**纪律**：**每批收口时跑一次** `coverage_delta.py`，把前后对比贴进该批的实施记录。
覆盖率是**本批（Phase 118）**的**主判据**，但**不作硬门禁** —— 下降只报红，要求先解释清楚再入库。

### 1.1 总量（冻结于 2026-10-13）

| 指标 | 值 |
|---|---:|
| 语句数 `num_statements` | 19447 |
| 已覆盖 `covered_lines` | 11846 |
| 未覆盖 `missing_lines` | **7601** |
| 行覆盖率 | **60.91%** |

### 1.2 缺口表（按绝对缺口降序）

**第一梯队（本批主目标）**

| # | 文件 | missing | stmts | covered | cov% |
|---:|---|---:|---:|---:|---:|
| 1 | `app/services/maintenance_chain_service.py` | **1610** | 2463 | 853 | 34.6% |
| 2 | `app/services/archive_service.py` | **731** | 1638 | 907 | 55.4% |
| 3 | `app/services/task_service.py` | **697** | 1008 | 311 | 30.9% |

**第二梯队**

| # | 文件 | missing | stmts | covered | cov% |
|---:|---|---:|---:|---:|---:|
| 4 | `app/services/user_service.py` | 296 | 554 | 258 | 46.6% |
| 5 | `app/services/form_service.py` | 271 | 793 | 522 | 65.8% |
| 6 | `app/services/conversion_service.py` | 223 | 312 | 89 | 28.5% |
| 7 | `app/services/archive_entry_service.py` | 182 | 1642 | 1460 | 88.9% |
| 8 | `app/services/category_service.py` | 163 | 220 | 57 | 25.9% |
| 9 | `app/services/form_pdf_service.py` | 156 | 649 | 493 | 76.0% |
| 10 | `app/services/preview_service.py` | 153 | 361 | 208 | 57.6% |

**仓库层 / 端点层（缺口 70–133，另计）**

`statistics_repository` 133 · `maintenance_repository` 129 · `organization_service` 128 ·
`statistics_service` 120 · `endpoints/maintenance` 119 · `task_repository` 110 · `review_grant_service` 105 ·
`archive_file_repository` 103 · `academic_year_service` 101 · `archive_repository` 87 ·
`form_attachment_service` 86 · `maintenance_stats_service` 80 · …

**补充档（原目标，降级）**：`role_service` 66 · `organization_service` 128 ·
`academic_year_service` 101 · `statistics_service` 120 · `system_config_service` 50。

**全 0 覆盖（3 个）**：`app/core/async_utils.py`（24 语句，0%）—— 需单独看是否死代码。

---

## 2. 四条真失败逐条定性（P0-2，**本轮不改代码**）

> 口径：以下 4 条在**基线 `673bb58` 就已失败**（实测：基线 `13 failed`，失败集与本批**完全相同**），
> **不是**本批引入。**9 条 `ConnectionRefusedError` 是本机无 PostgreSQL 的环境失败**，另计。

### 2.1 `test_phase92_project_form_entries::test_add_entry_project_end_to_end_binds_form_instance`

- **现象**：`AttributeError: '_ProjCreateSession' object has no attribute 'get'`。
- **依据（代码锚点）**：`archive_entry_service.create_material:1350` 在 `title` 为空时调用
  `session.get(ArchiveForm, int(form_id))` 取表格名兜底（`build_entry_title`）；该用例的会话桩
  `_ProjCreateSession` 继承 `_ProjSession`，**只实现了 `add` / `flush`，没有 `get`**。
  —— 同文件的姊妹用例 `test_create_material_project_opens_instance_and_backfills` 用的是
  `_CreateSession`，它**有** `get`（docstring 明写「`get` 返回表对象（`_get_form_or_404` 用）」），因此**那条是绿的**。
- **结论**：**测试桩与实现漂移**（实现长了一条 `session.get` 分支，这个桩没跟上）。**非产品缺陷** —— 真 session 有 `get`。
- **建议处置**：给 `_ProjCreateSession` 补一个 `async def get(self, model, pk, **kw)` 桩（照 `_CreateSession` 抄），
  或该用例显式传 `title=` 绕开兜底分支。**1 行级**，属测试维护。

### 2.2 `test_phase99_assignment_transfer_hotfix::test_concurrent_loser_gets_400_when_candidate_taken`
### 2.3 `test_phase99_assignment_transfer_hotfix::test_transfer_without_successor_keeps_400_message`

- **现象**：两条都 `DID NOT RAISE BusinessError`。
- **依据（代码锚点 + 文档锚点）**：当前 `archive_entry_service._transfer_assignment_to_successor`
  在 `successor is None` 时**不再抛 400**，而是把 `assignment.status = "cancelled"`、写审计
  `assignment_cancelled_material_deleted`、**返回 `None`**。
  但**三处文件都写的是「400 + 固定文案」**：
  1. `docs/phase98-assignment-item-integrity-hotfix.md` §1.3：「**返回 400**，文案：`该材料是维护配置的唯一承载…`」；
  2. `docs/phase99-material-draft-delete-and-instance-repair.md` §10：「找不到接棒材料时**文案不变**（400）」；
  3. 测试文件自身的头部注释同样写着 400 契约。
  而**代码自身的 docstring** 写的是：「找不到接棒材料 → **撤销原配置并保留记录**，不绑定到其他人的表格」——
  即**代码与其 docstring 自洽，与上述三处文档冲突**。
- **结论**：**规格分裂（spec split），不是单纯测试问题**。同一行为：实现说「撤销配置」，文档 + 3 份用例说「阻断并 400」。
  ⚠️ **风险面**：400 的设计本意是**阻止删掉配置的唯一承载**；若「静默撤销配置」是现行语义，则删材料会**改数据**
  而不是**阻断**，属数据完整性相关行为，**必须由你裁决哪边是准**（我不替你选）。
- **建议处置**：
  - 若「撤销配置」是**现行正确语义** → 就地推翻 phase98 §1.3 / phase99 §10 的 400 口径（⚠️ 注记 + 指向替代），
    并把这两条用例改为断言新契约（配置 `cancelled` + `session.flushes == []` 与否 + 审计字段）。
  - 若「400 阻断」是**正确语义** → 这是**真缺陷**（P1：删材料会静默撤销配置），应**单独立项**修复实现，
    **不要**改测试。

### 2.4 `test_phase99_delete_scope_and_review_state::test_material_delete_mode_never_reads_responsible_user_id`

- **现象**：防回退断言 `assert "responsible_user_id" not in src` 被违反。
- **依据（代码锚点 + 文档锚点）**：`archive_entry_service.material_delete_mode` 里有一段：
  ```python
  if (
      is_project_archive(archive)
      and item is not None
      and int(getattr(archive, "responsible_user_id", 0) or 0) == int(principal.user_id)
      and int(getattr(item, "user_id", 0) or 0) != int(principal.user_id)
  ):
      return MATERIAL_DELETE_DENY
  ```
  这正是 **`docs/phase99-...md` §0.1 矩阵第 23 行的明文口径**：
  「项目负责人（`archive.responsible_user_id == principal.user_id`）→ 协作人材料 **不可编辑、不可删除（deny）**」；
  `docs/phase100-collaborator-scope-and-bundle-download.md:30` 亦有同款（负责人对协作人材料**不可编辑 / 不可删除**）。
- **结论**：**守卫断言已过时，不是「已作废口径被写回」**。
  该 `responsible_user_id` 读点**有明文规格依据**（phase99 §0.1 / phase100），
  而这条断言（「材料删除裁决只认 `item.user_id`，不读 `responsible_user_id`」）与**同一份 phase99 文档的 §0.1 自相矛盾** ——
  没有这个读点，就无法区分「负责人看自己的材料」与「负责人看协作人的材料」，§0.1 第 23 行表达不出来。
  —— 你上一轮把这条列为「最危险（已作废口径被写回）」，**依据不支持这个判断**：反证在文档里。
- **建议处置**：**就地更新守卫**（而非改实现）——把断言从「全函数不得出现 `responsible_user_id`」
  改为「**除『项目档案负责人不可删他人材料』那一处外**不读」（用精确断言 / 切片断言），
  并加 ⚠️ 注记指向 phase99 §0.1 第 23 行。**需你确认**该行口径仍在生效（若已作废，则反过来删那个读点）。

---

## 3. 目标（按绝对缺口排序，**一次一个模块一个 commit**）

1. `maintenance_chain_service.py`（缺 1610）—— **首要**
2. `archive_service.py`（缺 731）
3. `task_service.py`（缺 697）
4. `user_service.py`（296）/ `conversion_service.py`（223）/ `category_service.py`（163）
5. 补充档：`role_service` / `organization_service` / `academic_year_service` / `statistics_service` / `system_config_service`

**优先补「改动时要经过的路径」**（不是随便凑覆盖率）：

`configure_project` · `create_project` · `list_assignments` · `update_project` · `reassign_project_owner` ·
`create_assignments` · `_entry_reads` · `create_archive` · `_archive_capabilities` · `submit_archive`

> 理由：这些是**后续 Phase 115/116 拆分时会动到**的路径。先给它们装上「安全带」，
> 拆分时才拿得住 —— 覆盖率在这里是**工具**，不是**KPI**。

---

## 4. 纪律

- **只加测试**：本批**不改任何 `app/` 下实现**（`app/` 的 diff 必须为空）。
- 测试暴露的 bug → **单独立项报告**（写进本文 §5 或独立文档），**不混进** Phase 118 的 commit，**不顺手修**。
- 一个模块一个 commit；commit 末尾带 `Agent: workbuddy`。
- 每批收口贴 `coverage_delta.py` 的前后对比；**覆盖率不得下降**。

---

## 5. 实施记录

（收口时按模块回填：新增用例 / 前后覆盖率 / 暴露的 bug 立项 / 偏差。）

### 5.0 各目标函数的**起点**（2026-10-13 实测，供后续批次对照）

函数级口径 = 该函数 `def` 行区间内的语句（用 `coverage.json` 的 `executed_lines` /
`missing_lines` 与源码 AST 的 `end_lineno` 求交）。

| 函数 | 位置 | stmts | covered | pct（起点） |
|---|---:|---:|---:|---:|
| `create_project` | `:4206-4610` | 134 | 1 | 0.7% → **63.4%**（§5.2） |
| `configure_project` | `:5801-6232` | 148 | 69 | **46.6%**（§5.1）（含其入口守卫，已补） |
| `list_assignments` | `:1406-1774` | 125 | 88 | **70.4%**（其他测试顺带覆盖，**已达目标**） |
| `update_project` | `:4744-4992` | 98 | 1 | 1.0% → **100.0%**（§5.3） |
| `reassign_project_owner` | `:5179-5406` | 69 | 1 | 1.4% → **100.0%**（§5.5） |
| `create_assignments` | `:573-794` | 107 | 1 | 0.9% → **100.0%**（§5.6） |

> 「covered=1」= 只有 `def` 那一行被执行 —— 这些函数此前**零测试**。

### 5.1 `maintenance_chain_service.configure_project`（入口守卫链）—— ✅ 已补（2026-10-13）

- **文件**：`backend/tests/test_phase118_configure_project.py`（原名 `test_phase114_configure_project.py`，
  同日随编号修正改名）。**10 个用例**，**零 DB** —— 最小桩 `_Session`（`get`→档案、`scalar`→成员行）
  + `monkeypatch._get_project_archive`，**0.04s** 跑完。
- **覆盖到的分支**：状态闸门（SUBMITTED / ARCHIVED / REJECTED → 400，含状态回显文案）、
  草稿态**不**走状态闸门、负责人必填（400「请先指定项目负责人」）、已有 OWNER 行时沿用不报错、
  `_get_project_archive` 三闸门（不存在 / 非项目档案 / 403 / 管理员绕过）。
- **覆盖率变化**：`maintenance_chain_service.py` `853 → 937`（**+84 行**），`34.6% → 38.0%`；
  文件级 `missing 1610 → 1526`。
- **暴露的 bug**：无（本批只加测试）。
- **偏差**：`_archive()` 桩最初漏给 `year` → 中段
  `year = int(getattr(payload, "year", 0) or archive.year)` 在 `archive.year is None` 时崩 `int(None)`。
  **这是桩缺字段、不是实现 bug**（真 `Archive` 必有 `year`）—— 先补齐桩再判实现。

### 5.2 `maintenance_chain_service.create_project`（守卫链 + 直建主路）—— ✅ 已补（2026-10-13）

- **文件**：`backend/tests/test_phase118_create_project.py`，**15 个用例**，0.14s。
  - **§1 守卫链（零 DB，8 测）**：项目名必填 / 学院必填 / 学年越界 / `category_id=0` 时
    「表不存在 → **404**」「表未绑栏目 → 400」/ 仅附件模式不得带表 / 一档案一表（Phase 80）/
    `FORM_ONLY` 必选一张表。
  - **§2 `use_director` 批量下发（2 测）**：未选教研室 → 400；某室缺主任 → **列出室名**报错。
  - **§3 负责人 / 协作人的组织范围（4 测）**：用户不存在 / 软删 → 404；教研室 scope 越界 →
    403「只能指定本教研室教师」；学院 scope 越界 → 403「只能指定本院教师」。
  - **§4 直建主路（1 测，最小桩）**：`repo.batch_create` / `archive_service.create_archive` /
    `_ensure_project_member_visibility_item` 三处替换后跑通，断言 batch → archive → 成员计数。
- **覆盖率变化（函数级）**：`create_project` **0.7% → 63.4%**（covered `1 → 85`，stmts 134，
  missing `133 → 49`）；`maintenance_chain_service.py` 文件级 `937 → 1032`（**+95**），`38.0% → 41.9%`。
- **暴露的 bug**：无（只加测试）。
- **偏差 / 未覆盖**：余下 49 行的**大头是「带表 + 有人」那条链**
  （`repo.assignment_create` + `repo.item_create` + `_ensure_project_member_visibility_item`
  的真实实现）—— 要覆盖它得把 `maintenance_repository` 的写路径一起打桩，**成本高于收益**；
  按纪律**不追 100%**。

### 5.3 `maintenance_chain_service.update_project`（守卫链 + 三条变更支路）—— ✅ 已补（2026-10-13）

- **文件**：`backend/tests/test_phase118_update_project.py`，**22 个用例**，0.11s，**零 DB**。
  最小桩 `_Session`（`get` 按 (模型, 主键)、`scalars` / `scalar` 按队列）+ 三个写库出口
  （`audit_repository.create_operation_log` / `notification_repository.create_many` /
  `repo.assignment_create` · `repo.item_create`）换成记账桩 —— 于是审计「发了几条」、通知
  「发给了谁」都能直接断言。
- **覆盖到的分支**：
  - **§1 守卫**：已提交 / 已归档 / 已撤销 → 400（参数化 3 例）；档案不存在 → 404；
    非项目档案 → 400；无管理权限码 → 403；学院管理员跨院 → 403。
  - **§2 负责人变更**：教师不存在 → 404；教研室 scope 越界 → 403；
    `keep_progress=True` 只换人（原 OWNER 降 CONTRIBUTOR、新负责人已在成员表则**升**不新建）；
    原无负责人 → `from: None` + **新建** OWNER 成员行；
    `keep_progress=False` → 原 pending 维护项作废（`cancelled`）并按原表单**重建**（2 项 → 4 次写）；
    脏数据双 OWNER → 另一条一并降级（「全局单 OWNER」双保险）。
  - **§3 协作人全量替换**：新增 / 无记录被移除 / **有维护记录保留成员行**（审计留痕）/
    新名单里已存在不动 / 名单里塞了负责人本人 → 静默丢弃；新协作人不存在 → 404。
  - **§4 截止日期 / 说明**：改截止 → **同步 pending 维护项**；`clear_deadline` → 清空且**不同步**；
    传同值 → 不算变更（不刷审计）；说明变更 → `changes["description"] is True`。
  - **§5 派生结果**：什么都没改 → `changes == {}` 且**不写审计、不发通知**；
    草稿无负责人 → 派生状态 `pending_config`。
- **覆盖率变化（函数级）**：`update_project` **1.0% → 100.0%**（covered `1 → 98`，stmts 98，
  missing `97 → 0`）。
- **文件级**：`maintenance_chain_service.py` `1032 → 1144`（**+112**）；总量 covered
  `12024 → 12136`（**+112**）。本批增量**全部**落在该文件 —— 用「排除本批测试文件重跑全量」
  复核过：其余文件 Δcovered = 0。
- **暴露的 bug**：无（只加测试；打到 100% 也没翻出契约问题）。
- **偏差**：首轮到 `96/98`，余下 2 行分别是「全局单 OWNER 双保险的降级」与
  「协作者已在名单里的 `continue`」—— 都是**真实语义分支**（不是纯防御），各补一条用例后归零。

### 5.4 本批之外的一处 ⚠（继承，非本批引入）

`coverage_delta.py` 报 `app/services/conversion_engine.py` **⚠ Δcovered -3**（冻结基线 `132` → 本次 `129`）。

**与本批无关**，两条实证：

1. 把本批新增的测试文件 `--ignore` 掉重跑全量 → 该文件仍是 `129`，**Δ = 0**；
   本批的 +112 行**全部**落在 `maintenance_chain_service.py`，其余文件 Δcovered 均为 0。
2. 上一批（`f132acc`）记录的是 `132`，**无 ⚠** —— 而那一次与本轮的测试文件集**相同**
   （本轮只是多加了一个文件、且已排除）。同一文件集两次全量跑给出 `129` / `132` 两个值，
   说明该文件的全量覆盖率本身**在 ±3 行抖动**。

抖动范围集中在 `_find_libreoffice`（`shutil.which` / `Path.exists` 探测）、`subprocess.run`、
Pillow、PyMuPDF 这些**依赖外部二进制或可选库**的分支上（本机无 LibreOffice）。

→ 属 `conversion_engine` 自身的**环境/跨批次抖动**，归其负责人收口，**不阻塞**本批。

### 5.5 `maintenance_chain_service.reassign_project_owner`（两种改派模式）—— ✅ 已补（2026-10-13）

- **文件**：`backend/tests/test_phase118_reassign_project_owner.py`，**18 个用例**，0.17s，**零 DB**。
  桩法同上批，另加 `_sync_member_scope` / `_ensure_project_member_visibility_item` /
  `repo.assignment_get` 三个出口的记账桩。
- **覆盖到的分支**：
  - **§1 守卫**：已提交 / 已归档 / 已撤销 → 400（参数化 3）；**没有 OWNER 行** → 400（待配置）；
    新负责人 = 现负责人 → 400；新负责人不存在 / 软删 → 404；教研室 scope 越界 → 403。
  - **§2 `mode=reset`**：`form_id is None` 的项走 `_ensure_project_member_visibility_item`
    （补到 → 计数 +1；已存在 → **不计**）；新负责人已有同表项 → **重置该条**为 pending
    （2026-10-05 修复：绝不建第二条）；没有同表项 → `assignment_create` + `item_create` 重建；
    原负责人仍有非取消项 → **保留成员行**并重算其 `assigned_scope`。
  - **§3 `mode=keep_progress`**：维护项 + 其 `assignment` 行一起换 `user_id`（**进度 / 状态不动**）；
    新负责人已在成员表 → 升级 OWNER；不在 → 新建 OWNER 行；脏数据另有 OWNER → 一并降级。
  - **§4 审计 / 通知 / 返回体**：`detail` 为 `{action, mode, from, to, reason, items_touched}`
    （`action` 折进 `detail` 落 `OperationLog`），`target_type/target_id/target_name` 正确；
    通知发给新旧负责人；**文案按模式分流**（保留进度 / 重新指派）。
- **覆盖率变化（函数级）**：`reassign_project_owner` **1.4% → 100.0%**（covered `1 → 69`，stmts 69，
  missing `68 → 0`）。
- **文件级**：`maintenance_chain_service.py` `1144 → 1212`（**+68**）；总量 covered
  `12136 → 12204`（**+68**），同样全部落在该文件。
- **暴露的 bug**：无（只加测试）。
- **偏差**：首轮 1 例失败 —— 我把 `action` 断言在顶层 kw 上，实际 `_project_audit` 把它折进
  `detail`。改成 `audit["detail"]["action"]` 并补 `target_*` 断言后通过。**是测试自己的错**。

### 5.6 `maintenance_chain_service.create_assignments`（批量建维护项 + 幂等复活）—— ✅ 已补（2026-10-13）

- **文件**：`backend/tests/test_phase118_create_assignments.py`，**28 个用例**，0.12s，**零 DB**。
  桩：`repo.dept_task_get` / `repo.entry_get` / `organization_repository.get_by_id` /
  `repo.assignment_create` / `repo.item_create` / `_deadline_default` / `queue_event` 全部记账化。
- **覆盖到的分支**：
  - **§1 学院任务通道**：任务不存在 → 404；**跨教研室** → 403；任务未接收（pending）→ 400；
    成功路径的组织范围取自**任务**（不是 payload）。
  - **§2 无任务直配（指定教研室）**：目标不存在 / 软删 → 400；不是教研室（`DepartmentType.COLLEGE`）→ 400；
    学院管理员跨院 → 403；教研室管理员配他室 → 403；`target.parent_id` 推导 college。
  - **§3 无任务直配（按人推导教研室）**：人员不存在 → 404；**没有教研室归属** → 400（文案带姓名）；
    跨院人员 → 403；成功路径落在**该人自己**的组织上。
  - **§4 表格 / 词条四道校验（Phase 49 / 30）**：表不存在 → 400；仅附件却挂词条 → 400；
    词条与表不匹配（含词条缺失）→ 400；词条停用 → 400；既不开在线填报也不开附件 → 400；
    不选表 = 仅附件维护项（`form_id is None`）。
  - **§5 幂等 / 复活**：配置 `active` **且** 维护项本就待维护 → `skipped`（一行不动）；
    命中已有行（非 active 或维护项非待维护）→ **复用复活**并重置维护项（清 `archive_id` /
    `form_instance_id` / `submitted_at` / `reviewed_at` / `reject_reason`）；
    配置在但维护项被删 → 复活同时**补建**；`user_ids` 去重且过滤非正数；多人混合计数各自独立。
  - **§6 截止日期兜底**：留空 → `_deadline_default(year, term)` 并落到维护项上。
- **契约发现（非 bug，已写死用例）**：任务通道只有「该教研室的管理员」能走 —— 学院管理员
  `department_id is None` 会撞上 `None != task.department_id` → 403。这是设计意图
  （学院下发任务、教研室自行配置，学院不越位替教研室配人），**不改实现**。
- **覆盖率变化（函数级）**：`create_assignments` **0.9% → 100.0%**（covered `1 → 107`，stmts 107，
  missing `106 → 0`）。
- **文件级**：`maintenance_chain_service.py` `1212 → 1320`（**+108**）；总量 covered
  `12204 → 12312`（**+108**）。
- **暴露的 bug**：无（只加测试）。
- **偏差**：首轮有两处**桩自身**的问题，都不涉及实现 ——
  ① 假 id 用 `800 + len(repo_calls)` 在 append **之后**取值，会多算 1（改成固定 id）；
  ② `org_target` 缺省给 `None`，导致 form / entry / 幂等用例被「目标教研室」这道前置门提前挡掉
  （改成缺省给一个合法教研室，需要它缺失的用例自行置 `None`）。

### 5.7 Step 4 收口：6 个目标函数全部完成（2026-10-13）

| # | 函数 | 起点 | 终点 | 用例 | commit |
|---|---|---|---:|---:|---|
| 1 | `configure_project` | 46.6% | **46.6%**（入口守卫已补，见 §5.1） | 10 | v3 批 |
| 2 | `create_project` | 0.7% | **63.4%**（§5.2） | 15 | `f132acc` |
| 3 | `list_assignments` | 70.4% | **70.4%**（其他测试顺带覆盖，**已达目标**） | — | — |
| 4 | `update_project` | 1.0% | **100.0%**（§5.3） | 22 | `81b7285` |
| 5 | `reassign_project_owner` | 1.4% | **100.0%**（§5.5） | 18 | `ac7c3c0` |
| 6 | `create_assignments` | 0.9% | **100.0%**（§5.6） | 28 | 本批 |

- **只加测试**：`app/` 下 diff 为空（6 批合计 0 行实现改动）。
- **文件级累计**：`maintenance_chain_service.py` `853 → 1320`（**+467 行**，`34.6% → 53.6%`），
  `missing 1610 → 1143` —— 本文件仍是全后端最大缺口，但**已从「零测试」变成「主干有网兜」**。
- **总量**：`11846 → 12312`（**+466**），`60.91% → 63.31%`。
- **暴露的 bug**：**0 条**（6 批均无实现缺陷；两处契约疑问都核为设计意图并写死用例）。
- **未达 ~70% 的两个函数**：`configure_project` 46.6%、`create_project` 63.4% —— 剩余缺口都在
  「要连 repository 真实写路径一起打桩」的昂贵分支上（§5.2 已记），按纪律**不追 100%**；
  如需继续，建议单开一批并明确「允许打桩到哪个深度」。
