# Phase 80：项目表单单选 · 字段级锁定触发条件修正 · 填报页不再平铺

> 落档日期：2026-10-07 ｜ 来源：`整改建议.docx`（3 图）+ 口头拍板 + 代码核查
> **编号说明**：本方案原编号为 `phase77-project-scope-lock-and-deadline`，与**已实施的**
> `phase77-deadline-and-entry-actions.md` **撞号** → 依用户拍板改号 **Phase 80**
> （78 / 79 已被占用，本批工作排在其后）。
> 状态：**已拍板，待实施** ｜ 前提：**一个项目档案只能配置一张表**（用户口径） ｜ **无数据库迁移**

## 0. 一句话

学院下发**表格改单选**；字段级锁定的**触发条件**去掉对业务对象存在性的依赖（负责人 / 截止 / 表格范围都要真锁住）；
材料化档案的**填报页不再平铺**同档案其他材料（`PROJECT` 保持现状）。

## 0.1 本方案只含 3 条（原 7 条 → 现 3 条）

原始方案覆盖 7 条，其中 **4 条已由 `phase77-deadline-and-entry-actions.md` 实施完成**
（见其 **§8 实施记录**；全门禁绿、**未部署**）。**为保留可追溯性，下表列全原 7 条**，本方案只保留 3 条真工作：

| 原条目 | 现状 | 处置 |
|---|---|---|
| ③ 新建材料补默认截止（`_entry_deadline_default`，严格 400 / 宽松 None 分层） | **已完成** | 见 `phase77-deadline-and-entry-actions.md` §8 |
| ④ 删教师端「在线填报」入口（`TeacherArchiveTabs`） | **已完成** | 见 `phase77-deadline-and-entry-actions.md` §8 |
| ⑤ 截止列文案 `—` → 「未设截止」 | **已完成** | 见 `phase77-deadline-and-entry-actions.md` §8 |
| ⑦ 存量 15 份 NULL **不回填**（(a)） | **已完成** | 见 `phase77-deadline-and-entry-actions.md` §8 |
| **① 学院下发表格改单选** | 待实施 | 本方案 **§2.1** |
| **② 字段级锁定修触发条件（「该锁没锁」）** | 待实施 | 本方案 **§2.2** |
| **⑥ 填报页不再平铺 siblings** | 待实施 | 本方案 **§2.3** |

> ⚠️ **本方案一律以「符号名」定位代码，不写行号。**
> 行号会被后续插入顶掉 —— 本方案原始版本引的 `CONFIG_LOCKING_SOURCES`（当时 `:4551`）已被 phase77 的
> `resolve_deadline` 插入顶到了 `:4572`。**改代码前请用符号名在文件里重新定位。**

## 1. 需求 → 决策

| # | 需求 | 决策 |
|---|---|---|
| ① | 学院 / 教研下发项目**不能多选表格** | ✅ 改**单选**（一个项目一张表） |
| ② | 锁定「**该锁没锁**」（学院填了，教研室还能改） | ✅ 修**闸门触发条件**（不是补闸门 —— 字段来源判据 / 放行集合 / 闸门本体都已就位） |
| ⑥ | 新建材料**出现之前材料的东西** | ✅ 材料化档案的填报页**不再平铺 siblings** |

## 2. 逐项规格

### 2.1 学院下发：表格改单选

**主落点**：`frontend/src/components/CollegeProjectPanel.vue`

| 目标 | 现状（符号名定位） | 改 |
|---|---|---|
| 选中态 | `selectedFormIds: ref<number[]>`（`toggleForm(id, checked)` 去重拼接） | 改**单值** `selectedFormId: number \| null`；`toggleForm` 改为「设/清单值」 |
| 控件 | 表格选择用 `multiple` 语义（`selectedFormIds.includes(f.id)` + `@change`） | 去多选 → **单选**（表多时用带搜索的 `el-select` 单选）；文案「表格（**必选一张**）」 |
| 主题联动 | `onThemeChange()` 里 `selectedFormIds.value = selectedFormIds.value.filter(...)` | 同步为单值（失效则清空） |
| 提交载荷 | `submitDispatch()` 内 `form_ids: isForm ? selectedFormIds.value : []` | `form_ids: isForm ? [selectedFormId.value] : []` —— **仍发长度 1 的数组**（后端契约不变） |
| 校验 | 可留空 | `mode==='form'`（在线填表）→ **必须恰好 1 张**（未选 → 发布按钮 `disabled`）；`mode==='attach'`（仅附件）→ `form_ids=[]` 且**不允许**选表 |
| 重置 | 表单重置时 `selectedFormIds.value = []` | 改 `selectedFormId.value = null` |

**另一处口径对齐**：`frontend/src/components/ProjectArchiveBoard.vue` 的新建表单同样把 `createForm.form_ids` 当多选用，
并在 `toggleForm()` / 提交前用 `createForm.form_ids[0]` **隐式取首张**（自动带出栏目） → 一并对齐**单值数组**口径，
去掉「选了多张只取第一张」的隐式写法。

**后端双保险**：`POST` 下发端点对 `len(form_ids) >= 2`、以及「在线填表 `form_ids` 为空」→ **400**（前端可绕过，故后端必须兜）。
> 实施时先确认下发端点**现有校验**：若已有「多张」判断则复用，若无则补。

### 2.2 字段级锁定：修**触发条件**（真因）

**结论**：判据 / 放行集合 / 闸门本体**都没错**；错的是**进闸门的调用条件太窄**（依赖业务对象存在）。

**涉及符号（`backend/app/services/maintenance_chain_service.py`）**

| 符号 | 作用 |
|---|---|
| `CONFIG_TRACKED_FIELDS` | 可配置字段白名单（含 `owner_user_id` / `deadline` / `form_ids`…） |
| `CONFIG_LOCKING_SOURCES` | 锁定来源集合 `{COLLEGE, ADMIN, OVERRIDE}` |
| `config_field_source(archive, field)` | 取某字段的来源 |
| `_can_override_config(principal)` | 放行集合（超管 / `maintenance:project:dispatch` / `maintenance:override`） |
| `_assert_field_writable(archive, principal, *, field, label)` | **闸门本体**：非特权 + 来源 ∈ 锁定集合 → **403** |
| `project_config_capabilities(session, *, principal, archive)` | 逐字段能力位（前端按它 disable） |

**病根：闸门的「调用条件」依赖业务对象存在性**

| 字段 | 现状**调用条件** | 漏洞 |
|---|---|---|
| `owner_user_id` | `current_owner_member is not None and owner_id != current_owner_member.user_id` | 项目**刚下发还没有 OWNER 行** → **首次指定负责人不校验** → 教研室可自由改（线上 `sources.owner_user_id=ADMIN` 却拦不住） |
| `deadline` | `requested_deadline is not None and project_batch is not None and requested_deadline != project_batch.deadline` | `project_batch` 缺失（`archive.project_id` 为空 / batch 不存在）→ **锁失效** |
| `form_ids` | `locked_form_ids` 取自 `project_batch.form_ids`，`if locked_form_ids and …` | `project_batch` 缺失 → `locked_form_ids` 恒空 → **锁失效** |
| `archive_mode` | `if requested_mode and mode != current_mode` | **不依赖业务对象** → 一直正常（所以截图里只有它稳） |

**改法（统一为「闸门只看字段来源，不依赖业务对象存在性」）**

```python
def _locked(archive: Archive, field: str) -> bool:
    """字段是否被学院 / 管理员锁定（只看来源，不看业务对象是否存在）。"""
    return config_field_source(archive, field) in CONFIG_LOCKING_SOURCES

# owner_user_id：去掉 `current_owner_member is not None` 前置
if _locked(archive, "owner_user_id") or (
    current_owner_member is not None
    and owner_id != int(current_owner_member.user_id)
):
    _assert_field_writable(archive, principal, field="owner_user_id", label="该项目负责人")

# deadline：去掉 `project_batch is not None` 前置
if _locked(archive, "deadline") or (
    requested_deadline is not None
    and project_batch is not None
    and requested_deadline != project_batch.deadline
):
    _assert_field_writable(archive, principal, field="deadline", label="截止日期")

# form_ids：去掉 `locked_form_ids` 前置
if _locked(archive, "form_ids") or (locked_form_ids and <值变条件>):
    _assert_field_writable(archive, principal, field="form_ids", label="表格范围")
```

- `project_batch` **只保留作「学院下发的固定值」来源**，不再当**锁的判据**。
- `_assert_field_writable` **本体不改**（它已在做正确的来源判定），只把「何时调用」放宽。
- **注意别锁过头**：来源 `SYSTEM`（系统兜底 deadline）/ `DEPARTMENT`（教研室自建）**不在**锁定集合 → 仍可自由填改。

**前端同步（`frontend/src/components/ProjectConfigPanel.vue`）**

- **逐字段按后端 `project_config_capabilities` 输出 disable**：
  `can_edit_mode` / `can_edit_owner` / `can_edit_deadline` / `can_edit_form_scope` /
  `can_edit_form_assignment` / `can_edit_members` / `can_edit_remark` / `can_edit_category`。
- **每个被锁字段**补「**已由管理员设置**」标注 —— 截图里**负责人那行既没标注、也没 disable** → 前端这层必须补。

### 2.3 填报页**不再平铺**同档案其他材料

**落点**：`frontend/src/views/FormFillView.vue`

- **现状**：`copyInstanceIds` ← `listInstanceSiblings(instanceId)`；模板 `v-for="cid in copyInstanceIds"` 把同档案下本人的
  其他材料实例（含其数据）渲染在当前材料下方（Phase 56「新增表格」遗迹）；保存时还会**连带保存**它们。
- **改**：**`MAINTENANCE` 档案不调 `listInstanceSiblings`**（`copyInstanceIds` 恒空 → 不渲染任何「其他材料」）；
  **`PROJECT` 保持现状**（项目档案仍依赖平铺）。
  → 按**档案类型**（`MAINTENANCE` / `PROJECT`，前端已知）分流，**别一刀切删**（见风险 3）。
- 「新增表格」按钮：`MAINTENANCE` 下改为**新增一份材料**（或隐藏）；`PROJECT` 保持。
- **后端可选（双保险）**：`GET …/siblings` 对 `MAINTENANCE` **直接返回 `[]`**（实施时确认该端点归属文件）。

## 3. 接口 / 能力位影响

| 项 | 变更 |
|---|---|
| 学院下发 `POST`（publish / dispatch） | `form_ids` 语义收紧为**单值数组**（长度 0 或 1）；≥2 → **400** |
| `ProjectConfigPanel` 能力位 | **不变**（`project_config_capabilities`）；**前端改为逐字段消费** |
| `GET …/siblings` | `MAINTENANCE` → `[]`（可选，双保险） |
| 数据库 | **无迁移** |

## 4. 测试清单

**后端**
- 表格单选：下发传 ≥2 张 → **400**；在线填表传 0 张 → **400**；仅附件传表 → **400**
- **锁定条件**（三条，缺一不可）：
  ① **首次指定负责人**（**无 OWNER 行**）+ `sources.owner_user_id` 已锁 → **403**
  ② `project_id` / `project_batch` 为空时改 `deadline` / `form_ids`，`sources` 已锁 → **403**
  ③ **学院留空的字段**（`sources` 无它）→ 教研室改 → **通过**（不锁过头）

**前端**
- `CollegeProjectPanel`：表格控件**单选**；在线填表未选表时发布按钮 `disabled`
- `ProjectConfigPanel`：被锁字段 `disabled` + 「已由管理员设置」标注（**含负责人**）
- `FormFillView`：`MAINTENANCE` 不渲染 siblings；**`PROJECT` 的平铺用例必须保持绿**

## 5. 门禁

```bash
# 前端（cwd=frontend；直调 node 二进制 —— `npm run …` 被沙箱拦）
node node_modules/vue-tsc/bin/vue-tsc.js --noEmit
node node_modules/eslint/bin/eslint.js .
node node_modules/vitest/vitest.mjs run
node node_modules/vite/bin/vite.js build     # 先清 dist

# 后端（cwd=backend）
./.venv/Scripts/ruff.exe check app tests
./.venv/Scripts/mypy.exe app                 # 16 条已知基线、改动文件零新增
./.venv/Scripts/pytest.exe -q                # 允许 9 条 ConnectionRefused（本机无 PostgreSQL）
```

## 6. 端到端验收

1. 学院下发：表格**只能选一张**；在线填表不选表 → 发布被拦；仅附件不能选表
2. 学院填过的字段（含**负责人**）→ 教研室**全部置灰**且标注「已由管理员设置」；**绕过前端直调接口 → 403**
3. 学院**留空**的字段 → 教研室**可以**填 / 改（不锁过头）
4. 「+ 新增材料」→ 填报页**只有当前材料这一张表**（不再出现别的材料及其数据）
5. 回归：项目档案（审核 / 提交 / 材料平铺）与 phase76 的「仅附件型不显示材料清单页签」不变

## 7. 已知行为 / 不做 / 风险

| 项 | 说明 |
|---|---|
| **已知行为** | `deadline IS NULL` 的材料**永不判逾期、永不被到期自动提交**（见 `phase77-deadline-and-entry-actions.md` §2.4 已知行为） |
| **不做** | `MyMaintenancePanel` 的「在线填报」（管理员自查面板）本阶段保留，记后续统一 |
| 风险 1 | 锁定判据改「只看 `sources`」后，**存量** `sources` 不全的旧项目可能仍「该锁没锁」 → 建议先跑**只读脚本**列出 `config_json.sources` 与实际下发值的差异 |
| 风险 2 | 表格改单往后，若**存量**项目 `form_ids` 有多张 → 需定处理口径（建议：保留首张 + 记审计，**不批量改**） |
| 风险 3 | `FormFillView` 按类型分流 siblings 时，**项目档案的平铺用例必须保持绿**（别一刀切删） |

---

## 8. 实施记录（2026-10-07 完成，**未部署**）

**全门禁绿**：后端 `ruff` / `mypy`（16 条已知基线，改动文件零新增）/ `pytest`；
前端 `vue-tsc` / `eslint` / `vitest` / `vite build`。**无数据库迁移。**

### 8.1 逐条落地

| # | 落地内容 | 落点（符号名） |
|---|---|---|
| ① | `selectedFormIds: number[]` → **`selectedFormId: number \| null`**；勾选（`el-checkbox`）→ **单选 `el-select`（可搜索）**，文案「表格（**必选一张**）」；载荷仍发**长度 1 的数组**；新增 `onModeChange()`（切「仅附件」清空已选）与 `dispatchBlocked`（未选表 → 发布按钮置灰） | `CollegeProjectPanel.vue`：`selectedFormId` / `dispatchBlocked` / `onThemeChange` / `onModeChange` / `submitDispatch` |
| ① | 教研「新增项目档案」对齐单值：`toggleForm(id, checked)` → **`selectForm(id)`**（写 `form_ids = [id]`），控件同样改单选下拉，去掉「选多张只取第一张」的隐式口径 | `ProjectArchiveBoard.vue`：`selectForm` / `createForm.form_ids[0] ?? null` |
| ① | **后端兜底**：`len(form_ids) > 1` → 400「一个项目档案只能配置一张表格」；`FORM_ONLY` + 空 `form_ids` → 400「在线填表模式必须选择一张表格」 | `maintenance_chain_service.create_project` |
| ② | 闸门**触发条件**抽成三个纯函数并接回 `configure_project`（判据 / 放行集合 / 闸门本体**未改**）：`_owner_value_changed`（**无 OWNER 行也算变化**）、`_deadline_value_changed`（**`batch` 缺失视为变化**）、`_form_scope_needs_gate`（**无固定表但显式带了范围 → 仍过闸门**） | `maintenance_chain_service`：`_owner_value_changed` / `_deadline_value_changed` / `_form_scope_needs_gate` / `configure_project` |
| ⑥ | 维护档案：`loadCopies()` **短路**（`copyInstanceIds` 恒空）+「新增表格」按钮 `v-if="!isMaintenanceArchive"`；**项目档案保持平铺** | `FormFillView.vue`：`loadCopies` / `actions` 区按钮 |
| ⑥ | **后端双保险**：`list_instance_siblings` 对维护档案直接 `return []` | `form_service.list_instance_siblings` |

### 8.2 与方案的偏差（3 处，均已按实际代码修正）

1. **② 的前端**：方案 §2.2 要求「逐字段按 `project_config_capabilities` disable + 被锁字段补『已由管理员设置』标注」——
   **Phase 69 已经做完**（`ProjectConfigPanel.vue` 的 `canEdit(field)` / `hintOf(field)` + `utils/projectCapabilities.ts` 的
   `isFieldEditable` / `fieldHint`）。所以 ② **是纯后端问题**，前端**零改动**（截图里「负责人可编辑且无标注」的根因是后端没锁上，
   不是前端没画）。方案 §2.2 的「前端同步」一节按**已就绪**处理。
2. **① 后端 400 的适用范围**：方案说「在线填表 `form_ids` 为空 → 400」。实际 `ProjectCreate` 的缺省模式是
   **`FORM_ONLY`**（`_mode_or_default(archive_mode or "FORM_ONLY")`），若对**所有**模式强制选表，会波及
   `FORM_AND_ATTACHMENT`（存量默认）与「只建项目不下发」场景。故**只对 `FORM_ONLY` 强制**：
   `FORM_AND_ATTACHMENT` 仍允许先建项目、由教研室在「项目配置」选表（保住 Phase 69 的灵活性）。
3. **风险 2 的实际口径**：`CollegeProjectPanel` / `ProjectArchiveBoard` 改单值后，**存量**项目的 `form_ids` 多张
   仍由后端 `_form_scope_needs_gate` 与 `locked_form_ids` 按原口径处理（**不批量改存量**，与方案建议一致）。
   另：`ProjectConfigPanel`（教研室「项目配置」）的 `selectedFormIds` 是**多选**，属 Phase 69「学院未锁时可自由选」
   的口径，**本次不动**（超出「下发/新建」范围）。

### 8.3 新增 / 修改的测试

- **新增** `backend/tests/test_phase80_project_scope_and_lock.py`（15 例）：三条触发条件纯函数（含「无 OWNER 行」
  「batch 缺失」「无固定表但显式带范围」的**正例**与「值没变 / 只改成员」的**反例**）、闸门本体按来源放行/403、
  **装配回归**（三个纯函数真接在 `configure_project` 上，且旧合取前置已消失）、`create_project` 两条 400、
  `list_instance_siblings` 的维护档案短路。
- **新增** `frontend/src/phase80ProjectScope.spec.ts`（5 例）：三处组件的**源码审查**（单选落了、多选/平铺没被改回来）。
- **既有用例零改动**（`test_phase47_project_config.py` 的源码断言 `locked_form_ids` / `_assert_field_writable(..., field="form_ids"`
  均继续成立）。

### 8.4 已知行为（承 `phase77-deadline-and-entry-actions.md` §2.4）

`deadline IS NULL` 的材料**永不判逾期、永不被到期自动提交**。本次不改。
