# Phase 193：学院管理员配置本人维护档案

> 状态：已实施，已于 2026-10-23 部署。工作区只包含本次后端修复及测试，不涉及 WorkBuddy 改动。

## 一、问题

学院管理员在「我维护的档案」中点击「配置我的维护档案」时，选表器直接提示：

> 人员「李建国」没有教研室归属，无法配置维护项

学院管理员本身不归属任何教研室，因此无法进入选表步骤。

## 二、根因

同一个“本人维护档案”流程此前用了两套组织口径：

- `create_self_assignments()` 通过 `_self_org(principal)` 建档：
  - 学院管理员：`college_id = 本院`，`department_id = 学院节点`；
  - 教研室管理员：`college_id = 本院`，`department_id = 本室`。
- `config_options()` 却在选表阶段直接读取教师档案的 `department_id`，为空即拒绝。

结果是学院管理员还没提交，就在配置状态快照接口被提前拦截；即使创建接口本身支持学院节点兜底。

## 三、修复

文件：`backend/app/services/maintenance_chain_service.py`

`config_options()` 现与建档入口共用组织口径：

```text
teacher_id == principal.user_id 且没有 target_department_id
→ _self_org(principal)
```

边界保持不变：

- 学院管理员查看其它无教研室人员：仍拒绝；
- 按教研室查看其它人员：仍走原目标教研室校验；
- 教研室管理员、教师和超管原有路径不变；
- 数据范围校验仍在服务层执行，不依赖前端隐藏。

前端无需改动：`MyMaintenancePanel` 已固定传当前登录人 ID，`target_department_id=null`。

## 四、测试

文件：`backend/tests/test_phase171_config_options.py`

新增：

- 学院管理员给本人配置且无教研室 → 使用学院节点作为组织范围；
- 仓库查询收到 `college_id == department_id == 学院 ID`；
- 全部启用表正常返回；
- 原「管理员查看其它无教研室人员仍拒绝」用例保留。

定向测试：

```text
tests/test_phase171_config_options.py
tests/test_phase53_maintenance_scope_self.py
39 passed
```

## 五、门禁

| 项目 | 结果 |
|---|---|
| backend pytest 全量 | 2978 passed / 9 failed / 10 skipped |
| 9 条失败 | 本机无 PostgreSQL（ConnectionRefused）既有基线 |
| backend ruff | All checks passed |
| backend mypy app | 15 条既有基线错误 / 6 文件，零新增 |

## 六、部署影响

- 无数据库迁移；
- 仅需部署后端；
- 验收：学院管理员进入「我维护的档案」→「配置我的维护档案」，应正常显示表清单并可提交。
