# Phase 44：编号后缀 / 编号可填 / 无审核人直接归档（本轮已做部分）

> 需求来源：`C:\Users\27560\Desktop\整改建议.docx`。本轮 5 项，**实际完成 3 项 + 1 项回归修复**，其余见文末。

## 【三】同表多份档案加罗马后缀（✅）

- `archive_service.create_archive`：编号生成时 `allow_suffix=True` ——
  **维护档案与项目档案都支持** `.I` / `.II`（不再出现「同一人、同一学年、同一栏目下同一张表只能建一份档案」）；
- 不同栏目用的是**不同主题前缀**（Phase 39 已按「主题 = 栏目」现算 `S1-1` / `S2-1`），
  天然不会因为"同表"而误加后缀；
- 并发与唯一性仍由 `uq_archive_no` 兜底。

## 【四】档案编号可修改、留空自动生成（✅）

- `create_archive`：去掉「只有超管能填编号」的限制 —— `manual_override` 只看**是否填了值**，
  任何角色填了都会采用；格式与唯一性由 `_resolve_create_scope` 校验，
  **冲突直接报明确错误、不静默覆盖**；
- 前端 `ArchivesView` 上传弹窗：编号输入框去掉 `disabled`，placeholder 改为
  「留空即自动生成（M/P-学院-教研室-表格/主题-学年-工号）；也可手工填写」；
- 自动生成仍统一走 `archive_code_service.generate_archive_no`。

## 【五】没有配置审核人时直接归档（✅ 后端开关 + 语义）

- `core/bootstrap_data.py`：`archive.manual_require_review` 默认值 **True → False**；
  配成 `true` 才强制要求审核人（此时无审核人则拒绝提交）；
- 有匹配审核人 → 进审核；无审核人 → 直接归档（`archived`，不进 `submitted`）；
- **项目档案不受该开关影响**，仍按项目审核配置走审核流程。

## 【二】学院下发不再指定负责人（✅ 后端；前端待补）

`backend/app/services/maintenance_chain_service.py#create_project`：

- `owner_id` 不再回退成 `principal.user_id` —— **不传就不建 OWNER 成员**；
- `responsible_user_id` 因 NOT NULL 先写**创建人占位**，教研室在 `configure_project` 指定负责人时覆盖；
- 未配负责人时项目先落 `DRAFT`，**不再把学院创建人当成项目负责人**；
- 兼容：旧调用方仍可传 `owner_user_id`，传了照旧建 OWNER。

前端已同步移除（同轮）：`ProjectDispatchPanel.vue` 删除「项目负责人」`el-form-item`、
`createForm.owner_user_id` 字段与重置、提交载荷里的 `owner_user_id`、以及 `UserSelect` 的 import。
→ 学院下发表单现在只有：项目名称 / 学年 / 学期 / 项目栏目 / 所属学院 / 下发教研室 / 截止时间 / 项目说明。

## 【一】删除工作台「快捷入口」卡片（✅）

`frontend/src/views/DashboardView.vue`：删除 `v-if="!isTeacher"` 的「快捷入口」`el-card`
（进入任务中心 / 查看统计分析 / 查看档案中心三个按钮）——学院与教研室工作台都不再显示；
教师端**本来就没有**这一块，不受影响；其余统计、通知、最近记录卡片保持原样。

`.quick-links` 样式类保留（无害，避免动样式表引入意外）。

⏸ 仍待下一轮：`ProjectDispatchPanel` 的「项目负责人」表单项移除（后端已不采纳，
但表单还在，用户仍能看到并填写）。

## 回归修复

本轮改默认值后 `test_bootstrap_data.py::test_manual_upload_review_config_default` 断言失效
（原断言默认 True）→ 已改为断言 **False** 并注明 Phase 44 口径。修复后后端回到基线：
**9 failed（全部环境类 `ConnectionRefusedError`）/ 452 passed / 10 skipped**。

## 门禁

后端 ruff `All checks passed`；前端 vue-tsc **0** / eslint **0** / vitest **18 files · 98 tests** / build **9.12s**。
