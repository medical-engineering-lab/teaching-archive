# Phase 45：归档修改「先修改，再提交审核」两段式（设计，待实施）

> 需求（Phase 41【一】）：「不要点『申请修改』就直接进入审核，必须经过先修改再提交」。
> 现状（Phase 37）：`POST /archives/{id}/amend-request` 一步把档案置 `submitted` +
> `review_kind=ARCHIVE_AMEND`，**缺"编辑"这一段**。复用既有 `archive:amend` / `ARCHIVE_AMEND` /
> `review_grant` / `review_record`，不重做审核体系。

## 一、目标流程

```text
① 教研室管理员点「申请修改」
     → 建**修改申请单**（review_record: amend_request）+ 档案进入「修改中」
     → **不进审核**（status 保持 archived，只是加了"修改中"标记）
② 在「修改中」期间编辑内容 / 上传新版本（**只有申请人本人**可写）
③ 点「提交审核」
     → review_kind = ARCHIVE_AMEND，status = submitted（这里才真正进审核）
④ 学院审核（走既有 review_grant / 既有审核链，不新增机制）
⑤ 通过 → 新版本设为当前版本（原版本保留，`version_no+1`）；档案仍 archived
⑥ 退回 → 回到**申请人**（退出"修改中"，通知申请人，可再次申请）
```

不变式：教师始终不能改已归档档案；教研室管理员也不能直接覆盖归档版本（必须走①②③）。

## 二、状态与标记（不新增档案状态值）

`archive.status` 仍是五态。用**已有的 `review_kind`** 承载"修改中"：

| 阶段 | `status` | `review_kind` | `prev_status` |
|---|---|---|---|
| 已归档 | `archived` | `NULL` | `NULL` |
| ① 申请修改后（**修改中**） | `archived` | **`ARCHIVE_AMEND_DRAFT`**（新增值） | `archived` |
| ③ 提交审核 | `submitted` | `ARCHIVE_AMEND` | `archived` |
| ⑤ 通过 | `archived` | `NULL` | `NULL` |
| ⑥ 退回 | `archived` | `NULL` | `NULL`（并通知申请人） |

### 迁移 0035（唯一新增迁移）

- `archive.ck_archive_review_kind` 放开，增加 `ARCHIVE_AMEND_DRAFT`；
- `review_record.ck_review_record_action` 放开，增加 `amend_draft`（建申请）/ `amend_submit`（提交审核）。
  `amend_approve` / `amend_reject` 已存在（Phase 37）。

## 三、接口（两段）

| 方法 | 路径 | 行为 |
|---|---|---|
| `POST` | `/archives/{id}/amend-request` | **改为只建申请**：校验 `archived` + 非申请人已有在办申请 → 写 `review_record(amend_request)` + `review_kind=ARCHIVE_AMEND_DRAFT` + `prev_status=archived`；**不置 submitted**；返回"已进入修改中" |
| `POST` | `/archives/{id}/amend-submit` | **新增**：校验当前处于 `ARCHIVE_AMEND_DRAFT` 且是**申请人本人** → `review_kind=ARCHIVE_AMEND`、`status=submitted`、`review_submitter_id=本人` → 走既有 `submit_archive` 的审核链解析（无审核人时按既有口径处理） |
| `PUT`/`POST` | 现有版本上传 / 编辑接口 | `ensure_archive_writable()` 增加例外：档案 `review_kind == 'ARCHIVE_AMEND_DRAFT'` 时，**仅申请人本人**可写（教师与其他管理员仍拒绝） |
| `POST` | `/archives/{id}/review` | **不变**（学院审核，`_review_amend` 分支已有：通过→新版本生效；退回→通知申请人） |

## 四、权限（后端强制）

```text
申请/编辑/提交   → 仅「本人是申请人 且 持 archive:amend」；且只能对自己（或有权限范围）的归档档案
教师             → 始终拒绝（archived 只读，amend_draft 期间也拒绝）
其它管理员       → 只读；不能替他人编辑正在修改的档案
学院             → 只审不改；审核通过才产生新版本
```

## 五、前端（`ArchivesView` 详情抽屉）

- 已归档且持 `archive:amend`：按钮「**申请修改**」→ 调 `amend-request` → 抽屉内进入**编辑态**
  （可改元数据 / 上传新版本 / 编辑在线表），底部按钮变为「**提交审核**」→ 调 `amend-submit`；
- `ARCHIVE_AMEND_DRAFT` 期间展示「修改中（仅你能编辑）」提示条；
- 提交后转为"审核中"，编辑入口消失；
- 退回后回到「申请修改」状态（可再审请）。

## 六、测试（实施时补）

1. 申请后 `status` 仍是 `archived`、`review_kind=ARCHIVE_AMEND_DRAFT`，**未进审核**；
2. 修改中：申请人可写、教师/他人不可写；
3. `amend-submit` 后 `status=submitted` + `review_kind=ARCHIVE_AMEND`；
4. 学院通过 → 新版本 `version_no+1` 生效、原版本保留、档案仍 archived；
5. 学院退回 → 档案仍 archived + 申请人收到通知，可再次申请；
6. 回归：项目档案审核、维护档案免审直通不受影响。

## 七、实施顺序（下一轮）

```text
迁移 0035 → schema（AmendSubmit 空体）→ service（request_amend 拆两段 + 新增 submit_amend + ensure_archive_writable 例外）
→ 端点（新增 amend-submit）→ 后端单测 → 前端抽屉两段交互 → 前端 spec → 全量门禁
```

## 附：实施进展

### 后端已实施（2026-10-04）

| 文件 | 改动 |
|---|---|
| `migrations/versions/0035_amend_two_stage.py` | **新增**（head）：`archive.review_kind` 放开加 `ARCHIVE_AMEND_DRAFT`；`review_record.action` 放开加 `amend_draft` / `amend_submit` |
| `models/archive.py` / `models/review.py` | 两个 CHECK 同步 |
| `services/archive_service.py` | 新增常量 `REVIEW_KIND_AMEND_DRAFT`；`request_amend` **改为只建申请**（档案仍 `archived`，只打「修改中」标记，写 `review_record(amend_draft)`，**不进审核**）；新增 `submit_amend()`（`ARCHIVE_AMEND_DRAFT` → `ARCHIVE_AMEND` + `submitted`，仅申请人本人）；`ensure_can_edit_archive` 增加例外：**修改中 + 本人是申请人**可编辑 |
| `api/v1/endpoints/archives.py` | **新增** `POST /archives/{id}/amend-submit`（`archive:amend`） |

门禁：ruff `All checks passed`；pytest **9 failed（环境类）/ 452 passed / 10 skipped**（与基线一致）。

### 前端已实施（同轮）

| 文件 | 改动 |
|---|---|
| `api/archives.ts` | 新增 `submitArchiveAmend(archiveId)` → `POST /archives/{id}/amend-submit` |
| `views/ArchivesView.vue` | 新增 `amendDraft` 本地标记 + `canSubmitAmend` + `onSubmitAmend()`；「申请修改」成功后置 `amendDraft=true`，按钮切换为「**提交审核**」（`canRequestAmend && !amendDraft` 才显示申请）；申请提示改为「已进入修改中：可继续编辑/上传新版本，完成后点『提交审核』」 |

- 申请后**不会**直接进审核（档案仍 `archived`），流程变成：申请 → 编辑 → **提交审核** → 学院审；
- 后端已加**防重**：已在修改中再点申请会明确报「该档案已在修改中，请先提交审核」。
- 门禁：ruff 全绿 / vue-tsc 0 / eslint 0 / vitest 98 / build 9.14s。

### 「修改中」状态改为读后端 `review_kind`（2026-10-04 收口）

原实现用 `amendDraft` **本地标记**承接「修改中」，**刷新页面会回退**为「申请修改」（再点被后端拒，不会重复建单）。

复核发现：后端 `ArchiveDetail` **本来就暴露 `review_kind`** —— `ArchiveDetail extends ArchiveRead`，而 `ArchiveRead.review_kind` 由 `_to_reads()`（`review_kind=getattr(archive, "review_kind", None)`）装配、`_detail()` 走 `base.model_dump()` 透传；前端 `ArchiveRow` 也已声明 `review_kind?: string | null`。**无需改任何契约**，只改前端：

| 文件 | 改动 |
|---|---|
| `views/ArchivesView.vue` | 删本地 `amendDraft`；新增 `inAmendDraft = detail.review_kind === 'ARCHIVE_AMEND_DRAFT'`；`canRequestAmend` 加 `!inAmendDraft`；`canSubmitAmend` 改为 `inAmendDraft && status==='archived' && archive:amend`；抽屉加「修改中」提示条（`el-alert`，`v-if="inAmendDraft"`） |
| `services/archive_service.py` | 订正 `request_amend` 过期 docstring（旧文写"申请期间进入 submitted"，已改为两段式口径） |

现在**刷新后**「提交审核」按钮仍在、状态持久（不再依赖内存标记）。门禁：ruff 全绿 / pytest 9 环境红 + 452 passed / vue-tsc 0 / eslint 0 / vitest 98 / build 9.12s。
