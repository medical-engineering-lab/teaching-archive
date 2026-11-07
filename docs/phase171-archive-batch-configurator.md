# Phase 171 V1：单教师维护档案批量配置器

> 基线：`494130c`（Phase 170）。范围：**只做 V1**，不做多教师矩阵 / 历史配置模板 / 后端
> `form_ids` 批量接口 / 名称模板 / 项目档案页签重做 / 下载与 ZIP 改动 / 部署。

## 1. 现场问题

「维护档案配置」现在的「新增配置」是**一次一张表**的小弹窗：

- 主题下拉 + 表格多选混在一个小表单里，配置 10 张表要反复开关弹窗；
- 看不到「这张表这位老师是不是已经配过 / 已归档 / 有旧账挡着」，只有提交后才知道
  `skipped` / `blocked`；
- 弹窗宽度 560px，主题内的表名与编号挤在一起，核对成本高；
- 「必填」开关对维护档案没有业务意义（维护项统一按必交处理），却要管理员每次确认。

## 2. V1 目标

一个**单教师**的批量配置器：

```text
┌ 顶部：配置教师 / 学年 / 学期 / 截止 / 说明 / 搜索 ─────────────────────┐
├ 左：主题导航(S1…S9) ┬ 中：当前主题的表（含状态、不可选原因） ┬ 右：已选清单 ┤
└ 预览 → 逐表提交（后端二次校验）──────────────────────────────────────┘
```

要点：

1. **一次只配一位教师**（保留现有「配置教师」单选口径）；
2. 左侧主题导航显示该主题「可选 / 总数」，切换主题**不丢**已选；
3. 中间表格按后端下发的 `status` 渲染徽标，`can_select=false` 的行置灰并给出原因；
4. 全选只勾 `can_select=true` 的行；已归档 / 已作废的表**可选**（开新周期）；
5. 全局搜索：输入关键词时中间栏改为跨主题的搜索结果，左侧主题导航仅作高亮；
6. 提交前**预览**：教师、学年学期、张数、按主题分组的清单、截止时间；
7. 提交时**逐表**调用现有 `POST /maintenance/assignments`，单表失败不中断其余表，
   最后汇总 `created / skipped / blocked`。

## 3. 后端接口

### 3.1 `GET /maintenance/assignments/config-options`

路由必须声明在 `/assignments/{assignment_id}` **之前**，否则 `config-options`
会被当成 `assignment_id` 路径参数匹配（FastAPI 按声明顺序匹配）。

查询参数：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `teacher_id` | int ≥1 | 是 | 目标教师 |
| `year` | int 2000–2100 | 否 | 仅回显（判据不含学年） |
| `term` | int 0–2 | 否，默认 0 | 仅回显 |
| `target_department_id` | int ≥1 | 否 | 学院端指定教研室时按该室判定 scope；不传则按教师自身归属 |

响应：

```json
{
  "teacher_id": 101,
  "teacher_name": "张三",
  "college_id": 3,
  "department_id": 12,
  "year": 2026,
  "term": 1,
  "themes": [
    {"theme_code": "S1", "theme_name": "教学建设", "total": 12, "blocked": 3}
  ],
  "forms": [
    {
      "form_id": 41,
      "display_no": "S1-3",
      "form_name": "课程建设规划",
      "theme_code": "S1",
      "theme_name": "教学建设",
      "status": "ARCHIVED",
      "can_select": true,
      "blocked_reason": null,
      "existing_archive_id": 9001,
      "existing_archive_status": "archived",
      "existing_item_status": "archived",
      "deadline": "2026-12-31"
    }
  ]
}
```

- `themes[].total`：该主题下表数；`themes[].blocked`：`can_select=false` 的表数；
- 表集合与旧弹窗口径一致：`ArchiveForm.status = 1`（启用），按主题 `sort_order`、
  表内 `theme_seq` 排序；
- `display_no` 由后端拼（`{theme_code}-{theme_seq}`，缺一则退回 `form_no`），前端不再拼。

### 3.2 状态口径（复用 `maintenance_dedupe`，不新写判据）

判定单位仍是 `maintenance_scope = (teacher_id, form_id, college_id, department_id)`，
**不含** `year` / `term`，只看档案状态。

| `status` | 含义 | `can_select` |
|---|---|---|
| `UNCONFIGURED` | 从未配置 | ✅ |
| `IN_PROGRESS` | 有在办档案 / 未建档的未完成材料（draft、rejected、pending） | ❌ |
| `FINALIZED_NOT_ARCHIVED` | 已提交 / 审核中，或材料已定稿但尚未建档 | ❌ |
| `ARCHIVED` | 上一轮已归档（可开新周期） | ✅ |
| `VOID` | 上一轮已作废（可开新周期） | ✅ |
| `BLOCKED_DATA` | 已归档但仍有未完成材料 / 状态异常，需先修复 | ❌ |

实现方式：

1. 仓库层 `list_scope_candidates_by_org()` **一次**捞回该教师 + 组织的全部
   `(item, archive)` 候选（按 `form_id` 分组），避免 81 张表 81 次查询；
2. 纯函数 `maintenance_dedupe.pick_blocking_hit()` 从候选中挑「挡路的那一条」——
   它由 `find_blocking_maintenance_scope()` 抽出，两者**同一段代码**；
3. 纯函数 `maintenance_dedupe.config_option_state()` 把
   `blocking` + `latest` 映射为 `(status, can_select, blocked_reason)`；
4. 没有任何挡路项时，用最新的已结束档案（archived / void）给出 `ARCHIVED` / `VOID`。

`POST /maintenance/assignments` **不改判重逻辑**：提交时仍逐表跑
`find_blocking_maintenance_scope()`，因此在预览与提交之间状态变化会被后端重新校验。

### 3.3 权限

- 依赖：`_config_panel`（`maintenance:configure` 或 `maintenance:override`）；
- 超管：任意教师；
- 学院管理员：只能查本院教师（`teacher.college_id == principal.college_id`）；
- 教研室管理员：只能查本室教师（`teacher.department_id == principal.department_id`）；
- 越界 403，教师不存在 404；无教研室归属的教师 400（与 `create_assignments` 同口径）。

### 3.4 `GET /maintenance/assignments` 只返回维护档案

新增可选参数 `maintenance_only`（默认 `false`，仅本面板传 `true`）：

```text
排除 project-bound assignment（maintenance_item.archive_id → archive.archive_type = PROJECT）
并且只保留：未派发行 / archive_id 为空 / archive.archive_type = MAINTENANCE
```

`/self/assignments`（「我维护的档案」）不传该参数，项目合成行行为不变。

## 4. 前端

### 4.1 `api/maintenance.ts`

新增 `MaintenanceConfigOption` / `MaintenanceConfigTheme` / `MaintenanceConfigOptions`
类型与 `fetchMaintenanceConfigOptions(params)`。

### 4.2 `MaintenanceConfigPanel.vue`

- 列表区：`listAssignments({ maintenance_only: true })`，不再展示项目档案行；
- 「新增配置」→ 全宽 `AppFormDialog`（宽 1080px）三栏配置器；
- 左栏主题导航：`S1 主题名 可选 3/12`（Phase 172 加「可选」前缀），点击切换；
- 中栏：`el-table` + 复选框；列 = 编号 / 表名 / 状态 / 说明；
  不可选行 `selectable=false` 且说明列显示 `blocked_reason`；
  状态列 Phase 172 起只显示四态（可配置 / 维护中 / 待归档 / 不可配置，见 §6.2.1）；
- 右栏：已选清单（跨主题保留），支持单条移除 / 清空；
- 顶部搜索：关键词跨主题过滤，命中行标注所属主题；
- 预览弹窗：分组清单 + 汇总；确认后逐表提交，逐表 `try/catch`；
- 删除「必填」开关（`MyMaintenancePanel.vue` 同步删除）；提交仍固定带
  `required: true` —— 与原开关默认值一致，避免静默变成「非必填」（后端字段保留，
  只是前端不再暴露）。
## 5. 测试

后端：

- `test_maintenance_config_options.py`：六种状态映射、已归档可选、权限越界 403、
  项目档案配置不计入、`maintenance_only` 过滤；
- `maintenance_dedupe` 增加 `pick_blocking_hit` / `config_option_state` 的纯函数用例。

前端：

- `MaintenanceConfigPanel.spec.ts`：三栏渲染、全选只勾可选、跨主题保留、搜索、
  预览张数、逐表失败汇总；
- `MyMaintenancePanel.spec.ts`：不再出现「必填」。

## 6. 门禁与验收

```bash
# backend
python -m pytest
ruff check app tests
mypy app

# frontend
node ../fe_gate.cjs tsc
node ../fe_gate.cjs lint
node node_modules/vitest/vitest.mjs run
node node_modules/vite/bin/vite.js build
```

手工验收：

1. 学院管理员选本院教师 → 打开配置器 → 主题切换不丢已选；
2. 搜「课程」→ 跨主题命中；全选只勾可选行；
3. ~~已归档表显示「已归档」且可勾选~~ → **Phase 172 已改**：上一轮结束的表显示「可配置」且可勾选（见 §6.2）；在办表置灰并显示原因；
4. 预览张数与清单一致 → 提交 → 汇总与列表刷新；
5. 「目前维护中的档案」不再出现项目档案行。

## 6.1 现网修复（2026-10-20）

首次部署后，配置器打开即返回 `ResponseValidationError`：接口声明为
`ApiResponse[dict[str, Any]]`，服务层实际返回 `MaintenanceConfigOptions`，
Pydantic v2 会以 `dict_type` 拒绝该响应。修复为
`ApiResponse[MaintenanceConfigOptions]`，并新增一条经过 FastAPI 完整响应序列化的
TestClient 回归用例，防止服务层测试全绿但接口实际 500。

## 6.2 Phase 172：状态语义收口（2026-10-21）

V1 上线后暴露的问题不是功能缺陷，而是**语义错位**：配置器把后端的「档案历史状态」
直接透给了用户。用户看到 `S1-2 已归档` 的第一反应是「这张表已经办过了，为什么还能勾」，
看到 `未配置 / 已归档 / 已作废` 三个词并列更会以为它们影响配置结果 —— 实际上它们
对「现在能不能配」是同一个答案。

**定调：配置器是操作界面，不是档案历史界面。**

### 6.2.1 后端状态保留，前端只做展示映射

后端六态（`UNCONFIGURED / IN_PROGRESS / FINALIZED_NOT_ARCHIVED / ARCHIVED / VOID /
BLOCKED_DATA`）**继续保留**，它承载判重逻辑，也是 `create_assignments` 提交时复验的依据；
本轮**不改** `maintenance_dedupe`、不改接口响应结构、不改数据库。

前端 `CONFIG_STATUS_LABELS` 把六态压成四态：

| 后端状态 | 界面标签 | 颜色 | 说明列 |
|---|---|---|---|
| `UNCONFIGURED` | 可配置 | success | `—` |
| `ARCHIVED` | 可配置 | success | `—` |
| `VOID` | 可配置 | success | `—` |
| `IN_PROGRESS` | 维护中 | warning | 后端 `blocked_reason` 原样透出 |
| `FINALIZED_NOT_ARCHIVED` | 待归档 | primary | 后端原因；无原因时「已提交，归档后可配置新周期」 |
| `BLOCKED_DATA` | 不可配置 | danger | 后端 `blocked_reason` |

界面最终只出现：**可配置 / 维护中 / 待归档 / 不可配置**。旧的
「上一轮已归档，可开新周期」「上一轮已作废，可重新配置」两句话删除 —— 它们解释的是历史，
不是当前可操作性。

### 6.2.2 主题计数加「可选」前缀

`S1 2/3` → `S1 可选 2/3`。避免被读成「已经配了 2 次 / 共 3 张」这类重复数量。

### 6.2.3 截止日期留空 = 自动兜底

后端行为（`POST /maintenance/assignments`，`deadline` 为空时）：

- 全学年 → 学年 `end_date`；
- 第一学期 → `term1_end_date`；
- 第二学期 → `term2_end_date`；
- 学年或对应结束日缺失 → 400。

前端因此把输入框改成 `placeholder="留空则按学年或学期结束日自动设置"`，并在下方补一行
辅助说明（三档逐条列出）；提交预览里的「按学年周期」改为
「按所选学年/学期结束日自动设置」。

### 6.2.4 只配当前学年

原实现用 `new Date().getFullYear()` 造出 `2026-2027 / 2025-2026 / 2024-2025 / 2023-2024`
四个下拉项，但这些年份**不产生按学年独立的状态**（判重口径 `(teacher, form, college,
department)` 不含学年学期）—— 选了历史学年只是把旧学年又配一遍，徒增重复档案。

改法：

- `listAcademicYears()`（`@/api/admin`）取学年表，`is_current === true && status === 1` 定位当前学年；
- `createForm.year` 初始化为该学年 `start_year`，快照与提交都用它；
- 顶部不再是下拉，改为只读文本「当前学年：2026-2027」；
- 学期仍是 `全学年 / 第一学期 / 第二学期` 三选一；
- 取不到当前学年时回退自然年（安全兜底），但**不会**重新出现历史学年下拉。

### 6.2.5 「仅附件档案」入口下线

配置器 footer 左侧的「仅附件档案」按钮连同 `submitAttachmentOnly()`、
`SubmitSummary.attachmentOnly` 一并删除。维护档案只保留一条路径：

```text
选择表格 → 预览 → 逐表提交
```

后端对 `form_id = null` 的兼容路径**不动**（其他业务仍在用），只是配置器不再提供这个入口。
顺带把逐表提交的 blocked 文案统一到 `describeBlocked()` / `blockedCountNotice()`
（与「我维护的档案」同一份，Phase 165G 的契约仍然成立）。

### 6.2.6 本轮验收

1. `UNCONFIGURED / ARCHIVED / VOID` 三行都显示「可配置」，说明列都是 `—`；
2. 中栏不出现「未配置 / 已归档 / 已作废」；
3. `BLOCKED_DATA` 显示「不可配置」并展示后端原因；
4. 左栏显示「可选 X/Y」；
5. 页面不再出现「仅附件档案」；
6. 日期框 placeholder 与三档说明存在；预览显示「按所选学年/学期结束日自动设置」；
7. 学年只有当前学年，历史学年不可选；提交 payload 的 `year === 当前学年 start_year`；
8. 跨主题选择、全选、搜索、预览、逐表失败汇总等 V1 测试继续通过。

### 6.2.7 明确不做

不改后端状态机 / 响应结构 / `maintenance_dedupe`；不清理测试数据与历史重复档案；
不新增「按学年独立判重」；不处理其他页面的「仅附件档案」能力。

## 7. 不做 / 回滚

- 不做多教师矩阵、最近配置、模板、名称规则、`form_ids` 批量接口；
- 不改下载 / ZIP / 归档逻辑；
- 回滚：前端回退本组件即可；后端新增接口与可选参数不改变既有调用方行为。
