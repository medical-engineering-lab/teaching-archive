# Phase 132 · 三年模拟档案的「维护档案」做成已归档（并修掉「到期自动归档」的真缺陷）

- 状态：**已实施 · 已在线执行**；后端只多一个迁移（`0059`，**已单独 apply 到生产**）；前端零改动
- 触发：用户 2026-10-16「你再上传三年的归档档案」+「**到期归档仅用于维护档案**」
- 起点：`docs/phase124-three-year-demo-archives.md`（seed 只建结构与分工，**不填内容**）

---

## 0. 一句话

把 2024–2026 三学年的 **75 份维护档案**填上内容并推进到**已归档**；过程中撞到并修掉一个**真缺陷**：
`ck_notification_type` 缺 `maintenance_auto_submitted` ⇒ **「到期自动归档」从来没成功过**。

---

## 1. 先修的那个缺陷（挡住本批，也挡住生产）

| 项 | 事实 |
|---|---|
| 代码 | `NotificationType.MAINTENANCE_AUTO_SUBMITTED = "maintenance_auto_submitted"`（**Phase 72** 加的，`app/models/enums.py:232`） |
| 约束字面量 | `app/models/notification.py` 的 `CheckConstraint` **没有它**；DB 亦同（`0007` / `0018` / `0028` 三次迁移都没加） |
| 后果 | `auto_archive_due` **第一步插通知**就 `CheckViolationError: ck_notification_type` → **整个事务回滚** |
| 为什么长期潜伏 | 该通知**只在真的命中到期件时才发**；而维护档案此前**一份都没填过内容**（提交前置「该材料还没有内容」挡住）⇒ 这条路从未真正走到插通知那一步 |

**修法**：① 模型字面量补上；② 迁移 `0059_notification_auto_submitted`（drop + create constraint，与 `0018` 同款）；
③ **两条集合相等守卫** —— `test_type_constraint_matches_enum_exactly`（模型侧）与
`test_type_constraint_migration_matches_enum`（迁移侧）。
⚠️ 既有用例 `test_notify_config_group_and_model_constraints` 只做**子集**断言（`kind in …`），
**抓不到「枚举多了一个值」** —— 这正是它潜伏到今天的直接原因。

---

## 2. 口径（本批必须知道，别照旧注释写代码）

| # | 口径 | 依据 |
|---|---|---|
| 1 | **提交 ≠ 归档** | `maintenance_chain_service.py:3120`（Phase 73 §5.1）：「提交**不再改档案状态**」 |
| 2 | **`auto_archive_due` 是唯一入口** | 同上注释：只有它把维护档案置为 `ARCHIVED` |
| 3 | **到期归档只管维护档案** | 该函数对 `archive_type=PROJECT` 明确 `continue`（2026-10-16 用户确认） |
| 4 | **`--today` 传未来日期** | 2026 学年截止日 = 2027-08-31（未来）；按真实今天跑第三年不会收口。**不改任何 `deadline` 数据**，只「假装那天到了」 |
| 5 | `api/v1/endpoints/maintenance.py:821` 的 summary「提交即归档」是**旧文案** | 与实现不一致（Phase 64-72 口径已废），勿照抄 |

---

## 3. 执行账（生产，2026-10-16 19:39–19:47）

| 步 | 结果 |
|---|---|
| 备份 | `/root/tams-pre-archive-20261016_193926.dump`（799 K）+ 本机副本（817 171 B） |
| 填内容 `--dry-run` → `--apply` | **75 / 75**，走 `form_service.save_draft`（按表类型造占位内容）；**幂等**（已有版本即跳过） |
| **首次** `--apply` | ❌ 归档步抛 `CheckViolationError`（**填内容那步已提交**：75 条 revision 已落库） |
| 迁移 | `alembic upgrade head`：`0058_material_amend_round` → **`0059_notification_auto_submitted`** |
| **重跑** `--apply` | ✅ `auto_archive_due(today=2028-01-01)` → `{'checked': 300, 'created_or_linked': 0, 'auto_submitted': 75, 'failed': 0}` |

**占位内容的形状**（`build_content()` 纯函数，与 `form_service.validate_content` 同口径）：
`repeating` / `semester_table` → `{"rows": [ {...} ]}`（strict 要求 ≥1 行）；
`matrix` → `{"cells": {"<行>__<列>": 1}}`（合计 / % 由服务端 `compute_matrix_cells` 重算）；
其余（`doc`）→ `{key: value}`；`attachment` **不进 content**（值由附件表承载）。

---

## 4. 验收

| 项 | 实测 |
|---|---|
| 档案 | **`archived\|MAINTENANCE`：2024 = 25 / 2025 = 25 / 2026 = 25（共 75）**；`draft\|PROJECT` 各 25（2026 为 **27** = seed 25 + 用户手动 2） |
| `archive_revision` | **75** 条 `submit` 版本（另有 75 条保存版本） |
| `sys_notification` | **75** 条 `maintenance_auto_submitted` —— 证明那个约束真的补上了 |
| **功能级** | archive 531 的实例 678 → `GET /archive-forms/instances/678/pdf/render` → **200 / `application/pdf` / 42 588 B / `%PDF-1.7`** |

---

## 5. 门禁

- `ruff check`（5 个改动/新增文件）**All checks passed**；
- `pytest -q` **9 failed / 2195 passed / 10 skipped**（9 条全为 `ConnectionRefused`，与基线逐条一致；
  通过数 2181 → **2195** = 新增 12 条脚本用例 + 2 条守卫）；
- **前端零改动** ⇒ 前端门禁未涉及。

---

## 6. 登记项（本批不做）

1. **项目档案归档不在本批** —— `auto_archive_due` 对 PROJECT 明确跳过，项目档必须走
   「协作人确认 → 负责人提交 → 审核人通过」；要那批需另开一支（涉及 3 类身份）。
2. `--today` 是「假装那天到了」的杠杆（**不改数据**）；语义已写进脚本 docstring 与本文 §2，**别当 bug 改掉**。
3. **同类「枚举 ↔ 约束字面量」漂移建议照做集合相等守卫**（本仓还有 `ck_config_group` 等同类约束）。
4. `scripts/archive_demo_maintenance.py` 与 `seed_three_year_demo_archives.py` 是**两支脚本**：
   前者「填内容 + 推归档」，后者「建结构」（Phase 124）。
