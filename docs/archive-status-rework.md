# Phase 31：档案状态收口——「未归档」降级为派生口径，不再是可流转业务状态

> 日期：2026-10-03
> 关联：`docs/phase23-stage2-review-grant.md`（审核链 v2）、`docs/phase29-task-system-rework.md`（第 2 轮教师端收口）
> 状态：**已落设计，代码未部署**

---

## 一、问题

「未归档」被当成了一个可操作、可流转的业务状态，导致一个状态承担两种含义：

| 现象 | 位置 |
|---|---|
| `submitted` 在审核流程里表示**审核中**，在档案页面又被显示成**待归档** | `ArchivesView.STATUS_LABELS.submitted = '待归档'` 实际是 `'待审核'`；但筛选下拉把 `submitted` 标成「待归档」 |
| 存在 `POST /archives/{id}/archive`「归档确认」二次动作 | `archive_service.confirm_archive` + `archive:archive` 权限 |
| 存在配置 `archive.auto_archive_on_task_approve` 控制「审核通过是否直接归档」 | `bootstrap_data.ConfigSeed` + `task_service._archive_on_approve` |
| 存在独立统计位 `pending_archives` | `DashboardSummary.pending_archives` |
| 人员删除前检查「未归档档案」 | `archive_repository.count_unarchived_for_user` |

根源：**审核通过 = 归档完成**，中间不该再插一个「待归档」人工确认位。在审核链 v2（免审直通、`auto_approved`）落地之后，`submitted` 的唯一正确语义就是「审核中」。

---

## 二、最终状态机（唯一口径）

### 2.1 五个状态

| 状态 | 枚举值 | 含义 | 终态 |
|---|---|---|---|
| 草稿 | `draft` | 还在维护，可继续修改、可提交 | 否 |
| 审核中 | `submitted` | 已提交，等待审核人处理 | 否 |
| 已退回 | `rejected` | **新增**状态：审核不通过，返回维护人继续修改 | 否 |
| 已归档 | `archived` | 最终结果，正式入库 | 是 |
| 已删除 / 作废 | `void` | 软删除或作废 | 是 |

> **明确没有的状态**：`pending_archive` / `unarchived` / `normal`。
> **明确不再存在的 UI/权限/接口**：「待归档」标签、「归档确认」按钮、`archive:archive` 权限、`auto_archive_on_task_approve` 配置、`pending_archives` 独立统计位。

### 2.2 三条流转

**教师维护档案（维护链路）**

```text
草稿 ──提交即归档（无审核授权 → 免审直通）──> 已归档
```

不出现「审核中」：维护项提交走 `maintenance_chain_service.submit_item` → `archive_service.submit_archive`，后者的 `auto_approved` 由 `review_grant` 解析结果决定；链空/超管 = 直通 `archived`。
（若学院配了审核授权，则与项目档案同口径走 `草稿 → 审核中 → 已归档 ↘ 已退回`，规则统一，不做特例。）

**项目档案（年度任务通道）**

```text
草稿 ──提交──> 审核中 ──通过──> 已归档
                   └──退回──> 已退回 ──修改后提交──> 审核中 / 免审直通 已归档
```

关键动作：**审核通过就是归档完成**，不再有任何人在界面上点一次「归档确认」。

**删除**

```text
任意状态 ──申请删除──> 上级审核通过 ──> 软删除（status 不变，deleted_at 置位）
                ↑
                └──审核不通过──> 回到申请前状态（prev_status）

已删除 ──恢复──> 原状态（prev_status）；无则 草稿
```

---

## 三、「未归档」只作为派生查询口径

### 3.1 定义（唯一公式）

```text
未归档档案 = status ∈ { draft（草稿）, submitted（审核中）, rejected（已退回） }
           且 deleted_at IS NULL
```

即：**只要不是 `archived` / `void` 且未被软删除，就是未归档**。

### 3.2 允许用于

| 场景 | 位置 | 说明 |
|---|---|---|
| 档案中心「未归档」筛选器 | `ArchivesView` 高级搜索 | 下拉里是**状态多选**（草稿/审核中/已退回），不出现「未归档」这一项 |
| 人员删除前的交接检查 | `count_unarchived_for_user` → `user_service` | 文案改为「草稿、审核中或已退回档案」 |
| 统计报表分母 / 工作台提醒 | 派生计算，**不落库、不占独立字段** | 需要时按 3.1 实时算，不新增统计位 |
| 缺失明细 | 基于任务项口径，不引入档案状态 | — |

### 3.3 明确禁止

- 「未归档」状态标签 / 下拉选项
- 「归档确认」按钮
- `archive:archive` 权限
- 独立「待归档」列表
- 手工把档案改成「未归档」

---

## 四、状态语义到代码映射

| 代码位置 | 现在 | Phase 31 后 |
|---|---|---|
| `models/enums.py ArchiveStatus` | `draft/submitted/archived/void` | 追加 `REJECTED = "rejected"` |
| `models/archive.py` CHECK `ck_archive_status` | `('draft','submitted','archived','void')` | 追加 `'rejected'` |
| `archive_service.ARCHIVE_SUBMITTABLE_STATUSES` | `{draft}` | `{draft, rejected}` |
| `archive_service.review_archive` reject 分支 | `status = draft` | `status = rejected` |
| `archive_service.review_archive` approve 分支 | `status = archived` | 不变（**这就是归档动作本身**） |
| `archive_service.confirm_archive` | 存在 | **删除**（连同端点与权限） |
| `form_service` 保存草稿 | `status != draft → draft` | 仅在 `submitted/archived/void` 时回退 `draft`；`rejected` **保持** `rejected`（退回状态不该被静默改写） |
| `task_service._archive_on_approve` | 读 `archive.auto_archive_on_task_approve`，决定 `submitted` 或 `archived` | **恒 `archived`**，删配置读取 |
| `archive_repository._ACTIVE_ARCHIVE_STATUSES` | `(draft, submitted)` | `(draft, submitted, rejected)` = 未归档口径 |

---

## 五、删除清单（Phase 31 动刀项）

| # | 对象 | 文件 |
|---|---|---|
| 1 | 归档确认接口 `POST /archives/{archive_id}/archive` | `api/v1/endpoints/archives.py` |
| 2 | 服务层 `confirm_archive()` | `services/archive_service.py` |
| 3 | 权限码 `archive:archive`（菜单项 + 学院列表 + 所有角色持有） | `core/bootstrap_data.py` |
| 4 | 配置 `archive.auto_archive_on_task_approve` | `core/bootstrap_data.py`（ConfigSeed） |
| 5 | 配置项读取分支 | `services/task_service.py` |
| 6 | 统计位 `DashboardSummary.pending_archives`（与 `pending_count` 重复，且是任务项口径） | `schemas/statistics.py`、`services/statistics_service.py` |
| 7 | 前端 `confirmArchive()` API | `api/archives.ts` |
| 8 | 前端 `DashboardSummary.pending_archives` 类型 | `api/business.ts` |
| 9 | 归档确认按钮 + `onConfirmArchive()` | `views/ArchivesView.vue` |
| 10 | 筛选下拉「待归档」（`submitted`）→ 改「审核中」；补「已退回」 | `views/ArchivesView.vue` |
| 11 | 人员删除文案「未归档档案」 | `services/user_service.py`、`views/UsersView.vue` |
| 12 | `TeacherArchiveTabs` 页签注释与分桶（补 `rejected`） | `components/TeacherArchiveTabs.vue` |

---

## 六、迁移（0031_archive_status_rework）

```text
revision: 0031_archive_status_rework
revises: 0030_college_portal
```

内容：

1. `archive.status` CHECK 约束放开：
   `('draft','submitted','archived','void')` → `('draft','submitted','rejected','archived','void')`
   （`rejected` 是**新增可空状态值**，存量数据无需改写：旧「退回 → draft」语义由新链路直接写 `rejected`。）
2. 不碰数据、不删列、不碰 `archive_annual_task` 链路。

---

## 七、权限与配置影响

- 权限总数 63 → **62**（撤 `archive:archive`）。
- 迁移 head：0030 → 0031。
- 部署后**必须**跑 `init_db` 同步角色权限表（`sys_role_permission` 里 `archive:archive` 行要清掉），否则学院仍显示一个无对应界面的「归档确认」菜单位。
- 配置 `archive.auto_archive_on_task_approve` 随代码删除而失效；即便数据库里残留该行，`task_service` 不再读取，无需额外清理（可选在部署后 `DELETE FROM sys_system_config WHERE config_key=...`）。

---

## 八、验收标准

1. 档案状态只有 `draft / submitted / rejected / archived / void` 五种，代码与数据库 CHECK 一致。
2. 页面上不存在「待归档」「未归档」状态标签；`submitted` 一律显示「审核中」。
3. 档案列表不出现「归档确认」按钮，后端 `POST /archives/{id}/archive` 返回 404/405。
4. `archive:archive` 权限码从种子、角色矩阵、界面菜单中全部消失。
5. 配置 `archive.auto_archive_on_task_approve` 读取分支删除，任务项审核通过后档案**直接 `archived`**。
6. 审核不通过 → 状态 `rejected`，页面显示「已退回」，维护人可继续编辑并重新提交。
7. `rejected` 保存草稿后状态仍为 `rejected`（不被静默改回 `draft`）。
8. 档案中心筛选下拉含「草稿 / 审核中 / 已退回 / 已归档 / 已作废」，无「未归档」选项。
9. 人员删除提示文案为「草稿、审核中或已退回档案」。
10. 工作台 / 统计不再出现 `pending_archives` 独立位。
11. 教师维护档案提交后（免审直通）直接到「已归档」，无中间态。
12. 迁移 0031 可回滚，数据零改写。

---

## 九、待确认（P1，不阻塞本轮）

- **P1-1 历史 `submitted` 存量**：老数据里停在 `submitted`（旧「待归档」）的档案，本轮按「审核中」直接展示；若其审核已实际完成，需人工在页面上「通过」一次完成归档，或由 DBA 一次性 `UPDATE archive SET status='archived' WHERE status='submitted'`（只对**确认已审完**的存量执行）。
- **P1-2 rejected 的编辑权限**：当前 `can_edit` 对非 draft 走「task:manage + 数据范围」。`rejected` 允许**维护人本人**继续修改（与 draft 同权）。若学院希望退回后只有教研室管理员能改，改 `archive_service.can_edit` 一个分支即可。
- **P1-3 工作台「未归档提醒」**：不新增统计字段，改用派生计算（3.1）。若后续需要缓存，另起 Phase 落 `maintenance_assignment` 派生位，不动 `archive.status`。
