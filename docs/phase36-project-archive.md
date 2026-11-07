# Phase 36：项目档案完善（档案模式 · 职责边界 · 成员权限）

> ⚠️ 本文件自述「§3.10–§3.13 与 Phase 37 重叠，以 Phase 37 为准」；重叠部分已被 Phase 37 替代，见 [phase37-archive-code-and-status.md](phase37-archive-code-and-status.md)。

> 状态：**方案存档，暂缓实施（代码改动已全部回滚，2026-10-04）**。
> 需求方要求「一次只做一个闭环」，本项目档案改造（模式 / 逐表分配 / 成员附件 / 成员权限）
> 拆到后续 Phase 分步执行；**本轮改做 Phase 37**（档案编号 + 未归档状态 + 归档修改申请），
> 见 `docs/phase37-archive-code-and-status.md`。
> 本文保留作为后续实施的设计稿，文中 §3.10–§3.13 与 Phase 37 有重叠，以 Phase 37 为准。
>
> 状态：**方案已定稿，正在实施中**。文档先行（铁律「先 docs 后代码」）。
> 需求来源：本轮口头需求 + **《整改建议.docx》**（已转存
> `docs/phase36-reform-requirements.md`，docx 原文件在 `C:\Users\27560\Desktop\整改建议.docx`）。
>
> 拍板记录（2026-10-04，用户确认）：
> - **R6 已定**：档案模式用**三态 `archive_mode`**（新建默认 `FORM_ONLY`，
>   **存量项目档案默认 `FORM_AND_ATTACHMENT`**，避免存量项目被禁附件）。
> - **R2 已定**：统计口径加 `archive.metric_basis`
>   （`LEGACY_NXM` / `PER_ASSIGNMENT`）解决 item 数量阶跃，
>   另加 `archive_metric_daily` 日清表（前端趋势图按该表取数，与后端同一真源）。
> - **R5 已定**：项目档案禁止走通用 `/archives/{id}` 更新接口，
>   统一走 `maintenance_chain_service.ensure_archive_writable(archive, principal)` 收口。
> - **R7 已解**：docx 已找到并转 Markdown，见上。

---

## 0. 本轮做了什么 / 没做什么

| 动作 | 说明 |
|---|---|
| 只读审查 | 前端 6 处、后端 6 处代码走查，梳理数据模型、端点、页面与附件能力 |
| 方案设计 | 本文（按铁律「先 docs 后代码」） |
| 未做 | **没有动任何代码**、没有建迁移文件、没有跑测试、没有部署 |

---

## 1. 现有实现盘点（代码事实）

### 1.1 数据模型（`backend/app/models/`）

- `archive`：Phase 34 起按 `archive_type`（`MAINTENANCE` / `PROJECT`）收口，**共用一张表**；
  项目档案额外有 `project_id`（→ `task_batch`）、`archived_at`。状态为
  `draft / submitted / rejected / archived / void`（Phase 31 五态，不存在「待归档」）。
- `archive_member`（**仅项目档案**）：`role ∈ OWNER|CONTRIBUTOR`；
  `uq_archive_member(archive_id, user_id)` 唯一；
  `status ∈ pending/draft/ready/returned`（**无 archived**）；
  `assigned_scope` JSONB = `[{"form_id": n, "entry_id": n|null}]`，即「该成员负责的表范围」。
- `maintenance_item`：Phase 34 起可通过 `archive_id` 挂到项目档案，
  `status ∈ pending/ready/submitted/reviewing/rejected/completed/archived`。
- `review_record`：Phase 34 起真实存在（退回、重新开放都写它）。
- **无模式字段**：`archive` 表既没有 `archive_mode`，也没有 `allow_online_fill` / `allow_attachment`
  （这两列只存在于 `form_entry` 表库词条上，是**表级**不是**档案级**）。

### 1.2 后端项目档案链路（`maintenance_chain_service.py` 1266–1899 行）

| 端点 | 服务函数 | 现状能力 | 缺口 |
|---|---|---|---|
| `POST /maintenance/projects` | `create_project` | 建 `task_batch` + `archive(PROJECT, DRAFT)`；负责人可传可不传，**不传时退化为 `principal.user_id`（创建人自己）**，并立刻建 OWNER 成员；下发教研室幂等 | 学院不填负责人 → 学院管理员本人变成项目负责人，与「负责人由教研室指定」冲突 |
| `POST /maintenance/projects/{id}/config` | `configure_project` | `form_ids × user_ids` 笛卡尔生成 assignment + item；**强制二者都非空**；同步 `assigned_scope`；负责人角色由成员表反推 | 一张表都不选就配不了（附件模式被挡）；无法逐表指定归属人；无法显式指定负责人 |
| `GET /maintenance/projects/{id}/members` | `list_project_members` | 负责人看全部，协作人只看自己（`if not is_owner and member.user_id != principal.user_id: continue`） | 本身已满足，但回带信息不含附件 |
| `POST .../members/{member_id}/ready` | `mark_member_ready` | 只能标记自己（`member.user_id != principal.user_id → forbidden`）；把本人名下 item 全推 `ready` | 无表时直接报「该成员名下没有任何分配到任何表格」→ 附件模式不可用 |
| `POST /maintenance/projects/{id}/submit` | `owner_submit_project` | 校验 OWNER、无审核人拒绝、非 OWNER 成员未 ready → 先返回 `need_confirm` 再确认提交 | **不校验必填表是否真填了**（只看成员 status），不校验附件，不看模式 |
| `POST /maintenance/projects/{id}/reopen` | `reopen_project_members` | OWNER 指定成员 `returned/ready/pending → draft`，item `ready → pending`，写 `review_record` | 已满足「退回后负责人重新开放」 |

统一入口 `_get_project_archive()`：超管 / 持 `maintenance:override|configure` 的管理员放行，
其余人必须是该档案 OWNER 成员，否则 `FORBIDDEN`。

### 1.3 前端项目档案链路

- `TaskCenterView.vue`（438 行）：学院 `dispatch` / `progress`；教研室 `mine` / `config` / `maintenance`；
  共用 `review` 页签。（Phase 35 已扁平化指向 `/task-center`，本轮不改动它内部业务。）
- `ProjectDispatchPanel.vue`：新建项目含项目负责人 `UserSelect`（可留空，placeholder 已写「由教研室在「项目配置」里指定」）。
- `ProjectConfigPanel.vue`：选项目 → 多选表格（表号/表名搜索 + 全选当前结果）→ 多选教师（全选本室 / 添加）→ 词条 / 份数 / 必填 / 截止 → `configureProject`；下附「成员维护状态」表。
- `MyProjectsPanel.vue`：承接项目列表 + 「去配置 / 看进度」。
- `api/maintenance.ts`：项目接口齐备（`listProjects` / `createProject` / `configureProject` /
  `listProjectMembers` / `markMemberReady` / `submitProject` / `reopenProjectMembers`）。

### 1.4 附件能力现状

- 档案级文件：`POST /archives`（`file` 字段）→ `archive_version` + `archive_file`，
  **整档一份，无成员归属**。
- 在线填表字段附件：`GET /archives/{id}/attachments`，挂在**表单实例字段**上（`instance_id`），非成员维度。
- 教师端「上传附件」按钮：`disabled = !row.form_instance_id`
  → **附件模式没有在线填表实例，按钮直接灰掉**。

---

## 2. 需求 vs 现状 Gap 矩阵

| # | 需求 | 现状 | 判定 |
|---|---|---|---|
| G1 | 学院只选 名称/学年/学期/栏目/教研室/截止/说明，不指定负责人与协作人 | 可留空，但**回填创建人自己当 OWNER** | ❌ 语义错误 |
| G2 | 项目先建 DRAFT，负责人/协作人由教研室配置阶段补齐 | 创建时即建 OWNER 成员 | ⚠ 部分满足 |
| G3 | 档案模式三态（FORM_ONLY / ATTACHMENT_ONLY / FORM_AND_ATTACHMENT） | 无模式字段 | ❌ 缺失 |
| G4 | 在线填表模式可选多张表、不必选满 82 张 | 支持任意张数（代码里本就没有 82 硬校验） | ✅ 现状满足 |
| G5 | 一张表都不选，只用附件 | `configure_project` 强制 `form_ids` 非空 | ❌ 阻挡 |
| G6 | 每张表可分配给负责人或协作人（逐表指定归属） | `form_ids × user_ids` 全员全表笛卡尔 | ❌ 缺失 |
| G7 | 成员只能维护分配给自己的表 | `assigned_scope` 已记录，item 过滤已按 scope | ✅ 满足 |
| G8 | 协作人只能上传自己的附件；负责人看所有附件 | 无任何成员维度附件 | ❌ 缺失 |
| G9 | 负责人最终提交、协作人不能提交 | 已后端强制（OWNER 校验） | ✅ 满足 |
| G10 | 提交前校验必填表完成 / 附件齐备 / 有审核人 | 只看成员 status，不看表与附件 | ❌ 缺失 |
| G11 | 提交后全档只读 | submit 后成员锁定、`configure_project` 拒改；但 `update_archive` 等通用接口未见成员级只读校验 | ⚠ 需补 |
| G12 | 退回回到负责人、记录退回原因、不逐人退 | `review_archive` reject 已写 `review_record` 并把成员置 `returned` | ✅ 满足 |

其他审查发现：

- **项目档案零后端单测**：`backend/tests/` 下没有 `test_maintenance_chain.py` / `test_project_archive.py`，
  相关能力目前只靠人工点。
- 前端 `TeacherArchiveTabs.spec.ts` 只覆盖 Phase 35 的「手动上传」按钮，项目档案相关无覆盖。
- 附件上传目前最自然的落点是「档案版本文件」，但它整档一份，天然满足不了「成员维度附件」，
  必须新增一张成员附件关联表（详见 §3.5）。

---

## 3. 方案

### 3.1 迁移 0033（只有这一次新增迁移）

| 对象 | 变更 | 兼容 |
|---|---|---|
| `archive.archive_mode` | `VARCHAR(20)` NOT NULL，`server_default='FORM_AND_ATTACHMENT'`；CHECK 三态 | **存量项目档案默认 `FORM_AND_ATTACHMENT`**（拍板 R6），行为不变、不会被禁附件 |
| `archive.metric_basis` | `VARCHAR(20)` NOT NULL，`server_default='LEGACY_NXM'`；CHECK 两态 | 存量全落 `LEGACY_NXM`（= 现口径：未完成数 ÷ (N人×M表)），新项目可由教研室选 `PER_ASSIGNMENT` |
| 新表 `archive_member_attachment` | `archive_id` / `member_id` / `file_id`(→`archive_file`) / `original_name` / `file_size` / `file_type` / `remark` / `created_by`；索引 `(archive_id, member_id)`、`(member_id)` | 新表，不影响存量 |
| 新表 `archive_metric_daily` | `archive_id` / `basis` / `total` / `completed` / `pending` / `late` / `stat_date`；`uq_metric_daily(archive_id, stat_date)` | 新表；项目档案创建当天插一条初值，任务成功/失败/归档时 upsert，前端趋势图按它取数 |

CREATE-PROJECT 时按用户传入写 `archive_mode`：

```text
新建      → FORM_ONLY        （新项目默认「只能在线填表」，拍板 R6）
存量回填  → FORM_AND_ATTACHMENT
```

> 不新增 `archive_member.status` 取值、不改 `review_record`、不改 `archive_type` 体系（遵守「不建第二套项目档案体系」）。

配套后端函数（新增，供任务与统计复用）：

- `metric_basis_total(archive, n_members, n_items) -> int`
  → `LEGACY_NXM`：`n_members × n_items`；
  → `PER_ASSIGNMENT`：`n_items`（每人只负责自己被分配的表/附件，天然不重复计）。
- `upsert_archive_metric_daily(session, archive_id, **delta)` → 按 `(archive_id, stat_date)` upsert，
  任务成功/失败/归档三处调用，前端【统计分析】趋势图改读该表（不再各自算）。

### 3.2 档案模式：`archive_mode` 单一真源

```text
FORM_ONLY              只能在线填表（不强制全选 82 张，选几张由教研室定）
ATTACHMENT_ONLY        不挂任何表，成员只传附件
FORM_AND_ATTACHMENT    既可选表也可传附件（不强制所有成员都填表）
```

- **只加一个 `archive_mode` 字段**，不另加 `allow_online_fill` / `allow_attachment` 两个布尔：
  两者可由 mode 唯一推导（`FORM_ONLY` → 在线 only；`ATTACHMENT_ONLY` → 附件 only；其余 both），
  两个真源会互相打架（例如改了 mode、忘了改布尔）。
  若后续确实要档案级覆盖表级配置，再在 `archive_member` 上加 `allow_*` 覆盖位，仍然不冗余。
- 后端做 helper `mode_flags(archive_mode) -> (allow_online_fill: bool, allow_attachment: bool)`，
  `configure_project` / 提交校验 / 教师端按钮显隐统一读它。
- 前端 `maintenance.ts` 加类型 `ArchiveMode = 'FORM_ONLY' | 'ATTACHMENT_ONLY' | 'FORM_AND_ATTACHMENT'`，
  以及 mode → 中文标签的映射（放在 `utils/maintenanceStatus.ts` 与既有状态文案放一起）。
- **存量默认值（拍板 R6）**：`FORM_AND_ATTACHMENT`；新建项目默认 `FORM_ONLY`。
  即：老项目不会因为这次迁移被"禁掉附件"或"被强制要求选表"，行为零变化。

### 3.2.1 成员完成口径：`DONE / PENDING`（**不新增状态取值**）

`archive_member.status` **收敛为两态**，由迁移 0033 统一（放开 `ck_archive_member_status`
并做存量数据映射，downgrade 反向还原）：

| 值 | 含义 | 进入条件 |
|---|---|---|
| `DONE` | **我这部分搞定了**（= 需求 §五「标记完成」） | 自己被分配的表全部 `ready`**且**附件模式下自己至少有 1 个附件 |
| `PENDING` | 还没搞定（含 `draft` / `returned` / 未开始） | 其余全部 |

- OWNER 的 `DONE` 额外要求：**该负责人自己那份维护项也完成**（负责人同样「标记完成」，
  最终提交是独立动作，不是标记完成的替代品）。
- 提交校验只看「活跃成员 == `DONE`」，不再出现"某个成员 status 卡在 draft 导致整体提交卡死"。
- 兼容：老代码里出现 `ready` 的读取点（前端项目配置面板表格、统计）改为只认新值
  （迁移已把存量 `ready → DONE`、`pending|draft|returned → PENDING`，无遗留取值）。

### 3.3 学院端 / 教研室端职责边界

| 环节 | 学院 | 教研室 |
|---|---|---|
| 建项目（DRAFT） | ✅ 名称/学年/学期/栏目/所属学院/下发教研室/截止/说明 | ❌ 不建 |
| 指定负责人 | ❌ **不再作为业务动作**（字段保留只读兼容，`create_project` 允许为空） | ✅ `configure_project` 里首次指定，一个项目只一个 OWNER |
| 指定协作人 | ❌ | ✅ 多选本室教师 |
| 选表 / 逐表分配 | ❌（明确不做替教研室配） | ✅ 可全选也可只选 3 张；可一张不选 |
| 选档案模式 | ❌ | ✅ `FORM_ONLY` / `ATTACHMENT_ONLY` / `FORM_AND_ATTACHMENT` |
| 看进度 | ✅ 本院项目大盘 | ✅ 本室项目 + 本室成员状态 |

`create_project` 改造要点：

- `owner_user_id` 语义从「必填业务字段」降级为「可选兼容字段」：**传了就用**（兼容旧前端），
  传空则**不建 OWNER 成员行**，只让 `archive` 先落 `DRAFT`。
- 为避免 `archive.responsible_user_id` NOT NULL 卡住，`create_project` 依旧写入创建人作占位，
  但**同时给一行注释级说明**：该值在教研室 `configure_project` 指定负责人后会被正式负责人覆盖，
  学院侧 UI 不再提交它，列表展示口径为「未配置负责人直至教研室指定」。
- 一条硬约束写进代码：**未配置负责人前，除超管/管理员外任何人访问该档案的成员/提交接口都返回
  「项目负责人未指定，请先到项目配置指定负责人」**，而不是把创建人当负责人放行。

### 3.4 项目配置载荷升级（本轮核心改动）

`configure_project` 载荷从「笛卡尔」升级为「逐表指定」，同时保留旧载荷兼容：

```text
{
  archive_mode: 'FORM_ONLY' | 'ATTACHMENT_ONLY' | 'FORM_AND_ATTACHMENT',
  metric_basis: 'LEGACY_NXM' | 'PER_ASSIGNMENT',     // 选 LEGACY_NXM 时后端按 N人×M表 还原口径
  owner_user_id: number,                 // 首次指定负责人；重复配置时若空则沿用现有 OWNER
  member_ids: number[],                  // 协作人（不含 OWNER）
  form_items: [{ form_id, user_id, entry_id?, required?, copies? }],   // 逐表逐人
  deadline?, entry_id?, required?, copies?      // 整单默认值（简写时用）
}
```

- `metric_basis` 缺省时沿用档案当前值（存量 `LEGACY_NXM`；新项目若新建时已给则用它）。
  选 `LEGACY_NXM` 时，前端进度仍按"N 人 × M 表"显示，后端内部折算，
  **`archive_metric_daily` 里 `basis` 列区分**，两种口径的当日快照互不污染。

- `form_items` 为空 + `ATTACHMENT_ONLY` → **合法**（只配人，不配表，一人一条 `assigned_scope=[]`）。
- `form_items` 为空 + 其余两种 mode → `bad_request("在线填表模式必须至少分配一张表")`。
- 旧载荷 `{form_ids, user_ids}`（笛卡尔）**保留兼容路径**：内部展开成 `form_items` 后走同一段逻辑，
  这样老前端不炸；Phase 36 前端跟进后可在下个 Phase 删兼容分支。
- 幂等规则不变：同项目同人同表只覆盖不新增（`uq_maintenance_assignment` 已保证）；
  `assigned_scope` 每次全量覆盖（先把该项目下本次涉及成员的 scope 重建，不动其他成员）。
- OWNER 唯一性：`owner_user_id` 存在则把本人 member 行 `role='OWNER'`，同一项目只能一个（沿用现有双保险）。

### 3.5 成员附件模型与权限

新表 `archive_member_attachment`，上传走现有 `file_service`（local / minio 两种驱动都不动）：

```text
POST /maintenance/projects/{archive_id}/members/{member_id}/attachments   body: multipart file
GET  /maintenance/projects/{archive_id}/attachments?member_id=            OWNER 看全部 / 本人看自己的
DELETE .../attachments/{attachment_id}                                    只能删自己的；OWNER 可删自己那份流程里的任何
```

后端强制（不止前端隐藏按钮）：

- 上传者必须是该 `member_id` 本人，或当前 principal 是该档案 OWNER；否则 `FORBIDDEN`。
  （对应需求 §三「协作人不能查看他人私有维护内容」——附件就是这个"私有内容"的载体。）
- 档案处于 `submitted / archived` → 拒绝新增附件（只读）。
- 附件校验（对应需求 §五「附件模式下，协作人可以上传自己的附件，负责人可以查看所有附件」）：
  - `ATTACHMENT_ONLY` / `FORM_AND_ATTACHMENT` 模式下，成员进入 `DONE` 前**必须自己至少有 1 个附件**，
     否则 `bad_request` 明确提示「请上传至少一份附件后再标记完成」（`mark_ready` 增加该校验）；
  - 删除附件会把成员打回 `PENDING`（附件没了就不算"我这部分搞定了"）。
- `mark_ready` 放宽：附件模式下无 `assigned_scope` 不再报错，改校验「有表 → 表都 ready；无表 → 自己有附件」。
- `ATTACHMENT_ONLY` 且 `member_ids` 为空 → 一个可行成员都没有，直接 `bad_request`（防空项目）。

### 3.6 提交前校验与审核（不碰 review_grant）

`owner_submit_project` 现有校验保留并补强：

1. 调用者必须是 OWNER（现状已有）；OWNER 自身也必须 `DONE`（自己那份也填/传完了）。
2. 按 `archive_mode` 与成员态分项校验：

   - **成员态门槛（新口径，替代旧的"某成员卡在 draft"）**：每个成员必须
     `status == DONE`，其中
     - `FORM_ONLY` / `FORM_AND_ATTACHMENT`：该成员**名下所有 `required=true` 的 item** 都必须 `ready`；
     - `ATTACHMENT_ONLY`：该成员**自己至少 1 个附件**；
     - 有未达标的成员 → 返回 `need_confirm` + 明细（沿用现有二次确认，前端弹窗列出人名与缺什么）。

   - **OWNER 附件校验**：`ATTACHMENT_ONLY` 下 OWNER 自己那份附件必须存在（与上面成员态一致，不单列）。

   - **`metric_basis` 不影响校验**，只影响前端进度条的分母展示（见 §3.4）。

3. 无审核人（`_archive_reviewers` 空集）→ **禁止提交**（现状已有，呼应需求 §五.2）。
4. 提交：走 `archive.status = SUBMITTED` → `submit_archive` → 审核通过直接 `archived`
   （**不引入「待归档」**，与 Phase 31 口径一致）。
5. 退回：`review_archive(reject)` → 档案 `rejected`、成员 `returned`、**退回原因写进 `review_record`**
   并同步到 `maintenance_item.reject_reason`（负责人可见）；负责人 `reopen_project_members` 指定协作人重开。
6. 提交后全档只读：成员 status `DONE/PENDING` 冻结、`configure_project` 拒 `submitted/archived`。

### 3.6.1 R5 定稿：项目档案统一走 `ensure_archive_writable()`（不再走通用 `/archives/{id}`）

拍板结论（R5）：**项目档案禁止走通用档案更新接口**，统一由
`maintenance_chain_service.ensure_archive_writable(archive, principal)` 收口。

```text
ensure_archive_writable(archive, principal)
  ├─ archive.archive_type == 'PROJECT'
  │    └─ 任何写动作（update / 上传版本文件 / 删档 / 删附件）
  │          → 直接 bad_request('项目档案请通过项目接口维护，不支持通用档案更新')
  └─ archive.archive_type != 'PROJECT'（维护档案）
       └─ 沿用现有逻辑：archived → 教师禁改；教研室管理员改了要提交申请（见 §3.13）
```

- 老前端（Phase 34 发出来的）对项目档案的通用更新请求会在这一层被明确拒绝并给出可执行提示，
  不会静默失败。
- 该 helper 同时被项目附件上传/删除端点复用，保证"提交后只读"只有一个判定入口。

> 不逐人审核：审核对象始终是**档案**这一份最终成果，`review_record.archive_id` 保持单一维度。

### 3.7 教师端档案中心（`TeacherArchiveTabs.vue`）

首页签名（项目档案行）扩展为：**项目名称 / 类型（项目档案）/ 负责人 / 我的角色 / 我的维护状态 / 截止时间**。
`/maintenance/mine` 需回带：`project_title`、`role`(OWNER|CONTRIBUTOR)、`project_status`、
`archive_mode`、`uploaded_attachment_count`（附件模式下显示自己传了几个）。

按钮分流：

| 视角 | 按钮 |
|---|---|
| OWNER | 在线填报（有表时）/ 上传附件（mode 允许时）/ 查看全部成员与附件 / **最终提交审核**（仅 draft、有审核人时亮）/ 重新开放（rejected 时） |
| CONTRIBUTOR | 在线填报（自己的表）/ 上传附件（自己的）/ 保存草稿 / **标记完成**（自己的部分齐了才亮）；**没有最终提交** |

- 附件模式下「上传附件」按钮不再依赖 `form_instance_id`。
- 项目档案提交后全部只读：非 OWNER 且 `project_status ∈ (submitted, archived)` → 只留「查看 / 预览 / 下载」。

### 3.8 后端强制权限矩阵（写进代码，不是前端隐藏）

```text
OWNER
  ✅ 查看整个项目档案与全部成员状态          (list_project_members 不过滤)
  ✅ 查看/下载全部成员附件                   (附件接口 OWNER 放行)
  ✅ 最终提交审核 / 重新开放指定协作人
CONTRIBUTOR
  ✅ 只查看、编辑自己的维护项与附件
  ✅ 标记自己那部分完成
  ❌ 看不到他人私有内容（list_project_members 逐行过滤；附件接口按 member_id 过滤）
  ❌ 不能最终提交（owner_submit_project 校验 OWNER）
任意成员
  ❌ submitted / archived 后不能再改（编辑、删、重传一律拒绝）
```

### 3.9 兼容与存量

- **存量项目档案 `archive_mode` 落 `FORM_AND_ATTACHMENT`**（拍板 R6），行为与现在一致：
  老项目不会被"禁附件"或"强制必须选表"；新建项目默认 `FORM_ONLY`。
- 存量 `archive_member.status` 由四值（`pending/draft/ready/returned`）**映射为两值**
  （`PENDING/DONE`，`ready → DONE`，其余 → `PENDING`），迁移内一步完成，downgrade 反向还原。
- 存量学院下发项目若「负责人 = 学院创建人」：保留原数据不动，**不自动改写**；
  教研室第一次 `configure_project` 指定负责人时，正常覆盖 `responsible_user_id` 与 OWNER 成员。
- 旧 `configure_project` 载荷（笛卡尔）在 Phase 36 继续接受，Phase 37 再删兼容分支。

---

## 3.10《整改建议》编号规则（系统自生成档案号）

> 需求原文（见 `phase36-reform-requirements.md`）：表格按主题 `S1/S2` 分类细分 `s1-1`；
> 档案编号系统自己生成，规则如下；同主题同年同人多项目尾部追加罗马数字。

### 3.10.1 编号格式

| 类型 | 条件 | 格式 |
|---|---|---|
| 维护档案 | — | `M-<学院编号>-<教研编号>-<表格编号>-<学年编号>-<工号>` |
| 项目档案 | 有表格 | `P-<学院编号>-<教研编号>-<表格编号>-<学年编号>-<工号>` |
| 项目档案 | 无表格（纯附件） | `P-<学院编号>-<教研编号>-<主题编号>-<学年编号>-<工号>` |
| 同主题同年同人多项目 | — | 尾部追加 `.I` / `.II` / `.III` … |

- **学年编号**：第一学期 = `<年份>01`，第二学期 = `<年份>02`，全学年 = `<年份>00`（沿用既有「学年 = 起始年」口径，Phase 34 已落 `task_batch.year`）。
- **同主题同年同人多项目**：判定键 = `(responsible_user_id, theme_code, year, term)`，
  已在命名 1 条的档案上追加罗马数字，**重名才追加**（不是无脑 +1）。
- 生成时机：`create_archive` / `create_project` 落库前统一由 `generate_archive_code()` 生成，
  **前端不再手工填档案编号**（Phase 31 口径是"档案编号手工输入"，本轮起改为系统生成 + 允许超管在配置中心覆盖）。

### 3.10.2 本轮实现范围

- 后端 `app/services/archive_code_service.py`：`generate_archive_code()` + 唯一性重试（尾部 .I/.II）。
- 前端：教师/管理员建档弹窗里的档案编号输入框改为**自动生成 + 只读展示**（超管可覆盖）。
- 与项目档案的关系：`ATTACHMENT_ONLY` 用**主题编号**（由栏目/主题下拉取），`FORM*` 用**表格编号**。

## 3.11 表格主题分类（`S1/S2/s1-1`）

**复用现有模型，不加列**（审查发现主题能力 Phase 23 阶段六 6.1 已建）：

- `FormCatalogTopic`（`form_catalog_topic`）= 表 ↔ 主题**多对多**；
- 主题 = `archive_category` 中 `level == 1` 的顶层节点（即 `S1`–`S9`）；
- 细分形态 `s1-1` = 主题下的第二层栏目节点（`level == 2`）。

→ 表库目录页按 `form_catalog_topic` 分组展示（`S1` 分组 + `s1-1` 子项），
表库词条编辑页沿用既有「主题多选」；**零模型改动、不新增任何列**。
档案编号里的「主题编号」= 该主题节点的 `archive_category.code`（无主题时回退栏目 ID）。

## 3.12「未归档」与到期自动归档（与 Phase 31 口径一致）

- 需求原文"档案加入未归档状态"→ 与 Phase 31 定案**同源**：「未归档」不是流转状态，
  是 `draft + submitted + rejected` 的派生口径（项目档案未提交 = 未归档 ✅；维护中档案 = 未归档 ✅）。
- **维护档案到期自动归档**：`maintenance_item` 有 `deadline`，到期当天由
  `schedule_archives()` 每日任务把 `status in (pending, submitted, reviewing, rejected)` 的到期项
  置为 `archived` 并写 `archived_at`（**仅维护档案，不涉及项目档案**，项目档案永远等审核）。
- 归档后口径：**教师不能改**；教研室管理员可改但**必须提交申请、学院审核**（见 §3.13）。

## 3.13 归档后修改申请（学院审核）— 本轮**不做**的列明

需求原文："归档档案教师不能修改，教研室管理员能修改，但是要提交申请，这个审核权是学院审核。"

- 本轮（Phase 36）只落：**维护档案到期自动归档**（§3.12）与
  **项目档案禁止通用更新**（§3.6.1，对应 R5）。
- 「归档后修改申请 → 学院审核」涉及新增申请单模型 + 学院审核端点 + 教师端申请入口，
  属于改动面较大的独立链路，**列为 Phase 37**，本轮不实现、不建相关表。
- 已落地的部分先保证一句话：**归档档案教师侧只读**（`ensure_archive_writable` 对 `archived` 直接拒教师写）。

---

## 4. 测试计划（对应需求【七】5 类）

**后端新建 `backend/tests/test_project_archive.py`**（当前项目档案零单测）：

1. 学院下发项目
   - 只传教研室、不传负责人 → 201，archive `draft`、`archive_type=PROJECT`，**`archive_member` 无 OWNER 行**；
   - 传负责人（存量兼容）→ 仍按老逻辑建 OWNER。
2. 教研室配置
   - 指定负责人 + 多名协作人 + 只选 3 张表 → 每人 3 条 item，`assigned_scope` 对得上；
   - `ATTACHMENT_ONLY` + `form_items=[]` → 通过，成员 `assigned_scope=[]`，`archive_mode` 落库正确；
   - `FORM_ONLY` + `form_items=[]` → `bad_request`；
   - 重复保存同配置 → item 数不增长（幂等）。
3. 权限
   - OWNER `list_project_members` 拿到全部成员；CONTRIBUTOR 只拿到自己一行；
   - CONTRIBUTOR 调 `owner_submit_project` → `FORBIDDEN`；
   - CONTRIBUTOR 传附件到他人 `member_id` → `FORBIDDEN`；传给自己 → 成功；
   - OWNER 传附件给任一成员 → 成功；`submitted` 后再传 → 拒绝。
4. 提交与审核
   - 必填未完成时提交 → `need_confirm`（第一次）/ 确认后仍拒（item 未 ready）；
   - 无审核人 → 拒绝提交且状态不变；
   - 审核通过 → `archive.status == archived`（**不出现待归档**）；
   - 审核退回 → `rejected`、成员 `returned`、`review_record` 有退回原因；负责人 reopen 指定成员后
     该成员 item 回 `pending` 且可重新编辑。
5. 回归
   - 维护档案（`MAINTENANCE`）免审直通、教师三页签分桶不受影响（`test_phase23_stage3.py` 全绿）。

**前端新增/扩展 spec**：
- `ProjectConfigPanel.spec.ts`：模式选择存在；`ATTACHMENT_ONLY` 时表格选择可空、保存按钮可用；
  只选 3 张表时的成功提示。
- `TeacherArchiveTabs.spec.ts` 扩展：OWNER 行有「最终提交审核」、CONTRIBUTOR 行没有；
  附件模式下「上传附件」按钮可用（不再 disabled）。

---

## 5. 风险与未决项

| # | 风险 / 未决 | 说明与建议 |
|---|---|---|
| R1 | 迁移 0033 必须**与部署同批**执行 | 本机无 PostgreSQL，`alembic upgrade head` 跑不了；部署流程固定「迁移 + `init_db` 同步 `sys_role_permission`」 |
| R2 | `form_items` 逐表指定会让 item 数阶跃下降 | **已定**：加 `archive.metric_basis`（`LEGACY_NXM` / `PER_ASSIGNMENT`）+ `archive_metric_daily` 日清表；前端趋势图改读日清表，与后端同一真源（§3.1） |
| R3 | 「成员 `DONE` 前必须自己有附件」是硬校验 | 若某教研室希望「允许协作人不传任何东西」，需给项目加 `optional_attachment` 开关；本轮先不做，后续按需 |
| R4 | 附件模式没有在线填表实例 | 「在线填报」按钮对附件模式成员不存在（不是禁用），需 UI 文案区分——本轮已按 §3.7 做按钮分流 |
| R5 | 成员提交通用 `/archives/{id}` 绕过成员校验 | **已定**：项目档案统一走 `ensure_archive_writable()`，通用更新接口对 PROJECT 直接拒（§3.6.1） |
| R6 | 需求里「至少支持 need_forms / allow_attachment 两个布尔」 | **已定**：三态 `archive_mode`，新建默认 `FORM_ONLY`、存量默认 `FORM_AND_ATTACHMENT`（§3.2） |
| R7 | 《整改建议.docx》未在仓库找到 | **已解**：源文件不在仓库/桌面，需求正文由需求方消息给出，已转存 `phase36-reform-requirements.md`；不使用桌面同名文件 |
| R8 | 档案编号系统生成会改变既有手工编号习惯 | Phase 31 口径是"手工输入"，本轮改为**系统生成 + 超管可覆盖**；存量手工编号档案不动（只在建档时生成新号） |
| R9 | 「归档后修改申请 → 学院审核」体量大 | 明确列为 Phase 37（§3.13），本轮只落「到期自动归档」+「归档后教师只读」 |

---

## 6. 实施计划（已开工）

实施顺序（沿用 Phase 34 的分步节奏，每步结束停下汇报）：

```text
① docs 定稿                     ✅ 已完成（本文 + phase36-reform-requirements.md）
② 迁移 0033                     archive_mode / metric_basis / 两张新表 / archive_form.theme_code
③ 后端 model + schema
④ 后端 service + endpoint       项目链路改造 + 附件端点 + ensure_archive_writable
⑤ 后端单测 test_project_archive.py
⑥ 前端 面板（Dispatch/Config/MyProjects/Progress）+ api
⑦ 前端 TeacherArchiveTabs 项目档案改造
⑧ 前端 spec
⑨ 全量门禁 + 交付报告
```

门禁基线（本轮已知）：前端 vue-tsc / eslint / vitest / build，后端 ruff / mypy / pytest；
后端全量 pytest 有 9 条环境类红（`ConnectionRefusedError`，本机无 PostgreSQL），非本轮引入。

