# Phase 96：建档 → 直进详情 → 详情页内完成 → 提交；未提交即不留记录（甲方案）

状态：已实施（2026-10-08，**未部署**，待验收）
上游口径：交办正文（甲方案定稿）
行尾：本文件 LF

---

## §0 口径（已定稿，写死）

1. 建档成功 → **直接打开该档案详情抽屉**（不跳填报页、不回列表）。
2. 建档弹窗加「**要表格 / 不要表格**」两态单选：
   - **要表格（默认）**：必选 主题 + 表格 + 学期 → 建「有表项目档案」；
   - **不要表格**：隐藏 主题 / 表格 / 学期，**改选「栏目」（必选）** → 建「无表项目档案」
     （`archive_mode=ATTACHMENT_ONLY`、无 `form_id`）。
3. 详情页内完成：
   - 有表 →「材料清单」→「+ 新增材料」（自动绑定建档所选表）→「修改」→ 填报 → 保存；
   - 无表 →「材料清单」右上「上传文件」（上传即建 `form_id=NULL` 材料）。
4. 详情右上主操作 =「查看内容」。
5. 提交文案按审核配置切（**仅教研**）：
   - 有审核配置 →「提交审核档案」；无 → 「提交档案」；
   - 判据沿用 `ArchivesView` 既有的 `fetchMyReviewers('ARCHIVE').has_reviewer`；
     后端提交时再终判。学院 / 超管 / 教师沿用现有口径（「提交项目」）。
6. 关闭详情时若**从未提交过** → 弹确认（文案见 §3）；确认后 → **物理删该档案（不留记录）**。
7. **已提交过 → 不提示、不删**。

---

## §0.1 实施前实测更正（两处，均经用户确认后定稿）

交办正文有两条与现存代码冲突，开工前已实测定位并交出选择，用户裁定如下（其余条款照原文实施）。

### 更正 1：「不要表格」必须仍选一个「栏目」（用户裁定：保留栏目下拉）

- **实测事实**：`POST /archives` 端点上 `category_id` 是**必填**（`archives.py` 的 `category_id: int = Form(..., ge=1)`）；
  `archive.category_id` 是 **NOT NULL**（`models/archive.py`）；`bootstrap_data` **没有**「未分类 / 其他」默认栏目；
  `archive_service.resolve_category_for_form(session, None)` 直接 **400「请选择档案栏目」**。
- **冲突点**：正文说「不要表格 → 隐藏 主题 + 表格 + 学期」，而前端的 `form.category_id` **只**由所选表格
  带出（`ArchivesView.vue` 的 `onFormSelect`：`if (picked?.category_id) form.category_id = picked.category_id`）
  → 三项一隐藏，栏目即为空 → 建档**必然 422**。
- **定稿**：「不要表格」时隐藏 主题 / 表格 / 学期，**改为显示一个「栏目」下拉（必选）**，用它填 `category_id`。
  表格与学期照旧隐藏。理由：归档数据的 `category_id` 是 NOT NULL 事实约束，栏位不可缺；
  保留一个栏目下拉是**不改表结构、不 seed 存量数据、不动 `bootstrap_data`** 的最小解。
- **连带实现**：端点新增 `archive_mode` 表单参数并透传服务层（现状端点**完全不接收** `archive_mode`，
  故「走 ATTACHMENT_ONLY」这句在代码上原本无法表达）。

### 更正 2：丢弃权范围（用户裁定：建档人皆可）

- **实测事实**：教师也用同一个「上传档案」弹窗建档（`ArchivesView.vue` 的 `isTeacher` 分支），
  故 §0-6「关闭详情时若从未提交过 → 弹确认 → 物理删」若不限角色，就与 §4「教师不经此入口」冲突。
- **定稿**：**凡能建档的角色（超管 / 学院 / 教研 / 教师）都可丢弃「自己创建的、从未提交过的」草稿**；
  删除**他人**的草稿一律拒绝。超管额外可丢弃任意草稿。教师不再被特殊排除。

---

## §1 建档弹窗（`frontend/src/views/ArchivesView.vue`）

### §1.1 表单模型

- 新增 `form.has_form = ref(true)`（默认要表格），语义：`true` = 有表项目档案；`false` = 无表项目档案。
- `form.category_id`、`form.form_id`、`form.term` 复用现有字段，不新增同类字段。

### §1.2 UI（在「档案类型(项目档案)」下方插入一行）

```
档案类型：[项目档案]
建档方式：◉ 要表格   ○ 不要表格      ← 新增
```

- **要表格**：显示「先选主题 / 选择表格 / 学期」三项（现状不动），且 **主题 + 表格 + 学期 必选**。
- **不要表格**：隐藏上述三项；显示「栏目」下拉（必选，数据源 = 既有 `categories` 栏目树）。

### §1.3 提交校验（`submitUpload`）

```
if (form.has_form !== false) {
  if (!form.form_id) → 「请选择表格」
  if (!form.category_id) → 「所选表格未绑定档案栏目…」（现状文案）
} else {
  if (!form.category_id) → 「请选择栏目」
}
再校验 名称 / 学院 / 负责人（现状不动）
```

### §1.4 建档入参

- **要表格**：`form_id = form.form_id`、`term = form.term`、`archive_mode` 不传（沿用库默认）。
- **不要表格**：`form_id` 不传、`term` 不传、`archive_mode = 'ATTACHMENT_ONLY'`。
- 两种情况都传 `category_id`（有表由表格带出，无表由栏目下拉提供）。

---

## §2 建档成功 → 直开详情（`ArchivesView.vue`）

- `createArchive` 返回体 `ArchiveCreated.archive_id`（既有类型）。
- 改法：拿到 `archive_id` 后 → `uploadVisible = false` → `ElMessage.success('已建档')`
  → `await load()` → `await openDetailById(id)`（**复用**既有 `openDetailById`）。
- **不新增组件 / 不新增路由**：`openDetailById` 与 `<ArchiveDetailDrawer>`（根级）都是现成的。

---

## §3 退出提示（`ArchiveDetailDrawer.vue` + `ArchivesView.vue`）

> ⚠️ **2026-10-16 状态更新**：本节口径曾被**有意关掉**（`ArchivesView.onDrawerBeforeClose` 直接 `done()`，
> 且有守卫钉着「不许调 `discardDraftArchive`」），**当日已按用户裁决恢复** —— 见
> [phase133](phase133-discard-draft-on-close.md)。本节 §3.2 的文案与 §3.3 的行为**仍然是现行口径**。

### §3.1 触发判据

关闭详情抽屉时，**后端能力位** `detail.can_discard_draft === true` 才弹确认。

> 说明：正文 §3 写「`status==='draft'` 且 `submitted_at` 为空 且 无 submit 版本」。
> 其中「无 submit 版本」需要跨表查询（`archive_revision.change_type='submit'`），详情返回体里没有该字段；
> 且本项目既有约定是「能力位后端下发、前端只读不重算」（见 `ArchiveDetail` 类型注释）。
> 故**把三条判据收敛为后端能力位 `can_discard_draft`**（与 §4 的 `_can_discard_draft` **同一真源**），
> 前端只读该位。此为实现细化，判据本身与正文一致。

### §3.2 文案（写死）

- 标题：`档案尚未提交`
- 正文：`这份档案还没有提交。离开后它不会被保存，也不会留下任何记录。确定要离开吗？`
- 按钮：`confirmButtonText = '放弃并离开'`、`cancelButtonText = '继续填写'`、`type = 'warning'`

### §3.3 行为

- 确认 → `await discardDraftArchive(id)` → 关抽屉；
- 取消 → 留在页内。

### §3.4 实现（关闭钩子）

- `ArchiveDetailDrawer` 新增 **可选 prop** `beforeClose?: (done: () => void, canDiscardDraft: boolean) => void`，
  接到 `el-drawer` 的 `:before-close`；未传时直接 `done()`（现状行为零变化）。
- `ArchivesView` 传入该 prop：抽屉把 `detail.can_discard_draft` 一并回传，父级据此弹确认框，
  确认后调接口再 `done()`（不确认则**不调 `done()`** → 抽屉不关）。

---

## §4 「未提交即不留记录」——甲方案（后端）

### §4.1 不与软删混用

- **不复用** `DELETE /archives/{id}`（软删、留记录、可恢复）；
- **不放宽** `archive:purge` 权限码。

### §4.2 新增内部路径（`backend/app/services/archive_service.py`）

```
async def discard_draft_archive(
    session: AsyncSession, *, principal: Principal, archive_id: int, meta: dict[str, Any]
) -> ArchiveDiscardResult
```

### §4.3 护栏（纯函数 + 异步包装）

- **纯函数（可直接单测矩阵）**：
  ```
  def _discard_guard_reason(
      archive: Any, *, has_version: bool, has_submit_revision: bool
  ) -> str | None
  ```
  三条护栏，任一不满足即返回原因串，全部满足返回 `None`：
  1. `status == 'draft'`；不成立时的文案为「该档案已提交、已归档，不能舍弃」；
  2. `has_version is False`（无 `archive_version`）；
  3. `has_submit_revision is False`（无 `change_type='submit'` 的 `archive_revision`）。
- **异步包装（查两次库后调纯函数）**：
  ```
  async def _can_discard_draft(session, principal, archive) -> bool
  ```
  先过**权限**：`is_super` 成立 → 放行；`uploader_id == principal.user_id`（建档人本人）→ 放行；其余 → 拒绝。再 `async with` 查
  `has_version` / `has_submit_revision`，最后交给纯函数。

**护栏不满足 → `400`，文案 `该档案已提交、已归档，不能舍弃`**（`ErrorCode.INVALID_PARAMETER`）。

### §4.4 清理顺序（复用既有真删实现）

材料 → 实例 → 附件 → 归档 PDF → 原文件 → 删 `archive` 行：

1. 取该档案全部材料（`maintenance_item.archive_id == archive.id`，含已作废），
   逐条调 **既有** `archive_entry_service._hard_delete_material`（级联 revision / 版本 / 附件 /
   实例 / PDF / 物理文件），`write_audit=False` 以免产生 N 条「材料删除」审计；
2. 兜底清理未被材料覆盖的档案级对象（遗留实例 / 附件 / 版本 / 视图授权 / 成员 / 成员附件）；
3. 物理文件删除；
4. 删 `archive` 行（`archive_member` / `archive_revision` / `archive_form_instance` /
   `review_record` 等下游为 `ondelete=CASCADE`；`maintenance_item.archive_id` 是 `SET NULL`，
   故**材料必须先删**，不然会被置空成孤儿）。

### §4.5 审计

写 `operation_log`：`operation_type=DELETE`，`detail` 含
`action='discard_draft_archive'` / `archive_no` / `materials` / `files_removed`。

### §4.6 端点与前端

- 端点：`POST /archives/{archive_id}/discard-draft`，`response_model` 用既有成功信封。
- 前端：`api/archives.ts` 新增 `discardDraftArchive(archiveId): Promise<ArchiveDiscardResult>`。

### §4.7 能力位 `can_discard_draft`

- ① schema：`ArchiveDetail.can_discard_draft: bool`；
- ② 装配：`_archive_capabilities()` 返回该位（与 `_can_discard_draft` **同一真源**）；
- ③ `get_archive` 经 `model_copy(update=capabilities)` 合并（既有链路，无需改）；
- ④ 前端类型：`ArchiveDetail.can_discard_draft?: boolean`。

---

## §5 测试清单

### §5.1 后端（新建 `backend/tests/test_phase96_draft_discard.py`）

| # | 用例 | 断言 |
|---|---|---|
| 1 | `_discard_guard_reason` 全矩阵 | draft + 无版本 + 无 submit 版本 → `None`；另有任一不满足 → 非 `None` |
| 2 | 超管丢弃自己的草稿 | 真删；材料 / 实例 / 附件 / PDF / 版本 / 文件全清；返回计数正确 |
| 3 | 建档人（非超管）丢弃自己的草稿 | 放行（§0.1 更正 2） |
| 4 | 非建档人丢弃他人草稿 | **403**（`DATA_SCOPE_DENIED`） |
| 5 | 直调 discard 对**已提交**档案 | **400**「该档案已提交、已归档，不能舍弃」 |
| 6 | 直调 discard 对**已归档**档案 | **400**（同上） |
| 7 | 直调 discard 对**有 submit 版本**的草稿 | **400**（护栏 3） |
| 8 | 审计 | `operation_log` 一条 `DELETE` + `detail.action='discard_draft_archive'` |
| 9 | 能力位装配回归 | `_archive_capabilities()` 输出**真的含** `can_discard_draft` |
| 10 | 无表建档 | `archive_mode='ATTACHMENT_ONLY'` + `form_id is None` + 不抛「请选择表格」 |

### §5.2 前端（新建 `frontend/src/phase96*.spec.ts`）

| # | 用例 |
|---|---|
| 1 | 要表格 + 选表 → 建档成功 + **直开详情**（`openDetailById` 被调、`uploadVisible` 归 false） |
| 2 | 要表格但没选表 → 阻断（提示「请选择表格」）且**不建档** |
| 3 | 不要表格 + 未选栏目 → 阻断（提示「请选择栏目」）且**不建档** |
| 4 | 不要表格 + 选栏目 → 建档入参 `archive_mode='ATTACHMENT_ONLY'`、无 `form_id` |
| 5 | 教研 + 有审核配置 → 主操作文案「提交审核档案」；无 → 「提交档案」 |
| 6 | 非教研（学院 / 超管）→ 文案仍为「提交项目」 |
| 7 | 未提交（`can_discard_draft=true`）关闭 → 弹确认；「继续填写」留页；「放弃并离开」调 `discardDraftArchive` 并关闭 |
| 8 | 已提交（`can_discard_draft=false`）关闭 → **不弹**、正常关闭 |

---

## §6 门禁

- 后端：`ruff check app tests scripts` / `mypy app`（基线 **16 errors / 6 files**）/ `pytest -q`（基线 **9 条 WinError 1225**）；
- 前端：`node fe_gate.cjs`（tsc + lint + vitest）+ `vite build`；
- **全绿后停下汇报，不部署**（部署由用户执行）。

---

## §7 硬约束

- 无迁移、不新建表、不改 `bootstrap_data` 权限授予；
- **discard 必须有护栏**：仅「从未提交过的 draft」，其余 400；
- 判据复用同一族；改前读原文用精确锚点；源码审查 spec 先剥注释；`el-table` spec 先 `await nextTick()`；
- 本文档不得出现交办 §7 列出的四个禁用词（自检口径：四串计数均为 0）。

---

## §8 实施记录

### §8.1 落点表

| 文件 | 改动 |
|---|---|
| `backend/app/services/archive_service.py` | `_discard_guard_reason` / `_can_discard_draft` / `discard_draft_archive`；`create_archive` 放行 ATTACHMENT_ONLY 无表路径；`_archive_capabilities` 增 `can_discard_draft` |
| `backend/app/schemas/archives.py` | `ArchiveDetail.can_discard_draft`；`ArchiveDiscardResult` |
| `backend/app/api/v1/endpoints/archives.py` | `POST /archives` 增 `archive_mode` 表单参数；新增 `POST /archives/{archive_id}/discard-draft` |
| `backend/app/services/archive_entry_service.py` | `_hard_delete_material` 增 `write_audit` 开关 |
| `frontend/src/api/archives.ts` | `discardDraftArchive`；`ArchiveDiscardResult`；`ArchiveDetail.can_discard_draft` |
| `frontend/src/views/ArchivesView.vue` | §1 建档方式单选 + 栏目下拉 + 校验分流；§2 建档后直开详情；§3 关闭确认 |
| `frontend/src/components/ArchiveDetailDrawer.vue` | `beforeClose` prop（未传时行为不变）；教研提交文案 |
| `frontend/src/utils/archiveActions.ts` | 主操作支持「教研 + 审核配置」两档文案 |

### §8.2 门禁实测

**后端**（`backend/`，venv `backend/.venv/Scripts/python.exe`）

| 步骤 | 命令 | 结果 |
|---|---|---|
| ruff | `python -m ruff check app tests` | ✅ `All checks passed!` |
| mypy | `python -m mypy app` | ✅ 与基线一致：**16 errors / 6 files**（`system_config_repository` 1、`system_config_service` 1、`task_service` 6、`archive_service` 2、`form_pdf_service` 3、`review_grants` 3 —— 全为既有问题，**本轮未新增**） |
| pytest（Phase 96 专测） | `pytest tests/test_phase96_draft_discard.py -v` | ✅ **26 passed**（护栏纯函数矩阵 7、权限与能力位 5、端到端 4、能力位装配 2、无表建档放行 3 + 守住旧闸 3） |
| pytest（受影响旧契约） | `pytest tests/test_phase92_manual_upload.py tests/test_phase96_draft_discard.py` | ✅ **33 passed**（phase92 的 `test_source_gate_order` 已按 §0-2 更新，见 §8.3） |
| pytest（全量） | `pytest -q` | ⚠️ **9 failed / 1382 passed / 10 skipped** —— 9 条失败**全为基线 `WinError 1225`**（本机无 PostgreSQL，连接被拒）：`test_archives` 1、`test_logs` 4、`test_organization` 2、`test_tasks` 1、`test_users_roles` 1。**相较开工基线 9 条未新增** |

**前端**（`frontend/`，`node fe_gate.cjs all` —— 直调二进制，绕开被安全策略拦截的 `npm run`）

| 步骤 | 结果 |
|---|---|
| tsc（`vue-tsc --noEmit`） | ✅ `exit=0` |
| eslint | ✅ `exit=0` |
| vitest | ✅ **67 files / 563 tests passed**（新增 `src/phase96DraftDiscard.spec.ts` 22 例） |

**§4 护栏「对已提交档案返回 400」实测**（直调 `archive_service.discard_draft_archive`，身份 = 建档人本人）：

```
ErrorCode.INVALID_PARAMETER = 40001
status=submitted（已提交）        -> BusinessError code=40001 message='该档案已提交、已归档，不能舍弃' 已删材料/档案=[]
status=archived（已归档）         -> BusinessError code=40001 message='该档案已提交、已归档，不能舍弃' 已删材料/档案=[]
status=rejected（已退回）         -> BusinessError code=40001 message='该档案已提交、已归档，不能舍弃' 已删材料/档案=[]
status=draft 但有 submit 版本     -> BusinessError code=40001 message='该档案已提交、已归档，不能舍弃' 已删材料/档案=[]
status=draft 但有 archive_version -> BusinessError code=40001 message='该档案已提交、已归档，不能舍弃' 已删材料/档案=[]
```

> 端点层同源：`POST /archives/{archive_id}/discard-draft` 内 `raise bad_request(reason, ErrorCode.INVALID_PARAMETER)` → HTTP **400**（`40001`）；非建档人走 **403**（`DATA_SCOPE_DENIED`）。两者分开报，前端才给得出准确提示。

**端点计数**（`docs/api.md` §3 口径，按 `app.routes` 实测）：Archives **39**（+1 `discard-draft`）/ 合计 **266**；顺带纠正 Archive Forms `22 → 21`（详见 `docs/api.md` §3 的 Phase 96 复核条）。

### §8.3 偏差

1. **「合计 266 → 267」的预期不成立 —— 实测合计仍为 266。**
   按「Archives 38→39 则合计 +1」推算应为 267；按桶重算后发现旧表 `Archive Forms` 行写 **22**、实际只有 **21**（`backend/app/api/v1/endpoints/forms.py` 21 条路由装饰器，脚本同数）。本轮 Archives **+1** 与 Archive Forms **−1** 相抵，**合计仍 266**。已在 `docs/api.md` §3 加「Phase 96 复核」条并修正该行。
2. **§0-2「不要表格」与既有「必须选表」闸冲突（开工前实测定位，已征得用户裁定）。**
   详见 §0.1 更正 1：保留「栏目」下拉（`archive.category_id` 为 NOT NULL）；服务层闸门由 `if file is None and form_id is None and not allow_plain:` 改为 `... and not attachment_only:`，**仅** ATTACHMENT_ONLY 通道放行。
3. **两条旧契约随 §0 / §2 有意变更，已同步更新（否则套件永不可能绿）：**
   - 后端 `tests/test_phase92_manual_upload.py::test_source_gate_order` —— 断言更新为含 `and not attachment_only` 的新闸门，并补断言归一语句 `attachment_only = requested_mode == "ATTACHMENT_ONLY"`；
   - 前端 `src/phase92ManualUpload.spec.ts` —— ①「建档成功 → 回列表 + 提示」改为「建档成功 → **直开详情**（`await openDetailById(created.archive_id)`）」；②`form_id: form.form_id,` 改为 `form_id: hasForm ? form.form_id : undefined,`。两处均加 Phase 96 注释说明取代关系。
4. **§4.4 清理复用 `_hard_delete_material`，新增 `write_audit: bool = True` 开关。**
   丢弃草稿时批量真删材料**不**逐条写材料级审计，只写**一条**档案级 `detail.action='discard_draft_archive'`（避免一次丢弃动作刷出 N 条审计）。
5. **护栏未落成单参 `_can_discard_draft(archive)`，而是拆成三层（语义等价、更可测）。**
   按「三条护栏写成独立可测函数」的要求，实际落点为：纯函数 `_discard_guard_reason(archive, *, has_version, has_submit_revision)`（无 IO、可直接矩阵测）、异步取数 `_draft_version_state(session, archive_id)`、对外 `_can_discard_draft(session, principal, archive)`（权限 → 状态短路零查询 → 查库）。判据与取数分离后，7 组矩阵可纯函数覆盖。

---

## §9 未做 / 未覆盖

1. **未部署** —— 按硬约束，全门禁绿后停下汇报，本轮不做部署。
2. **未做真实点击链的人工验收**（本机无 PostgreSQL、无浏览器会话）。前端行为由 `src/phase96DraftDiscard.spec.ts`（源码审查 22 例）与后端 26 例覆盖；「建档 → 直开详情 → 关闭弹确认 → 列表无残留」的端到端点击留待部署后人工过一遍。
3. **`archive_mode` 另两态暂无前端入口** —— 后端接受并归一 `FORM_ONLY` / `FORM_AND_ATTACHMENT`；「要表格」走**不传** `archive_mode` 的既有通道（语义等同旧路径），仅「不要表格」显式发 `ATTACHMENT_ONLY`。
4. **`can_discard_draft` 未接入实时推送** —— 关闭详情时读一次详情即可判定；未在 `archive:update` 事件里随列表刷新。
5. **审计只落 `operation_log` 单表** —— 与本动作无关的 `login_logs` 未触碰。
6. **`docs/api.md` 计数已回填**（Archives 39 / 合计 266，并修正 Archive Forms 行 22 → 21）；§2.7 表已补 `discard-draft` 端点行。
