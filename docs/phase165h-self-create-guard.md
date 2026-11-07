# Phase 165H：教师不能自建 + 判重跑在自愈之前

> 2026-10-19。承接 [Phase 165](phase165-maintenance-scope-dedupe.md)（判重收敛为 scope × 档案状态）。
> 165 把「判重判什么」定下来了，165H 补的是**「判重什么时候判」**和**「谁能建」**。
>
> 四件事，一笔收口：教师 guard、判重前移、`IntegrityError` 收窄、前端空兜底。

## 1. 四个洞

| # | 现场 | 后果 | 级别 |
|---|---|---|---|
| 1 | 教师直连 `POST /maintenance/self/assignments` 仍能建 | 口径是「教师没有自建权」，但**前端藏入口 ≠ 后端禁止** | P0 |
| 2 | 自愈（补 item）跑在 scope 判重**之前** | 同一 scope 另有一条 open 档案时，先补出一条重复材料，**从自愈分支绕过判重** | P2 |
| 3 | `except IntegrityError` 捕获所有完整性错误 | FK / CHECK / 字段超长也被翻成「旧任务链路不支持新周期」，排障方向全错 | P2 |
| 4 | 前端只拿到 `blocked > 0`、`blocked_details` 为空时弹空串 | 看起来像「点了没反应」，比不提示更糟 | P3 |

### 1.1 为什么端点层的权限码挡不住

`POST /maintenance/self/assignments` 的依赖是 `maintenance:self:edit`，
而**教师角色本来就有**这个码 —— 它是「填报 / 提交 / 撤销自己的材料」用的，
不能拿掉，否则教师连自己的材料都交不了。

所以「自建」必须按**另一组码**判定，且判定放在**服务层**（端点层只能表达
「填报本人材料」，表达不了「能不能新开一份」这件事的分寸）。

## 2. 谁能自建：权限矩阵

`_assert_self_create_allowed(principal)`：

```python
if principal.is_super or principal.has_permission(
    "maintenance:configure", "maintenance:override", require_all=False
):
    return
raise forbidden(
    "教师不能自行新增维护档案，请由学院/教研室配置",
    ErrorCode.PERMISSION_DENIED,
)
```

| 角色 | 关键权限码 | 能否自建 | 备注 |
|---|---|---|---|
| 超级管理员 | `is_super` | 允许 | 不看权限码 |
| 学院管理员 | `maintenance:override` | 允许 | 建的是**本人**档案，不是替别人建 |
| 教研室管理员 | `maintenance:configure` | 允许 | 同上 |
| 教师 | 只有 `maintenance:self:*` | **403** | `PERMISSION_DENIED` |

两个刻意的取舍：

- **不看 `data_scope`**：`SELF` 不是判据 —— 教师和「只维护自己档案的管理员」都是 `SELF`，
  区分他们的是权限码；
- **不动端点依赖**：`maintenance:self:edit` 仍然挂在路由上（教师的填报 / 提交 / 撤销都要它），
  guard 只挡 `create` 这一条路。

## 3. 判重必须在自愈之前

### 3.1 旧顺序为什么会漏

```text
1. 查 existing（同人 + 同表 + 同任务）
2. existing.status == active 且 item 缺失 → 补 item，continue   ← 自愈
3. 跑 scope 判重
4. 无阻挡 → 新建
```

第 2 步在判重之前就 `continue` 了：只要有一条 `active` 但 `item` 缺行的配置，
而同一 scope 下**另有一条** open 档案挡着，自愈会先补出一条**重复材料** ——
判重根本没机会开口。

### 3.2 新顺序

```text
1. pg_advisory_xact_lock(scope)          ← Phase 165E，串行化「检查 + 创建」
2. find_blocking_maintenance_scope(scope)
3. is_blocking(hit) → is_healthy_in_progress ? skipped : blocked（都 continue）
4. 无阻挡 + existing 是 active 且 item 缺失 → 自愈（只补 item）
5. 否则新建
```

一句话：**自愈只在「这个 scope 确实没有别的 open 档案」时发生。**

两个入口（`create_assignments` / `create_self_assignments`）都是这个顺序，不只改一个。

### 3.3 批量目标先排序（Phase 165I）

`pg_advisory_xact_lock` 是**事务级**锁，会一直持有到事务提交。批量配置若按请求里的
`user_ids` / `form_ids` 原顺序逐个加锁，两个请求一个 `[1, 2]`、一个 `[2, 1]`，就会形成
「A 锁 1 等 2、B 锁 2 等 1」的死锁。

因此两个入口都在循环前先排序：

- `create_assignments()`：`sorted(dict.fromkeys(user_ids))`
- `create_self_assignments()`：`sorted(dict.fromkeys(form_ids))`，空列表仍落 `[None]`

锁 key 不变，只是**获取顺序**确定。测试在 `test_phase165h_self_create_guard.py` §4。

### 3.4 判定调用一律 `is_blocking(hit)`

`find_blocking_maintenance_scope()` 返回 `hit | None`，但 `hit is not None` **不等于拦住
（可能命中一条已归档的档案 = 放行）。所以两个入口都写 `if is_blocking(hit):`，
不再出现 `hit is not None and ...`。

## 4. `IntegrityError` 只认 `uq_maintenance_assignment`

「旧任务链路不支持在同一任务下配置新周期」这句话只对应**一条**唯一索引：
`uq_maintenance_assignment (department_task_id, user_id, form_id)`。

```python
except IntegrityError as exc:
    if not _is_assignment_unique_violation(exc):
        raise
    blocked_details.append({... "reason": _REASON_TASK_CHANNEL_NO_CYCLE})
```

判定逐层往下：

| 顺序 | 取什么 | 结果 |
|---|---|---|
| 1 | `exc.orig.diag.constraint_name` | 有值 → **按名字精确比对**（PostgreSQL 走这条） |
| 2 | `str(exc.orig)` 是否含索引名 | 命中 → 认；不命中 → 不认（SQLite / 包装层） |
| 3 | 都拿不到 | 不认 → 原样抛出 |

有 `constraint_name` 时**不再看消息文本** —— 消息里出现别人的索引名（比如外键报错
引用了整条 DDL）不该被误判成唯一冲突。

## 5. 前端：没有明细也要说话

`blocked > 0` 而 `blocked_details` 为空时，`blockedNotice([])` 返回空串 → 弹窗空白。

新增 `utils/maintenanceBlocked.ts#blockedCountNotice(count, action = '未下发')`：

```text
有 {count} 条{action}，请检查当前档案状态
```

两个面板同一条规则：**有明细就用明细**（说全档案号 / 状态 / 截止），
**没明细就用计数兜底**，绝不一 `message: ''`。

## 6. 测试

`backend/tests/test_phase165h_self_create_guard.py`（16 例）：

| 场景 | 断言 |
|---|---|
| 教师直连自建 | 403 / `PERMISSION_DENIED` / 一条库都没碰 |
| 教研室管理员（`configure`）自建 | 允许，且建的是**本人** |
| 学院管理员（`override`）自建 | 允许 |
| 超管 | 允许 |
| guard 判据源码契约 | 含 `configure` / `override` / `require_all=False`，代码段不含 `self:edit` |
| 端点依赖源码契约 | 仍是 `maintenance:self:edit` |
| open 档案 + active 缺 item（下发） | `blocked`，`item_create` 零调用，`scalar` 零调用 |
| 正常在办 + active 缺 item（下发） | `skipped`，同样零补建 |
| 无阻挡 + active 缺 item（下发 / 自建） | `repaired`，只补 item |
| 源码契约 | 两个入口 `find_blocking...` 都在 `repaired_ids.append` 之前 |
| 撞 `uq_maintenance_assignment` | 转 `blocked` |
| 撞别的约束 | 原样抛 `IntegrityError` |
| `constraint_name` 与消息文本冲突 | 以 `constraint_name` 为准 |

`frontend/src/phase165BlockedNotice.spec.ts`（+3 例）：计数文案非空、非正数返回空串、
两个面板都回落到计数文案。

配套改动（既有测试按新口径更新，非新增行为）：

- `test_phase98_assignment_item_integrity.py`：自愈用例改按管理员身份调（教师已 403）；
  契约测试重写为「判重在前、自愈在后」；
- `test_phase163a_no_revive.py`：自愈用例从「不查 scope」改成「先查 scope 且只查一次」。

## 7. 这次没有做

- 没给 scope 加 `year` / `term`（跨学年草稿仍是另一单）；
- 没恢复「撤销」来放行（撤销 = 整档物理删除，Phase 163）；
- 没删 `uq_maintenance_assignment`（旧任务链路的限制仍在，只是现在会如实说明）；
- 没动 `create_project`（项目档案是另一条链路，不参与这套判重）；
- 没新增教师自建入口（口径就是没有）。
