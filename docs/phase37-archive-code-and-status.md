# Phase 37：档案编号 + 未归档状态 + 归档修改申请

> 状态：**实施中**（先 docs 后代码）。
> 前情：Phase 36「项目档案模式 / 成员附件 / 逐表分配」方案已存档
> （`docs/phase36-project-archive.md`），但**代码改动已全部回滚**——
> 需求方要求拆成小闭环、一次只做一件事，故 Phase 36 暂缓，本轮只做下面四项。
> 需求正文见 `docs/phase36-reform-requirements.md`。
>
> 同轮补充（已完成）：
> - **「未归档」派生筛选**：`archive_repository.search` 支持 `status="unarchived"`
>   （展开为 `draft+submitted+rejected`，复用 `_UNARCHIVED_ARCHIVE_STATUSES` 同一份口径常量）；
>   前端高级搜索「状态」下拉新增「未归档（草稿/审核中/已退回）」。
> - **修改申请附件上传 UI**：`ArchivesView` 详情抽屉「申请修改」改为独立弹窗
>   （修改原因必填 + 版本说明选填 + `el-upload` 选文件、`auto-upload=false` 随申请一起提交）；
>   `api/archives.ts#requestArchiveAmend` 组装 `FormData`（reason / version_note / file）。

---

## 0. 本轮范围（四项，其余一律不碰）

| # | 事项 | 是否本轮做 |
|---|---|---|
| 1 | 表格编号按主题重编（`S1` / `S1-1`）+ 档案编号系统自动生成 | ✅ |
| 2 | 「未归档」状态展示 + 维护档案到期自动归档 | ✅ |
| 3 | 归档修改申请（教师禁改、教研室管理员申请、学院审核、留版本） | ✅ |
| 4 | 手动上传：不强制关联学院项目、教研室管理员可上传 | ✅（以核对 + 补齐为主） |
| — | 项目档案模式 / 逐表分配 / 成员附件（Phase 36） | ❌ 暂缓 |
| — | 旧任务系统清理、菜单收口、通知、统计改版、部署 | ❌ 不做 |

---

## 1. 档案编号

### 1.1 表格编号：`S1` / `S1-1`（迁移 0033）

现状：`archive_form.form_no` = 栏目 code 去 `T` 前缀（如 `18-1`），**不是主题式**。
主题能力已存在：`form_catalog_topic`（表 ↔ 主题多对多）+ `archive_category`（`level == 1` 为主题节点）。

新增两列并回填：

| 列 | 类型 | 回填规则 |
|---|---|---|
| `archive_form.theme_code` | `VARCHAR(8)` NULL | 取该表主题节点（`level=1`）在**全部主题节点按 `sort_order, id` 排序**中的序号 → `S{n}` |
| `archive_form.theme_seq` | `INTEGER` NULL | 同一主题内按 `form_no` 排序的 `row_number()` |

- 展示编号 `display_no = f"{theme_code}-{theme_seq}"`（如 `S1-1`、`S2-1`）。
- 一张表可属多个主题（`form_catalog_topic` 多对多）→ 取**序号最小的主题**做编号归属，保证唯一稳定。
- 无主题归属的表：`theme_code = NULL`，`display_no` **回退 `form_no`**（不伪造编号）。
- 表库目录、表库词条、项目配置三处的表编号展示统一走 `display_no`（后端 read schema 补该字段）。
- `form_no` 保留不动（业务主键，`uq_form_no`）；**旧编号不回溯修改**——只新增展示编号。

### 1.2 档案编号：后端统一生成

新增 `backend/app/services/archive_code_service.py`：

```text
维护档案      M-{学院编号}-{教研编号}-{表格编号}-{学年编号}-{工号}
项目档案·有表  P-{学院编号}-{教研编号}-{表格编号}-{学年编号}-{工号}
项目档案·无表  P-{学院编号}-{教研编号}-{主题编号}-{学年编号}-{工号}

学年编号：term==1 → {year}01；term==2 → {year}02；其余（全学年）→ {year}00
学院编号 = department.code（学院），教研编号 = department.code（教研室），工号 = user.employee_no
```

- `display_no`：表格编号用 `archive_form.display_no`；无表项目用主题编号 `theme_code`。
- **同人 / 同学年 / 同主题多份** → 前缀相同即追加罗马数字 `.I` `.II` `.III` …（最多到 `X`，
  超出继续用 `.XI` 形式）；判定键 = `前缀 + (user_id, year, theme_or_form)`。
- **并发防重**：编号在事务内生成 + `uq_archive_no` 唯一索引兜底；捕获唯一冲突后**重试 3 次**
  （每次重算后缀），仍冲突则报「编号生成失败，请重试」。
- **前端只展示、不手填**：`POST /archives` 的 `archive_no` 变可选——为空即后端生成；
  档案中心/手动上传弹窗里的编号输入框改为**只读展示**（生成后的值），超管保留手改入口。

---

## 2. 「未归档」状态

### 2.1 展示口径（不新增状态值）

沿用 Phase 31 定案：「未归档」= `draft + submitted + rejected` 的**派生口径**。

- 前端档案状态列、筛选下拉、统计文案增加「未归档」选项（多选/口径筛，映射三态）；
- 单个档案的状态文案保持精确五态（草稿 / 审核中 / 已退回 / 已归档 / 已作废），
  仅在**汇总/筛选/提醒**场景使用「未归档」；
- 维护中档案（`maintenance_item.status in pending/ready/draft`）在教师端列表显示「未归档」标记。

### 2.2 维护档案到期自动归档（Celery 每日任务）

- 新增 `TASK_AUTO_ARCHIVE = "app.workers.tasks.auto_archive_due_maintenance"`，
  beat 每日 00:30（业务时区）执行；
- 服务层 `maintenance_chain_service.auto_archive_due(session, today)`：
  扫**维护档案**（`archive_type=MAINTENANCE`）且 `deadline < today` 且状态在
  `draft/submitted/rejected` → 置 `archived` + 写 `archived_at`；
- **不改变**「审核通过直接归档」规则；**不碰项目档案**（项目档案等审核，不自动归档）；
- 幂等：重复执行只处理未归档项；写审计日志（`OperationType.UPDATE`，detail 记 `auto_archive`）。

---

## 3. 归档修改申请（学院审核）

### 3.1 规则

```text
教师          → 归档档案只读（后端强制，非 UI 隐藏）
教研室管理员  → 不能直接改；只能发起「修改申请」
申请          → 进入审核（走既有 review_grant / 审核链，不新建审核系统）
审核通过      → 生成新版本（archive_version 追加，version_no+1），原版本不被覆盖
审核退回      → 回到申请人（档案仍为已归档，通知申请人可再次申请）
留痕          → 申请人 / 修改原因 / 审核人 / 版本号 全部落 review_record + 审计日志
```

### 3.2 落点

| 对象 | 变更 |
|---|---|
| 权限码 | 新增 `archive:amend`（「申请修改归档档案」），**只授予 DEPARTMENT_ADMIN**；权限总数 63 → 64 |
| `archive.review_kind` | CHECK 放开，新增 `ARCHIVE_AMEND` |
| `review_record.action` | CHECK 放开，新增 `amend_request` / `amend_approve` / `amend_reject` |
| `review_record` | 新增 `version_no INTEGER NULL`（审核通过生成的新版本号） |
| 端点 | `POST /archives/{id}/amend-request`（body：`reason` 必填、`file` 可选、`version_note` 可空） |
| 服务 | `archive_service.request_amend()` / `review_archive()` 增加 amend 分支 / `_apply_amend_version()` |

### 3.3 状态机（复用五态，不新增状态）

```text
archived ──(教研室管理员申请)──> submitted (review_kind=ARCHIVE_AMEND, prev_status=archived)
submitted ──(学院批准)──> archived（新版本 version_no+1）
submitted ──(学院退回)──> archived（原档案不动）+ 通知申请人可再次申请
```

- `ck_archive_status` **不加值**，靠 `prev_status` 记住「申请前是 archived」；
- 教师在 `archived` 与 amend 审核期间都无法编辑；
- 教研室管理员在 amend 审核期间也无法编辑（只有申请权），避免绕过审核直改。

---

## 4. 手动上传（核对结论）

| 需求 | 现状 | 处理 |
|---|---|---|
| 学院项目关联可以为空 | 手工上传判据＝`task_item_id` 与 `maintenance_item_id` 皆空，本就不挂项目 | ✅ 已满足，补前端提示文案 |
| 教研室管理员可直接手动上传 | `_DEPARTMENT_ADMIN_PERMISSIONS` 已含 `archive:create` | ✅ 权限已具备 |
| 仍按现有审核配置进审核 | Phase 35 已有 `archive.manual_require_review`（无审核人拒提交） | ✅ 已满足 |
| 不强制先创建学院项目 | 无项目前置校验 | ✅ 已满足 |

→ 本轮**不改逻辑**，只把「不关联项目也可上传」写进前端弹窗说明与文档。

---

## 5. 迁移 0033（唯一一次新增迁移）

| 对象 | 变更 |
|---|---|
| `archive_form.theme_code` / `theme_seq` | `VARCHAR(8)` NULL / `INTEGER` NULL，按 §1.1 回填 |
| `archive.review_kind` CHECK | 放开，增加 `ARCHIVE_AMEND` |
| `review_record.action` CHECK | 放开，增加 `amend_request` / `amend_approve` / `amend_reject` |
| `review_record.version_no` | `INTEGER` NULL |

**不新增业务表**（复用 `archive` / `archive_version` / `review_record` / `archive_form`），
不删旧表旧数据，不动 `archive_type` 体系与 `review_grant` 机制。

---

## 6. 测试计划

后端 `backend/tests/test_phase37_archive_code.py`：

1. 编号：维护档案编号格式正确；项目档案有表/无表两种格式；学年编号三态（01/02/00）；
   同人同学年同主题多份 → `.I` / `.II`；旧编号不被改写。
2. 未归档：`draft/submitted/rejected` 都被「未归档」筛选命中；`archived` 不被命中。
3. 到期自动归档：过期的维护档案被归档、未过期的不动、项目档案不动、重复执行幂等。
4. 修改申请：教师申请被拒；教研室管理员申请 → `submitted`（review_kind=ARCHIVE_AMEND）；
   学院批准 → 新版本 `version_no+1` 且原版本仍在；退回 → 档案仍 `archived` + 通知申请人。
5. 回归：维护档案免审直通、教师三页签、项目档案审核链不受影响。

前端：`archiveStatus.spec.ts`（未归档文案与筛选映射）、编号只读展示断言；
门禁：vue-tsc / eslint / vitest / build，后端 ruff / mypy / pytest。

---

## 7. 验收对照（需求方给的五项）

| 验收项 | 落点 |
|---|---|
| 表格编号显示为 `S1`、`S2`、`S1-1` | §1.1 `theme_code/theme_seq` + `display_no` |
| 维护/项目档案编号自动生成且规则正确 | §1.2 `archive_code_service` |
| 同主题同年同一人多项目生成 `.I/.II` | §1.2 后缀递增 |
| 维护中显示未归档 | §2.1 派生口径 |
| 项目未提交显示未归档 | §2.1 |
| 维护档案到期自动归档 | §2.2 Celery 任务 |
| 教师不能改已归档档案 | §3.1 后端强制 |
| 教研室管理员只能通过申请改归档档案 | §3.1 + `archive:amend` |
| 学院审核修改申请 | §3.3 复用 review_grant |
| 手动上传不强制关联项目 | §4 已满足 |
