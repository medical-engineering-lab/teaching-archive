# Phase 126 · 管理员可为已归档维护档案补材料

- 状态：**已实施 · 门禁全绿 · 未部署**
- 前置：Phase 125（编辑器段落级 heading / 工具栏）—— **未完成，被本单插入 parking**
- 裁决：**2026-10-16 用户裁决** → 规则落档见 [decisions/DR-007](decisions/DR-007-admin-add-material-on-archived-archive.md)
- 仓库：`D:\work\jaioxuedangan`
- 铁律：先文档后代码；改源码走**字节级读写** + 精确锚点 `count == 1`；改完换进程复核；
  `app/` 只动**两处**落点；**不部署**。

---

## 0. 一句话

维护档案**已归档（`archived`）**后，**管理员**（教研 `maintenance:configure` / 学院
`maintenance:override` 本范围 / 超管）可以**补材料** —— 无论走「+ 新增材料」（绑表）还是
「上传文件」（仅附件型）。**已作废 / 已提交 / 已退回仍全拒；负责人仍只读。**

> 完整规则、适用范围 / 不适用、副作用清单、不变式 → **[decisions/DR-007](decisions/DR-007-admin-add-material-on-archived-archive.md)**。
> 本文档只记「这一批**改了什么、怎么验的**」。

## 1. 改了什么（两处落点）

### 1.1 `can_add_entry` 维护档案分支 —— 状态判据改白名单

`backend/app/services/archive_entry_service.py`（**唯一真源**：能力位 / 服务层 / 路由三处共用）

| | 改前 | 改后 |
|---|---|---|
| `status` 判据 | `== 'draft'`（非 draft 一律拒，管理员也不例外） | **白名单 `{draft, archived}`** |
| 管理员 | 只在 `draft` 放行 | `draft` + **`archived`** 放行 |
| 负责人本人 | `draft` + 未过截止 | **仅 `draft`**（`archived` 拒） |
| `void` / `submitted` / `rejected` | 拒 | 拒（**含管理员**） |

判定顺序**不变**：`status` 白名单 → `lifecycle_status` → 管理员 → 负责人本人（+ 截止）。
白名单闸仍**先于**管理员判据（源码顺序守卫
`backend/tests/test_phase98_assignment_item_integrity.py::test_can_add_entry_status_gate_precedes_admin` **加强**守护）。

### 1.2 上传入口首附件改走无闸门落库

`upload_archive_entry_with_file` 里「建材料 + 第一个附件」那一句：

```diff
- attachment = await upload_entry_attachment(...)    # 内含 Phase 81 归档写闸
+ attachment = await register_entry_attachment(...)  # 无闸门；落盘 / revision / 审计 / 白名单全在
```

**为什么非改不可**：Phase 81 的归档写闸（`archived_edit_write_blocked`）保护的是
「**既有**归档产物被静默改动」，对「**新建**一份材料 + 它的第一个附件」不成立 ——
后者的权威判据就是紧邻上方的 `can_add_entry`。留着它的后果是**同一件事两条入口行为分叉**：
绑表新增（本就无该闸）对管理员放行，上传建材料却对管理员 403 —— 在**仅附件型**归档档案上
上传是**唯一**入口 ⇒ 界面呈现「按钮能点、一点就 403」（本仓最忌讳的失败）。
先例：Phase 106 §四.3 为「成员附件通道」做的是同一件事（拆出无闸门的
`register_entry_attachment`，权限各归各）。

**没有丢校验**：`register_entry_attachment` 仍做全局白名单（DR-006）+ 20MB 上限 + 落盘 +
`attach_entry_attachment`（revision + 实时信号）+ 审计。丢掉的只是权限三判 ——
其中 `can_write_entry` / `can_edit_entry(item)` 对本路径由 `can_add_entry` + 「新建的 draft 材料」覆盖；
**非管理员在归档档案上仍被 `can_add_entry` 挡在 403**。
**Phase 81 判据本体与其其余调用点（行内附件上传）原样保留。**

### 1.3 前端：零改动

两个入口（`ArchiveEntryContent.vue` 的 `v-if="canAddEntry && !attachmentOnly"` /
`v-if="canAddEntry && attachmentOnly"`）只读 `capabilities.can_add_entry`，不判角色 / 状态
→ 后端下 true 即出现。`frontend/src/phase98MaterialIntegrity.spec.ts` 仅同步注释。

### 1.4 未改（防线仍在）

- **项目档案** `can_add_entry` 分支：一字不动（`archived` 项目档案仍一律拒）。
- **`ensure` 自动补建**：不动（Phase 103 §3「终态档案不得自动补建 draft 材料」仍在）。
- **路由层**：不动 —— `archive_entries.py` 的 `_entry_write_checker` **本就**含 `configure` / `override`
  （Phase 74 §8 回填加的那道闸），管理员在路由层从未被拦。
- **数据库**：无迁移、无新列、无新端点、无新权限码。

## 2. 裁决现场（2026-10-16）

开工核影响面时发现**分叉**：`can_add_entry` 改完后，绑表新增对管理员放行，但**上传建材料**会撞上
Phase 81 归档写闸 → 仅附件型归档档案上管理员 403。三选一交用户裁决：

| 选项 | 结果 |
|---|---|
| **首附件走无闸门落库** | ✅ **用户选定（推荐）** |
| 只改 `can_add_entry`、接受 403 | ❌（等于功能半死） |
| 放宽 `archived_edit_write_blocked` 本体 | ❌（会顺手削弱「既有产物」的保护面） |

## 3. 必须新增 / 改写的断言（正反成对）

| # | 断言 | 用例 |
|---|---|---|
| a | 管理员 + 已归档维护档案 → `True`（三种管理员都对） | `test_phase126_...::test_archived_allows_all_three_admin_kinds` |
| b | 非管理员（负责人 / 越范围管理员）+ 已归档 → 仍 `False` | `...::test_archived_denies_owner_and_out_of_scope_admin` |
| c | 管理员 + `void` / `submitted` / `rejected` → 仍 `False` | `...::test_only_draft_and_archived_are_whitelisted`（参数化） |
| d | 管理员 + 已归档但 `lifecycle=closed` → 仍 `False` | `...::test_archived_admin_denied_when_lifecycle_closed` |
| e | 上传建材料：管理员 + 已归档 → **不 403** | `...::test_upload_bypasses_phase81_archived_gate_for_admin` |
| f | 上传建材料：负责人 + 已归档 → **仍 403**（反向对照） | `...::test_upload_still_forbidden_for_owner_on_archived` |
| g | 能力位与服务层同口径（唯一真源） | `test_phase98_...::test_can_add_entry_archived_allowed_for_admin`（+ `...::test_can_add_entry_status_gate_precedes_admin` 源码顺序） |

另有两条**反向保护**（防「顺手推翻 Phase 81」）：
`...::test_archived_write_gate_still_guards_existing_material_attachment_upload` /
`...::test_archive_attachment_endpoint_still_uses_gated_upload`；
一条源码守卫 `...::test_upload_create_uses_ungated_register_helper`（断言首附件只调 `register_`）。

## 4. 怎么验的（先红后绿 + 反向对照）

1. **先红**：改实现前跑受影响 spec（phase74 / phase88 / phase98 / phase105）
   → **11 failed** = 7 条上传桩路径（`upload_entry_attachment` → `register_entry_attachment`）+ 4 条口径反转。
2. **后绿**：改实现 + 改测试桩 → 受影响批 **250 passed**（含新 `test_phase126` 12 例）。
3. **反向对照**：把实现**临时打回旧写法**（白名单改回 `!= 'draft'`、首附件改回 `upload_entry_attachment`）
   → 恰好 **4 条**转红（其余 8 条仍绿）；还原后 **12 passed**、md5 一致、备份删除。
   ⇒ 证明新用例**非空转**。

## 5. 改动文件清单

| 类型 | 文件 |
|---|---|
| 实现 | `backend/app/services/archive_entry_service.py`（`can_add_entry` 维护分支 + `upload_archive_entry_with_file` 首附件） |
| 新增测试 | `backend/tests/test_phase126_admin_archived_add_material.py`（12 例，自带 harness） |
| 改写测试 | `test_phase74_maintenance_add_entry.py`（`archived_denied` → `archived_allowed`）、`test_phase98_assignment_item_integrity.py`（参数化移出 `archived` + 新增 allowed + 顺序守卫加强）、`test_phase88_attachment_only_material.py` / `test_phase105_material_reuse_and_rejected.py`（打桩点改 `register_entry_attachment`） |
| 前端 | `frontend/src/phase98MaterialIntegrity.spec.ts`（**仅注释**） |
| 决策 | `docs/decisions/DR-007-admin-add-material-on-archived-archive.md` |
| 文档同步 | `docs/decisions/README.md`（6→7 条 + §6 清单行）、`docs/当前口径.md` §2.1（新增「谁能新增材料」）、`docs/api.md`（`can_add_entry` 口径）、`docs/phase98-*.md`（顶部指针）、`docs/phase74-*.md`（§3.2 指针）、`docs/README.md` 索引 |
| **未改** | 路由 / 模型 / 迁移 / 项目档案分支 / `archived_edit_write_blocked` 本体 / 前端代码 |

## 6. 收口

- **门禁**：后端全量 pytest（对基线比对）+ `ruff` + `coverage_delta`；前端四项门禁（仅 spec 注释变更）。
- **提交**：① `fix(be)` ② `docs(decisions)` ③ `docs(memory)`。
- **部署**：`make_deploy_package` → `_deploy_latest`，验收只认 `ASSET_MATCH`，独立复核
  （含**后端容器内**新逻辑在场）。
