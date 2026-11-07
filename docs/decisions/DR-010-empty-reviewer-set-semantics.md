# DR-010 · 「审核人解析为空集」的语义 = **一律免审直通**（2026-10-17 修订；原「教师／教研室 400」已废止）

> **结论已于 2026-10-16 由用户裁决（选项 A）**。本文档是**落档**（把裁决写成一条可检索的
> 规则），不是「提出方案」；现场（9 条带锚点的事实 + 生产只读实测）与门禁实值见
> [`../phase135-review-scope-and-manual-upload.md`](../phase135-review-scope-and-manual-upload.md)。
>
> **为什么非落档不可**：这条链上**同时存在四种说法**，两两互相否定 ——
> ① `review_grant_service.resolve_reviewers`（审核链规则 **v2**，2026-10-02）：「超管（4）／
> **学院管理员（3）**：免审直通，返回空」，硬规则「解析不到审核人即视为『无人审核』，
> **调用方按免审直通处理**」；
> ② `archive_service.submit_archive`（Phase 91 §2.1，2026-10-05）：「『无审核人 → 免审直通归档』
> 已**全局废止**（任务／手工／项目共用本函数，一并收口），非超管一律 400」；
> ③ `archive_service.submit_amend`（Phase 83 §2.1）：空集 = **免审直通**（**不区分层级**）；
> ④ `maintenance_chain_service.owner_submit_project`：空集 = **一律 400**（**连超管也不豁免**）。
> 而后人照着任一条"顺手改对"，**改完还是错的那一半**。附带一处**用户可见的分裂**：
> 详情抽屉的按钮文案（`archive_review_state.requires_review`）**早就**按「空集 = 免审」显示
> 「**提交并归档**」，点下去却是 400。
>
> ⚠️ 本 DR 的**实现落点**只有一处（`archive_service.submit_archive`），随 Phase 135 **批 2** 落地；
> **批 1**（与本文档同批提交）只落 DR 本身 + D1 的两组反向用例（把上述冲突**钉住**）。

## ⚠️ 2026-10-17 修订（用户裁决 · **最终口径**）

**空集 = 一律免审直通**（**任何**提交人层级、**任何**提交路径），不再有 400。

- `submit_archive`：删除 400 分支，`auto_approved = bool(principal.is_super) or not reviewers`；
- `owner_submit_project`：删除自家 400 闸门，**最终委托** `submit_archive`（语义只有一处）；
- `archive_service._review_exempt` **删除**（不再有「层级豁免」这一档）；
- 与 `submit_amend`（Phase 83 §2.1，空集即免审）**统一成同一条口径**；
- 建档弹窗文案同步：「未配置审核人时**直接归档（免审）**」。

> 下文 §「结论」「副作用清单」「不变式」中凡出现「教师／教研室 400」的表述，**均以此节为准**（历史留档）。

---

## 结论

1. **「解析为空集」不是一种语义，而是按提交人层级分档的两种语义。** 本次裁决**只**收口
   **首次提交**（`submit_archive`）这条路上的**终审层级**：

   | 提交人层级（`level_of(roles)`） | `submit_archive`（首次提交） | `submit_amend`（归档后修改提交） | `owner_submit_project`（项目负责人整档提交） |
   |---|---|---|---|
   | 超管（4） | **免审直通** → `archived` | 免审直通 | 400（残留，见「不适用」） |
   | 学院管理员（3） | **免审直通** → `archived`（**本次裁决新增**） | 免审直通 | 400（残留） |
   | 教研室管理员（2） | **400**（文案逐字不变） | 免审直通 | 400 |
   | 教师（1） | **400**（文案逐字不变） | 免审直通 | 400 |

2. **落地形态是一处**收窄的豁免分支**（`archive_service.submit_archive`）**：
   - 判层与 `_archive_reviewers` **同源**（都走 `_submitter_roles(session, submitter_id)`）；
   - 豁免 = 「`reviewers` 为空」**且**（超管 **或** 层级 ≥ 3）——两个条件**同时**成立；
   - 400 分支的**文案一个字不改**；`auto_approved` 只在「超管」或「空集 + 终审层级」时为真。
3. **不做**（明确收口，防外推）：不把空集**全局**改判免审（那会连教师档一起放行，与 Phase 91 初衷相反）；
   `resolve_reviewers` 的 v2 判据**一行不动**；`submit_amend` 的「空集 = 免审直通」**不动**；
   `owner_submit_project` 的闸门**不动**（登记，见「不适用」）。
4. **不动**「归档后修改必须走审核」（Phase 73 §5.1）与「维护档案首次提交不走审核」（Phase 72），
   也不动 `archive_revision` 存储形态与 `auto_archive_due` 的「唯一入口」地位。

## 适用范围

- **判据唯一落点**：`archive_service.submit_archive`（首次提交的唯一真源；A 通道直调、B 通道
  `owner_submit_project` 委托进来后**同样**经过它）。
- **判层输入**：`archive_service._submitter_roles` + `review_grant_service.level_of`
  （**不得**改用 `principal.roles` —— 见「不变式 2」）。
- **留痕**：`submit_archive` 的审计 `detail`（`auto_approved` / `manual_upload` / `manual_no_reviewer`）。
  免审直通**必须**在审计里可见，不静默。
- **前端**：建档弹窗文案（`views/ArchivesView.vue`）；详情抽屉按钮文案**不改判据**
  （它读后端 `requires_review`，本次只是**让后端与现实对齐**）。
- 测试锚点：`backend/tests/test_phase135_review_scope.py`（D1 两问 + 批 2 的 F1 正/反向）。

## 不适用

- **`owner_submit_project`（项目档案 B 通道）的空集闸门**：仍是「一律 400」，**连超管也不豁免**。
  与本 DR 结论的差异**只登记、不改** —— 该函数的提交人通常是项目负责人（教师／教研室），
  落在「保留 400」档；但**学院管理员当负责人**时两处结论不同（`submit_archive` 直通 / 此处 400）。
  越界后果：合并两处闸门要连带项目档案整档提交的协作人流程，**必须另开一批**。
- **`submit_amend`（归档后修改提交）**：Phase 83 §2.1 的「空集 = 免审直通」**保持**。
  由此形成一处**已知不对称**：教师**首次**提交空集 → 400；教师**归档后修改**提交空集 → 直通。
  这是两条链的既有设计差异（见「理由」第 4 条），**不是**本 DR 的疏漏；要统一须**另开 DR**。
- **`resolve_review_org` 与 `review_grant_service` 模块头 docstring**：仍写着 **v1** 口径
  （`学院管理员 → 超管池`；模块头「教师→教研室 / 教研室管理员→学院 / 学院管理员→超管池 / 超管→免审」）。
  与 v2 **不一致**，但**本裁决不改** —— `/review-grants/resolve` 诊断端点的 `exempt`
  （= `resolve_review_org(...) is None`）会一起被拖进语义变更，属另一件事。**登记为残留**。
- **`archive_revision` 存储形态 / `auto_archive_due` 的唯一入口地位 / 维护档案首次提交的不审核**：不碰。
- **档案级读模型 `archive_review_state` 的 `requires_review` 定义**：不改（它本来就是「空集 = 不审」，
  正因如此它才是本次裁决的**旁证**而非待改项）。

## 依据（逐条可复核）

1. **v2 判据**（`review_grant_service.resolve_reviewers` docstring，2026-10-02）：
   「超管（4）／**学院管理员（3）**：免审直通，返回空（院系管理员具终审权，不再上交超管）」；
   硬规则「**取消超管兜底**——解析不到审核人即视为『无人审核』，调用方按免审直通处理」。
   代码：`if level >= 3: return []`。
2. **Phase 91 的相反宣布**（`archive_service.submit_archive` docstring）：
   「Phase 91 §2.1/§2.8b：「无审核人 → 免审直通归档」已**全局废止**……仅超管保留免审兜底」。
   代码：`if not reviewers and not principal.is_super: raise bad_request(...)`。
3. **同族第三/第四种说法**：`submit_amend` 的 `approved = not reviewers`（空集即免审，不分层级）；
   `owner_submit_project` 的 `if not reviewers: raise 400`（无任何豁免）。
4. **UI 与后端早已分裂**：`archive_review_state` 的 `requires_review = bool(reviewers)` 驱动
   详情抽屉「提交并归档 / 提交审核」文案，而其自身 docstring 就承认
   「解析为空时非超管一律 400，**不会因为这里显示『提交并归档』就放行**」（Phase 99 §4）。
5. **生产只读实测（2026-10-16）**：`_resolve_reviewers_for_submitter` —— user 6（教研管理员）→ `[7]`；
   **user 7（院系管理员）→ `[]`**；user 3（教师）→ `[6]`。⇒ 学院管理员提交**任何**自己负责的档案
   当天必 400（现场：`archive 602` 那批维护档被提前归档后，谁都改不动）。
6. **用户 2026-10-16 裁决 = 选项 A**（`docs/phase135-review-scope-and-manual-upload.md` §3「F1」；
   口径由 codex 预填、用户具否决权）。
7. **死锁论证**：空集若一律 400，学院管理员**必须**先给自己配审核人 —— 而他正是本院终审，
   配出来会解析到他自己，再被「不能审本人提交」拦住（`submit_archive` 内注释「上级管理员（学院）
   编辑下级上传的档案时……形成死锁」讲的正是这件事）。

## 部分取代 / 推翻

| 被取代的口径 | 出处 | 处置 |
|---|---|---|
| 「`submit_archive`：无审核人 → **非超管一律 400**」 | Phase 91 §2.1 / §2.8b；源码守卫 `backend/tests/test_phase91_submit_gate_and_member_columns.py::test_submit_gate_source_review`（原断言 `auto_approved = bool(principal.is_super)` 且 `"or not reviewers" not in body`） | **收窄对象**：免审直通恢复给**终审层级**（超管／学院管理员），教师／教研室仍 400。旧源码守卫随 Phase 135 **批 2** 改造成**收窄后的**形态（豁免必须**同时**满足「空集」与「层级 ≥ 3」）—— 它此后不再宣称「空集绝不免审」。 |
| 「学院管理员提交 → 超管池」（**v1** 上交口径） | `review_grant_service.resolve_review_org`（`level == 3 → SUPER_POOL`）与同模块头 docstring | **不采**（v2 已于 2026-10-02 改为免审直通）；但两处**文案/判据仍留着 v1** ⇒ 在「不适用」栏**登记为残留**，不在本批改。 |

> 本 DR **不推翻** DR-001 … DR-009。与它们无判据交集（最近邻是 DR-007「谁能在已归档档案上补材料」
> 与 DR-009「归档后修改中的材料归属」，都属**归档后**邻域，但判的是**材料**、本 DR 判的是**审核人解析**）。

## 理由

1. **一处的"废止"敌不过其他三处的"照旧"**：`submit_archive` 单方面宣布废止，却没改自己的调用方
   docstring（`resolve_reviewers` 仍写"调用方按免审直通处理"），也没改 `submit_amend` 与
   `archive_review_state`。选 A = **让这一处向 v2 收拢**，而不是再发第五个说法。
2. **终审层级没有"上一级"可配**：学院管理员已是本院终审（v2）。对他的空集不是"没配人"，
   而是"**无人可配**"；400 等于**剥夺他提交自己档案的能力**（依据 7 的死锁）。
3. **教师／教研的 400 是"有意的"**：他们的空集是**可修的配置问题**（去「审核授权」配人即可），
   报 400 让人去配 —— 与 Phase 91 的初衷一致，故**保留**。
4. **`submit_amend` 不跟着收**：那条链的失败模式是「置 `submitted` 后**没人能审**、档案永久卡住」，
   与首次提交的「**提交不上去**」是两种故障，各自的最优解本来不同（Phase 83 §2.1 的取舍成立）。
5. **零风险面**：改动是**一处判据**，不碰表结构、不碰数据、不碰其他四个入口；且「空集 + 非终审」
   与「有审核人」两条路径**逐字不变**，回归面被压缩到最小。

## 副作用清单

| 用户动作 | 系统实际改动 |
|---|---|
| 学院管理员提交自己上传／负责的**手工 / 任务 / 项目**档案（本院未配审核人） | **从 400 改为免审直通**：`status → archived`、`review_kind → None`、`review_submitter_id → None`；审计 `SUBMIT` 带 `auto_approved=true` 留痕；**不**发「待审核」通知（没人在审） |
| 学院管理员对**已归档**档案走本通道提交（改动后提交） | `was_archived` 分支 + 免审直通 ⇒ 保持 `archived`，改动落为新版本（与超管同款） |
| 学院管理员提交**项目档案** | 免审直通 ⇒ 走 `_record_project_final_revision` 落档案级 `submit` revision（与超管同款）；「协作人未完成不许提交」的拦截**位置不变**（在闸门之前） |
| 教师／教研室管理员提交、空集 | **2026-10-17 修订**：改为**免审直通**（原 400 已废止，见上节） |
| 任何层级、**有**审核人 | **逐字不变**：`submitted` + 通知审核人 |
| 超管、空集 | **逐字不变**：免审直通 + `manual_no_reviewer` 留痕 |
| 详情抽屉按钮文案（学院管理员的档案） | 从「提交并归档（一点就 400）」变成**名副其实**；前端判据**未改**（读后端 `requires_review`） |
| 建档弹窗文案（`views/ArchivesView.vue`） | ①「未配置审核授权时**直接归档、无需审核**」→ 改为「**未配置审核人时，教师与教研室管理员提交会被拒绝**（请先到「审核授权」为本档案配置审核人）」；②「院系管理员与超管提交免审直通」**保持**（本次起为真） |
| 数据库 | **零改表、零回填**（纯判据变更） |
| `owner_submit_project` | **2026-10-17 修订**：删除自家 400 闸门，委托 `submit_archive`（残留消除） |

## 守卫测试（可跑、可证伪）

- **D1 ①｜终审层级 → 空集**（v2 判据，本次**不动**）：
  - `backend/tests/test_phase135_review_scope.py::test_d1_resolve_reviewers_empty_for_terminal_levels`
  - `backend/tests/test_phase135_review_scope.py::test_d1_level_of_college_admin_is_three`
- **D1 ②｜空集 → 免审直通**（2026-10-17 修订后；教师／教研室两档**都**钉住）：
  - `backend/tests/test_phase135_review_scope.py::test_d1_submit_archive_auto_approves_for_teacher_when_no_reviewer`
  - `backend/tests/test_phase135_review_scope.py::test_d1_submit_archive_auto_approves_for_department_admin_when_no_reviewer`
- **F1｜豁免分支（正向 / 边界 / 反向）**（Phase 135 批 2 已落地，同文件）：
  - 正向（学院管理员空集 → 免审直通 `archived` + 审计留痕 + **不**发待审通知）：
    `backend/tests/test_phase135_review_scope.py::test_f1_college_admin_exempt_goes_archived`
  - 边界（豁免必须**同时**满足「空集」与「层级 ≥ 3」，见不变式 6）：
    `backend/tests/test_phase135_review_scope.py::test_f1_college_admin_with_reviewer_still_submitted`
  - 反向（教师 / 教研室空集 → **免审直通**，2026-10-17 修订）：见上「D1 ②」两条。
- **D1 ③｜另一条路径「并排」钉**（`submit_amend` 空集 = **免审直通** —— 与首次提交**刻意不同**）：
  - `backend/tests/test_phase135_review_scope.py::test_d1_submit_amend_without_reviewer_stays_exempt`
  - 该路径的原守卫（本 DR 不改它）：
    `backend/tests/test_phase83_amend_submit.py::test_submit_amend_without_reviewer_is_auto_approved`
- **旧源码守卫改造**：`backend/tests/test_phase91_submit_gate_and_member_columns.py::test_submit_gate_source_review`
  （批 2 已改造：钉**收窄后**的形态 —— 豁免必须**同时**满足「空集」与「终审层级」；
  无条件免审的 `"or not reviewers"` 写法仍被禁止）。

## 不变式

1. **「空集」的语义只按 `level_of(submitter_roles)` 分档**，**不得**按档案形态 / 是否手工上传 /
   谁上传分档 —— 形态分档正是 Phase 91 §2.8 已经淘汰过一轮的错法。
2. **判层的角色来源必须与解析审核人的角色来源同源**（同走
   `archive_service._submitter_roles(session, submitter_id)`）。一处查库、一处读 `principal.roles`，
   就会出现「发给 A 审、判给 B 免审」的分叉。
3. **免审直通必须留痕**：`auto_approved=true` 必须进审计 `detail`，不得静默归档。
4. **400 文案不得改动** —— 它是既有守卫（`backend/tests/test_phase99_delete_scope_and_review_state.py::test_submit_paths_still_final_arbiter`）
   与用户手册的共同锚点。
5. **`submit_amend` 的「空集 = 免审直通」不得"顺手统一"**：那是另一条链的故障模式，要改**另开 DR**。
6. **豁免判据必须同时要求两个条件**（空集 **且** 层级 ≥ 3）：只写「层级 ≥ 3」会在
   「学院管理员 + 已配审核人」时越权直通（那么配的审核人形同虚设）。
