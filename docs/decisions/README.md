# Decision Records

> **本目录回答的是「这条规则为什么是这样、和哪条旧约束撞过」。**
> 索引见 [`../README.md`](../README.md)；现状口径见 [`../当前口径.md`](../当前口径.md)。

## 0. 为什么需要这一层

本仓原本只有两层文档，缺的正是「按主题」的那一层：

| 层 | 组织维度 | 回答的问题 |
|---|---|---|
| `docs/phaseNN-*.md` | **按时间** | 「那一批做了什么」 |
| [`../当前口径.md`](../当前口径.md) | **按现状** | 「现在是什么」 |
| **Decision Record**（本目录） | **按主题** | 「这条规则**为什么**这样、和哪条旧约束**撞过**」 |

## 1. 什么时候写 —— 只有一种情况

**只在「契约冲突」时写**：两个口径撞车、需要**选一个**。

- 日常功能决定 → 归 **phase 文档**，**不要**开 DR。
- 没有冲突的规则 → 归 **《当前口径》**。

> **DR 的数量应该很少 —— 只会随「撞车」增长，不随工作量增长。**
> 本目录目前 15 条（DR-001 … DR-015），这**不是**欠账。

### 两种 DR（2026-10-14 补）

| 类型 | 依据从哪来 | 处置 |
|---|---|---|
| **记录型**（DR-001、DR-002） | 有依据（文档 / 代码旁证），只是**分散或矛盾** | **收敛** —— 把散落的对齐成一条 |
| **定义型**（DR-003） | **没有依据**，谁都没定过 | **必须停下等人拍板** —— 不可自行选 |

**「没有依据」必须能被识别出来**，否则 Agent 会拿「当前代码」当依据
（DR-003 点1 的现场：补测时一度写了「属调用方契约，实现不吞」—— 文档 / DR 里没有这句话）。
这正是 §2.5 四问里「未定义」档的作用：**拿不出锚点 → 一律落「未定义」档**，停下开 DR。

## 2. 两条硬要求

1. **每条 DR 必须绑定一条守卫测试的锚点。没有测试的 DR = 散文。**
2. **每条 DR 必须写「适用范围 / 不适用」** —— 没有边界的规则，下一个人会把它外推到它管不着的地方。

## 2.5 补测 / 改测试的四问（2026-10-13 补）

当一条测试**红了**（或补测时发现「实现与预期不符」），先走四问，再决定改哪边：

| # | 问题 | 判断 | 改哪边 |
|---|---|---|---|
| 1 | 是**测试错**了吗？ | 断言 / 桩 / 期望值写错了 | 改测试 |
| 2 | 是**实现错**了吗？ | 有业务依据说实现该是别样 | 改实现（先开 DR） |
| 3 | 是**需求变**了吗？ | 需求文档已更新 | 改测试 + 改文档 |
| 4 | 还是**未定义**？ | 从没人定过这件事 | **停下写 DR，不自行选** |

两条硬约束：

1. **第 2 问「有业务依据吗」必须有锚点**（DR / 文档 / 用户确认）。拿不出锚点 → **一律算「未定义」**（第 4 问），不算「实现错」。
2. **凡钉住业务行为的测试，注释里必须带依据锚点**（`见 DR-NNN` / `见 phaseNN-*.md §X` / `见用户 2026-XX-XX 确认`）。没有锚点的业务断言 = 散文，后人分不清它是「真契约」还是「作者随手写」。

> 目的：把「补测试没找出 bug」与「因找不出 bug 就把断言写松」分开。
> **断言该红就红** —— 实现与业务预期不符时，让测试红、开 DR 等裁决，
> 而不是把断言改成「实现真实行为」去凑绿。

### 「只加测试、不改实现」是默认，不是铁律（2026-10-14 补）

四问的第 2 问判为「实现错」（有业务依据、有锚点）时，**改实现是正确动作** ——
补测批的「不动 `app/`」只约束**补测本身**，不约束**裁决之后**的落地：

1. 裁决为「实现不对」→ 改实现 + 让测试跟上（按最终契约写死断言）；
2. **单独立项、单独 commit**，不混进补测试的 commit（两件事的审查口径不同）；
3. DR 的裁决补记里写明「改了什么、为什么」，测试锚点同步更新。

实例：DR-003 点2（409 文案死分支 → 改实现，见该 DR 裁决补记②，commit 与补测分属两个 commit）。

## 3. 模板

```markdown
# DR-NNN · <一句话规则>

- 结论：<选了什么>
- 适用范围：<管哪些入口 / 场景>
- 不适用：<明确不管什么；越界了怎么办>
- 依据：<文档 / 代码锚点，逐条>
- 推翻：<推翻了哪条旧口径或旧守卫；旧物就地标注，不删>
- 理由：<为什么这么选>
- 副作用清单：
  | 用户动作 | 系统实际改动 |
  |---|---|
  | ... | ① ... ② ...（逐条列全；多出来的每条都要解释） |
- 守卫测试：<文件::用例名>
- 不变式：<一句话>
```

## 3.5 DR 被取代时的规则（2026-10-14 新增）

DR 是**演变记录**，不是活文档 —— 允许直接改写结论，「为什么改」就丢了，
而那正是 DR 存在的唯一理由。

1. **DR 的【结论】栏不修改** —— 只允许追加「补记」（DR-001 裁决补记、DR-003 裁决补记①② 都这么做）。
2. **规则【根本变了】（不是补充）→ 新开一条 DR**，在其「推翻」栏写旧编号。
3. 旧 DR **顶部加一行指针**：「已被 DR-NNN 取代」，正文保留。

三层文档的改写权限对照：

| 文档 | 性质 | 改写权限 |
|---|---|---|
| `docs/phaseNN-*.md` | **历史**（按时间记一次改动） | 只增不改（改了就加 ⚠️ 指针） |
| `docs/decisions/DR-*.md` | **演变记录**（按主题记为什么） | **只能追加、不能改写**；根本变了 → 新开 DR + 旧 DR 加指针 |
| [`../当前口径.md`](../当前口径.md) | **现状**（「今天怎么算」） | **唯一会被改写的地方** |

## 4. 命名与位置

- 路径：`docs/decisions/DR-NNN-<slug>.md`（编号三位、全局递增、**不复用**）。
- 代码里引用：`# cross-entity: <被改动的实体>（须显式确认，见 DR-NNN）` ——
  由 `backend/scripts/_check_cross_entity.py` 校验（**引用的 DR 必须在本目录落库**，否则算「悬空 DR」）。
- **反向校验（2026-10-14 补）**：DR 末尾「守卫测试」锚点里的 `*.py::test_name` **必须真实存在** ——
  由 `backend/scripts/_check_dr_anchors.py` 校验（**用例被删 / 改名 / 文件被拆会在此暴露**，
  否则 DR 会变成「指向虚空的散文」）。锚点行若标注「已被 … 取代」（如 DR-003 裁决前的旧锚点）
  则跳过，**取代方（补记）必须提供新锚点**。
- 表格里引用：写本条规则被写进代码后，**就地加一行指针**，别只在本目录里说。

## 5. 观察指标：`# cross-entity:` 标记数量

`backend/scripts/_check_cross_entity.py` 每次输出**标记数量**，当作观察指标（**不是** KPI）：

| 标记数 | 含义 | 该做什么 |
|---|---|---|
| **≤ 10** | 正常 —— 跨实体、且需要裁决的写入本来就少 | 什么都不做 |
| **≥ 100** | 跨实体写入已遍地都是 | **独立评估**（另开一轮），不是「多标几个」能解决的 |

**本批实测（2026-10-13）**：**1 条** ——
`archive_entry_service.py` `_transfer_assignment_to_successor` 里的配置接棒（挂 DR-001）。

> 为什么只有 1 条：标记的语法要求**绑定一条 DR**，而 DR 只在**契约冲突**时写。
> 于是「清单的完整性」（每条跨实体写入都该出现）与「DR 必须少」这两件事**天然对不上**。
> 详见 §7「机制已知的边界」。

### 看分布，不看数量（2026-10-14 补，同样适用于 §6 的 DR 清单）

**数量只告诉你「撞了多少次车」，分布才告诉你「哪条路有问题」：**

| 信号 | 含义 | 该做什么 |
|---|---|---|
| 前 10 条 DR 里 ≥6 条挤在同一域（如都被「材料删除」占） | 那个域的口径表达本身有问题 | **结构性梳理**，不是一条条裁 |

当前信号（2026-10-23）：DR 共 **15 条** —— **5 条在「材料删除 / 归档后修改」域**
（DR-001 / DR-002 / DR-009 / DR-013 / DR-015）、**2 条在「富文本格式」域**（DR-004 / DR-005）、
1 条在「表单契约」域（DR-003）、**1 条在「上传判据」域**（DR-006）、
**1 条在「归档写入权」域**（DR-007）、**1 条在「归档件产物形态」域**（DR-008）、
**1 条在「审核授权解析」域**（DR-010）、**1 条在「关闭确认框语义」域**（DR-011）、
**1 条在「草稿清理」域**（DR-012）、**1 条在「实时事件载荷」域**（DR-014）。
最大簇 5 条。上一版写的是「若再有一条落进『材料删除』域，就该对该域做**结构性梳理**」——
DR-015 正好落进来了，**触发线已到**，见下「⚠️ 待办」。

### ⚠️ 待办：材料删除域需要一次结构性梳理（2026-10-23 登记）

现象：DR-001（无接棒 → 400）与 DR-015（无接棒 → 取消配置）**直接互相推翻**，
中间只隔了 10 天；同域还有 DR-002（删权归属）、DR-009（amend 新材料）、
DR-013（删材料不自动提交）。这不是「裁得不够细」，而是**这个域缺少一条总口径**：
「删材料的副作用边界是什么」——哪些必须拒绝、哪些必须告知、哪些可以静默重算。
建议下一轮**不再逐条开 DR**，先在 `docs/当前口径.md` 写一节「材料删除的副作用矩阵」
（用户动作 × 系统改动 × 处置档位），再让代码与测试对齐那一节。


## 6. 当前清单

| 编号 | 规则 | 守卫测试 |
|---|---|---|
| [DR-001](DR-001-material-delete-no-successor.md) | ~~删材料且无接棒人 → 400 阻断~~ **已被 [DR-015](DR-015-material-delete-cancels-orphan-assignment.md) 取代**（2026-10-23） | 旧锚点已被取代：`test_phase99_assignment_transfer_hotfix.py::test_transfer_without_successor_keeps_400_message` |
| [DR-015](DR-015-material-delete-cancels-orphan-assignment.md) | 删材料且无接棒人 → **取消配置 + 材料照常删除**（审计 `assignment_cancelled_material_deleted`）；「至少留一份」仍只认 `_ensure_not_last_material` | `test_phase204_material_delete_retention.py::test_cancel_writes_six_field_audit_with_owner_name`（+ `::test_transfer_without_successor_returns_none_after_cancel` / `::test_last_material_guard_is_archive_wide`） |
| [DR-002](DR-002-material-delete-owner-scope.md) | `material_delete_mode` **可以**读 `responsible_user_id`，**只允许**用在「负责人不得删协作人材料」这一处 | `test_phase99_delete_scope_and_review_state.py::test_material_delete_mode_owner_pair_is_item_based` |
| [DR-003](DR-003-replace-required-forms-contract.md) | `replace_required_forms`：**两点均已裁决**（2026-10-14）—— 点1 重复 `form_id` → 400（补记①）；点2 409 文案必须带表号表名、改实现（补记②） | `test_phase118b_replace_required_forms.py::test_replace_required_forms_rejects_duplicate_form_ids`（点1）；`::test_removing_form_with_instance_409`（点2） |
| [DR-004](DR-004-rich-text-trailing-terminator.md) | 富文本字段值的**尾随段落终止符**往返后**不保留**（`"a\n"` → `"a"`；`"a\n\n"` 逐字保留）—— 2026-10-14 裁决「接受归一」，前提**幂等已证** | `frontend/src/utils/tiptapRichText.roundtrip.spec.ts::连续 5 次往返`（+ 同文件 `::段与段之间的空行` / `::非空块数不减少` / `::换行骨架不变`） |
| [DR-005](DR-005-rich-text-redundant-blank-lines.md) | 富文本**正文里 ≥2 个连续空行**（原记「≥3 个连续换行」；实测**非奇偶**）—— 2026-10-14 裁决**单开**（不并入 DR-004）**且行为选 C 档：归一到 1 个空行**（与 DR-004「不适用」栏合成 → 《当前口径》§5.4） | `frontend/src/utils/tiptapRichText.roundtrip.spec.ts::阶梯全档`（+ 同文件 `::恰好 1 个空行` / `::归一是**幂等**的` / `::零影响证明`，**硬标准**）；`::多余空行的折叠`（台账·**成因快照**） |
| [DR-006](DR-006-category-extensions-not-for-material-chain.md) | 栏目级 `archive_category.allowed_extensions` **不约束材料链**（材料附件 / 表单附件）—— 判据**只有一处来源** = 全局 `upload.allowed_extensions`（2026-10-14 用户裁决＝「有意隔离」，非遗漏）；**项目档案主文件仍读栏目** | `test_form_full_chain.py::test_material_whitelist_reads_global_config`（**硬标准**）；`frontend/src/phase88UploadEntry.spec.ts::扩展名白名单**前端不再持有**：组件里不得出现扩展名字面量（判据只来自后端下发）`（+ `::四个材料链调用点都传后端下发的清单`） |
| [DR-007](DR-007-admin-add-material-on-archived-archive.md) | `can_add_entry`（维护档案分支）状态判据 = 白名单 **`draft ∪ archived`** —— **管理员可为已归档维护档案补材料**（2026-10-16 用户裁决）；`void` / `submitted` / `rejected` 仍对所有人（含超管）拒，负责人仅 `draft`。**部分取代** Phase 98 §3.1（「已归档」移出该集合）；并**收窄** Phase 81 一处调用点（上传建材料的首附件改走无闸门 `register_entry_attachment`） | `test_phase126_admin_archived_add_material.py::test_archived_allows_all_three_admin_kinds`（+ 同文件 `::test_only_draft_and_archived_are_whitelisted` / `::test_upload_bypasses_phase81_archived_gate_for_admin`）；`test_phase98_assignment_item_integrity.py::test_can_add_entry_archived_allowed_for_admin` |
| [DR-008](DR-008-archive-artifact-rendered-view.md) | 归档件（表单归档 PDF）**不再于提交/审核时落盘为固定快照** —— 改为**按当前内容即时渲染的视图**（读路径渲染 + Redis 24h 缓存 + 进程内并发闸 1；写路径 `generate_pdf` 降级 no-op）；留痕不变（`archive_revision.content_json` 仍为完整内容快照） | `test_phase129_render_on_demand.py::test_content_change_rerenders`（+ 同文件 `::test_same_key_hits_cache` / `::test_concurrency_gate_limits_simultaneous_renders` / `::test_render_key_covers_all_inputs` / `::test_submit_no_longer_writes_pdf_version`） |
| [DR-009](DR-009-amend-new-material.md) | 归档后「修改中」的**本轮新增材料**（`maintenance_item.amend_round_id` = 当前轮锚点）= **视为修改**：可直接删（`draft_direct`，**矩阵前的一条前置放行**、不改 Phase 97 矩阵）+ 放弃修改即撤销（硬删）；「建材料」也进「修改中」；「放弃修改」补全为三步（还原待删 / 撤新增 / 回滚本轮内容）；**老材料（`amend_round_id IS NULL`）行为逐字不变** | `test_phase130_amend_new_material.py::test_a_new_material_deletable_directly`（+ 同文件 `::test_d_discard_removes_new_materials` / `::test_d4_discard_rolls_back_amended_content` / `::test_i_amend_round_single_writer_invariant`）；`test_phase130_migration_structure.py::test_upgrade_adds_only_the_new_column` |
| [DR-010](DR-010-empty-reviewer-set-semantics.md) | 「审核人解析为空集」的语义 = **一律免审直通**（2026-10-17 修订）：任何层级、任何提交路径都直接归档，400 全部废止；`_review_exempt` 删除 | `test_phase135_review_scope.py::test_d1_resolve_reviewers_empty_for_terminal_levels`（+ 同文件 `::test_d1_submit_archive_auto_approves_for_teacher_when_no_reviewer` / `::test_d1_level_of_college_admin_is_three`） |
| [DR-011](DR-011-close-means-discard.md) | **关闭确认框上的 X / Esc = 放弃**（2026-10-17 用户裁决 = A）—— 抽屉的 X / Esc 仍**弹**确认框；确认框上的 X / Esc 与「放弃」**同一分支**（手工档 = 丢弃草稿并关闭；「修改中」= 废弃本轮修改并关闭）。**反转** Phase 133 的「X·Esc = 继续」；「修改中」确认框降为两按钮（取消 ⇒「继续修改」/ 确认 ⇒「废弃本次修改」）并**移除**「提交本次修改」（提交只走主按钮）；两框均 `closeOnClickModal: false`（防灰罩误删）。未采纳「抽屉直接丢」（物理删不可撤销 + Esc 误触率最高） | `frontend/src/phase137CloseMeansDiscard.spec.ts::X / Esc（close）落到与`（+ 同文件 `frontend/src/phase137CloseMeansDiscard.spec.ts::④ close（X / Esc）→ 废弃本次修改` / `frontend/src/phase137CloseMeansDiscard.spec.ts::⑤ cancel（「继续修改」`） |
| [DR-012](DR-012-stale-draft-auto-cleanup.md) | 未提交的**手工草稿**：进「我的档案」即**物理删**（2026-10-17 裁决；**不做夜间兜底**、无阈值、零 UI）—— 只清**本人**（超管也不越权）+ **手动建档** + **从未提交**；**「修改中」（`review_kind=ARCHIVE_AMEND_DRAFT`）一律不清**；删除走 `_discard_draft_core`（唯一实现），审计记**本人名下**（`detail.action='discard_draft_archive_auto'` + `reason='on_list_load'`）；单条失败由保存点隔离 | `test_phase141_stale_draft_cleanup.py::test_discards_own_manual_draft`（+ 同文件 `::test_other_users_draft_is_skipped` / `::test_amend_draft_is_skipped_even_if_it_leaks_into_candidates` / `::test_one_failure_does_not_stop_the_rest`）；`frontend/src/components/TeacherArchiveTabs.spec.ts::挂载时**先**调 discardStaleDrafts` |
| [DR-013](DR-013-delete-material-does-not-autosubmit.md) | 删材料**只登记待删、不自动送审**（2026-10-17 裁决；**推翻** Phase 102 §3.2）—— `review` 分支置 `pending=True` / `submitted=False`，档案**保持「修改中」**；送审统一由详情页「提交修改并审核」一次性完成（免审档同样要点）；`_submit_material_delete_amend` **整体删除**。连带修审核弹窗 0 行：`updated_at` 边界 `>` → `>=`，筛空退回全量 | `test_phase102_delete_amend_workflow.py::test_material_review_delete_only_registers_pending`（+ 同文件 `::test_material_review_delete_no_reviewer_still_waits_for_submit` / `::test_submit_material_delete_amend_removed`）；`test_phase90_delete_and_review_scope.py::test_instances_changed_since_uses_inclusive_bound`（+ 同文件 `::test_review_instances_falls_back_to_all_when_nothing_changed`）；`frontend/src/components/ArchiveEntryContent.spec.ts::Phase 146（DR-013）：review 模式只登记待删 → 提示去点「提交修改并审核」` |
| [DR-014](DR-014-review-grant-event-names-grantee.md) | **`review-grants` 事件必须点名被授权人**（2026-10-18，Phase 161）—— 「`event_visible_to` 对教师只发点名事件」×「`_emit_review_grants` 只带组织范围」两条口径凑起来，**被授权人自己是唯一收不到的人**；三条写路径（create / update / revoke）补 `user_ids=(grantee_user_id,)`，`revoke_grant` 必须**先取后软删**；组织范围与可见性规则**均不改** | `test_phase161_review_grant_naming.py::test_emit_review_grants_names_the_grantee_teacher`（+ 同文件 `::test_emit_review_grants_without_naming_stays_org_only` / `::test_create_grant_names_grantee` / `::test_update_grant_names_grantee` / `::test_revoke_grant_reads_grantee_before_soft_delete`）；`frontend/src/phase161RealtimeFreshness.spec.ts::页签补齐了` |

## 7. 机制已知的边界（本批实测出来的）

1. **检索是「引用式」，不是「枚举式」。** 工具**不负责**把未标记的跨实体写入找出来 ——
   跨文件 / 跨函数的写入链（`service_a.delete_x()` 里顺手扣了 `service_b` 的东西）机器判不准，
   硬做会滚成一个静态分析器。**「找出来」靠人**（写代码的人顺手标一行）；
   工具保证的是**已标的那份清单可信、可数、可拦**。
2. **「清单要全」↔「每条必须挂 DR」↔「DR 必须少」三者不能同时成立。**
   本批按交办实现为「必须挂 DR」；代价是清单只含**争议点**（当前 2 条：接棒 / 取消配置）。
   → **维持现状**（2026-10-13 v3 §0.1）：§5 的观察指标已经给了触发器（**≥ 100 才评估**），
   当前规模不足以证明需要「第二种挂法」。
3. **阶段二（半自动 AST 分析）明确不做**（2026-10-13 v3 §0.1）。实测全 `app/services` 层
   **只有 3 个函数**对 ≥2 个模型有写操作 —— **规模不支持**再上分析器。
   本工具**永久停在「标记 + 校验」**（同一条约束已写进 `_check_cross_entity.py` 的模块 docstring）。
   （这就是 v1 → v2 → v3 两次收窄的落点：**先留记忆 → 再让记忆可检索 → 最后才谈自动化**。）

## 8. 三条待裁决 —— **已裁决**（2026-10-13 v3）

本批登记的三条已于同日裁决落地，**不再是待办**：

| # | 原问题 | 裁决 | 落地位置 |
|---|---|---|---|
| 1 | 接棒**成功**时静默转移责任，要不要提示？ | **B 档：告知，不二次确认** | 返回体字段 `transferred_to` + 前端 toast（v3 §1.1）；见 [DR-001](DR-001-material-delete-no-successor.md)「裁决补记」 |
| 2 | 删材料静默改协作人状态（`_recalc_member_status_after_material_delete`）与 §0 冲突 | **改《当前口径》，不改实现** —— 属 **C 档（只重算派生状态）**，可静默 | [`../当前口径.md`](../当前口径.md) §0.1 三档表（v3 §1.2） |
| 3 | Phase 114 与覆盖率补测撞号 | **覆盖率 = 118；114 保留「富文本」**；roadmap 写明执行顺序 | [`../roadmap-110-117.md`](../roadmap-110-117.md) §13（v3 §1.3） |

> **连带结论**：`_recalc_member_status_after_material_delete` 按第 2 条属 **C 档**（责任本身不变），
> 因此**不应**进「须显式确认」的清单 —— 它**不加** `# cross-entity:` 标记。
> §7 第 1 条「清单只含争议点」由此自洽：当前 1 条标记是**对的**，不是欠账。

## 9. DR 候选（2026-10-14）—— **两条均已处置**（#1 → DR-004；#2 → DR-005）

| # | 候选规则 | 类型 | 依据现状 | 卡在哪 |
|---|---|---|---|---|
| 1 | ~~富文本存储的**尾随段落终止符**不保留（`"a\n"` → `"a"`）~~ | **定义型** | 无依据：谁都定过「存储格式长什么样」，但**没定过「尾随终止符算不算内容」** | **已裁决（2026-10-14，接受归一）→ 转为 [DR-004](DR-004-rich-text-trailing-terminator.md)** |
| 2 | ~~**≥2 个连续空行**被折叠成 1 个~~（实测**非奇偶**，见下）| **定义型** | 无依据：DR-004 只裁了**尾随**空行；本形态**非尾随**，字面上落在 DR-004「不适用」栏的**边界**上 | **已裁决（2026-10-14）：单开 → 转为 [DR-005](DR-005-rich-text-redundant-blank-lines.md)**（**不并入** DR-004）；**行为选 C 档 → 归一到 1 个空行**（该 DR「裁决补记①」，口径落《当前口径》§5.4） |

候选 #2 的背景与实测：

- 实测（真 Editor，连续 5 次往返）：`甲\n\n\n乙` → `甲\n\n乙`（**掉一个空行**）；
  但 `甲\n\n\n\n乙`（3 个空行）**逐字保留**，`k ≥ 6` 还会注入 `&nbsp;`
  —— ⚠️ 2026-10-14 复测更正：**不是「奇偶」而是「阶梯」**，故只能整条登记，不能外推规则
  （完整阶梯表见 [DR-005](DR-005-rich-text-redundant-blank-lines.md)）。
- 影响面：**零内容丢失、段落数不变、幂等**（`甲\n\n\n乙` 与 `甲\n\n乙` 在 Markdown 里都是「两段」），
  显示与归档 PDF 不变 —— 与候选 #1 **同族**（语法冗余），但 DR-004 的字面范围只覆盖**尾随**。
- 现值已锁进台账：`frontend/src/utils/tiptapRichText.roundtrip.spec.ts` 的
  `REDUNDANT_BLANK_LINE_CASES`（标注「**待确认**，不是通过标准」）。
- 语料里**不含**该形态（存量 26 条与口径 23 条都没有 ≥2 连续空行），故**不阻塞**编辑器切换。
- ✅ **已裁决（2026-10-14）：C 档（归一到 1 个空行）** —— 归一后 `&nbsp;` 分支**从根上消失**、
  阶梯也没了；且「**现有 49 条语料归一前后逐字不变**」有**零影响证明**用例兜着。见 DR-005 裁决补记①。

详见 [`../phase114-tiptap-probe.md`](../phase114-tiptap-probe.md) §4 / §6。
