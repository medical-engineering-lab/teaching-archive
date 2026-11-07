# Phase 86：`maintenance:override` 不得覆盖「学院锁定的项目配置」

> 落档日期：2026-10-07 | 来源：用户"学院配了，教研还能改" + 线上实测定位 | 状态：**已实施（见 phase90 §2.6）** | **无数据库迁移**

## 0. 一句话

教研管理员持有 **`maintenance:override`** → `_can_override_config` **第一行直接放行** →
后端闸门不拦（PATCH 200）、能力位全 true（前端看着置灰其实是自己判的）。
修法：**把 `maintenance:override` 从「覆盖学院锁定」的放行集合里移除**，只留 `is_super` + `maintenance:project:dispatch`。

> ✅ **已实施**：2026-10-07 并入 `docs/phase90-archive-delete-list-parity-review-diff.md` §2.6
> （§2.6.1 放行集合收窄 + §2.6.2 `config_source_for_principal` 同源修复），本文保留为**来源与实证记录**。

## 1. 线上实测（2026-10-07，教研管理员 id=6）

```
permissions: maintenance:configure ✓  maintenance:assign ✓  maintenance:override ✓  project:dispatch ✗
命中放行集合？ True          ← 就是这一行

archive 223（截图那条 212313124）：
  config_json.sources = remark/deadline/form_ids/category_id/archive_mode/owner_user_id（全 ADMIN/COLLEGE）
  GET  /maintenance/projects/223/config → capabilities = {八个全 true}
  PATCH deadline 2027-08-31 → 2027-12-31 → HTTP 200（改成功；已改回）
```

**这条同时解释**：后端能改（闸门被 override 早退）+ 能力位全 true（能力位里也有同一个 `if _can_override_config(...)` 分支）。

## 2. 拍板：方案 B —— 收语义，不动权限授予

```python
def _can_override_config(principal: Principal) -> bool:
    """谁能覆盖**学院锁定的配置字段** —— 只认学院与超管。

    2026-10-07 变更：**移除 `maintenance:override`**。
    该校验的本意是"教研室可越权处理**本室维护项**"，而"推翻学院已下发的项目配置"是另一件事；
    两者共用一个位，正是"学院锁了、教研照样能改"的根因。
    """
    return bool(
        principal.is_super
        or "maintenance:project:dispatch" in set(principal.permissions)
    )
```

**为什么不选 (A) 收权限**：`maintenance:override` 可能还被"越权处理本室维护项/审批"等场景使用，
直接回收会打断既有能力；**改判据只影响"学院锁"这一件事**，面小、可控。
（若排查发现它**只**服务于改学院配置，再考虑顺带清权限。）

## 3. 实施前必做：只读排查（不写代码）

```bash
grep -rn "maintenance:override" backend/app frontend/src | grep -v test
```
逐条确认每个判定点属于哪一类：
- **A 类（应保留）**：改本室维护项 / 审批 / 状态 → override 继续生效
- **B 类（应改）**：改**学院锁定的项目配置字段** → 走 §2 的新判据

> 排查结果决定是否还要动 `bootstrap_data._DEPARTMENT_ADMIN_PERMISSIONS`（**默认不动**）。

**排查结论（2026-10-07，实施时执行）**：`_can_override_config` 全仓**只有 2 个调用点**
（`_assert_field_writable()` 早退 / `project_config_capabilities()` 的 `privileged`），
其余 15 处 `maintenance:override` 判定点**全部属 A 类**（`can_administer_maintenance` / 附件通道 /
成员维护通道 / 端点路由闸门）→ **只改判据，权限授予不动**。

## 4. 与 phase85 的合并（两条一起修，一次测过）

| 文档 | 管什么 | 关系 |
|---|---|---|
| **phase85** `docs/phase85-config-capabilities-align.md` | 能力位与写入闸门**同源**（`_config_field_locked`） | 两处**都调**同一个判据 |
| **phase86（本文）** | `_can_override_config` 的**放行集合**收窄 | 是 phase85 那个判据的"早退分支" |

**最终形态（唯一正确写法）**：
```python
def _config_field_locked(archive, field) -> bool:          # 唯一判据
    return config_field_source(archive, field) in CONFIG_LOCKING_SOURCES

def _assert_field_writable(archive, principal, *, field, label):
    if _can_override_config(principal):            # phase86：只留超管 + 学院
        return
    if _config_field_locked(archive, field):       # phase85：与能力位同源
        raise forbidden(f"{label}已由学院设置，不能修改")

def project_config_capabilities(archive, principal):           # phase85：读同一判据
    if _can_override_config(principal):                        # phase86：同一放行集合
        return {k: True for k in ALL_CAPS}
    return {k: not _config_field_locked(archive, f) for k, f in FIELD_CAP_MAP.items()}
```

## 5. 测试清单

- **override 不再覆盖学院锁**：教研身份 + 字段已锁 → 写入 **403**、capability **false**
- **override 仍可用于其它场景**（A 类判定点）→ 逐个断言**行为不变**（回归，防误伤）
- **学院 / 超管** → 改任何字段都通过（`project:dispatch` / `is_super` 分支）
- **学院留空的字段** → capability true、写入通过
- **能力位与闸门同向**（phase85 §5 那条"判据同源"用例一并跑）
- **不自锁（phase90 §2.6.2 新增）**：教研写一个未锁字段 → 来源记 `DEPARTMENT` → **仍可再改**

## 6. 端到端验收（用 archive 223 复验，与实测同口径）

1. 教研拉 `GET /maintenance/projects/223/config` → 被锁字段 `can_edit_*` = **false**
2. 教研直调 `PATCH /maintenance/projects/223/config` 改 `deadline` → **403**「截止日期已由学院设置，不能修改」
3. 改**学院留空**的字段（若有）→ **200**
4. 学院身份或超管改同一字段 → **200**（放行集合未误伤）
5. 教研端界面：被锁字段置灰 + 「已由管理员设置」（**与 capability 一致**，不再"自己判"）

## 7. 风险 / 不做

| 项 | 说明 |
|---|---|
| 风险 1 | §3 排查若发现 override 确有"改学院配置"的业务需求 → **先回用户确认**，不要直接删判据（已排查：无） |
| 风险 2 | `_can_override_config` 是**多处调用**的公共函数（配置/成员/状态…）→ 改它会影响所有调用点，**必须逐个过一遍 §3 的 A/B 分类**（已确认只有 2 处调用） |
| 风险 3 | 改完教研端会有"以前能改、现在置灰"的观感变化 → 属**预期修复**，需在发布说明里写清 |
| 风险 4 | **存量数据**：历史上由教研写入的字段被标成 `ADMIN`（锁定来源）→ 收窄后教研改不动。phase90 §6 风险 7 登记，**本轮不回填** |
| 不做 | 本轮**不动** `bootstrap_data` 的权限授予；不改 `CONFIG_LOCKING_SOURCES` 集合；不动 `can_administer_maintenance()` 的 override 判定链 |
