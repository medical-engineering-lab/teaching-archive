> **Phase 191 状态：** 本文涉及的旧删除/代操作/草稿物理丢弃契约已被 Phase 191 取代。

# DR-007 · 管理员可为**已归档**的维护档案补材料（绑表新增 / 上传文件建材料）

> **结论已于 2026-10-16 由用户裁决：放开。** 本文档是**落档**（把裁决写成一条可检索的规则），
> 不是「提出方案」。裁决现场与落点表见
> [`../phase126-admin-add-material-on-archived.md`](../phase126-admin-add-material-on-archived.md)。
>
> 为什么非落档不可：本裁决**部分推翻** Phase 98 §3.1 的明确口径（「已归档不得被管理员绕过」），
> 并对 Phase 81 的归档写闸做了一处**收窄**。两处都是前人写过的、**带测试**的决策 ——
> 不落档，后人看到 `can_add_entry` 里多出一个 `archived` 档就会当成 bug 改回去。

## 结论

1. **`can_add_entry`（维护档案分支）** 的状态判据从「等于 `draft`」改成**白名单**
   **`draft` ∪ `archived`**：

   | 档案状态 | 管理员（`configure` / `override` 本范围 / 超管） | 负责人本人 | 其余 |
   |---|---|---|---|
   | `draft` | ✅ | ✅（且未过截止） | ❌ |
   | `archived` | ✅ **（本 DR 新增）** | ❌（归档后只读） | ❌ |
   | `void` / `submitted` / `rejected` / … | ❌ | ❌ | ❌ |

2. **两条入口同时放开**（都只经 `can_add_entry` 这一个真源）：
   - **绑表新增**：`POST /archives/{archive_id}/entries` → `add_archive_entry`；
   - **上传文件建材料**：`POST /archives/{archive_id}/entries/upload` →
     `upload_archive_entry_with_file`。

3. **上传入口的首附件改走无闸门的 `register_entry_attachment`**（不再经
   `upload_entry_attachment`）。见下「收窄 Phase 81」。

4. 新增出来的材料，编辑权按**既有**口径（《当前口径》§2 表）：归档态**管理员可改**
   （Phase 78 §2.3「直接改」，首次保存即置「修改中」），改完必须走
   `POST /archives/{archive_id}/amend-submit` 审核 —— 本 DR **不改**这条链。

## 适用范围

- `archive_entry_service.can_add_entry()`（`backend/app/services/archive_entry_service.py`）：
  **维护档案分支**的状态白名单。它是能力位与服务层校验的**唯一真源**。
- 能力位下发：`archive_service._archive_capabilities()`（`GET /archives/{archive_id}` 的
  `ArchiveDetail.can_add_entry`）与 `ensure_archive_entry_for_archive()` 的三条返回分支 ——
  三处**都已**调同一个函数，故本 DR 无需另改（「能力位两处同改」= 自动同源）。
- 上传入口的**首附件**落库：`upload_archive_entry_with_file` 内那一句
  `register_entry_attachment(...)`。

## 不适用

- **项目档案**的 `can_add_entry` 分支：**一字不动**（仍是「未归档 / 未作废 + 维护未结束 +
  管理员或 `archive_member`」）。`archived` 项目档案仍**一律拒**（Phase 88 §2.3 的「项目归档是
  真归档锁」口径不变，`test_phase64_..._project_archive_is_read_only` 仍绿）。
- **`can_ensure_entry` / 归档后自动补建**：**不动**。Phase 103 §3「终态档案不得自动补建 draft
  材料」依然成立 —— `ensure_archive_entry_for_archive` 在 `item is None and archive_is_closed()`
  时仍只读返回、**绝不凭空造材料**。本 DR 放开的是**用户显式入口**（点按钮），不是**打开详情**。
- **`void` / `submitted` / `rejected` 等非草稿态**：仍对**所有人**（含超管）一律拒 ——
  它们是白名单**之外**的档（回归保护用例
  `backend/tests/test_phase126_admin_archived_add_material.py::test_only_draft_and_archived_are_whitelisted`）。
- **`lifecycle_status != 'active'`（维护已结束）**：仍拒，**且闸门位置在管理员判据之前**。
- **行内「上传附件到既有材料」**：**不动**。`upload_entry_attachment` 仍带 Phase 81 的
  `ensure_archived_edit_write_allowed(...)`（反向保护用例
  `...::test_archived_write_gate_still_guards_existing_material_attachment_upload`），
  端点侧也仍调它（`...::test_archive_attachment_endpoint_still_uses_gated_upload`）。
- **`archived_edit_write_blocked` 本体**：**不改**。它仍服务「回退版本 / 上传附件 / 删除附件 /
  改材料名 / 内容保存」等**既有归档产物**的编辑类写入。
- **前端**：**零改动** —— 两个入口本来就读 `capabilities.can_add_entry`，前端不判角色 / 状态。

## 收窄 Phase 81（本 DR 的第二处）

被收窄的是**一处调用点**，不是那个判据：

| | 改前 | 改后 |
|---|---|---|
| `upload_archive_entry_with_file` 的首附件 | `upload_entry_attachment(...)`（内含 `can_write_entry` + `can_edit_entry` + **Phase 81 归档写闸**） | `register_entry_attachment(...)`（**无闸门**，落盘 / 落 revision / 审计 / 白名单校验全在） |

**为什么**：本次放行的动作是「**新建**一份材料 + 它的**第一个**附件」，其权威判据就是紧邻上方的
`can_add_entry`。而 Phase 81 那道闸保护的是「**既有**归档产物被静默改动」——
对「新建材料」不成立。留着它的直接后果是**同一件事两条入口行为分叉**：
绑表新增（本就无该闸）对管理员放行，上传建材料却对他们 403 —— 在**仅附件型**归档档案上，
上传是**唯一**入口 ⇒ 界面呈现「按钮能点、一点就 403」（本仓最忌讳的一种失败）。
先例：Phase 106 §四.3 为「成员附件通道」做的是同一件事（拆出无闸门的
`register_entry_attachment`，权限各归各）。

**没有丢校验**：`register_entry_attachment` 内仍做
`form_attachment_service.allowed_extensions_for_upload()`（**全局**白名单，DR-006）+ 20MB 上限 +
落盘 + `attach_entry_attachment`（落 revision + 实时信号）+ 审计。丢掉的只是**权限**三判 ——
其中 `can_write_entry` / `can_edit_entry(item)` 对本路径由 `can_add_entry` + 「新建的 draft 材料」
覆盖；**非管理员在归档档案上仍被 `can_add_entry` 挡在 403**（反向对照用例
`...::test_upload_still_forbidden_for_owner_on_archived`）。

## 依据（逐条带锚点，2026-10-16 实测）

1. **`can_add_entry` 是三处唯一真源** —— 路由依赖（`archive_entries.py` 的
   `_entry_write_checker` = `maintenance:self:edit` / `configure` / `override` 任一）、
   服务层（`add_archive_entry` / `upload_archive_entry_with_file`）、能力位
   （`archive_service._archive_capabilities` + `ensure_*` 三条分支）共用。故**改一处即三处同改**。
   → **路由层早已前置放行管理员**（`_entry_write_checker` 本就含 `configure` / `override`）
   ⇒ 本 DR **只登记，不改路由**。
2. **归档态管理员本来就「改得动」材料** —— `can_edit_maintenance_material` 对 `archived` +
   管理员返回 `(True, None)`（Phase 78 §2.3 (B)）。若新增材料却改不动，功能是死的；
   实测**改得动** ⇒ 「放开新增」与编辑链**自洽**，不需要再动 Phase 78。
   → 实测手法：`Phase 191 已废止该锚点`
   跑真实 `can_add_entry`，只打桩下游建材料。
3. **Phase 81 的闸是本批唯一真正的拦路虎，且只拦住一条入口** —— 实测（把实现临时打回旧写法，
   见 phase126 文档「反向对照实验」）：旧写法下 `test_upload_bypasses_phase81_archived_gate_for_admin`
   与 `test_archived_allows_all_three_admin_kinds` 等 **4 条**转红，其余 8 条仍绿。
4. **用户裁决（2026-10-16）**：本 DR 的 1 / 2 / 3 三条均经用户逐条确认；
   「首附件走无闸门落库」为**用户在三个选项中显式选定**（另两个选项：只改 `can_add_entry`
   而接受 403；放宽 `archived_edit_write_blocked` 本体）。

## 推翻 / 部分取代

| 被取代的口径 | 出处 | 处置 |
|---|---|---|
| 「已归档 **/** 已作废 → 管理员也不能新增材料」 | `docs/phase98-assignment-item-integrity-hotfix.md` §3.1（Phase 98 §3.1） | **部分取代**：**已归档移出**该集合；**已作废仍在**。原文档正文**只加指针、不改写**（Phase 98 是历史记录）。测试侧：`backend/tests/test_phase98_assignment_item_integrity.py::test_can_add_entry_blocked_by_status_even_for_admin` 的 `archived` 参数**移出**（改为 `void` / `submitted` / `rejected`），并新增 `Phase 191 已废止该锚点`；源码顺序守卫 `Phase 191 已废止该锚点` **加强**（从「等于 DRAFT」改为「白名单 + 三段相对顺序」）。 |
| 「项目归档是**真归档锁**」→ 连管理员也不给新增 | `docs/phase88-material-instance-link.md` §2.3（Phase 88 §2.3） | **部分取代（Phase 128 · 2026-10-16）**：**已归档项目档案的管理员也放行**；`void` 与 `lifecycle_status != active` 仍对所有人拒。见文末「裁决补记①」 |
| 「已归档 → 管理员也不能新增」 | `docs/phase74-maintenance-detail-rework.md` §3.2 的矩阵（Phase 74）+ 其回填注 | 同上（Phase 74 的矩阵本来就是 Phase 98 覆盖过的，此处一并登记）。测试侧：`test_phase74_...::test_configure_in_scope_archived_denied` **改名**为 `..._archived_allowed` 并反转断言（**改名而非删除**，便于 `grep` 找到改动的历史锚点）。 |
| 「上传即建材料的首附件必须过归档写闸」 | `docs/phase81-archived-write-endpoint-guard.md` 的**调用点**（**不是**判据本身） | **收窄一处调用点**：`upload_archive_entry_with_file` 改走 `register_entry_attachment`。Phase 81 判据本体与其其余调用点**原样保留**。 |

> 本 DR **不推翻** `docs/decisions/` 里任何既有 DR（DR-001…DR-006 全部不受影响）。

## 理由（为什么这个裁决是自洽的）

- **归档 ≠ 冻结**：本仓的归档语义是「**内容已定稿 + 改动要走审核**」（Phase 78 §2.3），
  不是「谁都别想再动」。管理员能改既有材料、能改完走 amend 审核，却没有「补一份新材料」的入口 ——
  这个缺口本身就是不一致：**同一件事（往归档档案里加内容）在「改」上放行、在「加」上拦住**，
  结果是管理员被迫去改一条既有材料来塞新内容（污染历史记录），而不是堂堂正正加一条。
- **`archived` 是唯一有业务意义的放行档**：`void` 是作废（不该再写）、
  `submitted` / `rejected` 都在审核链上（另有 `amend` 通道）—— 都拒，不放开。
- **负责人侧不放开**：归档后负责人对既有材料本就只读（`maintenance_archived`），
  让他能新增会绕过「管理员代改 / 走审核」这条链。

## 副作用清单

| 谁 | 发生了什么 |
|---|---|
| 教研 / 学院管理员，已归档**有表**维护档案 | 「+ 新增材料」入口**出现**（原不出现）→ 可建一份带表材料 → 可填 → 首存进「修改中」→ 走 `amend-submit` |
| 教研 / 学院管理员，已归档**仅附件型**档案 | 「上传文件」入口**出现** → 上传即建材料**成功**（不再 403） |
| 超管 | 两种入口都能用（改前就能用一条：上传；绑表新增在本 DR 前被状态闸拦住） |
| **档案负责人**（已归档） | **无变化** —— 两个入口仍不出现 |
| 已归档**项目档案** / 已作废 / 已提交 / 已退回档案 | **无变化** —— 一律拒 |
| ~~已归档**项目档案**~~（**已被 Phase 128 取代**，见裁决补记①） / 已作废 / 已提交 / 已退回档案 | 已作废等**无变化** —— 一律拒 |
| 「行内附件上传到既有材料」 | **无变化** —— Phase 81 闸仍在 |
| 打开详情的 `ensure` 自动补建 | **无变化** —— Phase 103 §3 闸仍在（不凭空造材料） |
| 前端 | **零改动** |
| 数据库 | **无迁移、无新列、无新端点、无新权限码** |

## 守卫测试（可跑、可证伪）

- **硬标准**（档位矩阵）：
  - `Phase 191 已废止该锚点`
  - `backend/tests/test_phase126_admin_archived_add_material.py::test_only_draft_and_archived_are_whitelisted`
  - `backend/tests/test_phase126_admin_archived_add_material.py::test_archived_denies_owner_and_out_of_scope_admin`
  - `backend/tests/test_phase126_admin_archived_add_material.py::test_archived_admin_denied_when_lifecycle_closed`
- **两条入口的正向 + 反向对照**：
  - `Phase 191 已废止该锚点`
  - `Phase 191 已废止该锚点`
  - `Phase 191 已废止该锚点`
- **反向保护（Phase 81 未被顺手推翻）**：
  - `Phase 191 已废止该锚点`
  - `Phase 191 已废止该锚点`
    —— **Phase 154 修订**：行内附件上传入口（`upload_entry_attachment`）与
    `/archive-entries/{id}/attachments` 已**整体下线**（不是禁用），材料只能「上传文件即建材料」；
    原「附件上传仍受归档写闸保护」的两条锚点随入口消失而失效，改为钉「入口不存在」。
- **源码顺序守卫（防「顺手把状态闸挪到管理员之后」）**：
  - `Phase 191 已废止该锚点`
- **前端（只读能力位，零改动）**：
  - `frontend/src/phase98MaterialIntegrity.spec.ts::Phase 240：`+ 新增材料 ▾` 与档案级能力位`
    （Phase 240 起「`+ 新增材料 ▾`」入口整体下线，原锚点 `::唯一来源 =`（钉
    `capabilities.can_add_entry` 为唯一来源）随入口消失而失效，改为钉「入口与能力位一起退场」）

## 不变式

**「谁能给某档案新增材料」只有一处判据 = `can_add_entry`。**
谁要在别处再加一条（无论严于还是宽于它）→ **先改本案**，否则必然出现
「能力位说能点、一点就 403」或「按钮不显示但接口能调」。

## 裁决补记①（Phase 128 · 2026-10-16）：**项目档案**同样放行

**追加，不改写上文**（`docs/decisions/README.md` §3.5）。本补记**部分取代**上文
「不适用」栏第 1 条与「副作用清单」里「已归档项目档案 → 无变化」。

### 改了什么

`archive_entry_service.can_add_entry()` 的**项目档案分支**，与维护档案分支**同款**：

| 项目档案状态 | 管理员（`configure|override` 本范围 / 超管） | 项目成员 | 其余 |
|---|---|---|---|
| `draft` | ✅ | ✅（是成员） | ❌ |
| `archived` | ✅ **（本补记新增）** | ❌（只读，走「归档后修改申请」） | ❌ |
| `void` / 维护已结束 | ❌（**连管理员也不能绕过**） | ❌ | ❌ |

- 管理员判据**移到 `ARCHIVED` 闸之前**；`VOID` 与 `lifecycle_status != 'active'`
  **仍在管理员之前**（与维护档案同款）。
- `ensure` 的「**不自动建档**」语义**不变** —— 放开的只是**用户显式入口**（点按钮），
  不是"打开详情就凭空造材料"（Phase 103 §3 仍成立）。

### 为什么这次可以推翻 Phase 88 §2.3

- Phase 88 §2.3 的原话是「项目归档是**真归档锁**」，且 `test_phase71` 明确写过
  「**不许被维护档案分支带偏**」—— 那是**前人有意的防线**，本补记是**用户裁决**推翻它，
  不是"后人顺手"。
- 自洽理由与 Phase 126 同源：**归档 ≠ 冻结**（归档语义是「内容已定稿 + 改动走审核」）。
  **同一件事（往归档档案里加内容）在"改"上放行、在"加"上拦住** —— 结果管理员只能去改
  既有材料来塞新内容（污染历史）。项目档案此前正是这个缺口。
- **合规前置已确认**（2026-10-16 用户）：**不要求**归档件的不可重现性。

### 守卫（可跑、可证伪）

- `Phase 191 已废止该锚点`
- `...::test_archived_project_still_denies_member`（**反向保护**：成员仍只读）
- `...::test_void_project_denies_everyone`（`void` 仍对所有人锁）
- `...::test_closed_lifecycle_denies_admin`（生命周期闸仍在管理员之前）
- `...::test_draft_project_still_allows_member` / `...::test_draft_project_denies_non_member`（不回归）
- `...::test_source_contract_archived_gate_after_admin`（**源码顺序守卫**）
- 同族翻转：`backend/tests/test_phase64_maintenance_archive.py::test_ensure_project_archive_is_read_only`
  —— 只翻 `can_add_entry` 那一条；**其余断言（不自动建档）全部保留**

**反向对照已做**（打回旧实现 → 恰好 2 条转红，且含核心那条）。
