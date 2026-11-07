> **Phase 191 状态：** 本文涉及的旧删除/代操作/草稿物理丢弃契约已被 Phase 191 取代。

# DR-012 · 未提交的手工草稿：进「我的档案」即清

- **状态**：**现行有效**（2026-10-17 用户裁决 —— 「进列表就删」；**明确否掉夜间兜底**）
- **性质**：定义型（此前从未定过「浏览器强杀 / 断网留下的草稿」怎么处理）
- **适用范围**：「我的档案」页（`TeacherArchiveTabs`）加载时，对**当前登录人**的
  **从未提交**、**手动建档**的草稿做一次**物理删**；覆盖「关浏览器 / 刷新 / 断网」三条
  关闭钩子接不住的路径（DR-011 §11.4 的已知差异在此**换一种方式收尾**，不是修好钩子）
- **不适用**：派发填写的档案、已提交 / 已退回 / 已归档的档案、「修改中」的档案、
  别人建的档案（**连超管也不清**）；学院端「档案中心」的列表**不动**（见 §5.3）

## 1. 问题：三条路径没有任何钩子能接住

Phase 138 给抽屉补了 `beforeunload`（只**原生提示**，不丢弃），Phase 139 把确认框的
✕ / Esc 收回成「取消」。于是出现一个**没有出口**的形态：

| 用户动作 | 触发过什么 | 草稿的下场 |
|---|---|---|
| 抽屉 X / Esc → 选「放弃并离开」 | `before-close` → 确认框 | 物理删（有出口） |
| 后退 / 点菜单 | `onBeforeRouteLeave` → 确认框 | 物理删（有出口） |
| F5 / 关标签页 | `beforeunload`（**只能**原生提示） | **留下**（用户点「留在页面」就什么也没发生） |
| 断网 / 强杀进程 | 无 | **留下** |
| 「就在标签页里关掉浏览器」 | 无 | **留下** |

留下的是一行 `archive`（`status='draft'`、零版本、零材料）—— 用户在**任何列表里都看不到它**
（「我的档案」按维护项出，手工草稿没有维护项），谁也清不掉。交办单的判断是：
**它既不可见也无用，进列表就删**。

## 2. 裁决（2026-10-17，用户逐条确认）

1. **进「我的档案」时先删**，不是隐藏、不是加「草稿箱」入口（**直接物理删**）；
2. **只清手工草稿**（`_is_manual_archive`：`series_key` / `project_id` / `task_item_id` 皆空）；
3. **「修改中」一律不清** —— 自动回滚会抹掉别人（或本人）正在改的内容；
4. **不做夜间兜底**（用户明确否掉：不需要定时任务、不需要 `system` 身份）；
5. **零 UI 新增**：不弹提示、不加配置项、**不设时间阈值**（进列表就清）；
6. **失败静默**：清理失败不打扰用户，列表照旧加载，**下次进列表再清**。

## 3. 判据复用：**不另写一份**

自动清理与「放弃并离开」走**同一套**判据，只是**入口不同**：

| 层 | 判据 | 自动清理怎么用 |
|---|---|---|
| 候选集（SQL） | `uploader_id = 我` + `deleted_at IS NULL` + `status='draft'` + 三个来源字段皆空 + `review_kind != 'ARCHIVE_AMEND_DRAFT'` | 先粗筛，避免每进一次列表就为每条 draft 扫版本表 |
| 逐条（Python） | `uploader_id == 我`（**严格**，超管不例外）→ 非「修改中」→ `_is_manual_archive` → `_discard_guard_reason`（四条护栏） | 与 `discard_draft_archive` **同一个纯函数** |
| 删除 | `_discard_draft_core`（本次抽出的**唯一**实现） | 材料级联 → 实时信号 → 授权行 → 档案行 → 审计，一步不差 |

**为什么抽 `_discard_draft_core`**：删除链有 5 步、其中「材料必须先删」和
「`enforce_handover=False`」都是踩过坑写下的（DR-001）。第二个入口若抄一遍，
迟早漏掉某一步 —— 这正是 Phase 136「双写边界」的同型教训。**删除只能有一套。**

**为什么还要有 Python 层的第二道判据**：SQL 筛的是「候选」，不是「结论」。将来谁把 SQL
放宽（比如为了别的功能加个 `or_`），逐条判据仍然兜得住 —— 尤其是
**「修改中」不清**与**「别人的不清」**这两条硬边界（守卫测试各钉一条）。

## 4. 审计：记在**本人名下**，不是 `system`

- 不新增 system 身份、不新增 Celery、不改 `models/log.py`（交办单硬约束）；
- `_audit(session, principal, OperationType.DELETE, ...)`，`detail.action='discard_draft_archive_auto'`
  \+ `detail.reason='on_list_load'` —— 和自己点的「放弃并离开」（`discard_draft_archive`）**可区分**；
- 手工入口不传 `audit_reason`，`detail` 形状**逐字不变**（Phase 96 的端到端用例仍在钉它）。

## 5. 已知代价（接受，登记）

### 5.1 多标签页：A 建的草稿会被 B 的列表刷新删掉

用户在 A 标签页建了草稿（还没提交），又在 B 标签页打开「我的档案」→ B 的清理把 A 的删掉。
按「不能留」的口径**接受**：这份草稿本来就「从未提交、零版本、零材料」，
A 再点提交会因为档案不存在而失败（有明确报错，不会静默丢内容）。

### 5.2 本人从不打开「我的档案」→ 草稿留在库里

清理是**读路径的副作用**，不是定时任务（用户否掉了夜间兜底）。所以一个人如果建档后
再也不进「我的档案」，那行会一直留着 —— **无害**：谁也看不到、不进任何统计、
不占唯一约束（`series_key` 为空）。这条**不是欠账**，是裁决的一部分。

### 5.3 学院端「档案中心」仍可能看到这些行

本批**不动**学院端列表的口径（那属于另一个入口的可见性规则）。若将来发现管理员端
被这些空行干扰，应当**单独立项**（要么同款清理，要么列表过滤）—— 不在本 DR 的范围里。

### 5.4 物理删不可撤销

「从未提交」的判据（零版本 + 无 submit revision）保证删掉的东西**没有内容**：
材料为零、版本为零。若未来出现「有材料但从未提交」的手工草稿，`_discard_guard_reason`
**不会**拦它（它只看版本与状态）—— 这是既有口径（Phase 96 的「丢弃」本就按这个尺度），
本批**没有放宽也没有收紧**。

## 6. 不做（交办单 §7 明确边界）

- 不隐藏、不新增「草稿箱」入口（直接删）；
- 不自动回滚「修改中」（DR-011 的关闭流程才是它的出口）；
- 不加时间阈值 / 配置开关（命中就清）；
- 不加 Celery 任务（不做夜间兜底）；
- 不动「档案 · ⋯」标签（原 Phase 142 作废）。

## 7. 不变式

1. **只清本人** —— SQL 与 Python 两层都判 `uploader_id == principal.user_id`，**超管不例外**；
2. **只清手工档** —— `_is_manual_archive` 与手工丢弃**同一函数**，不另写来源判据；
3. **「修改中」绝不进删除路径** —— `review_kind=ARCHIVE_AMEND_DRAFT` 双层排除；
4. **删除只有一套实现** —— `_discard_draft_core`；新入口不许自己抄级联；
5. **失败不阻断** —— 单条 `begin_nested` 保存点 + `skipped` 计数；
6. **零 UI** —— 前端 `.catch(() => null)`，不加提示 / loading / 空态。

## 8. 守卫测试

- **后端**（`backend/tests/test_phase141_stale_draft_cleanup.py`）：
  - `backend/tests/test_phase141_stale_draft_cleanup.py::test_discards_own_manual_draft` —— ① 正常清理 + 审计口径
  - `backend/tests/test_phase141_stale_draft_cleanup.py::test_idempotent_second_call_discards_nothing` —— ⑦ 幂等
  - `backend/tests/test_phase141_stale_draft_cleanup.py::test_other_users_draft_is_skipped` —— ② 越权（连超管）
  - `backend/tests/test_phase141_stale_draft_cleanup.py::test_dispatched_archive_is_skipped` —— ③ 派发填写
  - `backend/tests/test_phase141_stale_draft_cleanup.py::test_archive_with_versions_is_skipped` —— ④ 有版本 / 有 submit
  - `backend/tests/test_phase141_stale_draft_cleanup.py::test_non_draft_status_is_skipped` —— ⑤ 非 draft
  - `backend/tests/test_phase141_stale_draft_cleanup.py::test_amend_draft_is_skipped_even_if_it_leaks_into_candidates` —— ⑥ 「修改中」兜底
  - `backend/tests/test_phase141_stale_draft_cleanup.py::test_one_failure_does_not_stop_the_rest` —— ⑧ 单条失败不中断
  - `backend/tests/test_phase141_stale_draft_cleanup.py::test_endpoint_declared_before_path_param_route` —— ⑨ 静态路径先生效
- **前端**（`frontend/src/components/TeacherArchiveTabs.spec.ts`）：
  - `Phase 191 已废止该锚点` —— 先清、后拉列表
  - `Phase 191 已废止该锚点` —— 失败不弹错、列表照常
- **回归**：`backend/tests/test_phase96_draft_discard.py::test_discard_hard_deletes_archive_and_materials`
  仍走 `discard_draft_archive` → 抽核心后**行为一字不变**（审计 `detail.action` 仍是手工口径）。

## 9. 与其它 DR 的关系

- **补 DR-011 §11.4 的已知差异**（F5 / 关标签页后草稿仍在）：钩子侧**不修**（浏览器限制），
  改成「下次进列表清掉」。DR-011 的关闭语义**不变**；
- **不动** Phase 96 §4（手工丢弃的四条护栏）与 Phase 135 的能力位 `can_discard_draft`；
- 与 DR-001 的接棒守卫**正交**：`_discard_draft_core` 照旧 `enforce_handover=False`（整档丢弃）。
