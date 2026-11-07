# Phase 163：撤销 = 整档物理删除

> 2026-10-19 用户裁决。前置 Phase 163A（移除复活）已在 `e0a88ec` 落地。
> 本阶段**只做维护档案**这条链，项目档案的撤销行为一个字没动。

## 1. 口径

维护档案的「撤销」不再是软撤销（`assignment.status = cancelled`），也不再升级为
`archive.status = void`，而是：

> 删除该维护档案下的**全部**配置、材料、文件、版本、审核记录、授权行和档案本体，
> 物理删除，不可恢复。只留一条 `operation_log` 审计快照。

删除范围（逐项，与实现一一对应）：

| 对象 | 怎么删 |
|---|---|
| `maintenance_assignment` | `_discard_draft_core(delete_assignments=True)` 里 `delete(...).where(id.in_(assignment_ids))` |
| `maintenance_item` | `_hard_delete_material` 内部删除 |
| `archive_revision` / `archive_version` | 同上（按材料逐层） |
| `archive_file` + 存储层原文件 / PDF | 同上（`get_storage_driver().delete`） |
| `archive_form_instance` / `archive_form_data` | 同上 |
| `archive_form_pdf` / `archive_form_attachment` | 同上 |
| `review_record` | FK CASCADE（档案删除时随行清除） |
| `archive_view_grant` / `review_grant` | `archive_grant_repository.delete_for_archive` |
| `archive` 本体 | `archive_repository.hard_delete` |
| 审计 | **保留一条** `operation_log`，`detail` 含 `archive_no` / `materials` / `assignments` / `files_removed` / `objects_pending` / `reason` |

保留这条审计是**明确要求**（用户 §1：「如果连这条审计也不要，必须再明确一次」）。

## 2. 为什么不新写一套删除

`archive_service._discard_draft_core()` 早就是这个项目唯一的整档级联
（Phase 96 落地「丢弃从未提交过的草稿」时抽出来的），材料级再委托
`archive_entry_service._hard_delete_material()`。它有两条现成的安全语义：

- `write_audit=False` —— 整档删只写**一条**档案级审计，不产生 N 条「材料删除」噪音；
- `enforce_handover=False` —— 档案本体随后就物理删，接棒没有落点，不能过 DR-001 的守卫。

本阶段只加一个开关 + 一处顺序修正：

```python
async def _discard_draft_core(
    ...,
    delete_assignments: bool = False,
) -> ArchiveDiscardResult:
    items = ...
    # ⚠️ 顺序不能反：材料删完 item.assignment_id 就取不到了
    assignment_ids = {int(it.assignment_id) for it in items if it.assignment_id is not None}

    for item in items:
        await archive_entry_service._hard_delete_material(...)

    if delete_assignments and assignment_ids:
        await session.execute(
            delete(MaintenanceAssignment).where(MaintenanceAssignment.id.in_(assignment_ids))
        )
    ...
```

`ArchiveDiscardResult` 补 `assignments: int = 0` 与 `objects_pending: int = 0`。
**`objects_pending` 的意义**：物理文件删除失败只记日志、不阻断响应（磁盘/OSS 抖动
不该让「撤销」失败），但必须让调用方知道「库里删了、盘上可能还有」，留给后续
清理脚本处理 —— 静默吞掉就是永久脏数据。

## 3. 入口收敛

| 入口 | 改前 | 改后 |
|---|---|---|
| `cancel_assignment`（配置页） | 改状态；最后一份材料时升级为整档 `void` | 调 `revoke_maintenance_archive_core`；**项目档案分支保持改状态** |
| `cancel_self_assignment`（本人） | 同上 | 同上 |
| `void_maintenance_archive` | 整档 `void` + 配置 `cancelled` | **deprecated 别名**，内部调撤销核心；前端不再调用；路由保留（存量脚本/老客户端还在打） |
| `void_self_maintenance_archive` | 同上 | 同上 |
| `delete_assignment_record` / `delete_self_assignment_record` | 清理孤儿配置 | **不变**，只用于「档案已经不在」的孤儿行；进行中的配置提示「请先撤销」 |

为什么项目档案不能整档删：它承载的是**别人下发的**项目材料。删掉等于毁掉别人的项目档。
所以 `cancel_assignment` 里先判 `archive_type`，维护档案走撤销核心，项目档案走老路径。

## 4. 权限

| 角色 | 范围 |
|---|---|
| 超管 | 任意维护档案 |
| 学院 | 本院范围内 |
| 教研室 | 本室范围内 |
| 教师本人 | 只有自己的材料 → 可整档删；**含他人材料 → 403** |

403 文案：`该档案含他人材料，请联系管理员撤销`。

判断放在**删之前**（先数材料归属，再决定删不删）。不做「先删自己的、发现问题再回滚」——
物理删除没有回滚可言，删了一半的档案比 403 难收拾得多。

## 5. 幂等

- 档案已不存在 → `200 {already_revoked: true}`；
- `assignment` 已不存在 → `200`；
- **不返回 404 / 500**。

理由：撤销是用户点的「结束这件事」，第二次点（网络重试、双开）不该报错，
更不该因为「已经没了」而看起来像失败。

## 6. 前端

`MyMaintenancePanel.vue` / `MaintenanceConfigPanel.vue`：

- `⋯` 里删掉「作废」；只留「撤销」；
- 二次确认文案：

  > 撤销将永久删除该维护配置、档案及档案下全部 N 份材料（含他人材料），不可恢复。

- 成功后：刷新列表 → 详情抽屉开着就关 → 后端推 `archives` 实时信号（Phase 161 的
  查询层负责让别的页面跟着更新）；
- 403 时按后端文案提示（含他人材料），不吞成「撤销失败」。

`api/maintenance.ts`：`cancelSelfAssignment` / `cancelAssignment` 保留；
`voidSelfMaintenanceArchive` / `voidMaintenanceArchive` 不再被页面调用（保留导出用于兼容）。

**`canCancelRecord` 的终态护栏收窄到项目档案分支**：维护档案要能整档撤掉，
终态材料挡在这里会让「已提前提交」的档案永远撤不了（那正是 Phase 162 的场景）。
护栏没松 —— 项目档案仍是「终态 → 不给撤销」，且判断先于超管短路。

## 7. 存量 void 清理脚本

`backend/scripts/cleanup_void_maintenance_archives.py`（单独一笔提交）：

- 默认 **dry-run**：只查、只出清单、`session.rollback()`，绝不回写；
- `--apply` 必须同时给 `--backup`，否则 **exit 2 且在开库之前**返回；
- 逐档独立事务，逐条复用 `revoke_maintenance_archive_core`（脚本里一行级联删除都不写）；
- 目标集三条同时成立：`archive_type = MAINTENANCE`、`status = void`、`deleted_at IS NULL`；
- 清单 JSON：`archive_id / archive_no / materials / files / assignments`；
- 备份路径写进审计 `reason`，事后能追到「按哪份清单删的」。

**不自动在部署时执行。** 先在真库 dry-run、人工核对清单，再 `--apply`。

## 8. 测试

`backend/tests/test_phase163_revoke_full_delete.py`（11 例）：

1. 一个档案 N 份材料 → 全删后 assignment / item / revision / version / file /
   form_instance / review_record / grant / archive 全为 0；
2. 档案含他人材料 → 教师 403 且**一行都没删**；
3. 管理员可删含他人材料的档案；
4. 重复撤销 → 第二次仍 200（不 404 / 500）；
5. 审计只有一条 `revoke_maintenance_archive`，`detail` 计数正确；
6. 项目档案 `void` 行为不变（走老路径，不整档删）；
7. `void_*` 别名不写 `ArchiveStatus.VOID`（源码守卫 + 行为）。

`backend/tests/test_phase163_void_cleanup_script.py`（4 例）：
缺 backup 不开库、dry-run 不连库但落清单、apply 必须走 revoke 核心、筛选三条齐全且无 PROJECT。

前端（改口径但不删断言）：

- `phase98MaterialIntegrity.spec.ts`：终态护栏 → 项目档案分支；
- `phase101VoidArchiveAndAmendGuard.spec.ts`：整段「作废」规格重写成「全删」规格；
- `phase148LastMaterialCancelVoids.spec.ts` / `phase152ArchiveCompactRow.spec.ts` /
  `capabilityRenderPoints.spec.ts`：「作废入口」断言改成「入口不存在 + 撤销在位」；
- `MyMaintenancePanel.spec.ts`：删掉「已恢复」文案用例。

## 9. 门禁（实值）

| 门禁 | 结果 |
|---|---|
| `pytest -q`（全量） | **2444 passed / 9 failed / 10 skipped**；9 条全是 `ConnectionRefusedError`（本机无 PostgreSQL 的既有基线） |
| `ruff check app tests scripts` | exit 0 |
| `mypy app` | 17 errors（基线 15 + `archive_entry_service` 行号平移 2 处），**改动文件零新增** |
| `vitest run` | **1133 passed（102 files）** |
| `vue-tsc --noEmit` | exit 0 |
| `eslint src` | 0 error / 3 warning（`ArchiveOverviewTab.vue`，既有） |
| `vite build` | exit 0（8.92s） |

## 10. 不变式

1. 项目档案的撤销**永远**只改状态，不整档删。
2. 维护档案的撤销**永远**走 `revoke_maintenance_archive_core`，不另写级联。
3. 删 assignment 之前必须先取 `assignment_id`（材料删完就取不到）。
4. 物理文件删除失败不阻断，但必须计数上报（`objects_pending`）。
5. 撤销**幂等**：第二次 200，不 404。
6. 含他人材料时教师 403，判断在删之前。

## 11. 已知边界

1. **存量 `void` 档案不会自动消失** —— 要跑脚本（§7）。跑之前，这些档案仍在列表里
   显示「已撤销」（Phase 164 改的文案），点撤销会走新语义整档删。
2. `review_record` 依赖 FK CASCADE；若某张表历史上漏了 `ondelete="CASCADE"`，
   删档案时会报外键错（会在 `pytest` 的集成用例里暴露，本机无 PG 验不到）。
3. 教学档案的**物理文件**如果被同路径复用（理论上不会），删除会顺带清掉新文件 ——
   路径由 `archive_file` 行唯一定位，不做兜底猜测。
4. 「撤销」目前没有二次身份校验（只有二次确认弹窗），管理员误点即不可恢复。
   若需要「输入档案编号确认」之类的强确认，是另一单。
