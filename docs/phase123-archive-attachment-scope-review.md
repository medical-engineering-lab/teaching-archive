# Phase 123 §1 · 档案级附件（`list_archive_attachments`）行级过滤评审

> ⚠️ **已被 Phase 154 取代**（2026-10-18）：「档案级附件」这个消费方本身已不存在 ——
> `list_archive_attachments` 与 `GET /archives/{archive_id}/attachments` 随材料模型收敛一并下线，
> 本评审的结论（(i) 两条消费方保持全量）不再有对象可适用。
> 见 [phase154-material-model-convergence.md](phase154-material-model-convergence.md)。本文保留作为历史记录。

> **状态：评审完成 · 结论 = (i) 两条消费方都保持「档案级全量」→ 本批不动代码**（只落评审结论）。
> HEAD：`f703ce4`（评审时工作树干净）。日期：2026-10-16。
>
> 上游：Phase 122 把「按材料聚合」那条（`archive_entry_service.list_archive_entry_attachments`）
> 补了逐条行级过滤，档案级这条**未评审**（见 `docs/phase122-attachment-tab-unification.md` §9 遗留 2）。

## 1. 被评审的对象

| 项 | 值 |
|---|---|
| 函数 | `backend/app/services/archive_service.py:1457 list_archive_attachments` |
| 端点 | `GET /archives/{archive_id}/attachments`（`backend/app/api/v1/endpoints/archives.py`） |
| 当前闸门 | **仅档案级**：`_context_for` + `can_view`（`:1466-1471`）—— **无行级过滤** |
| 聚合口径 | `task_item_id is None`（维护档案）→ 按 `archive.id` 取实例 + 按 `MaintenanceItem.archive_id` 取年度记录；否则（项目档案）→ 按 `task_item_id` 取实例（`:1472-1514`） |
| 消费方（全仓仅 2 处） | `frontend/src/components/ArchiveDetailDialog.vue:58`、`frontend/src/views/TaskCenterView.vue:200` |

## 2. 两条消费方各自的「应该看到什么」+ 依据

### 消费方 A —— `TaskCenterView.vue:200`（**审核弹窗**：`待我审核` → 「审核」按钮）

| 项 | 结论 |
|---|---|
| 档案类型 | **项目档案**（`:14` 注释「待我审核 —— 只审**项目档案**的最终成果（维护档案免审直通，不进这里）」） |
| 谁在用 | **审核人**（`isReviewer` 由「审核授权」决定，`:76-80`；审核授权以**组织**为单位：学院层级=整院 / 教研室层级=本教研室，`task_service.py:1016-1018`） |
| 该看到什么 | **该看全量** —— 审核人核对的是**别人提交的**材料 |
| 依据 | ① `:612` 注释「审核人可在此直接核对上传的原件（只读…）」；② `:261` 注释「**项目档案归档审核要核对全量材料**」；③ `task_service.py:979` 审核链口径「**教师→教研室授权人**」；④ 线上 22/25 个项目档案的**材料分属 3 位不同归属人**（见 §3） |

### 消费方 B —— `ArchiveDetailDialog.vue:58`（**档案详情弹窗**）

| 项 | 结论 |
|---|---|
| 档案类型 | **维护档案**（全仓唯一挂载点 `MaintenanceConfigPanel.vue:833`，入口按钮文案「查看档案（含附件与版本）」`:809`；该面板 Phase 43 口径 = 学院：本院教研室管理员 / 教研室：本室教师） |
| 谁在用 | 维护档案配置页的管理员（学院 / 教研室）；维护档案**不建 `archive_member`**（`docs/phase34-archive-system-rework.md:84`），**不存在协作人** |
| 该看到什么 | 「负责人本人 / 组织范围管理员」——与 `can_read_entry` **同集合** |
| 依据 | ① 维护档案**按负责人分组**：`build_series_key()`（`archive_entry_service.py:110-131`）把 `:owner=` 写进分组键 ⇒ 结构上**单负责人**；② 线上 25 个维护档案 **0 个多负责人**（`maintenance_item.user_id` 去重全为 1，见 §3）；③ `can_view` 对维护档案只放行「负责人 / 上传人 / 组织范围管理员 / 数据授权」 |

## 3. 线上实证（2026-10-16，只读 SELECT）

| # | 事实 | 数值 |
|---|---|---|
| 1 | 档案按类型 | MAINTENANCE 25 / PROJECT 25 |
| 2 | **多负责人档案数**（`maintenance_item.user_id` 去重 > 1） | **MAINTENANCE 0** ／ PROJECT 22 |
| 3 | `archive_member` 分布 | PROJECT：OWNER 24 档 / CONTRIBUTOR **43 行（22 档）** |
| 4 | 项目档案材料归属 | 稳定为「3 位不同 user_id 各一份材料」（如 #491 软件教研室 = `19,20,3`） |
| 5 | **审核人身份**（`review_grant` ⋈ 角色） | 含 **TEACHER 角色** 的审核人：uid 3 / 19（`wangxm`）/ 23–26（`sim_*` 测试号） |
| 6 | **TEACHER 是否持有 `can_read_entry` 的组织分支权限** | `maintenance:view_department` / `configure` / `override` / `batch:view` → **全部为 f**（COLLEGE_ADMIN 与 DEPARTMENT_ADMIN 才有） |
| 7 | 附件形态（复验 Phase 122 口径） | 只有 `maintenance_item_id` 9 / 只有 `instance_id` 3 / 两者都有 2 / 合计 14 |

复核命令（只读）见 §8。

## 4. 为什么 (iii)「在 `list_archive_attachments` 里补行级过滤」**不采纳**

若照 Phase 122 的模式加 `items = [i for i in ... if can_read_entry(principal, i, archive)]`：

1. `can_read_entry`（`archive_entry_service.py:900-925`）对**非本人**材料的放行只来自两处：
   `can_write_entry`（= 管理维度 `maintenance:configure`/`override`）与
   组织分支四权限之一 + `_org_scope_ok`；
2. **TEACHER 角色四个权限全无**（§3-6）⇒ 教师审核人对**别人的材料**恒 `False`；
3. 而 `can_view` 对这类人**是通的**（`can_view` 放行 `member_user_ids`；
   `wangxm` 正是 #491/#505/#519 的 **CONTRIBUTOR(ready)**，§3-3）⇒ 现在他看得到**全量**，
   加过滤后掉成「只有自己的材料」甚至（无可读材料时）`403`
   （Phase 122 在 `:4984-4985` 就是这么写的：`if all_items and not items: raise forbidden`）。
4. ⇒ **审核人核对不到待审材料 = 功能退化**。本批最硬的一条证据是 §3-5/§3-6：
   线上**确有 TEACHER 身份的审核人**，而该角色**不持有**任何一条组织分支权限。

> 附带发现（**不在本批判定范围**，登记为遗留）：这些 TEACHER 审核人**没有**
> `user_scope`（数据范围例外）行 ⇒ 真正点「通过 / 退回」时会被
> `archive_service.py:1650`（`ensure_can_review_archive` 要求 `_in_org_range`）判 **403**。
> 即「能进待审队列、能在弹窗里看附件，但**审不了**」——这是审核链上另一处独立缺陷，需另开一条判。

## 5. 为什么 (ii)「只有详情弹窗该窄」对本条**无收益**

消费方 B 的档案是**维护档案**：结构上单负责人（§2-B）、线上 0 多负责人（§3-2）、无
`archive_member` ⇒ 对 B 逐条过滤与现状**逐字节等价**（`can_read_entry` 对
「负责人 / 上传人 / 组织范围管理员」恒 `True`）。
⇒ 为它新开端点 / 加参数 = **纯增面**，不换来任何行为修正。（若将来「改派」造成一个维护档案
跨负责人，两处口径会分叉 —— 已登记为观察项，见 §7-2。）

## 6. 结论

**(i) 两条消费方都保持「档案级全量」，本批不动 `list_archive_attachments`。** 只落本评审结论。

- 边界遵守：❌ 不动 `TaskCenterView` 的审核 UI；❌ 不删 `list_archive_attachments`
  （它确有 2 个消费方，「退役」前提不成立）；❌ 未新造判据真源。
- 本批因此**纯文档**（另见 DR-006）→ **不部署**。

## 7. 遗留登记（**待用户裁决**，本批不自行落）

1. **API 级可见面**：`GET /archives/{id}/attachments` 对**项目档案**只有 `can_view`，
   而 `can_view` 放行 `archive_member`（协作人）⇒ **协作人直连该 API 可读到其他成员材料的附件**，
   与 Phase 100 §3「协作人不得看其他成员材料」（Phase 122 已在 `entry-attachments` 侧落实）**口径分叉**。
   当前**无 UI 入口**（该端点唯一的项目档案消费方是审核弹窗，只对审核人开放），
   故属「后端强制」层面的欠口，不属线上可见的越权。
   若要收口，两条路（**都要产品裁决，且都要另开一批 + 部署**）：
   - **(甲) 审核人例外**：`can_read = can_read_entry(...) or can_review_archive(principal, archive)`
     —— 保住审核人全量、收紧协作人；风险面 = 「数据授权（`grant_level`）查看者」是否也该看全量（未定义）。
   - **(乙) 按消费方拆端点**：审核弹窗走「全量」端点、详情弹窗走「行级」端点 —— 面更大，收益同 (甲)。
   - 若落地，**必须**照 Phase 122 的纪律做：① 复用 `can_read_entry`，不新造真源；
     ② **反向对照实验**（临时还原旧写法 → 新断言必红，失败信息里要能直接看到越权面）；
     ③ 新增断言「协作人 → 看不到别人材料的附件」。
2. **观察项**：维护档案若因「改派」出现跨负责人材料，B 侧（`ArchiveDetailDialog`）与
   附件页签（Phase 122，已逐条过滤）会分叉 —— 触发条件出现时重开本案。

## 8. 复现命令（只读）

```bash
# 线上库（容器内 psql；只 SELECT，不写）
docker exec tams-prod-postgres-1 psql "$DATABASE_URL" -P pager=off -c \
"select a.archive_type, count(*) from archive a where a.deleted_at is null group by 1"
# 多负责人档案数 / archive_member 分布 / 审核人身份与角色 / 附件形态 → 见 D:\work\_diag\p123_db_query.py
```

- 代码锚点：`archive_service.py:1457-1578`（函数全文）、`archive_entry_service.py:900-925`
  （`can_read_entry`）、`:110-131`（维护档案分组键）、`archive_service.py:250-260`（`can_view`）。
- 消费方：`ArchiveDetailDialog.vue:58`、`TaskCenterView.vue:200 / :261 / :612`。
