# Phase 90：档案删除分级 · 教师列表对齐维护档案 · 审核只对「改过的表」

> ⚠️ §2.7 的「跨院直通」已被 Phase 97 §3.7 推翻（`can_delete_project_content_directly` 只允许超管跨院），见 [phase97-material-delete-review-and-consistency.md](phase97-material-delete-review-and-consistency.md)。

> 落档日期：2026-10-07 | 来源：用户 3 图 + 4 条口头拍板（含「按你的」）+ 3 条补充整改（§2.6 / §2.7 / §2.10）
> 状态：**已实施**（§2.1~§2.7 + §2.10 代码 + 测试落地、门禁全绿；**未部署**，待 §5 人工验收；逐条见 §9 实施记录） | **无数据库迁移** | 关联：**推翻** phase88 §2.6（「上传文件」可点）；**补齐** phase87 §2.3 未覆盖的教师端；**落地** phase86 方案 B（§2.6）；**补齐** phase49 截止变更通知的前提（§2.10）

## 0. 一句话

1. **档案删除分级**：超管 / 学院 → **直接删**；教研 → **走删除审核**。
2. **教师端「我的档案」列表操作列与维护档案一致**：项目档案行也给「材料 / 提交记录 · 查看」，**去掉「我的附件」**。
3. **表名列「上传文件」改为不可点提示**（推翻 phase88 §2.6 的可点按钮）。
4. **审核弹窗只列被改过的表**，且**原件与该表修改件按表配对**并排，未改的表一律不显示。
5. **学院锁修正**：教研（持 `maintenance:override`）**不再能覆盖学院锁定的项目配置字段**。
6. **项目档案内容删除分级**：与档案删除**同一把尺** —— 超管 / 学院**直接删**，教研须先处于「修改中」。
7. **截止日期一改就通知**：待维护（**未提交过内容**）的行**也发**通知；项目配置改截止日期**真的落库**并通知项目负责人。

## 1. 需求 → 决策（用户已拍板，勿再翻）

| # | 用户原话 | 决策 |
|---|---|---|
| 1 | 「档案的删除，超管，学院能直接删，教研删要走审核」 | 直删判据换成既有的 `can_delete()`（超管 ∪ COLLEGE 同院） |
| 2 | 「去掉『我的附件』，附件统一走详情抽屉的『附件』页签」 | 教师端操作列删按钮；**前置**：附件页签补项目档案成员维度通道（§2.3） |
| 3 | 「『上传文件』确认改成不可点提示」 | 表名列由 `<el-button>` 改 `<span>`；**明确推翻 phase88 §2.6** |
| 4 | 「审核…只显示修改项的，修改项的和原来项放一起，其它的都不放」+「A（推荐，无迁移）」 | 后端按 `updated_at > 本次修改起始时间` 过滤；前端按 `form_instance_id` 配对渲染 |
| 5 | 「学院配了，教研还能改」（线上实测复现） | `_can_override_config` 放行集合收窄为「超管 + 学院」；**落地 phase86 方案 B** |
| 6 | 「项目档案的表格版本 / 附件删除，和档案删除一样分级」 | 学院档直接删（归档也可）；教研档归档后须「修改中」；教师归档后只读 |
| 7 | 「改了截止日期，状态还是待维护的那些行没有任何通知」 | (A) 去掉 `submitted_at` 前提；(B) 项目配置补**落库 + 通知**；收件人**按选项 A**（项目档案 → 项目负责人） |

## 2. 逐项规格

### 2.1 档案删除分级（后端唯一改动点）

**文件**：`backend/app/services/archive_service.py` → `delete_or_request()`（`:3188`）

**现状**：只有 `if principal.is_super:`（`:3233`）直删；**其余一律转删除审核** —— 所以**学院现在也走审核**，与 `can_delete()`（`:276`，学院同院已返回 True）不一致。

**改法**：

```python
# :3233  —— 直删判据换成既有的 can_delete（超管 ∪ `data_scope=COLLEGE` 且同院）
if can_delete(principal, ctx):
    await delete_archive(session, principal=principal, archive_id=archive_id, meta=meta)
    return ArchiveDeleteResult(archive_id=archive_id, deleted=True, review_requested=False).model_dump()
```

```python
# :3223 —— 维护档案例外同步放宽（保持「维护档案不走删除审核」这条 phase64 铁律）
if _is_maintenance_series(archive) and not can_delete(principal, ctx):
    raise bad_request("维护档案不走删除审核；…", ErrorCode.INVALID_PARAMETER)
```

**不改**：教研 / 教师仍走 `REVIEW_KIND_DELETE` 审核链（`:3239-3282`）；无审核人时「兜底直删」（`:3249`）保留；返回体 `deleted` / `review_requested` 结构不变。

**前端零改动**：`ArchivesView.vue:652/699` 已按返回文案区分「档案已删除」/「已提交删除审核」。

⚠️ **注释要同步**：`:3196-3201` 的 docstring 与 `:3198` 注释写的是「学院管理员由超管审核」，落地后改掉，否则下一个人当 bug 改回去。

### 2.2 教师端列表操作列对齐（`frontend/src/components/TeacherArchiveTabs.vue`）

**现状**（`pending` 页签 / 截图那一页）：

| 位置 | 维护档案行 | 项目档案行 |
|---|---|---|
| 材料 / 提交记录列 `:628-635` | 按钮（`entryYearsText`） | **纯文本** `termLabel(year, term)` |
| 操作列 `:653-681` | 「材料 / 提交记录」`:665-667`（`v-if="!isProjectItem"`） + 查看 | **「我的附件」**`:656-663` + 提交/标记完成 `:669-678` + 查看 |

**改**：

1. `:665` 的 `v-if="!isProjectItem(row.item)"` **删掉** → 项目档案行也出现「材料 / 提交记录」，调用**同一个** `openMaterialTab(row)`（该函数已含孤儿项 `ensureArchiveForItem` 幂等补建，`:265-282`）。
2. `:656-663` 的「我的附件」按钮**删除**。
3. 材料 / 提交记录列 `:630` 的项目档案分支也改成按钮 → 复用 `openMaterialTab(row)`；文案维持 `termLabel(year, term)`。**两处入口同一个函数**，不写第二套。
4. 连带删除（**仅本文件**）：`openAttachments` / `loadAttachments` / `onPickAttachmentFile` / `onDeleteAttachment` / `formatSize` / `attachVisible|attachArchiveId|attachMemberId|attachIsOwner|attachOwnerName|attachLoading|attachUploading|attachments` 状态 / 「项目档案附件」弹窗（`:813-850`）/ import（`listProjectMembers` / `listProjectAttachments` / `uploadProjectAttachment` / `deleteProjectAttachment`）。
   ⚠️ **前置条件见 §2.3** —— 先删按钮再补通道 = 协作人**丢掉上传附件的入口**。**实施顺序：§2.3 → §2.2。**
5. 「提交 / 标记完成」**保留**（`:669-678`）：详情抽屉里没有这个动作，删了就没入口；`showSubmitButton` / `primaryActionText` 不动。

### 2.3 项目档案「附件」页签补成员维度通道（§2.2 的前置条件）

**现状（会导致丢功能）**：

- `ArchiveDetailDrawer.vue:162` → `entry: isMaintenance.value ? entrySummary.value : null` —— **项目档案的 `entry` 恒为 null**
- `ArchiveAttachmentsTab.vue:112-116` → `canUpload`：非维护档案时 = `props.entry?.can_manage_attachments && props.entry?.entry_id` → 项目档案恒 `false`（**只有 `hasForm === false` 走 `showCreateUpload` 分支例外**）
- 所以**有表型项目档案**的附件读 / 传 / 删，**只有「我的附件」那一条路**（成员维度 API：`listProjectAttachments` / `uploadProjectAttachment(archiveId, memberId, file)` / `deleteProjectAttachment`）

**改法（落地 (a)）**：

- **(a) 把现有「我的附件」弹窗内容整块搬进附件页签**（同一套 API、同一套口径，不做第二份实现）：
  - 读：`listProjectAttachments(archiveId, 我是负责人 ? undefined : 我的 memberId)`
  - 传：`uploadProjectAttachment(archiveId, 我的 memberId, file)`
  - 删：`deleteProjectAttachment(attachment_id)`
  - 显隐：**负责人看全部成员、协作人只看自己**（与「我的附件」逐字同口径）
- **(b) 在 `ArchiveAttachmentsTab.vue` 内新增「项目档案（有表）」分支**按同样三个 API 走 —— **不采纳**（等价，但要小心与 (a) 漂移）。

**硬约束**：

- `memberId` 必须来自**后端**（`MaintenanceItem.member_id` / `ArchiveDetail`），**禁止前端拼**；
- 「我是不是负责人」沿用现有判据：`listProjectMembers(archiveId)` 找 `role === 'OWNER'` 与 `authStore.profile.id` 比对（**不新造判据**）；
- `hasForm === false` 的「上传即建材料」分支（`showCreateUpload`）**保持不动**。

### 2.4 表名列「上传文件」→ 不可点提示

**现状**：`TeacherArchiveTabs.vue:585-588`

```vue
<!-- Phase 88 §2.6：无表（仅附件）→ **可点的「上传文件」**（原显示「—」） -->
<el-button v-else link type="primary" @click="openUploadMaterial(row)">上传文件</el-button>
```

**改**：换成**不可点**的提示（弱化样式，`var(--el-text-color-secondary)`）：`<span v-else class="form-hint">上传文件</span>`。

**连带（仅本文件）**：`openUploadMaterial` / `uploadVisible` / `uploadArchiveId` / `uploadItemId` / `onMaterialUploaded` / `<UploadMaterialDialog>`（`:852-858`）/ 对应 import 全删。

⚠️ **`UploadMaterialDialog.vue` 必须保留** —— `MyMaintenancePanel.vue` / `MaintenanceConfigPanel.vue` / `ArchiveOutcomeTab.vue` 三处仍在用，删了会连锁红。

⚠️ **本条约推翻 phase88 §2.6**：落地后要同步改 `docs/frontend.md:627` 与 `docs/phase88-material-instance-link.md` 的对应措辞（标注「已被 phase90 推翻」），否则文档与代码反向。

### 2.5 审核弹窗：只列改过的表 + 原件 / 修改件按表配对（方案 A，无迁移）

**现状**：

- 弹窗「档案审核：原件与修改件」→ `frontend/src/views/TaskCenterView.vue:544-625`；打开逻辑 `openArchiveCompare()` `:203-265`
- 右栏 = `listArchiveReviewFormInstances(id)` → `GET /archives/{id}/review-form-instances` → `form_service.list_archive_review_instances()`（`form_service.py:1167`）→ `instances_for_archive(only_filled=True)` = **该档案下全部已填表** → 必然「共 N 张」全列
- 左栏 = `getArchive(id).versions` → `buildOriginalList()` `:191-201` —— **本来就是「一张表一个归档 PDF」**，且带 `form_instance_id`（配对键现成）

#### 2.5.1 后端：只给改过的表

**文件**：`backend/app/services/form_service.py` → `list_archive_review_instances()`；端点 `backend/app/api/v1/endpoints/archives.py:653-666`

- 新增入参 `only_changed: bool = True`；端点加同名查询参数（默认 `true`）。
- 判据：`ArchiveFormData.updated_at > 起始时间`（`ArchiveFormData` 继承 `TimestampMixin`，`onupdate=func.now()`，字段存在）。
- **起始时间**（按优先级回落）：
  1. 该档案**最近一条** `review_record`，`action in ('amend_draft','amend_submit')` 的 `created_at`；`ORDER BY id DESC LIMIT 1`
  2. `archive.archived_at`
  3. 该档案 `archive_version` 最新一条的 `created_at`
- `only_changed=False` 保留**全量**（排查 / 兼容用），默认 true。

> ⚠️ **口径实证**：`request_amend` 实际写的是 `action="amend_draft"`（`archive_service.py:2753-2761`），
> 而 `_settle_amend_products()`（`:2611`）查的是 `"amend_request"` —— **字面量对不上，且全仓已无人写 `amend_request`**
> （phase45 两段式起改 `amend_draft`）。本方案**按实际写入值取**，并把 §7-1 一并修掉。

#### 2.5.2 前端：一张表一块

**文件**：`frontend/src/views/TaskCenterView.vue`

- **配对键 = `form_instance_id`**：原件行（`detail.versions` 中该 id 命中者）↔ 修改后实例（`listArchiveReviewFormInstances` 返回值）。
- **渲染成一张表一块**：块头 `表N 表名`（沿用 `row.instance.form.form_no/name`）+ 左右两栏：
  - 左 = **该表的原件**（`PdfViewer` / `<img>`），票据**按块懒签**（点开该块才 `createVersionPreviewTicket(version.id)`；**不要**一次性签 N 个 ticket）
  - 右 = `FormRenderer`（`:editable="false"`）渲染修改后内容
- **未改的表整块不渲染**（数据源已被 §2.5.1 收窄，前端不再兜一层过滤）。
- **删掉顶部「第 N 张」切换条**（`original-picker`，`:557-571`）：配对后每块自带原件，切换条失去意义；连带删 `reviewOriginalList` / `reviewOriginalActiveId` / `reviewOriginalCurrentId` / `previewOriginalVersion()` 的"全局当前原件"语义（改为**每块自己的**原件状态）。
- 配对不到原件的块（新增材料）→ 原件栏显示「**无原件（新增）**」。
- 保留空态：`review_kind === 'ARCHIVE_EDIT'` → 「没有可比对的新版本表格内容」（`:615-619`）。

### 2.6 学院锁被教研绕过（`maintenance:override` 越权覆盖学院锁定配置）

**来源**：`docs/phase86-override-vs-college-lock.md`（2026-10-07 拍板「方案 B」），方案落档后**一直未实施**；本方案把它并进来一次测过。

#### 2.6.1 放行集合收窄（唯一判据）

**文件**：`backend/app/services/maintenance_chain_service.py` → `_can_override_config()`（`:4883`）

**现状**：

```python
def _can_override_config(principal: Principal) -> bool:
    """学院 / 超管 / override：可以改任何已锁定字段。"""
    return bool(
        principal.is_super
        or {"maintenance:project:dispatch", "maintenance:override"} & set(principal.permissions)
    )
```

`maintenance:override` **同时**授予学院管理员（`bootstrap_data._COLLEGE_ADMIN_PERMISSIONS`）与教研室管理员（`_DEPARTMENT_ADMIN_PERMISSIONS`）→ 教研也命中放行集合 → **学院锁形同虚设**（线上实测：PATCH 200、8 个能力位全 true）。

**改法**：

```python
def _can_override_config(principal: Principal) -> bool:
    """谁能覆盖**学院锁定的配置字段** —— 只认学院与超管（Phase 90 §2.6）。

    2026-10-07：**移除 `maintenance:override`**。该校验的本意是「教研室可越权处理
    **本室维护项**」，而「推翻学院已下发的项目配置」是另一件事；两者共用一个位，
    正是「学院锁了、教研照样能改」的根因。
    """
    return bool(
        principal.is_super
        or "maintenance:project:dispatch" in set(principal.permissions)
    )
```

**两个调用点自动跟随，本轮不新增调用点**：

- `_assert_field_writable()`（`:4895`）→ 教研改已锁字段 → **403**「{字段}已由学院设置，不能修改」；
- `project_config_capabilities()`（`:4962`）→ 教研不再 privileged → 已锁字段 `can_edit_*=false`（前端不再是「自己判」）。

**不动**：`can_administer_maintenance()`（`:451`）那条链继续认 `maintenance:override` —— 教研对**本室维护项**的越权管理动作（延期 / 补交 / 重新开放）不受影响；`CONFIG_LOCKING_SOURCES` 集合不动；`bootstrap_data` 权限授予不动。

#### 2.6.2 连带修复：来源标签与放行集合必须同源（不改就是新 bug）

**文件**：同文件 → `config_source_for_principal()`（`:4874`）

**现状**：`is_super or override → "ADMIN"`。教研也持 override → **教研自己写的**字段被记成 `ADMIN`（∈ `CONFIG_LOCKING_SOURCES`）→ 首次保存即被自己锁死：第二次改同一字段 → 能力位 false + PATCH 403。
这条在 §2.6.1 之前被「教研原本 privileged」掩盖，收窄后**立刻暴露**。同一文件 `:3780-3781` 的既有注释（「教研室自己建的项目…由 `config_source_for_principal` 判定为 `DEPARTMENT` → 不锁」）与 `_write_config_sources` 的 `DEPARTMENT` 不覆盖分支（`:4850`）本就把它当作 DEPARTMENT —— 是**实现与注释反向**，不是新口径。

**改法**：

```python
def config_source_for_principal(principal: Principal) -> str:
    """按操作者身份判定写入来源（Phase 90 §2.6.2：与 `_can_override_config` 同源）。

    - 超管 / 学院（`maintenance:project:dispatch`）→ `ADMIN`（**锁定**来源）；
    - 其余（教研 `maintenance:project:config` / `maintenance:override`）→ `DEPARTMENT`
      （**不锁**）—— 否则教研首次保存就把自己的字段锁死，二次修改 403。
    """
    if principal.is_super or "maintenance:project:dispatch" in set(principal.permissions):
        return "ADMIN"
    return "DEPARTMENT"
```

**影响面**：`config_source_for_principal` 全仓 2 个调用点（`:3791` 学院下发 / 直建、`:5496` 逐人配置），都是「写来源」，无判定分支；学院（有 `project:dispatch`）标签**仍是 `ADMIN`**，前端文案不变。

**存量数据**：历史上由**教研**写入的字段被标成 `ADMIN`（锁定来源）→ 收窄后教研改不动、学院/超管可改。是否回填由用户判断，**本轮不做数据回填**（见 §6 风险 7）。

**测试**（`backend/tests/test_phase69_project_field_config.py`）：

- 新增：教研（`maintenance:project:config` + `maintenance:override`）+ 字段来源 `COLLEGE` → `_assert_field_writable` 抛 403、`project_config_capabilities` 该位 `false`；
- 新增：学院（`maintenance:project:dispatch`）+ 同一锁字段 → 能力位 true；
- 新增：学院留空（无来源）字段 → 能力位 true；
- 改：`test_capabilities_privileged_overrides_flow_gate` 的 principal 由 `maintenance:override` 换成 `maintenance:project:dispatch`（override 不再是特权）；
- 改：`test_source_for_principal` 的 `override → "ADMIN"` 断言 → `override（无 dispatch）→ "DEPARTMENT"`；
- 回归：`maintenance:override` 仍能参与本室维护项的管理动作（`can_administer_maintenance` 用例）。

### 2.7 项目档案「材料版本 / 附件」删除权分级

**口径（与 §2.1 同尺，用户已拍板）**：

| 角色 | 未归档（`draft` / `submitted` / `reviewing`） | 已归档 / 已作废 |
|---|---|---|
| 超管 | 可删 | **直接删**（不要求「修改中」） |
| 学院（`maintenance:project:dispatch` / `data_scope=COLLEGE` 同院） | 可删 | **直接删**（不要求「修改中」） |
| 教研（`maintenance:configure` / `maintenance:override`，本组织范围） | 可删 | **仅 `ARCHIVE_AMEND_DRAFT`「修改中」** |
| 教师（负责人 / 协作人） | **仅本人那份**可删 | **只读，不能删** |

**现状（两端都与「删除权」无关）**：

- 版本删除 `archive_entry_service.can_delete_project_version()`（`:316`）把 超管 / 学院 / 教研 合成一个 `is_admin`（`override|configure` + `_org_scope_ok`）→ **学院删已归档档案的版本也必须先进「修改中」**，与 §2.1 的档案删除分级不一致；
- 附件删除 `delete_archive_attachment()`（`:3080`）闸门是 `can_write_entry()`（**写权**，含「上传」语义），归档态再过 `ensure_archived_edit_write_allowed()` → **学院也被挡**；前端 `ArchiveAttachmentsTab.canDelete()` 项目档案分支读的是 `canUpload && belongsToCurrentEntry(row)`，即**上传闸**（而且 `props.entry` 对项目档案恒为 `null` → 该分支实际**恒 false**）。

#### 2.7.1 后端：学院档 / 教研档（版本）

**文件**：`backend/app/services/archive_entry_service.py`

新增纯函数（**学院档唯一真源**，与 §2.1 `can_delete()` 同口径 + `project:dispatch`）：

```python
def can_delete_project_content_directly(principal: Principal, archive: Any) -> bool:
    """**学院档**（Phase 90 §2.7）：可直接删项目档案内容（版本 / 附件），**不需要审核**。

    超管；学院（`maintenance:project:dispatch`，或 `data_scope=COLLEGE` 且同院）。
    教研 / 教师**不在**本档 —— 教研归档后须「修改中」，教师归档后只读。
    """
    if archive is None:
        return False
    if principal.is_super:
        return True
    if "maintenance:project:dispatch" in set(principal.permissions):
        return True
    return bool(
        principal.data_scope == DataScope.COLLEGE
        and principal.college_id is not None
        and int(principal.college_id) == int(getattr(archive, "college_id", 0) or 0)
    )
```

`can_delete_project_version()` 的 `is_admin` 拆成两档：

```python
college_tier = can_delete_project_content_directly(principal, archive)
dept_tier = bool(
    principal.has_permission(
        "maintenance:override", "maintenance:configure", require_all=False
    )
    and _org_scope_ok(
        principal,
        college_id=getattr(archive, "college_id", None),
        department_id=getattr(archive, "department_id", None),
    )
)
if status in (str(ArchiveStatus.ARCHIVED), str(ArchiveStatus.VOID)):
    return bool(college_tier or (dept_tier and review_kind == _REVIEW_KIND_AMEND_DRAFT))
is_owner = owner_user_id is not None and int(owner_user_id) == int(principal.user_id)
return bool(is_owner or college_tier or dept_tier)
```

需在 `app/models/enums` 的 import 里补 `DataScope`（当前**未导入**本文件）。

`archive_service.delete_version()`（`:3828`）的 403 文案同步：「无权限删除该版本；已归档需先在「修改中」状态下删除（学院 / 超管可直接删）」。

#### 2.7.2 后端：**项目档案**附件删除闸门由「写权」换成「删除权」

**文件**：`backend/app/services/archive_entry_service.py` → `delete_archive_attachment()`（`:3080`）

**换闸门**。⚠️ **只管项目档案** —— 维护档案逐字沿用 `can_write_entry`，否则会改掉 Phase 81
「归档后教师负责人 403 文案」那条**既有契约**（`test_phase81` 明文断言「本人不可直接删除附件」）：

```python
# Phase 90 §2.7.2：**项目档案**闸门由「写权」换成**删除权**（与能力位 `entries[].can_delete`
# ── `_delete_capability` ── **同源**，避免「按钮能点但 403」）；
# **维护档案**逐字沿用写权闸门（用户口径：§2.7 只覆盖项目档案）。
if is_project_archive(archive):
    allowed = can_delete_maintenance_material(principal, item, archive=archive)
else:
    allowed = can_write_entry(principal, item, archive)
if not allowed:
    raise forbidden(
        "无权限删除该附件；已归档材料仅教研/学院管理员可删",
        ErrorCode.PERMISSION_DENIED,
    )
```

归档态 Phase 81 闸门**只对项目档案的学院档跳过**，其余场景逐字保留：

```python
if not (is_project_archive(archive) and can_delete_project_content_directly(principal, archive)):
    ensure_archived_edit_write_allowed(principal, item, archive, action="删除附件")
```

**效果（项目档案）**：学院 / 超管删已归档附件 → 通过；教研未进「修改中」→ 403（沿用 Phase 81
文案「删除附件需提交学院审核」）；教师（负责人）已归档 → 403（由删除权直接拒）；未归档 →
本人那份 / 管理员可删。

**效果（维护档案）**：**零差异** —— 闸门仍是 `can_write_entry`，归档态仍走
`ensure_archived_edit_write_allowed`，403 文案与错误码逐字不变（§6 风险 8）。

#### 2.7.3 后端：能力位与闸门同向（`entries[].can_delete`）

**文件**：同文件 → `_entry_reads()`（`:1850`）

已归档**项目档案**里，学院档与「修改中」申请人之外的 `can_delete` 必须收敛为 `false` —— 否则前端按钮可点、后端 403（Phase 76 教训「能力位必须真装配」）：

```python
def _delete_capability(principal: Principal, item: Any, archive: Any) -> bool:
    """材料删除能力位（Phase 90 §2.7）：项目档案归档后额外要求学院档或「修改中」。"""
    if not can_delete_maintenance_material(principal, item, archive=archive):
        return False
    if not (is_project_archive(archive) and archive_is_archived(archive)):
        return True
    return can_delete_project_content_directly(principal, archive) or being_amended_by(
        principal, archive
    )
```

`_entry_reads` 里 `"can_delete": _delete_capability(principal, item, archive)`。维护档案与未归档档案行为**逐字不变**。

**审计**：两条删除路径（`archive_service.delete_version` / `archive_entry_service.delete_archive_attachment`）本就写 `operation_log`（`OperationType.DELETE`）；本轮**不新写、不改写**，测试里加断言确认仍在。

#### 2.7.4 前端

- `frontend/src/components/ArchiveAttachmentsTab.vue` → `canDelete(row)` 的**项目档案分支**：删掉 `canUpload.value && belongsToCurrentEntry(row)`，改读**删除能力位** `entries[].can_delete`（与维护档案分支**共用**同一个 `canDeleteByEntry` 映射）。为拿到该位，`loadEntries()` 去掉 `!isMaintenance` 早退 —— **维护档案与项目档案都拉材料清单**。
- 成员维度区块（§2.3）下方那张「档案附件（全档案聚合…）」表的副标题去掉「只读」（它现在按能力位给删除入口）。
- `frontend/src/components/ArchiveOutcomeTab.vue` **不动** —— 表格清单的删除入口继续 `v-if="canDeleteVersion"`（`detail.can_delete_version`），**前端不重算规则**。

### 2.10 截止日期变更必须通知「项目人」

**来源**：用户 2026-10-07 实测 —— 「改了截止日期，列表状态还是『待维护』的那些行**没有任何通知**」。
两条配置链**一个漏发、一个全漏**。

#### 2.10.1 (A) 维护档案配置：通知**已写**，但被一个前提挡死

**文件**：`backend/app/services/maintenance_chain_service.py` → `update_assignment()`

**现状**：改截止日期的通知**早就写了**，但被前提 `item.submitted_at is not None` 挡住 ——
只要该行**没提交过内容**（教师端列表状态 = **待维护**），改截止日期**静默无通知**。

**改法**：**去掉 `item.submitted_at is not None`**，只要 `changed_deadline and item is not None` 就发。
「改没改」仍是**后端算的**（`clear_deadline` 分支与 `deadline` 比对，前端不参与），判据本身不动。

**逐字保留**（用户铁律）：

| 项 | 口径 |
|---|---|
| 收件人 | `item.user_id`（该材料归属教师） |
| 文案 | 标题「维护档案截止时间已调整」/ 正文「你负责的维护档案截止时间调整为 {新值}，请留意。」 |
| `dedup_key` | `assign:{assignment_id}:deadline:{时间戳}` —— 允许**同一天多次改各发一条** |
| 通知类型 | `NotificationType.ITEM_DUE` |

- `clear_deadline=true`（改空 → `_deadline_default` 兜底后与旧值比对）**同样走** `changed_deadline`，一并生效。
- ⚠️ **注释必须同步**：该函数 docstring 的「已有提交内容（`submitted_at` 非空）时改截止时间 → 通知维护教师」
  与实现处那句「已有提交内容 → 改截止时间必须通知维护教师（方案 §五.3）」，**要一并改掉** ——
  否则下一个人会把前提加回去。

#### 2.10.2 (B) 项目配置链：**完全没有通知，而且不落库**

**文件**：同文件 → `configure_project()`（`PATCH` / `POST /maintenance/projects/{archive_id}/config` 的服务层）

**现状**：算出的 `deadline`（`payload.deadline` 优先 → 回落 `TaskBatch.deadline` → 再回落 `_deadline_default`）
**只用于新建维护项**（`assignment_create` / `item_create` / `_ensure_project_member_visibility_item` 的 `deadline=`）
—— **既不写回 `TaskBatch.deadline`，也不发任何通知**。

**两个后果**：① 「项目档案 → 配置 → 改截止日期」**没人被通知**；② 改完**刷新即回退**
（`GET /config` 读的是 `TaskBatch.deadline`，新值只活在那些新建的维护项上）。

**改法（两件一起做）**：

**a. 落库**：显式提交的 `deadline` 与批次现值真的不同 → 写回 `TaskBatch.deadline`（同事务，随配置一起提交）。
判据抽成纯函数（**可与闸门判据分别直测**）：

```python
def _project_deadline_needs_write_back(*, project_batch: Any, requested_deadline: Any) -> bool:
    """配置里显式提交的截止日期与批次现值不同 → 需要落库（Phase 90 §2.10-B）。

    刻意**不同于**闸门判据 `_deadline_value_changed`：后者在「批次缺失」时也算「变化」
    （防的是「锁静默失效」）；本判据只问「**有没有可写对象、且值真的变了**」——
    没有批次就没有可写对象。
    """
    if project_batch is None or requested_deadline is None:
        return False
    return requested_deadline != getattr(project_batch, "deadline", None)
```

**b. 通知 + 审计**：变更时给**项目负责人**发通知（与 (A) **共用同一个函数**），
并写一条**项目审计**（`_project_audit(action="config_deadline")`，detail 带 `old_deadline` / `new_deadline`）。

**收件人口径（本轮实现：选项 A —— 任务书口径「先按 A 实现并在文档标注」）**：

| 行类型 | 收件人 |
|---|---|
| 维护档案（(A)） | `item.user_id`（该材料归属教师）—— **逐字保留现状** |
| **项目档案（(B)）** | **`archive.responsible_user_id`（项目负责人）** —— 即「项目人」的字面口径 |

> 选项 B（该行成员 `item.user_id`）与选项 C（两者都发）**未采纳**。用户如改选，
> 只需改 `_notify_deadline_changed` 里的**收件人解析**一处 —— 文案 / 去重 / `dedup_key` 全部共用。

#### 2.10.3 共用通知函数（**唯一真源**，禁止两套文案）

**位置**：`maintenance_chain_service.py`，与 `_maintenance_notice_rows()` / `_project_notice_rows()` 并列。

```python
async def _notify_deadline_changed(
    session: AsyncSession,
    *,
    archive: Any,
    item: Any,
    new_deadline: dt.date | None,
    dedup_key_prefix: str,
) -> int:
    """「截止日期已调整」通知 —— (A)/(B) 两条链**共用同一个函数**（Phase 90 §2.10）。

    - (A) `update_assignment()` → 传 `item`，收件人 = `item.user_id`；
    - (B) `configure_project()` → 传 `archive`、`item=None`，收件人 = `archive.responsible_user_id`。
    收件人**去重**（同一人既是负责人又是成员时只发一条）。
    `dedup_key_prefix` 由调用方给：(A) `assign:{assignment_id}:deadline`、
    (B) `project:{archive_id}:deadline` —— **前缀不同，两条链互不顶掉**；
    末尾时间戳允许「同一天多次改」各发一条。
    """
```

**口径**：

- **文案**：(A) 的既有文案**即**共用模板 —— 两条链**同一份**，杜绝漂移；
- **`old_deadline` 不进通知文案**（「保留既有文案」是硬约束）；变更前后值只进 (B) 的**审计 detail**（§2.10.2-b）；
- **`ref_id`**：传了 `item` 用 `int(item.id)`，否则 `None`（项目档案没有单一材料可指向）。

**不动**：`remind_assignment()` / `cancel_assignment()` / `reassign_assignment()` 的通知（催办 / 撤销 / 改派）
**零改动**；`_project_notice_rows()` 的既有调用点（`update_project()` / `cancel_project()` /
`reassign_project_owner()`）**零改动**。

**前端零改动**：通知列表只渲染后端下发的 `title` / `message`，无新字段、无新端点。

## 3. 接口变更汇总

| 端点 | 变更 |
|---|---|
| `DELETE /archives/{archive_id}` | **契约不变**，仅**判定放宽**（学院：转审核 → 直删）；响应字段与前端文案分歧逻辑不变 |
| `GET /archives/{archive_id}/review-form-instances` | **新增查询参数 `only_changed`（默认 `true`）**；返回体结构不变，只是**条数变少** |
| `DELETE /archives/{archive_id}/versions/{version_id}` | **契约不变**，判定放宽：**学院 / 超管免「修改中」**；未归档口径不变 |
| `DELETE /archive-attachments/{attachment_id}` | **契约不变**；**项目档案**闸门由「写权」→「删除权」（`can_delete_maintenance_material`），归档后学院档免「修改中」；**维护档案闸门逐字不变**（仍 `can_write_entry`） |
| `PATCH /maintenance/projects/{archive_id}/config` | **契约不变**（仍 403 / 200），**判定收窄**（教研 override 改学院已锁字段 → 403；写入来源标签 `ADMIN` 只给超管 / 学院）+ **行为补充**（§2.10-B）：显式提交的 `deadline` 现在**写回 `TaskBatch.deadline`**、给项目负责人发通知、写审计 `config_deadline`（旧口径既不落库也不通知） |
| `PATCH /maintenance/assignments/{assignment_id}` | **契约不变**；**通知前提放宽**（§2.10-A）：未提交过内容（待维护）的行改截止日期**也发**通知；收件人 / 文案 / `dedup_key` 逐字不变 |
| `GET /archives/{archive_id}/entries` | **契约不变**；已归档**项目档案**的 `entries[].can_delete` 收敛（学院档 / 「修改中」申请人以外为 `false`） |
| 其它 | **无新端点、无删端点、无数据库迁移** |

## 4. 测试清单

**后端**（新建 `backend/tests/test_phase90_delete_and_review_scope.py`）：

1. `delete_or_request` 四分支：超管 → `deleted=True`；**学院（COLLEGE 同院）→ `deleted=True`**；教研（DEPARTMENT）→ `review_requested=True` + `review_kind='ARCHIVE_DELETE'`；无审核人 → 兜底 `deleted=True`
2. 维护档案：超管 / 学院 → 直删；**教研 → 400**（phase64 铁律保持）
3. `list_archive_review_instances(only_changed=True)`：只返回 `updated_at > 起始时间` 的实例；`only_changed=False` 返回全量（条数断言）
4. 起始时间三级回落各一条：有 `amend_draft` 记录 / 只有 `archived_at` / 只有 `archive_version`
5. 回归：`_settle_amend_products()` 的 `pending_no` 能取到（§7-1 修正后）
6. **§2.6 字段锁**：教研（`project:config` + `override`）+ 来源 `COLLEGE` → 403 + 能力位 false；学院（`project:dispatch`）→ 能力位 true；学院留空字段 → true；超管 → true
7. **§2.6.2 来源标签**：`config_source_for_principal` 超管 / 学院 → `ADMIN`，教研（override，无 dispatch）→ `DEPARTMENT`；教研写一个未锁字段后**仍可再改**（不自锁）
8. **§2.7 版本删除权**：学院（`project:dispatch`）删**已归档**项目档案版本（**非「修改中」**）→ 通过；教研（`configure`）非「修改中」→ 拒绝、进「修改中」→ 通过；超管 → 通过；教师（负责人）已归档 → 拒绝；未归档：负责人 / 管理员 → 通过、协作人 → 拒绝（回归）
9. **§2.7 附件删除权**：`can_delete_maintenance_material` 承接闸门 + 学院档跳过归档闸门（用桩断言调用分支）；`_delete_capability` 对「已归档项目档案 + 教研未修改中」→ `false`，对「学院」/「修改中申请人」→ `true`，对维护档案 → 与旧口径逐字一致
10. **审计回归**：`delete_version` / `delete_archive_attachment` 仍写 `operation_log`（`OperationType.DELETE`）

**前端**：

11. `TeacherArchiveTabs`：项目档案行**有**「材料 / 提交记录」（→ 抽屉 `content` 页签）、**无**「我的附件」；**源码审查**：本文件 `not.toContain('openUploadMaterial')`、`not.toContain('uploadProjectAttachment')`
12. `ArchiveAttachmentsTab`：项目档案（有表）负责人看全部 / 协作人只看自己；上传调 `uploadProjectAttachment(archiveId, memberId, file)`；删除调 `deleteProjectAttachment`；**档案级表的删除入口读 `entries[].can_delete`**（不再读上传闸）
13. `TaskCenterView` 审核弹窗：只渲染改过的表；每块含原件 + 修改件；**无**「第 N 张」切换条
14. **回归（防误伤）**：`MyMaintenancePanel` / `MaintenanceConfigPanel` / `ArchiveOutcomeTab` 的「上传文件」入口仍可用（`UploadMaterialDialog.vue` 未被删）
15. ⚠️ 登录 `el-table` 坑：表头 / 行在**挂载后下一个 tick** 才渲染 → 读表格的用例必须先 `await nextTick()`（spec 内封装 `ready()`），否则 `wrapper.text()` 为空
16. ⚠️ 源码审查坑：断言「不直连某端点」前**先剥注释**（组件 JSDoc 里会写端点路径）

**§2.10 截止日期变更通知**（新建 `backend/tests/test_phase90_deadline_notice.py`）：

17. (A) `update_assignment` 行为：`submitted_at IS NULL`（待维护）改截止 → **发**通知且收件人 = `item.user_id`；
    `submitted_at` 非空改截止 → 发；**没改**（`deadline` 相同且 `clear_deadline=False`）→ **不发**；
    `clear_deadline=True`（走 `_deadline_default` 兜底）→ 也算变更、**发**
18. (A) 源码审查：`update_assignment` 里**不再有** `submitted_at is not None`（堵「后人把前提加回来」）
19. (B) `_project_deadline_needs_write_back` 纯函数矩阵：批次缺失 → `False`；未提交 → `False`；值相同 → `False`；值不同 → `True`
20. (B) 源码审查：`configure_project` 接上 `_project_deadline_needs_write_back(` + `project_batch.deadline = requested_deadline` + `_notify_deadline_changed(` + `_project_audit(`；`_notify_deadline_changed` 收件人矩阵（`item` 非空 → `item.user_id`；`item=None` → `archive.responsible_user_id`；同一人只一行）；两条链 `dedup_key` 前缀 `assign:` 与 `project:` **不同**
21. 回归：`remind_assignment` / `cancel_assignment` / `reassign_assignment` 的通知与 `dedup_key` 口径**逐字不变**

## 5. 门禁 / 验收

**门禁**（本机沙箱：`npm run` 被拦，直调二进制）：

- 后端：`ruff check app tests` / `mypy app`（**基线 16 errors / 6 files，零新增**）/ `pytest -q`（**9 条 `WinError 1225` 环境红为基线**）
- 前端：`node fe_gate.cjs tsc` / `lint` / `vitest`（**0 failed**）/ `build`

**人工验收（真机）**：

1. 超管删一条已归档档案 → **立刻消失**，且不产生 `review_record`
2. 学院（同院）同口径 → **立刻消失**
3. 教研删 → 提示「已提交删除审核」，档案转 `submitted + ARCHIVE_DELETE`
4. 教师端「我的档案」项目档案行：操作列 = `材料 / 提交记录 · 提交/标记完成 · 查看`，**无**「我的附件」；点「材料 / 提交记录」→ 详情抽屉落**材料清单**
5. 详情抽屉「附件」页签：**能看到并上传自己的附件**；负责人能看到**全部成员**的附件
6. 表名列「上传文件」= 灰字，**点不动**
7. 归档后改**一张**表 → 提交审核 → 审核弹窗**只出现那一张**，且**原件 / 修改件并排**；其余表不显示
8. 教研拉 `GET /maintenance/projects/{id}/config` → 学院设过的字段 `can_edit_*=false`；直调 `PATCH` 改 `deadline` → **403**「截止日期已由学院设置，不能修改」；学院 / 超管同字段 → **200**
9. 已归档项目档案（**非**「修改中」）：教研直调 `DELETE .../versions/{id}` → 403；学院 → 200；教师（负责人）→ 403。点「修改」进「修改中」后教研 → 200
10. 「目前维护中的档案」把一条**待维护**（未提交过内容）的行改截止日期 → 该教师**收到**站内通知（改造前静默无通知）；同一天再改一次 → **再收一条**
11. 项目档案「配置」里改截止日期 → 保存后**刷新仍是新值**（旧口径会回退），项目负责人**收到**通知，审计流水出现 `config_deadline`（带 old / new）

## 6. 风险 / 不做

| 项 | 说明 |
|---|---|
| **风险 1（最高）** | §2.2 删「我的附件」**必须先落 §2.3**，否则有表型项目档案的协作人**丢附件上传入口**。顺序：**§2.3 → §2.2** |
| 风险 2 | `updated_at > 起始时间` 是**启发式**：改了又改回原样也算「改过」（会显示，但两侧内容相同）。字段级精确 diff 需存快照（方案 B，本轮未采纳） |
| 风险 3 | 学院直删档案后**不再有审核留痕** → 依赖 `operation_log`（`delete_archive` 已写审计）。验收第 2 条要顺带确认审计仍在 |
| 风险 4 | 「我的附件」在 `MyMaintenancePanel.vue`（学院 / 教研）**仍在用**（phase87 §2.4 明确「详情抽屉暂不覆盖该通道」）→ 本轮**只动教师端**，两处口径**会短暂不一致**，在此登记 |
| 风险 5 | 删除 §2.5 的「第 N 张」切换条后，**原件不能整档翻页**了（按表看）——这是配对渲染的必然结果，属预期 |
| 风险 6 | §2.6 落地后教研端会有「以前能改、现在置灰 / 403」的观感变化 → **属预期修复**，发布说明必须写清（phase86 §7 风险 3） |
| 风险 7 | **存量数据**：历史上由**教研**写入的项目字段被标成 `ADMIN`（锁定来源）→ 收窄后教研改不动、学院 / 超管可改。**本轮不做数据回填**，需要时单独跑一条 SQL / 脚本并按档案逐条确认 |
| 风险 8 | §2.7.2 **只对项目档案**换闸门（写权 → 删除权）；**维护档案逐字保留 `can_write_entry`** → 维护档案**零行为差异**（含归档态教师负责人的 403 文案 / 错误码，Phase 81 契约不动）。项目档案本身不使用 `lifecycle_status=closed`，故「closed + 未归档 + 本人」这一格虽由拒改放、实际不可达 |
| 风险 9 | §2.10-A 去掉 `submitted_at` 前提后，**待维护行改截止也发通知**；同一天改 N 次 → N 条（`dedup_key` 带时间戳，**刻意不去重**），属预期 |
| 风险 10 | §2.10-B 落库后，`_sync_project_config_status()` 读到的 `batch.deadline` 是新值 → 「截止日期已配」判定随之变化（更准确）；存量未落库的历史值**不回填** |
| 不做 | 不新建 `archive_amend_snapshot` 表；不做字段级 diff；不改 `bootstrap_data` 权限授予；不动 `MyMaintenancePanel`；不改 `CONFIG_LOCKING_SOURCES`；**维护档案的归档后删除口径不变**（§2.7 只覆盖项目档案）；**不动**催办 / 撤销 / 改派 / 项目更新四条既有通知 |

## 7. 顺带发现（**非本轮产生**，建议一并修）

1. **`_settle_amend_products()` 的 action 字面量是死查询**：查 `ReviewRecord.action == "amend_request"`（`archive_service.py:2611`），但 `request_amend` 写的是 `action="amend_draft"`（`:2756`），且**全仓已无人写 `amend_request`**（phase45 两段式起）。
   **后果**：`pending_no` 永远 `None` → ① 「修改申请随带新文件」通过审核后 `archive.current_version_id` **不会指向新版本**；② `elif pending_no is None and edit_pdf_dirty` 分支会**误命中**（本该走"用 pending 版本"的路径却去重生成 PDF）。
   **修法**：把 `:2611` 的字面量改成 `"amend_draft"`（**不采纳**「改 OR 匹配两者」—— 全仓已无人写 `amend_request`），并加断言测试（§4-5）。`backend/tests/test_phase37_archive_code.py:105` 那条针对旧字面量的断言要一并复核。
2. `delete_or_request()` 的 docstring（`:3196-3201`）与注释（`:3198`）描述的是**改造前**的行为（"学院管理员由超管审核"），落地 §2.1 后必须同步，否则是下一个「文档与代码反向」的坑。
3. **`config_source_for_principal` 的 `override → ADMIN` 与自己的注释反向**（`:3780-3781` 说教研的项目「判定为 `DEPARTMENT` → 不锁」，实现却给 `ADMIN`）→ 已并入 §2.6.2 修复。

## 8. 实施顺序（给 agent 的执行序）

1. 后端：§2.1 删除分级 + docstring 同步
2. 后端：§2.6 学院锁收窄（§2.6.1 + §2.6.2 来源标签同源）
3. 后端：§2.7 删除权分级（§2.7.1~§2.7.3）+ §2.5.1 `only_changed` 过滤 + §7-1 `amend_draft` 修正
4. 前端：§2.3 附件页签补项目档案成员通道（**必须先于 §2.2**）
5. 前端：§2.2 操作列对齐 + 删「我的附件」
6. 前端：§2.4「上传文件」改不可点 + §2.5.2 审核弹窗配对渲染 + §2.7.4 删除入口读能力位
7. 文档：`docs/frontend.md`（§2.6 那行标「已被 phase90 推翻」）、`docs/api.md`（`only_changed` 参数 + 两级删除分级）、`docs/phase86-override-vs-college-lock.md`（状态改「已实施（见 phase90 §2.6）」）
8. 后端：§2.10 截止变更通知 + 项目配置截止落库（两条链共用 `_notify_deadline_changed`）
9. 门禁全绿后**停下汇报，不部署**

## 9. 实施记录（2026-10-07）

**状态**：§2.1~§2.7 + §2.10 **代码 + 测试全部落地**，门禁全绿；**未部署**，待 §5 人工验收。

### 9.1 逐项落点

| 项 | 落点 | 说明 |
|---|---|---|
| §2.1 档案删除分级 | `archive_service.delete_or_request()` | 直删判据换成 `can_delete()`；维护档案非学院档仍 400；docstring 同步 |
| §2.2 教师端操作列对齐 | `TeacherArchiveTabs.vue` | 项目档案行也给「材料 / 提交记录」（同一个 `openMaterialTab`）；「我的附件」弹窗整块下线 |
| §2.3 附件页签成员维度 | `ArchiveAttachmentsTab.vue` | 项目档案（有表）走 `listProjectAttachments` / `uploadProjectAttachment` / `deleteProjectAttachment`；`memberId` 只从后端拿 |
| §2.4 表名列不可点 | `TeacherArchiveTabs.vue` | 改 `<span class="form-hint">上传文件</span>`；`UploadMaterialDialog` 的 import / 弹窗 / 状态全删（**组件本身保留**） |
| §2.5 审核只列改过的表 | `form_service.list_archive_review_instances(only_changed=True)` + `TaskCenterView.vue` | 起始时间三级回落；前端按 `form_instance_id` 配对成「一张表一块」；「第 N 张」切换条删除 |
| §2.6 学院锁收窄 | `maintenance_chain_service.py` | `_can_override_config` 只留 `is_super` + `maintenance:project:dispatch` |
| §2.6.2 来源标签同源 | 同文件 `config_source_for_principal()` | 教研（override 无 dispatch）→ `DEPARTMENT`，不再「首次保存自锁」 |
| §2.7.1 版本删除两档 | `archive_entry_service.can_delete_project_version()` | 新增 `can_delete_project_content_directly()`（学院档唯一真源）+ `college_tier` / `dept_tier` |
| §2.7.2 附件删除闸门 | `archive_entry_service.delete_archive_attachment()` | **只对项目档案**换删除权；维护档案逐字沿用 `can_write_entry` |
| §2.7.3 能力位同向 | `archive_entry_service._delete_capability()` → `_entry_reads()` | 已归档项目档案收敛：学院档 / 「修改中」申请人以外 `can_delete=false` |
| §2.7.4 前端删除入口 | `ArchiveAttachmentsTab.vue` | `canDelete(row)` 读 `entries[].can_delete`；`loadEntries()` 项目档案也拉材料清单 |
| §7-1 `amend_request` 死查询 | `archive_service._settle_amend_products()` | 字面量改 `amend_draft`（实际写入值） |
| §2.10-A 通知前提放宽 | `maintenance_chain_service.update_assignment()` | 去掉 `item.submitted_at is not None`；收件人 / 文案 / `dedup_key` 逐字保留；docstring 与实现处注释同步改掉 |
| §2.10-B 项目截止落库 + 通知 | 同文件 `configure_project()` | 新增 `_project_deadline_needs_write_back()`；变更时写回 `TaskBatch.deadline` + `_project_audit(action="config_deadline")` + `_notify_deadline_changed()` |
| §2.10 共用通知函数 | 同文件 `_notify_deadline_changed()` | (A)/(B) **唯一真源**；收件人 = `item.user_id` / `archive.responsible_user_id`（选项 A），同一人去重 |

**本轮修正（防「文档与代码反向」）**：§2.7.2 的附件闸门改为**项目档案专属** —— 若全局替换，
会改掉 Phase 81「归档后教师负责人 403 文案」这条既有契约（`test_phase81` 明文断言）；
§6 风险 8 相应改为「维护档案**零行为差异**」（原写的「closed 那一格」在新口径下不可达）。

### 9.2 门禁结果（本机沙箱，`npm run` 被拦 → 直调二进制）

| 门禁 | 结果 |
|---|---|
| `ruff check app tests` | **All checks passed** |
| `mypy app` | **16 errors / 6 files** = 既有基线，**零新增**（`archive_entry_service.py` / `maintenance_chain_service.py` 均在报错名单之外） |
| `pytest -q -p no:warnings` | **1183 passed / 9 failed / 10 skipped**（§2.10 新增 10 例；**连跑两次结果一致**） —— 9 条全是本机无 PG 的 `WinError 1225` 环境红（基线）；结尾 `SAFE_DELETE_BULK_CONFIRM_REQUIRED` + atexit `SystemExit(1)` 是沙箱临时目录清理噪音 |
| 前端 `tsc` | **exit=0** |
| 前端 `lint` | **exit=0** |
| 前端 `vitest` | **60 files / 463 tests 全绿**（0 failed） |
| 前端 `build` | **`BUILD_OK chunks=46`**（`emptyOutDir:false`；pdfjs `Use of eval` 为存量噪音） |

⚠️ 本机**无 PostgreSQL** → 需真机 DB 的分支（§4-1/3/4/5/8/9/10）由桩测 + §5 人工验收覆盖。

### 9.3 未做 / 未覆盖

- **未部署**（用户口径：门禁全绿后停下汇报）。
- 存量数据**不回填**（§6 风险 7：历史上教研写入却被标 `ADMIN` 的字段）。
- **非成员管理员（如学院）打开项目档案的实例仍 403** —— 本轮只放开**项目成员**（phase82 §8 遗留，需单独立项）。
- §4-13（审核弹窗配对渲染）**无独立 spec**：`TaskCenterView` 无 spec 文件，靠源码审查 + 人工验收第 7 条覆盖。
- **§2.10-B 的「`TaskBatch.deadline` 真实落库」本机无 PG → 未跑**：由纯函数矩阵（§4-19）+ 源码审查（§4-20）+ 人工验收第 11 条三重覆盖。
- **编号说明**：任务书引用的 §2.8 / §2.9 在本文档**不存在**（本节之前本文档最大小节为 §2.7）；§2.10 的「通知写法」直接复用既有 `_notify_users()` / `_maintenance_notice_rows()`，不另立一节。

### 9.4 §2.10 的四处刻意选择（与任务书字面的偏差，逐条给理由）

1. **收件人口径按「选项 A」落地** —— 任务书原文是「先按 A 实现并在文档标注」。项目档案一律发给 `archive.responsible_user_id`（项目负责人）；用户如改选 B（该行成员）或 C（两者都发），**只需改 `_notify_deadline_changed()` 的收件人解析一处**（文案 / 去重 / `dedup_key` 全部共用）。
2. **共用函数签名不含 `old_deadline`**（任务书建议里有）—— 因为「**保留既有文案**」是同一份任务书的硬约束，而 (A) 的既有正文只有新值；把旧值塞进文案 = 改掉 Phase 49 的文案。旧值只进 (B) 的**审计 detail**（任务书对审计的要求就是 old / new）。
3. **§2.10-B 的落库判据刻意不复用闸门判据 `_deadline_value_changed()`** —— 后者在「批次缺失」时也算「变化」（防的是**学院锁静默失效**）；落库只问「**有没有可写对象、且值真的变了**」。两者语义不同，复用会让「没有批次」也进入通知分支（而通知的是一条从未落库的值）。
4. **顺带收口两处未闭合措辞**：§2.3 的「改法（二选一，推荐 a）」→「改法（落地 (a)）」、(b) 标 **不采纳**；§7-1 的「（或改 OR 匹配两者）」→ 标 **不采纳**。文档里「二选一 / 待确认」现已为 **0** 次。
