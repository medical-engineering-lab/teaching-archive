# Phase 72：维护档案「材料化」改造（去年度 / 多材料 / 保存提交分离）

> ⚠️ 本文件相关小节已被 Phase 73 替换，见 [phase73-maintenance-material-list.md](phase73-maintenance-material-list.md) §5。

> 落档日期：2026-10-06
> 上游：Phase 37（到期自动归档）、Phase 49（仅附件维护项）、Phase 54（附件进版本）、
> Phase 64（逻辑档案 + 内容版本）、Phase 65（能力位）、Phase 68（去锁定 + 年度附件）
> 需求来源：`整改建议.docx` + 2026-10-06 三轮口头拍板
> 状态：**已拍板，待实施**（本文件只落方案，不含代码改动）
> 关系：与 `phase71-archive-edit-flow-and-ia-rework.md` **并行但独立** —— phase71 管项目档案/概览/上传；
> 本文件管维护档案的**记录模型**。phase71 §4.5（维护档案可编辑的根因修复）与本文件 §6.4 是同一处代码，
> **实施时合并，只改一次**。

---

## 0. 一句话定稿

> **一条维护档案 = 一个事项**，下面挂 **N 份"材料"**（各自独立：各自的内容、附件、版本链、归档 PDF）；
> **不同年就是不同的档案**，不再有"年度记录 / 年份筛选"这一层；
> **保存与提交分离**：保存只记内容版本（不出 PDF），提交才冻结一份归档 PDF；
> 老师**截止前可无限次编辑 + 无限次提交**，**到截止时间系统自动提交**，之后**本人只读、教研可改**。

---

## 1. 需求 → 决策 → 实现（差异表）

| # | 需求（用户口径） | 决策 | 落点 |
|---|---|---|---|
| 1 | 不要年份，不同年的是不同的档案 | ✅ `series_key` 带 year，**不跨年复用** | §5.3 / §6.1 |
| 2 | 年度记录砍掉 | ✅ 去掉 `year/term` 分组、年份筛选、年度 tab（表保留，字段退出业务） | §7.1 |
| 3 | 老师能在一次维护档案提交多次 | ✅ 一条档案可挂 N 份材料；每份材料可多次提交 | §3 / §6.2 |
| 4 | **保存、提交分开** | ✅ 保存 = 记内容版本（**不出 PDF**）；提交 = 冻结一份**归档 PDF** | §6.2 |
| 5 | **各自独立的材料** | ✅ 每份材料有**自己的 form_instance**（各自内容/附件/版本/PDF） | §6.3 |
| 6 | 到截止时间自动提交 | ✅ `auto_archive_due` 从"只登记"升级为"**自动提交**" | §6.5 |
| 7 | 自动提交后本人只读、教研能改 | ✅ 编辑权按 **deadline** 判，不按 status | §6.4 |
| 8 | 截止前不限提交次数和编辑 | ✅ deadline 之前本人可无限次编辑/提交 | §6.4 |
| 9 | 提交时老师可填这条名字，不填自动生成 | ✅ `title` 可空 → `{表名}-{工号}-{yyyyMMdd-HHmm}` | §6.6 |
| 10 | 工号加时间的编号 | ✅ `entry_no = {工号}-{yyyyMMdd-HHmm}` | §6.6 |
| 11 | 同年 N 条加时间后缀 | ✅ 多份材料/多次提交一律用**时间**区分（编号与 PDF 文件名都带） | §6.6 |

---

## 2. 已拍板决策（实施时不得偏离）

1. **保存 ≠ 提交**：`保存` 只新增一条内容版本 `archive_revision(change_type='save')`，**不生成 PDF**；
   `提交` 新增一条 `archive_revision(change_type='submit')` **并生成一份归档 PDF**。
2. **材料各自独立**：每次"新增材料" = 新建一条材料记录 + **一份新的在线表格实例**
   （`archive_form_instance.seq = max+1`）；材料之间的内容、附件、版本、PDF **互不影响**。
3. **不看年份**：UI 不再出现"年度 / 学年 / 学期"分组与筛选；年份只作为逻辑档案的属性存在。
4. **编辑闸门 = 截止时间**（不是 `status`）；`status` 只表示"有没有提交过"。
5. **维护档案不走审核**（`_reject_maintenance_review` 是硬约束），自动提交也不进审核链。

---

## 3. 新模型

```
维护档案 archive（一条 = 一个事项，例如「发展史 · 2026 · 张三」）
  │
  ├─ 材料①  maintenance_item
  │    ├─ 名字 title        = 「发展史-12314-20261006-1844」（老师可改）
  │    ├─ 编号 entry_no     = 「12314-20261006-1844」
  │    ├─ 内容              = 自己的 form_instance（seq=1）
  │    ├─ 保存 × N          → archive_revision(save)        ★不出 PDF
  │    ├─ 提交 × M          → archive_revision(submit) + PDF
  │    └─ 附件 / 状态 / 截止
  │
  ├─ 材料②  （seq=2，全新的空白表 + 全新附件与版本链）
  └─ 材料③  （仅附件材料：form_id = NULL）
```

**术语对照（避免 agent 混淆）**

| 旧说法 | 新说法 | 表 |
|---|---|---|
| 年度记录 | **材料**（一份材料 = 一次独立维护） | `maintenance_item` |
| 年度记录的内容版本 | 材料的内容版本 | `archive_revision` |
| 年度附件 | 材料的附件 | `archive_form_attachment` |
| 归档 PDF（每次保存都生成） | **只有提交才生成的归档 PDF** | `archive_version` / `archive_file` |
| 年度记录 tab / 年份筛选 | **材料列表** | 前端 |

---

## 4. 现状代码定位（实施前必读，全部 `file:line`）

### 4.1 材料（现有 `maintenance_item`）创建与去重

| 位置 | 现状 | 必须改成 |
|---|---|---|
| `archive_entry_service.py:395 ensure_archive_entry` | 按 `(archive_id, year, term, form_id)` **取/建**（幂等）—— **这就是"一年只能一条"的根源** | 拆成 `get_material()` + **`create_material()`（新建）** |
| `archive_entry_service.py:433` | `MaintenanceItem(...)` 构造点 | 增加 `title` / `entry_no` |
| `repositories/maintenance_repository.py:463 item_create` | 按 `assignment_id` 幂等（配置链路，保留） | 不变 |
| `maintenance_chain_service.py:2058 start_fill_item` | 取 `seq` **最大**的实例复用（`order_by(seq desc).limit(1)`） | 改为**直接用 `item.form_instance_id`**；新材料在创建时已建好实例 |
| `form_service.py:917 open_manual_instance` | **已支持**同表多份（`seq = max+1`） | 不变（可直接复用） |

### 4.2 保存 / 提交 / 生成

| 位置 | 现状 | 必须改成 |
|---|---|---|
| `archive_entry_service.py:1059 record_entry_revision` | 每次调用**都生成 PDF**（`generate_pdf=True` 默认） | 保存传 `generate_pdf=False`；提交才生成 |
| `maintenance_chain_service.py:2110 submit_item`（`POST /maintenance/items/{id}/submit`） | `status='finalized'` 后再提交**直接 400**「已确认，无需重复确认」 | **去掉该拦截**，允许多次提交 |
| `api/v1/endpoints/archive_entries.py:178 finalize_archive_entry` | 「确认完成」= `draft → finalized`，不生成提交记录 | 语义升级为「**提交**」，见 §6.2 |
| `form_pdf_service.py:92 build_pdf_file_name` | `{学年}_{学期}_{表号}_{表名}[_负责人].pdf` | 改用**材料名**（含工号-时间） |
| `frontend/src/components/ArchiveEntryContent.vue` | 「继续填写 / 保存（生成新版本）/ 确认完成 / 作废年度」 | 「编辑内容 / 保存 / **提交** / 作废材料」 |

### 4.3 可编辑性（与 phase71 §4.5 同一处）

| 位置 | 现状 | 必须改成 |
|---|---|---|
| `form_service.py:1381 _instance_read`（`:1414-1437`） | 维护档案走 `archive.status` 分支 ⇒ 恒 `archived` ⇒ **恒只读** | 改调新函数 `can_edit_maintenance_material()`（按 deadline 判） |
| `form_service.py:376 _ensure_archive_instance_editable`（`:392`） | 维护豁免键是 **`series_key`**（线上 46/46 全 NULL ⇒ 死代码） | 改 `archive_entry_service.is_maintenance_archive(archive)` |
| `form_service.py:475 _assert_instance_visible` | 同上，`series_key` 门槛失效 | 同上 |
| `archive_service.py:1503 can_edit_metadata` | `archived_or_void` 粗判 ⇒ 维护档案恒 false | 维护档案改看 `lifecycle_status == 'active'` |

### 4.4 自动归档（要升级成自动提交）

`maintenance_chain_service.py:2657 auto_archive_due`（Celery 每日 00:30，`workers/tasks.py:147`）：

- 现在：扫 `deadline < 今天` 且未终态 → **只补建档 + `archive.status='archived'`**，
  注释明写「不改 `item.status`、不落版本、不生成 PDF」
- 要改：**自动提交**（见 §6.5）

### 4.5 线上实测（改造依据）

```
series_key: 46/46 全 NULL（跨年复用设计实际未生效）
archive 101: MAINTENANCE / status=archived / series_key=NULL
maintenance_item 189: year=2026 / status=draft / form_instance_id=59
GET /archive-forms/instances/59 → editable=false, item_status=null   ← 恒只读
5 条 archive.status=archived + item.status=draft 的组合（被上面两条卡死）
```

### 4.6 【重要】工作区已存在并行改动（实施前必须先看）

2026-10-06 19:09–19:28 期间，**工作区里已被另一轮改动**修掉了"维护档案恒只读"这个根因
（见 `docs/phase71-maintenance-archive-editable-gate.md`）。已落地的部分：

| 已改 | 内容 |
|---|---|
| `backend/app/services/form_service.py` | `_instance_read` 新增 **MAINTENANCE 分支**：改按 `archive_entry_service.can_edit_entry(entry)` 判可编辑；`_ensure_archive_instance_editable` / `_assert_instance_visible` 里的 **`series_key` 门槛已删**（不再依赖那个 NULL 字段） |
| `backend/app/schemas/forms.py:97` | 新增 `readonly_reason`，取值 `task_item_locked` / `maintenance_cancelled` / `archive_status` |
| `backend/app/services/archive_service.py` / `archive_entry_service.py` | 配套调整（`archive_has_entries` 等） |
| `frontend/src/utils/formReadonlyReason.ts`（+spec） | 只读文案映射（前端不再自行推断） |
| `frontend/src/views/FormFillView.vue`、`api/forms.ts` | 消费 `readonly_reason` |
| `docs/api.md` / `docs/frontend.md` / `docs/phase71-maintenance-archive-editable-gate.md` | 同步文档 |

**对本文件的三个影响（实施时务必遵守）：**

1. §4.3 里标"必须改成"的三项（`_instance_read` 维护分支、两处 `series_key` 豁免）**已经做完了**，
   **不要重复改**；本文件只剩 §6.4 要**替换判定规则**。
2. 他们当前的可编辑规则是 **按 `maintenance_item.status` 判**（`draft/finalized` 都可编辑）；
   本文件 §6.4 拍板的是 **按 `deadline` 判**（截止后本人只读、教研可改）。
   → **§6.4 是"替换"不是"叠加"**，实施时必须把 MAINTENANCE 分支里的
   `can_edit_entry(entry)` 换成 `can_edit_maintenance_material(...)`。
3. `readonly_reason` 的枚举框架可以直接复用，**只需新增一个取值 `deadline_passed`**
   （`backend/app/schemas/forms.py` + `frontend/src/utils/formReadonlyReason.ts` 两处同步）。

> 另外注意：`docs/` 下现有**两份 phase71**（`phase71-archive-edit-flow-and-ia-rework.md` 与
> `phase71-maintenance-archive-editable-gate.md`），内容是两件事。~~实施前先确认以哪份为准~~
> **已对齐（2026-10-06）**：两份文档头部均已加实施状态标注与互相引用 ——
> edit-flow（未实施）、editable-gate（已实施全绿）。本文件 §6.4 是在 editable-gate 之上**替换**判定规则。

---

## 5. 数据模型与迁移

### 5.1 `maintenance_item`（语义 = **一份材料**）

| 字段 | 变动 | 说明 |
|---|---|---|
| `title` | **新增** `varchar(200) NULL` | 材料名；老师可填，空则回落自动名 |
| `entry_no` | **新增** `varchar(64) NULL` | `{工号}-{yyyyMMdd-HHmm}`；**提交时生成**，生成后不回改 |
| `status` | 语义调整（**不加枚举值**） | `draft`=编辑中；`finalized`=**已提交过**（可再次提交）；`cancelled`=作废 |
| `year` / `term` | **保留字段，退出业务** | 不再用于分组/筛选/幂等；UI 不展示 |
| `deadline` | 语义强化 | **必填兜底**：派发记录取配置值；老师新增的材料默认取当前学年 `end_date` |
| `submitted_at` | 已有 | 最近一次提交时间 |

### 5.2 `archive_revision`（= 材料的内容版本 / 提交记录）

| 字段 | 变动 |
|---|---|
| `change_type` | CheckConstraint 增加 **`'submit'`**（现有 `save/restore/attachment`） |
| `title` | **新增** `varchar(200) NULL` —— 该次提交时的材料名快照 |
| `entry_no` | **新增** `varchar(64) NULL` |
| `pdf_version_id` | 已有；**只有 `submit` 类型才非空** |

### 5.3 `archive`（一条 = 一个事项）

- `series_key`：**公式带 year**，落地"不同年 = 不同档案"
  - 现在：`MAINT:college=..:department=..:owner=..:category=..:form=..`
  - 改成：`MAINT:college=..:department=..:owner=..:category=..:form=..:year=<学年>`
  - 位置：`archive_entry_service.build_series_key()`（`:84`）
- `status` 维持"恒 `archived` = 登记态"，`lifecycle_status` 表示进行中 / 已关闭
- `year` 仍保留（"不同年 = 不同档案"的判据）

### 5.4 迁移 `0054_maintenance_material_model`

```text
1. maintenance_item：ADD title varchar(200) NULL, ADD entry_no varchar(64) NULL
2. archive_revision ：ADD title varchar(200) NULL, ADD entry_no varchar(64) NULL
                     DROP/ADD ck_archive_revision_change_type（含 'submit'）
3. 存量回填：
   maintenance_item.title    = 对应 form.name（无表则 '维护材料'）
   maintenance_item.entry_no = '{工号}-{COALESCE(submitted_at, created_at) 本地时间 yyyyMMdd-HHmm}'
   archive_revision.title / entry_no = 取自所属 maintenance_item
4. 索引：maintenance_item(archive_id) 已有；不加"同年唯一"类约束
```

> **不动** `archive_revision.uq_revision_item_no`（材料内版本号唯一，仍然正确）。

---

## 6. 后端规格

### 6.1 建档：不同年 = 不同档案

- `build_series_key()` 加 `year` 参数；`get_or_create_archive_series()`（`archive_entry_service.py:324`）透传
- 调用方：`maintenance_chain_service._create_archive_for_item:2286`、`_create_plain_archive_for_item:2249`
- 效果：2026 / 2027 各自一条 `archive`；同一年重复派发仍命中同一条（幂等保留）

### 6.2 保存 / 提交（核心）

**保存（不出 PDF）**

```
PUT /archive-entries/{entry_id}/save        （现有端点，改行为）
  → record_entry_revision(change_type='save', generate_pdf=False)
  → 只落一条内容版本；响应 revision_no，pdf_version_id = null
```

**提交（生成 PDF，可多次）**

```
POST /archive-entries/{entry_id}/submit    （新增；finalize 保留为兼容别名）
  body: { title?: str | null }             ← 老师可填材料名
  1) 可编辑校验：can_edit_maintenance_material(principal, item, now)   ← §6.4
  2) entry_no 为空 → 生成 {工号}-{yyyyMMdd-HHmm}
  3) title 为空 → 生成 {表名}-{工号}-{yyyyMMdd-HHmm}
  4) record_entry_revision(change_type='submit', generate_pdf=True, title=..., entry_no=...)
  5) item.status = 'finalized'；item.submitted_at = now；item.title = title
  6) 推 archives 事件 + 通知（本人 / 教研）
  7) 返回：提交记录（revision_no / pdf_version_id / entry_no / title / submitted_at）
```

**多次与幂等**

- **允许**同一材料多次提交：每次一条 `submit` revision + 一份新 PDF，历史全留
- 自动任务重复跑：以 `(item_id, 触发日)` 去重（见 §6.5）；手动提交按请求次数（用户主动）

### 6.3 新增材料（各自独立）

```
POST /archives/{archive_id}/entries         （现有端点，语义改为「新增一份材料」）
  body: { form_id?: int | null, title?: str | null, deadline?: date | null }
  1) create_material(archive, ...)          ← 不再按 (year,term,form) 取旧
  2) form_id 非空 → open_manual_instance(seq = max+1)   ← 新材料 = 新实例
     form_id 为空 → 仅附件材料
  3) deadline 空 → _deadline_default(当前学年, 0)；学年未配置 → 400
  4) title 空 → 暂不生成（提交时才定名，见 §6.6）
```

**材料列表**

```
GET /archives/{archive_id}/entries?status=&page=
  → { items: [ { entry_id, title, entry_no, status, deadline, submitted_at,
                 revision_count, submit_count, current_pdf_version_id,
                 form_name, attachment_count, can_*} ] }
```

> **移除** `?year=` 筛选与 `years` 汇总；**移除** `_maintenance_entry_map` 的按年聚合
> （`maintenance_chain_service.py:2640`）。

### 6.4 编辑权（按 deadline，不按 status）

> ⚠️ **本节已被 Phase 73 替换（2026-10-06）**：`docs/phase73-maintenance-material-list.md` §5
> 把编辑闸门从「截止时间」改为「**档案归档状态**」——建档 `draft`（到期前含已提交材料一直是未归档，
> 负责人可改），`auto_submit_due` 到期自动提交并置 `archived`；归档后负责人只读
> （原因码 `maintenance_archived`），教研/学院/超管可改且**必须走 amend 两段式审核**。
> `deadline_passed` 原因码保留兼容但不再产生；`can_edit_maintenance_material` 签名加 `archive` 参数。
> 实施记录见 phase73 §6。

新增纯函数（放 `archive_entry_service.py`，与 `can_write_entry` 并列）：

```python
def can_edit_maintenance_material(principal, item, *, now=None) -> tuple[bool, str | None]:
    """返回 (可编辑, 只读原因码)。

    规则（phase72 §2）：
      1. item.status == 'cancelled'                    -> (False, 'cancelled')
      2. 管理员（maintenance:configure|override|超管）   -> (True, None)
      3. now < deadline（未到截止）                     -> 本人可编辑 (True, None)
      4. 已过截止 且 late_allowed == True               -> 本人可编辑 (True, None)
      5. 已过截止                                      -> (False, 'deadline_passed')
    """
```

- `form_service._instance_read` 的 **MAINTENANCE 分支改调它**，并回填 `readonly_reason`
  （见 §4.6：该分支目前已存在，但判定是 `can_edit_entry(entry)` —— **本文件要求替换成
  `can_edit_maintenance_material(...)`，不是叠加**）
- 原 `can_write_entry`（年度记录负责人判定）**保留为内层**：先判"是不是本人/管理员"，再叠加"截止窗口"
- `archive_service.can_edit_metadata`（`:1503`）维护档案改判 `lifecycle_status == 'active'`
- `readonly_reason` 新增取值 **`deadline_passed`**：`backend/app/schemas/forms.py` 与
  `frontend/src/utils/formReadonlyReason.ts` 两处同步（文案示例：
  「已到截止时间并自动提交，如需修改请联系教研室」）

### 6.5 自动提交（升级 `auto_archive_due`）

```
maintenance_chain_service.auto_archive_due()   →  auto_submit_due()（保留旧名别名）
  Celery: workers/tasks.py:147 _auto_archive_async → _auto_submit_async
  触发：每日 00:30 业务时区（celery_app.py:45-47 AUTO_ARCHIVE_HOUR/MINUTE）

  扫描：maintenance_item.status == 'draft'
        AND deadline IS NOT NULL AND deadline < business_today
        AND 所属 archive.archive_type != 'PROJECT'
  动作（逐条，幂等）：
    1) 没有 archive 的 → 补建档（保留现有逻辑）
    2) 调 submit 服务函数（by='auto'）：entry_no/title 自动生成 → submit revision + PDF
    3) archive.status = 'archived'（登记态，不变）
    4) 通知本人「已到截止时间，系统已自动提交」+ 推 archives 事件
  绝不：改无关材料、进审核、删除内容
```

> Phase 68 的"到期不锁定"被**部分取代**：到期仍不删内容，但**本人**在到期后变为只读（教研可改）——
> 这是本次拍板的新口径。

### 6.6 命名与编号

| 项 | 规则 | 位置 |
|---|---|---|
| `entry_no` | `{employee_no}-{yyyyMMdd-HHmm}`（业务时区 Asia/Shanghai） | 新增 `archive_entry_service.build_entry_no()` |
| `title` 自动值 | `{表名}-{工号}-{yyyyMMdd-HHmm}`（仅附件材料用 `维护材料-{工号}-{...}`） | 新增 `build_entry_title()` |
| 归档 PDF 文件名 | `{材料名}.pdf`（材料名已含工号-时间 ⇒ 天然不重名） | `form_pdf_service.build_pdf_file_name():92` |
| 同年 N 条 | 不再需要"年份后缀"，时间戳本身就是区分符 | — |

### 6.7 统计口径（本次明确）

- 完成率按 **材料** 计：每份材料都要 `finalized` 才算完成（分母 = 材料数）
- 档案级"有材料"判定：`archive` 下材料数 >= 1
- 受影响位置：`maintenance_stats_service.py`、`repositories/statistics_repository.py:259/280/346`、
  `repositories/maintenance_repository.py:596`
- **实施时必须逐个核对**：任何把 `maintenance_item` 当"年度记录"聚合的 SQL 都要改成按材料聚合

---

## 7. 前端规格

### 7.1 材料面板（改 `ArchiveEntryContent.vue`）

**删掉**

- 年度 `el-radio-group`（`:386`）
- 「共 N 个年度」提示（`:398`）
- 「新增年度」按钮（`:395`）-> 改「+ 新增材料」
- `entryLabel(entry)` / `termLabel(year, term)` 的年份语义

**改成**

```
┌ 材料列表 ─────────────────────────────────────────────┐
│                                     [+ 新增材料]       │
├───────────────────────────────────────────────────────┤
│ 材料名                        编号                状态   提交 PDF 附件 操作  │
│ 发展史-12314-20261006-1844    12314-20261006-1844 已提交 2   有  1  [编辑][提交][历史][附件][作废] │
│ 补充材料-12314-20261020-0912  12314-20261020-0912 编辑中 0   无  0  ...  │
└───────────────────────────────────────────────────────┘
```

- 点某行 → 下方显示该材料的摘要（状态 / 当前版本 / 当前 PDF / 附件 / 截止）
- 操作按钮**只认后端能力位**（`can_edit` / `can_submit` / `can_cancel` / `can_restore` /
  `can_manage_attachments`），新增 `readonly_reason` 用于只读文案

**提交弹窗（新）**

```
┌ 提交材料 ─────────────────────────────────┐
│ 材料名 [                        ]（可留空）  │
│   留空将自动生成：发展史-12314-20261006-1844 │
│ 提示：提交会生成一份归档 PDF，可多次提交        │
│                 [取消]  [提交]             │
└──────────────────────────────────────────┘
```

### 7.2 教师档案中心（`TeacherArchiveTabs.vue`）

- 「我维护中的档案」一行仍 = **一条逻辑档案**（按 `archive_id` 聚合，逻辑不变）
- 列口径调整：**去掉"学年学期"列**，改为「**材料 N 份 / 最近提交时间**」
- 入口文案：「年度记录」->「**材料 / 提交记录**」
- 「已提交 / 已归档」两个页签：维护档案不再出现（只有项目档案），维持现状
- 手动上传入口：维护档案分支按"新增材料"口径（与 phase71 §4.4 的 R5 合并实施）

### 7.3 `api/archiveEntries.ts`

- `ArchiveEntry`：去掉 `year/term` 展示用法，新增 `title` / `entry_no` / `submit_count` /
  `readonly_reason` / `can_submit`
- 新增 `submitArchiveEntry(entryId, { title })`
- `saveArchiveEntry` 返回值语义：`pdf_version_id` 恒为 null（保存不再出 PDF）
- `ArchiveEntryRevision.change_type` 联合类型加 `'submit'`

---

## 8. 接口契约变更汇总

| 接口 | 变更 |
|---|---|
| `PUT /archive-entries/{id}/save` | **不再生成 PDF**（`pdf_version_id` 返回 null） |
| `POST /archive-entries/{id}/submit` | **新增**：可多次提交，生成 `submit` 版本 + 归档 PDF，接收 `title` |
| `POST /archive-entries/{id}/finalize` | 保留为 `/submit` 的兼容别名，语义同提交 |
| `POST /archives/{id}/entries` | 语义改为「新增一份材料」；不再要求 `year/term`；内部 `seq+1` 新建实例 |
| `GET /archives/{id}/entries` | **移除** `?year=` 与 `years` 汇总；新增 `title/entry_no/submit_count/readonly_reason/can_submit` |
| `GET /archive-forms/instances/{id}` | 维护档案的 `editable` 改按 §6.4 判定；新增 `readonly_reason` |
| `GET /archives/{id}` | 能力位 `can_edit_metadata` 维护档案改看 `lifecycle_status` |
| Celery `auto_archive_due_maintenance` | 行为升级为「**自动提交**」（任务名保留，避免调度配置漂移） |

> **无权限码变更**；**有迁移**（§5.4）。

---

## 9. 测试清单

**纯函数**

- `build_series_key`：同 owner+category+form 但 **year 不同 -> key 不同**（不同年不同档案）
- `can_edit_maintenance_material` 矩阵：
  - 截止前 + 本人 -> True；截止前 + 无关人 -> False
  - 截止后 + 本人 -> (False, 'deadline_passed')；截止后 + 教研 -> True
  - 截止后 + `late_allowed=True` + 本人 -> True
  - `cancelled` -> False
- `build_entry_no` / `build_entry_title`：格式 `{工号}-{yyyyMMdd-HHmm}`

**服务 / 端点（打桩 session，照 phase65/70 风格）**

- `save` -> 新增 1 条 `save` revision，**PDF 未生成**（`generate_pdf=False`）
- `submit` 第 1 次 -> 1 条 `submit` revision + `pdf_version_id` 非空 + `entry_no/title` 已生成
- `submit` 第 2 次 -> **允许**，再 +1 条 submit revision + 新 PDF，历史全留
- `submit` 传自定义 `title` -> 采用老师的；不传 -> 自动生成
- `新增材料` -> 同一 archive 下 `maintenance_item` +1、`archive_form_instance.seq` +1，**内容互不串**
- `auto_submit_due` -> 只处理 `draft` 且 `deadline < today`；已 `finalized` 跳过；重跑幂等
- `auto_submit_due` 对 PROJECT 档案的材料 -> 跳过
- `_instance_read` -> 维护档案 `archive.status=archived` 时，**未到截止** -> `editable=True`（修掉恒只读）

**回归（必须保持绿）**

- 项目档案提交/审核链路、归档 PDF、协作可见性（phase70）、phase71 的项目档案改动

---

## 10. 门禁

```bash
cd frontend && npm run typecheck && npm run lint && npm run test && npm run build
cd backend && ./.venv/Scripts/python.exe -m ruff check app tests
cd backend && ./.venv/Scripts/python.exe -m mypy <本次改动文件>   # 允许既有 13 条基线，零新增
cd backend && ./.venv/Scripts/python.exe -m pytest -q            # 允许 9 条 WinError 1225（本机无 PG）
cd backend && ./.venv/Scripts/python.exe -m alembic heads         # 必须单头 0054
```

---

## 11. 端到端验收清单

1. **不同年不同档案**：2026 派发一条、2027 派发一条 -> 变成**两条 archive**（不再同一条挂两个年度）
2. **一档案多材料**：在同一档案下点「+ 新增材料」两次 -> 3 份材料，各自内容互不干扰
3. **保存不出 PDF**：点「保存」-> 版本 +1、`提交次数` 不变、PDF 仍为"无"
4. **提交出 PDF**：点「提交」填名字 -> 出现一条提交记录 + 一份归档 PDF；
   名字为空 -> 自动 `发展史-{工号}-{时间}`
5. **多次提交**：同一材料再点「提交」-> 第 2 份 PDF，历史两条都在
6. **截止前不限次**：截止日前连续提交 3 次 -> 3 份 PDF，全部可下载
7. **到截止自动提交**：把某材料 deadline 设成昨天 -> 跑 `auto_archive_due` ->
   该材料自动变成"已提交"且有 PDF + 通知
8. **截止后权限**：老师打开已过截止的材料 -> **只读**（提示"已到截止时间并自动提交，如需修改请联系教研室"）；
   **教研管理员**打开 -> 可编辑，改完可再提交生成新 PDF
9. **补交**：教研把材料 `late_allowed` 置真 -> 老师恢复可编辑
10. **回归**：项目档案、归档 PDF、协作可见性、phase71 各项全绿

---

## 12. 不做 / 风险

| 项 | 说明 |
|---|---|
| **不做审核** | 维护档案免审（`_reject_maintenance_review`）；自动提交也不进审核 |
| **不删 `year`/`term` 字段** | 仅退出业务；删字段牵连统计/迁移，收益低 |
| **不删 `maintenance_item` 表** | 它就是"材料"；改名成本远大于收益（术语在文档/API 层统一为"材料"） |
| **不加唯一约束** | 同一档案允许 N 份材料；编号唯一性靠时间戳 + id |
| 风险 1：统计口径 | 任何把 `maintenance_item` 当"年度记录"聚合的地方都要改，**必须全量 grep 核对**（`_maintenance_entry_map` / `statistics_*` / `maintenance_repository:596`） |
| 风险 2：`start_fill_item` 的实例复用 | 现在取 `seq` 最大复用，改成"用 `item.form_instance_id`"，**必须保证新材料创建时一定写了实例**，否则会落到"无表可填" |
| 风险 3：`series_key` 加 year 的副作用 | 存量档案（series_key=NULL）不受影响；新建后**旧的跨年档案不会自动拆分**，如需拆分要单独出数据订正脚本（**本次不做**） |
| 风险 4：**与并行改动冲突** | 见 §4.6：`_instance_read` 的维护分支**已被另一轮改过**（按 `item.status` 判）。本文件 §6.4 要把它**替换**为按 `deadline` 判 —— 实施时先读 `docs/phase71-maintenance-archive-editable-gate.md`，确认改动是在其**之上替换**，不要回退它已修好的 `series_key` 问题 |
| 风险 5：两份 phase71 文档 | `docs/phase71-archive-edit-flow-and-ia-rework.md` 与 `docs/phase71-maintenance-archive-editable-gate.md` 是两件事，实施前先对齐口径 |

---

## 13. 实施顺序（建议 6 个提交，逐个可回滚）

| # | 提交 | 内容 | 依赖 | 风险 |
|---|---|---|---|---|
| 1 | `迁移 0054 + 模型字段` | §5.1/§5.2/§5.4：`title`/`entry_no`/`change_type='submit'`；存量回填 | — | 低 |
| 2 | `保存/提交分离` | §6.2：`save` 不生成 PDF；新增 `submit`（可多次）；`record_entry_revision` 支持 `submit` | 1 | 中 |
| 3 | `材料化 + 不同年不同档案` | §6.1/§6.3：`series_key` 带 year；`create_material`；`start_fill_item` 用 `form_instance_id`；列表去 `?year=` | 1,2 | 中高 |
| 4 | `编辑权按截止时间` | §6.4：`can_edit_maintenance_material`；`_instance_read` / `_ensure_archive_instance_editable` / `can_edit_metadata`（**与 phase71 §4.5 合并**） | 3 | 中高 |
| 5 | `自动提交` | §6.5：`auto_submit_due`；通知；幂等 | 2,4 | 中 |
| 6 | `前端材料面板` | §7：`ArchiveEntryContent` 改材料列表 + 提交弹窗；`TeacherArchiveTabs` 列口径；`api/archiveEntries.ts` | 2~5 | 中 |

**每个提交后**跑 §10 门禁；第 4、5 步额外跑 §11 的 7/8/9 条。

---

## 14. 实施记录（2026-10-06 晚，一轮完成全部 6 个提交的内容）

**门禁结果（全绿）**：后端 pytest **901 passed / 9 环境红（无本机 PG 的 ConnectionRefused）/ 10 skipped**；
ruff 全绿；mypy 存量 19 条零新增；alembic 单头 `0054_maintenance_material_model`（离线 upgrade/downgrade DDL 双向渲染通过）；
前端 tsc / lint 0 错；vitest **331 passed / 50 files**；vite build（`emptyOutDir:false`）9.95s 通过。**未部署任何东西。**

### 与方案的偏差（3 处，均已在测试中守护）

1. **§6.5 自动提交复用 `auto_archive_due` 而非新建 `auto_submit_due`**：函数名、Celery 入口与两条
   Phase 37/68 函数体守卫测试（`test_project_assignment_fix.py` / `test_phase68_maintenance_unlock.py`）
   都锚在 `auto_archive_due` 上；改名要动调度配置且收益为零。函数体内新增自动提交段
   （扫描 `deadline < 今天` 且状态为 pending/draft/rejected 的非项目材料 → 以本人身份
   `submit_archive_entry(by='auto')` 跳过截止闸门 → 通知本人按天去重），`__all__` 保留 `auto_submit_due` 别名。
2. **§6.2 `finalize` 端点保留为 `submit` 的兼容别名**（同样落 submit 版本 + PDF），
   而非删除 —— 旧前端入口仍在引用，删除属于 breaking change，另立阶段处理。
3. **`series_key` 带 year 的同时，`0051` 迁移回填表达式与守卫测试同步改**（应用口径 == 迁移口径的不变式，
   `test_phase64_migration_series_key.py` 逐字符校验）—— 方案 §5.4 只提了 `build_series_key`。

### 实施中的关键决策

- **材料名 / 编号自动生成在 `submit` 时**（不是建档时）：`entry_no` = `{工号}-{yyyyMMdd-HHmm}`、
  `title` 留空 = `{表名或档案名}-{工号}-{时间}`，生成后不回改；建档时 `title` 可空。
- **截止闸门矩阵**（§6.4）：本人 = 未过截止可编辑（draft/finalized 均可）、已过截止只读
  （`readonly_reason='deadline_passed'`）；`maintenance:override` / `maintenance:configure` / 超管
  不受截止限制；作废（`cancelled`）任何人不可编辑（管理员走「撤销取消」）。
- **通知**：自动提交成功按天去重（dedup_key 含日期），复用 `notification_repository.create_many`，
  通知落既有通知表，不新增枚举。
- **回填 SQL 用标量子查询**（实施中对 §5.4 JOIN 版的修正，兼容真 PG 的 UPDATE FROM 语义）。

### 文档同步

`database.md`（§3.14 后补 0054 段、§3.37 maintenance_item 补 title/entry_no + year/term 可空、
§3.38 archive_revision 补 submit 与保存/提交分离口径）、`api.md`（§2.20 改 11 条材料化契约 +
submit 端点 + `readonly_reason` 四枚举 + Phase 72 语义表；§3 合计 253→254）、
`frontend.md`（§9.1 Phase 72 条目）。

### 待真机验收（§11 的 9 条，本机无 PG 无法执行）

重点：迁移 `0054` upgrade/downgrade、存量材料回填抽查、保存不出 PDF / 提交出 PDF、
截止前后编辑权矩阵、自动提交幂等（连跑两天第二批为 0）、不同年不同档案（2027 建新 archive）。
