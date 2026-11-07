# Phase 196：材料删除、配置接棒与提交结果一致性整改

> 状态：方案，待实施。
> 面向对象：WorkBuddy。
> 本轮只修现有删除流程，不新增业务类型，不放宽维护配置的唯一承载保护。

## 一、用户看到的问题

在“档案中心 → 已归档项目档案 → 材料清单”里，点击材料“删除”后：

1. 材料显示红色“已删除”；
2. 再点右上角“提交修改”；
3. 页面提示提交成功，但材料仍留在列表里，且仍显示“已删除”。

用户合理预期是：**提交成功后材料应消失；如果系统不能删，就不能把它显示成已删除，更不能提示提交成功。**

## 二、线上实测结论

以档案 284、285 为样本，问题不是缓存，也不是提交接口失败。

### 档案 284

- 材料：`T-1003-20261022-1950`（张伟）
- `maintenance_item.status = cancelled`
- `prev_status = finalized`
- `assignment_id` 非空
- 11:01:01 登记待删；
- 11:01:04 `amend_submit` 免审提交成功；
- 真正清理时日志：

```text
amend_purge_material_skipped
entry_id=372
reason=该材料是维护配置的唯一承载，找不到接棒材料，不能删除；请先让当事人新建一份同表材料
```

### 档案 285

- 材料：`T-1002-20261022-1950`（李晓梅）
- 第一次在 11:00:24 登记待删，11:00:28 提交；
- 清理同样因“唯一承载、无接棒材料”被跳过；
- 11:03:23 又对已经 `cancelled` 的材料删除了一次；
- 第二次删除把 `prev_status` 从 `finalized` 覆盖成了 `cancelled`；
- 11:03:26 再次提交成功，材料仍然保留。

## 三、根因

### 3.1 材料删除是两段式

已归档档案的材料删除流程：

```text
点击删除
→ status=cancelled，prev_status=删除前状态
→ 档案进入 ARCHIVE_AMEND_DRAFT
→ 用户提交修改
→ 系统执行 finalize/purge
→ 清理成功才物理删除材料
```

因此材料第一次被点删除时，只是“待删”，不是真正删掉。

### 3.2 真删前必须做维护配置接棒

材料若挂了维护配置（`assignment_id` 非空），删除前必须找到另一份接棒材料。接棒条件必须同时满足：

1. 同一档案；
2. 同一归属人；
3. 同一张表（`form_id` 相同）；
4. 未 `cancelled`；
5. `assignment_id IS NULL`；
6. 不是当前材料本身。

284 的张伟、285 的李晓梅都没有符合这六条的另一份材料，所以真删被 DR-001 守卫拦下。这个守卫本身是对的，不能删除。

### 3.3 提交阶段吞掉了“没删成功”

`purge_amend_cancelled_materials()` 逐条清理时捕获 `BusinessError`，只写 warning 日志并 `continue`，最终：

- 提交事务仍成功；
- 档案仍回到 `archived`；
- 操作日志只记 `amend_submit approved=true`；
- 没有把“材料未清理”的结果返回前端；
- 前端只显示“提交成功”。

这是本轮最需要修的契约缺口。

### 3.4 列表把 `cancelled` 当成“已删除”继续展示

`list_archive_entries()` 当前查询该档案下所有 `maintenance_item`，没有过滤 `cancelled`。

前端将：

```text
maintenance_item.status == cancelled
```

显示为红色“已删除”。

所以数据库里仍是实际存在的 cancelled 行，刷新、换浏览器、重新登录都不会消失。

### 3.5 重复删除会覆盖 `prev_status`

当材料已经是 `cancelled` 时再次点击删除，现有逻辑仍会执行：

```text
item.prev_status = entry_status(item)
```

于是 `prev_status` 从原来的 `finalized` 被覆盖成 `cancelled`，破坏恢复语义。

## 四、整改目标

1. 删除前先判断能否接棒，不能接棒时**立即报错，不写 cancelled**；
2. 提交前再次检查待删材料是否都可清理，不可清理时**不返回成功**；
3. 提交成功且材料真删后，材料从正常列表消失；
4. 正常材料列表不展示已完成的 cancelled 历史；
5. 对存量卡住的数据单独标识和处理，不把历史 cancelled 一律隐藏掉；
6. 重复删除同一材料必须幂等，不得覆盖 `prev_status`；
7. 不放宽维护配置唯一承载保护，不产生无配置承载的孤儿材料。

## 五、后端整改

### 5.1 删除前置校验：先找接棒，后写状态

改造 `archive_entry_service.delete_maintenance_material()` / `_cancel_material_for_amend()`：

当前顺序：

```text
ensure amend draft
set prev_status
set cancelled
flush
```

目标顺序：

```text
计算删除模式
→ 若 assignment_id 非空：先执行接棒候选检查
→ 找不到候选：返回 409，不创建 amend_draft、不写 cancelled、不改 prev_status
→ 找到候选：再创建 amend_draft、写 prev_status、写 cancelled
```

建议抽出纯预检函数，输出可直接用于前端提示的结构：

```json
{
  "code": 40900,
  "message": "该材料是维护配置的唯一承载，不能直接删除",
  "data": {
    "archive_id": 284,
    "entry_id": 372,
    "owner_user_id": 11,
    "owner_name": "张伟",
    "form_id": 75,
    "required_action": "请先为张伟新建或保留一份同表的有效材料，再删除当前材料"
  }
}
```

不要只在异常字符串里拼原因，前端需要结构化字段才能给出可操作提示。

### 5.2 重复删除幂等

`delete_maintenance_material()` 开头增加：

- 若 `status == cancelled` 且 `prev_status` 非空 → 直接返回“已在待删状态”，保持原 `prev_status`；
- 若 `status == cancelled` 且 `prev_status` 为空 → 视为历史留档，返回 409，不允许再次登记；
- 任何情况下都不能把 `prev_status` 写成 `cancelled`。

### 5.3 清理函数返回结构化结果

把：

```python
purge_amend_cancelled_materials(...) -> int
```

改为结构化结果，建议：

```python
{
    "purged_ids": [372],
    "blocked": [
        {
            "entry_id": 374,
            "owner_user_id": 10,
            "owner_name": "李晓梅",
            "form_id": 76,
            "reason": "找不到接棒材料"
        }
    ]
}
```

若要保持旧调用兼容，可新增 `purge_amend_cancelled_materials_detailed()`，旧函数只返回 `len(purged_ids)`，但提交流程必须使用 detailed 版本。

### 5.4 提交前统一预检

在 `submit_amend()` 调用 `_settle_amend_products(settle=True)` 之前，先检查本轮所有待删材料：

- 能接棒 → 继续；
- 任一不能接棒 → 抛 409，档案继续保持 `ARCHIVE_AMEND_DRAFT`；
- 不写 `amend_submit`；
- 不返回 `approved=true`。

这样用户不会看到“提交成功但没删掉”。

### 5.5 清理阶段仍保留兜底

提交前预检通过后，实际清理仍可能因并发或数据变化失败。此时：

- 提交结果必须返回 `entries_purged`、`entries_blocked`；
- `entries_blocked` 非空时前端显示“提交完成，但 N 条材料未清理”，不能显示纯成功；
- 写审计时同步记录 blocked 明细。

### 5.6 列表查询过滤

`list_archive_entries()` 默认只返回：

```text
maintenance_item.status != cancelled
```

新增可选参数：

```text
include_cancelled=false
```

仅以下场景显式传 true：

- 历史记录页；
- 审核详情；
- 数据修复/审计接口。

如果产品需要展示“待处理删除”，不要混在正常材料列表里，另下发：

```json
{
  "pending_delete_count": 2,
  "pending_delete_blocked_count": 2
}
```

由前端单独显示提示条。

## 六、前端整改

### 6.1 正常材料列表不再显示 cancelled

材料列表默认过滤 `cancelled`。这样已完成真删或历史留档材料不占正常业务列表。

### 6.2 删除按钮收到 409 时显示可操作提示

例如：

> 无法删除：这是张伟在本档案中“表75”的唯一维护配置承载。请先为张伟保留或新建一份同表材料，再删除当前材料。

不要用通用“无权限访问该资源”。

### 6.3 提交结果不能只看 HTTP 200

`submitAmend()` 返回后必须检查：

```text
entries_blocked
```

若为空：显示“提交成功”；
若非空：显示 warning/error，并保留详情页，不关闭、不刷新成“全部完成”。

### 6.4 存量问题提示

在档案详情顶部增加只读提示条：

```text
检测到 1 条材料执行了删除登记，但缺少接棒材料，当前未真正删除。
[查看原因]
```

只对：

```text
status=cancelled AND prev_status IS NOT NULL AND assignment_id IS NOT NULL AND 无接棒材料
```

的存量行展示。

## 七、存量数据修复

### 7.1 284 / 285 的处理原则

先恢复为“删除前状态”，不要让用户继续看到“已删除”假象：

- 284 / item 372：`prev_status=finalized` → 恢复 `status=finalized`，清 `prev_status`；
- 285 / item 374：`prev_status` 已被第二次删除覆盖成 `cancelled`，以 operation_log 中 11:00:24 的原始 `finalized` 为准，恢复 `status=finalized`，清 `prev_status`；
- 两份维护配置的 `assignment_id` 保持原值，不得删除、不得改挂到其他用户。

### 7.2 一次性修复脚本

新增仅数据修复脚本：

```text
scripts/repair_pending_material_deletions.py
```

参数：

```text
--dry-run
--write
--archive-id 284
--archive-id 285
```

行为：

1. 找出 cancelled + prev_status 非空 + assignment_id 非空 + 无接棒候选的材料；
2. 默认只打印，不写库；
3. `--write` 只恢复材料状态与原 prev_status；
4. 不删除材料、不删除配置、不修改文件；
5. 每次写操作保留 operation_log 审计。

### 7.3 修复后验收

- 284、285 的正常材料列表不再出现红色“已删除”；
- 张伟、李晓梅的原材料恢复为正常历史材料；
- 维护配置仍各自挂在原材料上；
- 用户以后必须先创建同人同表接棒材料，才能再次发起删除。

## 八、测试清单

### 后端

1. 有配置、无接棒候选 → 删除返回 409，`status/prev_status/archive.review_kind` 均未改变；
2. 有配置、有接棒候选 → 删除登记成功，接棒条件命中；
3. 重复删除 cancelled 行 → 幂等，`prev_status` 不变；
4. 提交时存在 blocked 待删材料 → 返回 409，不写 `amend_submit`，档案仍为修改中；
5. 提交时全部可清理 → 材料物理删除，响应 `entries_purged=N`；
6. 默认材料列表不含 cancelled；`include_cancelled=true` 才可见；
7. 历史 cancelled 且 `prev_status=NULL` 不被修复脚本误改；
8. 284/285 定向修复 dry-run / write 测试。

### 前端

1. 删除被 409 拦截时显示具体接棒要求；
2. 提交返回 blocked 时显示警告，不显示成功；
3. 正常列表不显示 cancelled；
4. 存量 blocked 提示条只在存在未清理待删材料时出现；
5. 提示条不提供“强制删除”按钮。

## 九、实施顺序（WorkBuddy）

1. 先写 Phase 196 实施记录，确认本方案 §四目标；
2. 后端先做删除前置接棒校验 + 重复删除幂等；
3. 后端做提交前 blocked 预检与结构化返回；
4. 后端默认过滤 cancelled，保留显式 include 参数；
5. 前端接 409 与 blocked 返回；
6. 修复脚本先 dry-run，再 `--write` 修 284/285；
7. 跑后端定向、全量 pytest、ruff；
8. 跑前端 vue-tsc、eslint、vitest、vite build；
9. 前后端一起部署；
10. 线上验收 284、285，确认“已删除”消失且维护配置未丢。

## 十、明确禁止

1. 不允许把 DR-001 接棒守卫删掉；
2. 不允许用前端 `v-if` 单独隐藏问题，数据库状态必须同步修；
3. 不允许提交接口继续在 blocked 非空时返回纯成功；
4. 不允许批量把 `cancelled` 行改成 deleted/hard-delete；
5. 不允许把配置转给其他用户；
6. 不允许在没有 successor 时“先释放 assignment_id 再报错”；
7. 不允许修复脚本触碰文件内容和物理存储。

## 十一、验收标准

一句话：**用户点删除时要么得到明确阻止，要么提交后材料真正消失；系统不能再出现“提示提交成功、页面仍显示已删除”的状态。**
