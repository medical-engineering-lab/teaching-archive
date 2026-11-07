# Phase 118-B · `task_service` 覆盖率补测

> **只加测试，不改 `app/` 实现。** 发现问题单独立项，不混进补测试的 commit。
> 本文件按「函数」分节追加；每节的判据不是百分比，而是**「改这个函数时有没有网兜」**。

---

## 1 · 起点基线（本批开始前，实测）

```
覆盖率总量        63.31%（12,312 / 19,447 语句）
门禁基线          ruff clean ／ mypy 14 errors / 5 files
                  pytest 10 failed（9 条无 DB 的 ConnectionRefused + test_phase92×1）
                  ／ 1918 passed ／ 10 skipped
```

**目标文件**：`backend/app/services/task_service.py` —— 2726 行 / 68 函数 /
**30.9%（covered 311 / stmts 1008，缺 697）**，是继 `maintenance_chain_service`
之后的全后端第二大缺口。

### 1.1 目标函数函数级起点（实测）

| 函数 | 行号 | 行数 | `stmts` | 起点 covered | 起点 % |
|---|---|---:|---:|---:|---:|
| `publish_tasks` | `:1383-1601` | 219 | 93 | 1 | **1.1%** |
| `submit_item` | `:1151-1245` | 95 | 38 | 28 | 73.7% |
| `review_item` | `:1248-1339` | 92 | 40 | 26 | 65.0% |
| `assign_items` | `:2540-2624` | 85 | 44 | 1 | **2.3%** |
| `_sync_task_intent` | `:501-573` | 73 | 38 | 1 | **2.6%** |

> 为什么先做这五个：`publish_tasks` / `submit_item` / `review_item` / `assign_items`
> 是**用户每天直接接触**的业务（发布任务 / 提交 / 审核 / 分配），
> `_sync_task_intent` 分支密度最高（12 分支 / 73 行）。

---

## 2 · 桩纪律（本批沿用交办 §2 六条）

1. **只加测试，不改 `app/` 实现。**
2. **先找最大业务函数**，不追求全文件覆盖。
3. **桩只替边界**（DB、通知、队列、外部服务）；**不替业务判断**。
4. **不 mock 同一文件里的业务函数。**
5. 每发现业务冲突**先停、写 DR**，不自行裁决。
6. **收手判据**：主要业务函数到 ~70–100%，且**没有再出现「需要越过业务判断去打通桩」的分支**。

### 2.1 第 3 / 4 条在本批的落法（一次明确的取舍）

这两条最容易做成「为了好测而把被验的代码换掉」。本批**刻意反向**：
`_validate_assignee` / `_sync_task_intent` / `recalculate_task` / `_audit` /
`_review_chain_precheck` / `_ensure_submit_rights` / `_get_item` / `_item_reads` /
`_generate_pdf_on_approve` / `_archive_on_approve`
**全部跑真实实现**，只把它们的**下游出口**换桩：

| 真实跑的业务函数 | 只换掉的下游（边界） |
|---|---|
| `_validate_assignee` | `user_repository.get_by_id` |
| `_sync_task_intent` | `session.execute` / `session.add` / `session.delete` / `session.flush` |
| `recalculate_task` | `task_repository.list_items` / `archive_counts_by_item` / `system_config_service.business_today` |
| `_audit` | `audit_repository.create_operation_log` |
| `_review_chain_precheck` | `system_config_repository.get_effective` / `category_repository.list_requirements` / `review_grant_service.missing_reviewer_orgs` |
| `_ensure_submit_rights` | `review_grant_service.resolve_reviewers`（仅管理员代提交时会走到） |
| `_get_item` / `_item_reads` | `task_repository.get_item` / `get_tasks_by_ids` / `user_repository.user_labels` / `roles_for_users` |
| `_generate_pdf_on_approve` | `form_pdf_service.instances_for_item` / `generate_pdf` |
| `_archive_on_approve` | `archive_repository.create` / `archive_file_repository.*` |

**代价**：桩要按调用序备好 `session.execute` 的结果队列 → 比「把业务函数整个换掉」脆。
**收益**：这批的断言是打在**真实判断**上的，而且顺带把非目标函数一起打了上去
（见 §4.1 的「溢出」列）。

---

## 3 · 分函数记录

### 3.1 `task_service.publish_tasks`（发布任务向导主路）—— ✅ 已补（2026-10-13）

- **文件**：`backend/tests/test_phase118b_publish_tasks.py`，**26 个用例**（含 3 组参数化），
  0.30s，**零 DB**。
- **桩**：`_Session` 的 `execute` 按**队列**吐行（`select(Department)` / `select(ArchiveForm.id)` /
  `select(TaskRequiredForm)` 共用），`add` / `delete` / `flush` 记账；
  四个 repository + `system_config` + `business_today` + 审核授权换桩。
  `PublishRequest` 用**真实 schema** 构造 —— 字段改名这里会先炸。

- **覆盖到的分支**：
  - **§1 守卫链**：学年不存在 → 400 `ACADEMIC_YEAR_NOT_FOUND`；学年停用 → 400 `RESOURCE_DISABLED`；
    主题**缺失 / 软删 / 停用** → 400（参数化 3 例）；主题 `level != 1` → 400「不是顶层主题」；
    `bind_mode=SPECIFIED` 未勾表 → 400；勾 2 张表只 1 张启用 → 400
    （**按 id 集合数量比对**，不是「至少一张活着」）。
  - **§2 成员过滤与分组**：越权成员 → 跳过且**不中断**，明细带**姓名**
    （2026-10-01 修复：原先只有 `user_id`，前端无法直接读）；成员查无此人 / 已禁用 → 跳过；
    未归属学院/教研室 → 跳过（任务是组织级的）；`COLLEGE` / `DEPARTMENT` 同范围的**放行**分支。
  - **§3 建任务 / 复用任务**：`topic_ids` 去重后**每个「主题 × 组织」1 个任务**、
    成员各 1 条任务项；新建 + `SPECIFIED` → 逐条写 `TaskRequiredForm`
    （含 `copies` / `sort` / `created_by`）；已存在同键任务 → **真实 `_sync_task_intent`**
    覆盖式同步（清单**增/删/改**、`requirement`、`deadline`、`kind`、`updated_at`）；
    `bind_mode=NONE` **不**把已指定表格的任务退回「不限表格」。
  - **§4 任务项续号**：已有该成员任务项 → 幂等跳过；`force_add=True` → 从 `max_item_no` 续号追加；
    `payload.name` 覆盖默认标题（`主题名-姓名-序号`）。
  - **§5 审核链前置校验（真实 `_review_chain_precheck`）**：开关默认关 → 放行；
    开关开但**无受影响组织**的四种成因（教研室行缺失 / `parent_id` 为空 / 学年要求非 required /
    `form_frequency` 为手动触发）→ 放行；开关开 + 缺授权 → 400 并**只列受影响组织名**。

- **覆盖率变化（函数级）**：

  | 函数 | 起点 | 终点 | 说明 |
  |---|---:|---:|---|
  | `publish_tasks` | 1.1% | **98.9%**（92/93） | 目标函数 |
  | `_sync_task_intent` | 2.6% | **100.0%** | **溢出**（真实跑） |
  | `recalculate_task` | — | **100.0%** | **溢出**（真实跑） |
  | `_review_chain_precheck` | — | **100.0%** | **溢出**（真实跑） |
  | `_validate_assignee` | — | **100.0%** | **溢出**（真实跑） |

  唯一未覆盖：`publish_tasks:1472` 的 `continue`（`if key in seen_pairs`）。
  **实测为不可达防御** —— `groups` 是以 `(college_id, department_id)` 为键的 dict，
  迭代 `groups.items()` 天然不会出现重复 key。**不是 bug，也不值得为它改实现。**

- **文件级**：`task_service.py` `311 → 469`（**+158**，`30.9% → 46.5%`）。
- **暴露的 bug**：无（只加测试）。
- **契约钉住（本节真产出）**：
  1. **绑表模式按「id 集合数量」校验**：勾 2 张表只 1 张启用 → 400。不是「过滤掉无效的继续走」。
  2. **越权成员只跳过、不中断**，且跳过明细**必须带姓名** —— 这是 2026-10-01 的修复点，
     原先只有 `user_id`，前端只能干瞪眼。
  3. **`bind_mode=NONE` 不后退**：已指定表格的任务不会被「不限表格」的下发覆盖（防误伤）。
  4. **任务项幂等 + 续号**：默认「已有该成员任务项就跳过」，`force_add` 时才追加，
     且 `item_no` 从 `max_item_no`（**含软删行**）续，不回填空洞。
  5. **审核链前置校验的四种「不受影响」成因**全都要放行 —— 任一被误判成「受影响」，
     发布就会被一条与本次下发无关的组织缺授权卡死。

### 3.2 `task_service.submit_item`（提交进入审核 / 免审直通）—— ✅ 已补（2026-10-13）

- **文件**：`backend/tests/test_phase118b_submit_item.py`，**11 个用例**（含 1 组参数化），
  0.21s，**零 DB**。补齐 `tests/test_tasks.py` 未盖到的 10 行（全落在免审直通分支）。
- **桩**：`_Session` 的 `execute` 按**队列**吐行 + `scalar_one_or_none()`
  （`_archive_on_approve` / `_demote_archive_on_reject` / `_filled_forms_by_item` 共用）；
  `task_repository` / `user_repository` / `audit_repository` / `form_service` /
  `form_pdf_service` / `notification_service` / `review_grant_service` 换桩。

- **覆盖到的分支**：
  - **§1 权限面**：非负责人**且**无 `task:submit` → 403（文案写死）；持 `task:submit`
    的管理员可**代提交**他人任务项（走真实 `_ensure_task_scope`）。
  - **§2 状态面**：`completed` / `reviewing` / `waived` → 400（参数化 3 例），
    仅 `pending` / `overdue` / `rejected` 可提交。
  - **§3 内容前置**：无档案 **且** 表单没内容 → 400，**文案来自表单引擎**
    （不是任务服务自己编的）；无档案但表单内容完整 → 放行（Phase 18 放宽）。
  - **§4 进入审核**：有审核人 → `submitted`（**不是** `completed`）、通知审核人、
    审计 `detail` 逐字段（`auto_approved=False` + `pruned_empty_instances`）。
  - **§5 重提**：`submitted_at` 保留**首提**时间（退回重提不覆盖）。
  - **§6 免审直通**（原缺口）：解析不到审核人 → `completed`、
    `reject_reason` 清空、`reviewed_by` = **负责人本人**、`reviewed_at` = 提交时刻、
    **不**通知下级；归档链抛异常（如转换环境不可用）→ **不阻断**提交。

- **覆盖率变化（函数级）**：

  | 函数 | 起点 | 终点 | 说明 |
  |---|---:|---:|---|
  | `submit_item` | 73.7% | **100.0%**（38/38） | 目标函数 |
  | `_ensure_submit_rights` | — | **100.0%** | **溢出**（真实跑） |
  | `_archive_on_approve` | 2.2% | 17.8%（8/45） | **溢出**（真实跑，命中「未绑主题立即返回」） |

- **文件级**：`task_service.py` `469 → 515`（**+46**，`46.5% → 51.1%`）。
- **暴露的 bug**：无（只加测试）。
- **契约钉住（本节真产出）**：
  1. **`task:submit` 独立于 `task:manage`**（Phase 23 阶段四 4.3）：教师持该码即可提交，
     且非负责人仍须落在数据范围内 —— 两条判定不能合并成一条。
  2. **`submitted_at` 只写首次**：退回再提交**不**刷新它 —— 首提时间是考核口径，
     被覆盖会让「按时提交率」失真。
  3. **免审直通 = `completed` + `reviewed_by` 写负责人本人**（**不是** `None`）：
     统计口径里它算「已审核通过」，`reviewed_by` 留空会让审核留痕断链。
  4. **免审直通不发通知**：没有下级审核人可提醒；发了就是噪音（还会暴露「未配审核授权」）。
  5. **PDF / 归档全程 try/except，失败不回滚提交** —— 归档是尽力而为，
     转换环境（LibreOffice）不可用时**不能**把教师的提交动作一起废掉。

### 3.3 `task_service.review_item`（受理 / 通过 / 退回）—— ✅ 已补（2026-10-13）

- **文件**：`backend/tests/test_phase118b_review_item.py`，**11 个用例**（含 1 组参数化），
  0.13s，**零 DB**。`tests/test_tasks.py` 已盖住 approve 三例（PDF 成功 / 无实例 /
  PDF 失败）与两条 403 守卫（不得自审、审核链未命中），本文件补齐余下支路。
- **桩**：`_Session.execute` 按队列吐行，且**队列元素若是异常实例就直接抛它** ——
  用来模拟「这一枪打库就失败」，验「失败不阻断」的兜底分支；
  `_Result` 备齐 `scalars()` / `scalar_one_or_none()` / `__iter__`。

- **覆盖到的分支**：
  - **§1 状态面**：`pending` / `completed` / `rejected` / `waived` → 400（参数化 4 例），
    仅 `submitted` / `reviewing` 可审 —— **已退回的也要重新提交才能再审**。
  - **§2 `start` 受理**：`submitted` → `reviewing`；**不写** `reviewed_by` / `reviewed_at`、
    **不**生成 PDF、**不**发通知。
  - **§3 `approve` 通过**：`completed` + 记审核人/时刻；无表单实例 → `pdf_generated=None`；
    任务未绑主题 → 归档返回兜底理由**并进审计**（不是静默吞掉）；
    归档链抛异常 → `archive_error` **只记安全文案**（驱动/SQL 原文绝不外泄）。
  - **§4 `reject` 退回**：`rejected` + 原因落库 + **通知负责人（含原因）**；
    已归档成果**拉回 `draft`**；没有已归档成果时空转不抛；
    **「拉回草稿」失败不阻断退回**。

- **覆盖率变化（函数级）**：

  | 函数 | 起点 | 终点 | 说明 |
  |---|---:|---:|---|
  | `review_item` | 65.0% | **100.0%**（40/40） | 目标函数 |
  | `_demote_archive_on_reject` | — | **100.0%** | **溢出**（真实跑） |
  | `_archive_on_approve` | 17.8% | 51.1%（23/45） | **溢出**（真实跑，含「建档案失败」路径） |

- **文件级**：`task_service.py` `515 → 550`（**+35**，`51.1% → 54.6%`）。
- **暴露的 bug**：无（只加测试）。
- **契约钉住（本节真产出）**：
  1. **`start`（受理）不算「审过」**：不写 `reviewed_by` / `reviewed_at`。
     受理只是「我正在看」；写了会让「谁审的」在受理阶段就有值，审核留痕失去区分度。
  2. **归档失败只记 `safe_failure_text`**（Phase 62 口径）：`archive_error` 里**绝不能**
     出现 SQLAlchemy / asyncpg 原文 —— 它会被前端直接显示。
  3. **归档的兜底理由也要进审计**：`{"archive_error": "任务未绑定主题，无法自动归档"}`
     是**可诊断信息**，静默吞掉会让「档案怎么没生成」无从查起。
  4. **`reject` 的档案降级是副作用，失败不阻断退回**：退回的语义价值是「交回负责人重做」，
     不能因为档案降级失败就卡住。
  5. **`reject` 必须通知负责人（含原因）**：退回不通知 = 负责人不知道「东西被退回来了」。

### 3.4 `task_service.assign_items`（批量改派任务项负责人）—— ✅ 已补（2026-10-13）

- **文件**：`backend/tests/test_phase118b_assign_items.py`，**12 个用例**（含 1 组参数化 ×3），
  0.16s，**零 DB**。
- **桩**：本函数**不打库**，所以 `_Session` 只需 `flush` 记账；user / task repository +
  `business_today` + `notify_assigned` 换桩。另加两个**调用计数器**
  （`items_by_ids_calls` / `list_items_calls`）—— 用来断言「校验在前」与「重算去重」
  这两条**顺序/次数**语义（覆盖率数字看不出来的东西）。

- **覆盖到的分支**：
  - **§1 守卫面**：改派对象越权 → 403 **整批中止**，且 `items_by_ids` **一次都没被调用**；
    改派对象查无此人 → 400。
  - **§2 计数面**：`item_ids` 里查不到的 id → `skipped`；任务项所属任务已不存在 → `skipped`；
    **任务越界 → `conflicts`**（不是整批 403）；`submitted` / `reviewing` / `completed`
    的任务项 → `skipped`（`append` 与 `replace` **两种模式都各试一遍**）；
    目标负责人 = 现负责人 → `skipped`（幂等）。
  - **§3 改派主路**：换 `responsible_user_id` + 通知**新**负责人（`assigned_by` / `assigned_at`）
    + 审计 `changes` 逐条记「从谁到谁」。
  - **§4 重算面**：同一任务下改派多条 → `affected_task_ids` 按 **`set` 去重**，
    `list_items`（= `recalculate_task`）只被调 **1** 次；且真实重算生效
    （改派后 `required_count == 2`）。

- **覆盖率变化（函数级）**：

  | 函数 | 起点 | 终点 | 说明 |
  |---|---:|---:|---|
  | `assign_items` | 2.3% | **100.0%**（44/44） | 目标函数 |
  | `_reassign_item` | — | 83.3%（5/6） | **溢出**（真实跑；余 1 行为调用方已挡的同人早退） |

- **文件级**：`task_service.py` `550 → 602`（**+52**，`54.6% → 59.7%`）。
- **暴露的 bug**：无（只加测试）。
- **契约钉住（本节真产出）**：
  1. **越权改派对象 = 整批 403 中止**，不是逐条跳过。改派是归属变更，
     「部分成功」比「整批失败」更难收拾 —— 调用方会以为改上了。
  2. **任何模式都不许改派已提交/待审核/已完成的任务项**（2026-09-30 修复）。
     顺带钉出一个**事实**：`AssignRequest.mode`（`append` / `replace`）**在实现里根本没被读**，
     两种模式行为完全一致 —— 这正是那条修复的直接后果（原实现只在 `append` 分支跳过，
     `replace` 会把 `completed` 的项静默转走）。**字段是遗留的，别指望它切分支。**
  3. **任务越界算 `conflicts`，不整批 403**：单个任务项不可见不该废掉整批改派。
  4. **受影响任务 `set` 去重后各重算一次**：一条任务挂几十个任务项是常态，
     不去重就是几十次全量重算。
  5. **零改动也写审计**：`assign` 动作发生过就留痕（`changes: []`），
     否则「点了没反应」和「没点过」在日志里无法区分。

### 3.5 `task_service.replace_required_forms`（整体替换应提交清单）—— ✅ 已补（2026-10-13）

- **文件**：`backend/tests/test_phase118b_replace_required_forms.py`，**7 个用例**，
  0.60s，**零 DB**。
- **桩**：`_Session.execute` 按队列吐行（表单查 / 旧清单查 / 移除项实例查 / delete / 回读）；
  `_Result` 备 `scalars()` / `all()` / `scalar_one_or_none()` / `first()` / `__iter__`。
  真实跑 `_get_task` / `_ensure_task_scope` / `_audit` / `list_required_forms_for_task`，
  只换 `task_repository.get_task_by_id` / `list_items` 与 `audit_repository.create_operation_log`。

- **覆盖到的分支**：
  - **§1 守卫面**：提交的 `form_id` 不存在或 `status != 1` → 400 `INVALID_PARAMETER`
    （且**一行不落库**）；`form_ids` 用 `dict.fromkeys` 去重（作用于「查表」与「审计 form_ids」）。
  - **§2 冲突面**：被移除旧清单项已有 `ArchiveFormInstance` → 409 `CONFLICT`，
    **整批中止不落库**（8.12 规则）。
  - **§3 主路**：删全部旧行、按 `(sort, form_id)` **稳定排序**加新行、
    `created_by = principal.user_id`、审计 `required_forms_update`（target_name 带任务 id）。
  - **§4 返回面**：经真实 `list_required_forms_for_task` 回读新清单
    （`item_id=None` → `done` 恒 `False`）。

  > 两个**未定义点**（重复 `form_id` 的入参行为、409 文案字段口径）曾挂 `xfail` 指
  > [`docs/decisions/DR-003`](decisions/DR-003-replace-required-forms-contract.md)；
  > **2026-10-14 两点均已裁决落地**（见该 DR 裁决补记①②），`xfail` 已清零 —— 见下方契约第 4 条。

- **覆盖率变化（函数级）**：

  | 函数 | 起点 | 终点 | 说明 |
  |---|---:|---:|---|
  | `replace_required_forms` | 3.4% | **100.0%**（29/29） | 目标函数 |
  | `list_required_forms_for_task` | — | **100.0%**（8/8） | **溢出**（真实跑） |

- **文件级**：`task_service.py` `602 → 637`（**+35**，`59.7% → 63.2%`）。
- **暴露的 bug**：无（只加测试）。
- **契约钉住（本节真产出）**：
  1. **表单不存在或停用（`status != 1`）→ 400，且一行不写**：校验在**任何写库之前**，
     不「过滤掉无效的继续走」。
  2. **已有实例的清单项不可删除 → 409，整批中止**（8.12 规则）：新增/改份数可以，
     删有实例的项必须先撤回提交。
  3. **加行 `created_by = principal.user_id` 且按 `(sort, form_id)` 稳定排序**。
  4. **两个 DR-003 契约点（2026-10-14 裁决落地，`xfail` 清零）**：
     - **重复 `form_id` → 400**「同一张表只能出现一次，份数请用 copies 表达」：
       校验在**查表之前**（DR-003 补记①）。
     - **409 文案必须带表号表名**：改实现 —— 查表集合扩为 `items ∪ 现有`，
       「不存在/停用 → 400」校验仍只走 items 的 form_ids（DR-003 补记②）。

### 3.6 `task_service._reviewable_items`（待我审核池可见性）—— ✅ 已补（2026-10-13）

- **文件**：`backend/tests/test_phase118b_reviewable_items.py`，**11 个用例**，0.55s，**零 DB**。
- **桩**：本函数**不打库**（`session` 只作哑参，全部边界已换桩）；真实跑
  `_reviewers_for_item`，只换 `review_grant_service.active_grants_for_user` / `resolve_reviewers`、
  `task_repository.list_reviewable_items` / `get_tasks_by_ids`、`user_repository.roles_for_users`。

- **覆盖到的分支**：
  - **§1 空池早退**：无授权 / 授权非学院非教研室 / 无候选 → 空列表。
  - **§2 组织过滤**：`COLLEGE_ADMIN` 命中 `college_ids` 放行（无论教研室）、
    `ROOM_TEACHER` 命中 `room_ids` 放行、任务项学院与教研室都不命中 → 跳过。
  - **§3 审核人解析**：真实 `_reviewers_for_item` 用 `resolve_reviewers` 返回判定命中；
    解析给他人 → 跳过；候选任务已不存在 → 跳过（不崩）。
  - **§4 缓存面**：缓存键 `(responsible, college, department)` 去重 ——
    同负责人同组织只解析一次（计数器断言 `resolve_reviewers` 调 1 次）、不同组织重新解析。
  - **§5 截断面**：命中满 100 立即 break，第 101 条不解析（计数器断言）。

- **覆盖率变化（函数级）**：

  | 函数 | 起点 | 终点 | 说明 |
  |---|---:|---:|---|
  | `_reviewable_items` | 36.7% | **100.0%**（30/30） | 目标函数 |
  | `_reviewers_for_item` | — | 83.3%（5/6） | **溢出**（缺 1 行 = `roles is None` 才走的 `_roles_of_user`，本函数恒传 `responsible_roles`） |

- **文件级**：`task_service.py` `637 → 656`（**+19**，`63.2% → 65.1%`）。
- **暴露的 bug**：无（只加测试）。
- **契约钉住（本节真产出）**：
  1. **审核权完全由「审核授权」决定**（`active_grants_for_user`），与职务/角色/数据范围无关
     （2026-10-01 口径）。
  2. **学院层级 = 整院可见，教研室层级 = 本教研室可见**：`college_id in college_ids` 与
     `department_id in room_ids` 是两条独立判定，二者都不命中才跳过。
  3. **自审禁止**：`list_reviewable_items` 传 `exclude_user_id=principal.user_id`。
  4. **缓存键含组织**：同负责人但不同学院/教研室 → 必须重新解析审核人。
  5. **单次最多返回 100 条**（`len(result) >= 100` 即 break）。

### 3.7 `task_service._archive_on_approve`（审核通过 → 成果入库）—— ✅ 已补（2026-10-13）

- **文件**：`backend/tests/test_phase118b_archive_on_approve.py`，**9 个用例**（含 1 组参数化），
  0.58s，**零 DB**。前几批已"路过"打到 51.1%（未绑主题立即返回），本文件补齐两个大分支。
- **桩**：`_Session.execute` 按队列吐行（查 topic / Department / existing Archive / 已用编号）；
  真实跑 `recalculate_task`，只换 `archive_repository.create` / `archive_file_repository.create_file` /
  `create_version` / `storage_drivers.get_storage_driver`、`task_repository.list_items` /
  `archive_counts_by_item`、`system_config_service.business_today`。

- **覆盖到的分支**：
  - **§1 已有档案**：`draft` / `submitted` → `archived`（参数化 2 例，复用同一档案不新建）；
    `archived` 已是终态 → `changed=False` 不重算。
  - **§2 新建档案**：自动编号 `{code}-{year}-{org}-{seq:03d}`（无 PDF 不写版本）；
    编号冲突 → `seq` 递增。
  - **§3 PDF 版本链**：多条 PDF 各写一个 file + version，第 1 个为 `current_version`，
    `archive_version_ids` 列表 + `archive_version_id` 指向第 1 个；单条 PDF 即当前版本。
  - **§4 未绑主题**：立即返回兜底理由，不建档案。

- **覆盖率变化（函数级）**：

  | 函数 | 起点 | 终点 | 说明 |
  |---|---:|---:|---|
  | `_archive_on_approve` | 51.1% | **100.0%**（45/45） | 目标函数 |
  | `archive_no_candidate` | — | **100.0%** | **溢出**（纯函数） |

- **文件级**：`task_service.py` `656 → 678`（**+22**，`65.1% → 67.3%`）。
- **暴露的 bug**：无（只加测试）。
- **契约钉住（本节真产出）**：
  1. **已有档案 `draft` / `submitted` 都升 `archived`**：退回重提复用同一档案，不新建第二份。
  2. **归档结果恒为 `archived`**（Phase 31 收口）：`auto_archive` 参数保留为向后兼容入参，
     但不再落地「待归档」二次确认。
  3. **自动编号冲突时 `seq` 递增**，且 `name` 用 `org.name`（有组织时）而非 `org_code`。
  4. **PDF 版本链第 1 个是 `current_version`**（`archive.current_version_id = version[0].id`）。
  5. **未绑主题 → 返回 `{"archive_error": ...}`**（可诊断信息，不是静默吞掉）。

---

## 4 · 收口表

### 4.1 函数进度（累计）

| # | 函数 | 起点 | 当前 | 用例 | commit |
|---|---|---:|---:|---:|---|
| 1 | `publish_tasks` | 1.1% | **98.9%**（92/93） | 26 | `f1b4087` |
| 2 | `submit_item` | 73.7% | **100.0%**（38/38） | 11 | `323bec3` |
| 3 | `review_item` | 65.0% | **100.0%**（40/40） | 11 | `e395c8f` |
| 4 | `assign_items` | 2.3% | **100.0%**（44/44） | 12 | `fb153ed` |
| 5 | `_sync_task_intent` | 2.6% | **100.0%**（38/38） | 溢出（随 #1） | `f1b4087` |
| 6 | `replace_required_forms` | 3.4% | **100.0%**（29/29） | 7 | `6e333a3` |
| 7 | `_reviewable_items` | 36.7% | **100.0%**（30/30） | 11 | `e604993` |
| 8 | `_archive_on_approve` | 51.1% | **100.0%**（45/45） | 9 | `910e810` |

**交办清单里的另外 4 个目标函数**（本文件 §1.1 列过的那批之外）：`list_checklist_presets`
已被**其他测试顺带**打到 **84.4%**（27/32）—— 已越过 ~70% 收手线，**不单开批**；
其余三个见 §5。

**溢出（本批未立项、被真实跑满）**：`recalculate_task` **100%** /
`_review_chain_precheck` **100%** / `_validate_assignee` **100%** /
`_ensure_submit_rights` **100%** / `_demote_archive_on_reject` **100%** /
`list_required_forms_for_task` **100%** / `archive_no_candidate` **100%** /
`_reviewers_for_item` 83.3% / `_reassign_item` 83.3%。

> 溢出是 §2.1 那条取舍的直接结果：**让业务函数跑真实实现**，被它调到的下游判断
> 就一起有了网兜。这也是为什么 `_sync_task_intent` 不需要再单开一批 ——
> 它的两种模式（覆盖式同步 / 不后退）已在 #1 的用例里被钉住（§3.1 §3 段）。

### 4.2 文件级 / 总量

| 口径 | 起点 | 当前 | Δ |
|---|---:|---:|---:|
| `task_service.py` covered | 311 | **678** | **+367** |
| `task_service.py` pct | 30.9% | **67.3%** | +36.4 |
| 后端总量 covered | 12,312 | **12,679** | **+367** |
| 后端总量 pct | 63.31% | **65.19%** | +1.88 |

### 4.3 门禁（每批实测）

| 项 | #1 `publish_tasks` | #2 `submit_item` | #3 `review_item` | #4 `assign_items` | #5 `replace_required_forms` | #6 `_reviewable_items` | #7 `_archive_on_approve` |
|---|---|---|---|---|---|---|---|
| ruff | **clean** | **clean** | **clean**（首轮 F841 已修） | **clean** | **clean** | **clean** | **clean** |
| mypy | 14 errors / 5 files | 14 / 5 | 14 / 5 | 14 / 5 | 14 / 5 | 14 / 5 | 14 / 5 |
| pytest | 10 failed / **1944** passed | 10 failed / **1955** passed | 10 failed / **1966** passed | 10 failed / **1978** passed | 10 failed / **1985** passed | 10 failed / **1996** passed | 10 failed / **2005** passed |
| skipped | 10 | 10 | 10 | 10 | 10 | 10 | 10 |
| `coverage_delta` | 无 ⚠ | 无 ⚠ | 无 ⚠ | 无 ⚠ | 无 ⚠ | 无 ⚠ | 无 ⚠ |
| `app/` diff | **0 行** | **0 行** | **0 行** | **0 行** | **0 行** | **0 行** | **0 行** |

两批的失败集与基线**完全相同**（9 条无 DB 的 `ConnectionRefused` + `test_phase92×1`）。

### 4.4 本批暴露的 bug

**0 条。** 唯一可疑点是 `publish_tasks:1472` 的 `continue` 不可达（§3.1 已定性为
**不可达防御**，`groups` 的键天然唯一）—— 既不是 bug，也不值得为它改实现。

---

## 5 · 剩余目标函数（Phase 118-B 已完成全部交办目标）

**交办 §2 的三个「其余」目标函数全部完成**（`replace_required_forms` 100% /
`_reviewable_items` 100% / `_archive_on_approve` 100%），`task_service` 主业务函数
已全部越过 ~70% 收手线（§2 收手判据达成：补的过程中**没有再出现**「需要越过业务判断
去打通桩」的分支）。

`task_service.py` 文件级 **30.9% → 67.3%**。剩余未覆盖主要是 `update_item` /
`cancel_item` / `update_task` / `export_tasks` / `withdraw_item` 等**低频管理动作**
与 `_form_instance_done_count`（实例份数统计），**不属本批「每天直面的业务主路」，
按 §2 收手判据停在这里、换模块**（§3 交办顺序：`user_service` 296 → `form_service` 271 →
`conversion_service` 223 → `archive_service` 731 → `category_service` 163）。

**之后的全文件候选**（按绝对缺口）：`update_item` 21 / `cancel_item` 18 /
`update_task` 16 / `export_tasks` 16 / `withdraw_item` 15 /
`_form_instance_done_count` 15 / `cleanup_empty_tasks` 14 / `_seed_annual_presets` 14。
