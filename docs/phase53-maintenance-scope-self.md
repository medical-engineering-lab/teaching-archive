# Phase 53：维护档案配置范围修正 +「我维护的档案」（2026-10-05）

需求来源：`整改.docx`（本轮只做「维护档案配置」与「我维护的档案」；
不动项目档案、不动审核机制、不部署）。

## 一、维护档案配置的范围修正

| 角色 | 人员候选 | 「全部」列表口径 | 「某人」列表口径 |
|---|---|---|---|
| 学院管理员 | **本院 + `DEPARTMENT_ADMIN`**（不含普通教师） | `role_code=DEPARTMENT_ADMIN` + 本院 | `user_id=<id>` + 本院 + 该人是 DEPARTMENT_ADMIN |
| 教研室管理员 | **本室 + `TEACHER`** | 本室范围（不传 role_code） | `user_id=<id>` + 本室 |

前端变化（`MaintenanceConfigPanel.vue`）：

1. 学院端「配置教师」**直接显示**（不再被「先选教研室」挡住）；教研室下拉退化为
   **可选过滤**（选了就按室过滤候选，不选就是全院室管理员）。
2. 「全部」不再等于「不传参」：
   - 学院端 → `role_code=DEPARTMENT_ADMIN`；
   - 教研室端 → 只按本室范围（后端按 `principal.department_id` 强制）。
3. 选中具体人 → 传 `user_id`。

后端变化（`maintenance_chain_service.list_assignments`）：

- 新增参数 `role_code`；学院范围（college）**默认且强制** `DEPARTMENT_ADMIN`：
  - 未指定 `user_id` → `MaintenanceAssignment.user_id IN (本院 DEPARTMENT_ADMIN ids)`；
  - 指定 `user_id` → 该用户必须是本院 DEPARTMENT_ADMIN，否则 403
    「只能查看本院教研室管理员的维护档案」；
- 教研室范围（department）→ 只加 `item.department_id = 本室`；传 `role_code` 时再叠加角色过滤；
- 组织范围依旧由 `_config_scope` 强制（上级可看下级，不能同级/向上）。

新增服务助手 `_user_ids_by_role(session, role_code, *, college_id, department_id)`。

## 二、「我维护的档案」（学院 / 教研室管理员各自配自己）

与「维护档案配置」**严格分离**的两个页面：

```text
维护档案配置  学院：配置本院教研室管理员的档案 / 教研室：配置本室教师的档案
我维护的档案  学院：配置学院管理员自己的档案 / 教研室：配置教研室管理员自己的档案
```

`我维护的档案` 页面（`MyMaintenancePanel.vue`）：

- 无「配置教师 / 下级人员」选择器（只管理自己）；
- 主题必选 → 表格**可多选也可留空**（留空 = 仅附件维护档案）；
- 学期：全学年 / 第一学期 / 第二学期；
- 截止日期留空 → 后端按学年周期补默认值（与配置页同一套 `_deadline_default`）；
- 份数 / 必填 / 说明；
- 列表只显示本人；操作：查看 / 撤销 / 修改配置（截止 + 说明）。

### 接口（新增，全部强制本人）

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/maintenance/self/assignments` | `maintenance:self:view` | 本人维护档案列表（`user_id` 固定当前登录人） |
| POST | `/maintenance/self/assignments` | `maintenance:self:edit` | 新增本人维护档案（`form_ids` 可空 → 仅附件） |
| GET | `/maintenance/self/assignments/{id}` | `maintenance:self:view` | 本人配置详情（含审计历史） |
| PUT | `/maintenance/self/assignments/{id}` | `maintenance:self:edit` | 改截止时间 / 说明 |
| POST | `/maintenance/self/assignments/{id}/cancel` | `maintenance:self:edit` | 撤销（不删记录，状态改 cancelled + 审计） |

强制规则（后端，不靠前端）：

- `user_id` 恒取 `principal.user_id`，请求体**没有** user 字段，无法代他人创建；
- 详情 / 修改 / 撤销前 `_assert_self_assignment`：非本人 → 403
  「只能操作自己的维护档案」；
- 组织归属 `_self_org`：学院管理员 → `college_id=本院, department_id=None`；
  教研室管理员 → `college_id=本院, department_id=本室`。

## 三、权限种子

`bootstrap_data.py`：`_DEPARTMENT_ADMIN_PERMISSIONS` 补齐
`maintenance:self:view` / `maintenance:self:edit` / `maintenance:self:submit`
（学院管理员原本已有）。权限码**数量不变**，部署时 `init_db` 同步 `sys_role_permission` 即可。

## 四、页签（TaskCenterView）

```text
项目档案       学院 / 教研室（maintenance:project:view）
维护档案配置   学院（本院教研室管理员）/ 教研室（本室教师）
我维护的档案   学院 / 教研室管理员（maintenance:self:view 且非教师）—— 不与配置页混用
待我审核       有审核授权者
```

顺带修正：Phase 52 的「项目下发」页签与 `ProjectDispatchPanel.vue` 未真正下线
（仍被 TaskCenterView 引用，且学院看不到「项目档案」页签）——本轮彻底移除。

## 五、测试

后端 `tests/test_phase53_maintenance_scope_self.py`（离线单测）：

- 学院范围默认按 `DEPARTMENT_ADMIN` 过滤（角色查询被 monkeypatch）；
- 学院指定非 DEPARTMENT_ADMIN 的 user_id → 403；
- 教研室范围只按本室过滤（不加角色条件）；
- `_self_org`：学院 → department_id=None；教研室 → 本室；
- `_assert_self_assignment` 非本人 → 403；本人 → 通过；
- 自服务创建：`form_ids=[]` → 仅附件一条；`form_ids=[1,2]` → 两条；
- 截止留空 → `_deadline_default` 三个学期分支 + 缺配置 400（复用既有规则）；
- 权限种子：学院/教研室/教师三个角色都含 `maintenance:self:*`。

前端：`api/maintenanceSelf.spec.ts`（接口契约）+ `components/MyMaintenancePanel.spec.ts`（无教师选择、仅附件创建）。

## 六、剩余风险

- 学院端「全部」= 本院所有教研室管理员，若某管理员同属多角色会按 `sys_user_role` 命中；
- 自服务维护档案的提交仍走既有教师端通道（`maintenance:self:submit` + `GET /maintenance/mine`）；
- 权限种子变更需要部署时执行 `init_db` 同步（本轮未部署）。
