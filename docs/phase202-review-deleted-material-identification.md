# Phase 202：审核弹窗明确标识被删除材料

> 状态：**已实施（批次 D，2026-10-23）**，见 §十三 实施记录；未部署。
> 面向对象：WorkBuddy。
> 本轮只改审核弹窗的 DTO 与展示，不改删除 / 审核状态机，不改数据库结构。

## 一、问题现象

“待我审核 → 归档后修改”弹窗中显示：

```text
本次变更
修改 0 份 · 新增 0 份 · 删除 1 份

本次变更材料
在线表格 [删除] 同行专家评价统计表
S4-19 同行专家评价统计表 v1 查看填报内容
```

用户无法快速确认到底删的是哪一份材料。

当前行虽然显示了表单名，但表单名不是材料身份：

- 同一张表可以被多名成员各填一份；
- 同一份表可以有多个材料实例；
- `maintenance_item.title` 可以为空；
- 前端在 title 为空时回落到 `form_name`，导致页面看起来像是在“删除一张表”，而不是“删除某个人的一份材料”。

## 二、代码事实

### 2.1 后端 DTO 缺少材料身份字段

`backend/app/services/archive_entry_service.py::list_review_materials()` 当前返回：

```json
{
  "material_id": 123,
  "title": "材料标题或 null",
  "material_type": "FORM",
  "form_id": 75,
  "form_no": "S4-19",
  "form_name": "同行专家评价统计表",
  "form_instance_id": 456,
  "change_type": "DELETED",
  "file_name": null,
  "file_size": null,
  "revision_no": 1,
  "preview_available": true,
  "status": "cancelled"
}
```

缺少：

- `entry_no`（材料编号）；
- `owner_user_id`（材料归属人 id）；
- `owner_name`（材料归属人姓名）；
- `owner_role`（可选，显示教师 / 教研等身份）；
- `prev_status`（删除前状态，可选）；
- `material_display_name`（稳定展示名，可选）。

### 2.2 前端标题回落实质上是在用表单名冒充材料名

`frontend/src/views/TaskCenterView.vue::reviewMaterialTitle()`：

```ts
return row.title || row.form_name || row.file_name || `材料 #${row.material_id}`
```

问题：

- title 为空时显示表单名；
- 用户无法区分“表单”与“材料”；
- 没有材料编号和归属人；
- 删除标记 `[删除]` 只是一个很小的文本标签，视觉层级不足。

## 三、整改目标

1. 删除材料明确显示“材料名 / 材料编号 / 归属人 / 原表 / 内容版本”；
2. 表单名只作为原表信息，不再冒充材料名；
3. 同一表单多人材料时不会混淆；
4. “删除 1 份”点击后能直接定位到被删除材料；
5. 新增、修改材料也使用同一身份字段，保持口径一致；
6. 前端不靠猜、不跨材料映射；
7. 零数据库迁移。

## 四、后端 DTO 扩展

### 4.1 `ReviewMaterialRow` 新增字段

在 `backend/app/services/archive_entry_service.py::list_review_materials()` 返回的每个 item 中新增：

```json
{
  "entry_no": "12314-20261023-1537",
  "owner_user_id": 6,
  "owner_name": "王海峰",
  "owner_role": "TEACHER",
  "prev_status": "finalized",
  "material_display_name": "同行专家评价统计表"
}
```

字段规则：

- `entry_no`：直接取 `MaintenanceItem.entry_no`，空则为 null；
- `owner_user_id`：`item.user_id`；
- `owner_name`：`user_repository.user_labels()` 一次批量解析；
- `owner_role`：可选，使用现有 `roles_for_users()` 一次批量解析；没有角色则 null；
- `prev_status`：删除登记前的材料状态，仅 `cancelled && prev_status` 有值；
- `material_display_name`：后端统一生成，避免前端各写一套：
  - `title` 非空 → title；
  - 否则 `entry_no` 非空 → entry_no；
  - 否则 `"未命名材料 #${id}"`。

不要把 `form_name` 放进 material_display_name 的兜底层级。

### 4.2 批量查询

现有函数已经在循环前批量查：

- ArchiveForm；
- last revision；
- active attachment。

新增：

```text
user_repository.user_labels(session, owner_ids)
user_repository.roles_for_users(session, owner_ids)
```

一次查询，禁止循环 N+1。

### 4.3 前端类型同步

`frontend/src/api/archives.ts::ReviewMaterialRow` 增加：

```ts
entry_no: string | null
owner_user_id: number
owner_name: string | null
owner_role: string | null
prev_status: string | null
material_display_name: string
```

## 五、审核弹窗改版

### 5.1 分开显示删除材料

当前统一行：

```text
[在线表格] [删除] 表单名 ...
```

改为：

```text
本次删除材料（1）
┌─────────────────────────────────────────────────────────────┐
│ [删除] 同行专家评价统计表                                  │
│ 材料编号：12314-20261023-1537                              │
│ 归属人：王海峰（教师）                                      │
│ 原表：S4-19 同行专家评价统计表                              │
│ 原内容版本：v1                                             │
│ [查看删除前填报内容]                                       │
└─────────────────────────────────────────────────────────────┘
```

要求：

- 删除块标题明确写“本次删除材料”；
- `[删除]` 标签使用 danger；
- 材料名、编号、归属人必须单独成行；
- 表单名只显示在“原表”字段；
- `material_id` / `entry_no` 不得省略；
- 对文件材料显示原文件名。

### 5.2 新增 / 修改材料区

其余变更继续显示在：

```text
本次新增材料（N）
本次修改材料（N）
```

每行也显示：

```text
材料名
材料编号
归属人
原表
版本
```

### 5.3 摘要可定位

“本次变更”计数：

```text
修改 0 份 · 新增 0 份 · 删除 1 份
```

删除数字应可点击：

- 点击“删除 1 份”滚动到“本次删除材料”区块；
- 删除块高亮 1 次；
- 不打开新页面。

### 5.4 查看内容

对 `change_type=DELETED` 的在线表格：

- 按钮文案从“查看填报内容”改为“查看删除前填报内容”；
- 仍复用现有 `openArchiveCompare()` / review compare；
- 不需要新增后端接口；
- 若材料已被真删，按钮不显示。

## 六、推荐展示函数

前端不要再用：

```ts
row.title || row.form_name || ...
```

改为只读后端下发的：

```ts
row.material_display_name
```

表单信息单独：

```ts
`${row.form_no ?? '—'} ${row.form_name ?? '—'}`
```

归属人：

```ts
`${row.owner_name ?? '—'}${row.owner_role ? `（${roleLabel}）` : ''}`
```

## 七、后端测试

1. `title` 为空、`entry_no` 非空 → `material_display_name=entry_no`；
2. 两者都为空 → `未命名材料 #id`；
3. `owner_name` / `owner_role` 正确批量解析；
4. DELETED 行返回 `prev_status`；
5. ADDED / MODIFIED 行也返回 entry_no / owner；
6. 多份材料使用同一表单时不会被合并；
7. 无 N+1 查询（可在调用点统计用户标签查询次数）。

## 八、前端测试

1. 删除块标题显示“本次删除材料（1）”；
2. 删除行显示材料编号；
3. 删除行显示归属人；
4. 删除行把表单名放在“原表”字段；
5. `title` 为空时显示 `entry_no`，不显示 form_name 冒充材料名；
6. 点击“删除 1 份”能滚动到删除块；
7. “查看删除前填报内容”仍调用原审核对比弹窗；
8. 文件材料显示文件名、归属人、编号。

## 九、实施顺序

1. 后端补 DTO 字段和批量标签查询；
2. 更新 `ReviewMaterialRow` 类型；
3. 审核弹窗拆分删除 / 新增 / 修改区块；
4. 更新摘要点击定位；
5. 补后端与前端测试；
6. 跑 backend ruff / 定向 pytest / 全量 pytest；
7. 跑 frontend vue-tsc / eslint / vitest / build；
8. 前后端一起部署；
9. 用本次审核样本验收。

## 十、明确禁止

1. 不允许继续用表单名代替材料名；
2. 不允许只改前端文案、不补 entry_no / owner；
3. 不允许在循环里逐条查用户姓名；
4. 不允许把同一张表的多份材料合并；
5. 不允许删除块只显示版本号；
6. 不允许把删除前内容预览做成新接口，复用现有审核对比即可。

## 十一、一句话交付标准

**审核弹窗必须让人一眼看清：删的是哪份材料、材料编号是什么、属于谁、来自哪张表、原内容版本是几。**

## 十二、补充：审核对比弹窗也必须标识材料身份

> 2026-10-23 截图复核追加。

### 12.1 当前现象

审核弹窗中可能出现：

```text
[删除] 现代教育技术开发应用情况 S7-7 ... v2
[删除] 现代教育技术开发应用情况 S7-7 ... v1
```

两条材料来自同一张表，`title` 均为空，页面只能回落到 `form_name`，因此看起来完全一样。

点击“查看本次修改”后，对比弹窗又显示：

```text
表1｜S7-7 现代教育技术开发应用情况
表2｜S7-7 现代教育技术开发应用情况
```

仍无法判断哪一块对应哪位成员、哪份材料。

### 12.2 根因

1. `ReviewMaterialRow` 缺 `entry_no` / owner 字段；
2. 对比块 `ReviewCompareBlock` 只有 `instanceId` 和 `FormInstance`；
3. 对比弹窗标题只按块序号和表单信息拼接；
4. 两个材料的 `form_instance_id` 不同，但页面没有把这个差异可视化；
5. 删除材料在对比弹窗里的右栏仍统一叫“修改后（在线表格）”，没有“删除前内容”的语义。

### 12.3 后端补充字段

`list_review_materials` 的每行除 Phase 202 正文已有字段外，必须确保：

```text
material_id
entry_no
owner_user_id
owner_name
owner_role
material_display_name
change_type
form_instance_id
revision_no
```

审核实例接口可以继续使用现有 `FormInstanceRead`；前端用 `form_instance_id` 或 `entry_id` 与 `reviewMaterials` 精确配对。

### 12.4 前端对比块补充

`ReviewCompareBlock` 增加：

```ts
materialId: number | null
entryNo: string | null
ownerName: string | null
ownerRole: string | null
changeType: ReviewMaterialRow['change_type'] | null
```

`openArchiveCompare()` 在创建 block 时：

```text
按 row.form_instance_id 或 row.entry_id
→ 从 reviewMaterials 精确找到材料
→ 把 materialId / entryNo / ownerName / ownerRole / changeType 写入 block
```

禁止按数组顺序猜配对。

### 12.5 对比块标题

标准格式：

```text
材料：{entry_no 或 material_display_name}｜归属人：{owner_name}｜
原表：{form_no} {form_name}｜内容版本：v{revision_no}
```

删除材料显示红色 `[删除]`。

示例：

```text
[删除] 材料：T-1005-20261022-1950｜归属人：陈志郭｜
原表：S7-7 现代教育技术开发应用情况｜v1
```

另一块必须能清楚显示：

```text
[删除] 材料：1234567890-20261022-1950｜归属人：张三｜
原表：S7-7 现代教育技术开发应用情况｜v2
```

### 12.6 删除材料的对比语义

对 `change_type=DELETED` 的块：

```text
左栏：原件（本轮修改前）
右栏：删除前填报内容
```

不要继续统一写“修改后（在线表格）”。

### 12.7 测试

1. 同表单两份删除材料：
   - 两条审核行分别显示不同 `entry_no` / 归属人；
2. 对比弹窗生成两个 block：
   - 分别绑定正确 `materialId` / `form_instance_id`；
   - 标题包含各自材料编号和归属人；
3. 不按数组下标错配；
4. 删除材料右栏标题为“删除前填报内容”；
5. 文件材料删除行显示文件名、归属人、材料编号；
6. 普通修改材料仍显示“修改后（在线表格）”。

### 12.8 验收标准

审核人看到两个同表材料时，必须在不打开其他页面的情况下直接分辨：

```text
是哪份材料
编号是什么
属于谁
内容版本是几
哪一份被删除
```

不能只显示“表1 / 表2 + 表单名”。

## 十三、实施记录（2026-10-23）

> 批次 D 已完成：后端 DTO + 审核弹窗 + 审核对比弹窗。**未部署**（等部署凭据），
> 需用 S7-7 双材料样本在现场复核一次。

### 13.1 后端（`archive_entry_service.py`）

1. 新增纯函数 `review_material_display_name(item, *, material_id)` —— 层级
   `title → entry_no → 未命名材料 #id`，**`form_name` 不在兜底层级**（§4.1）。
2. 新增纯函数 `review_material_identity(item, *, change_type, owner_labels, owner_roles)` ——
   一次装配 `entry_no` / `owner_user_id` / `owner_name` / `owner_role` / `prev_status` /
   `material_display_name`。拆成纯函数是为了单测能脱离 ORM 直接断言语义。
3. `list_review_materials()` 循环前**各一次**批量取 `user_labels` / `roles_for_users`
   （`owner_ids` 空则一次都不发）；返回行合并上述身份字段。
4. `prev_status` **只对 `DELETED` 行下发**（§4.1 原文“仅 cancelled && prev_status 有值”）：
   非删除行即便行上带着残留值也置 `None`，避免审核人误读。

### 13.2 前端（`TaskCenterView.vue` / `api/archives.ts`）

1. `ReviewMaterialRow` 补齐六个身份字段（§4.3）。
2. 展示名改读 `material_display_name`（`materialDisplayName()`），
   **删除**旧回落链 `row.title || row.form_name || row.file_name`（§6）。
   表单名只出现在「原表」项（`materialFormText()`）。
3. 材料清单按 `change_type` **分三块**：`本次删除材料（N）` / `本次新增材料（N）` /
   `本次修改材料（N）`，空块不渲染；删除块排最前、整行淡红底、`[删除]` 用 danger 标签（§5.1）。
4. 每行四行身份信息：材料编号 / 归属人（含 `RoleTag` 角色）/ 原表（文件材料为文件名）/
   内容版本（删除行写“删除前内容版本”）。
5. 「本次变更」三个计数**各自可点**（0 份 disabled）→ 平滑滚动到对应块 + 高亮 1.6s（§5.3）。
6. `ReviewCompareBlock` 增 `materialId` / `entryNo` / `materialName` / `ownerName` /
   `ownerRole` / `revisionNo` / `changeType`（§12.4）。
7. **精确配对**：`findReviewMaterialForInstance()` 先 `instance.entry_id → material_id`
   （维护档案：实例回链材料），再 `instance.id → form_instance_id`（项目 / 手工档案）；
   两把键都不中就返回 `null`，**不按数组顺序猜**、**不编造身份**（§12.4 禁止项）。
8. 对比块标题 `compareBlockTitle()` 按 §12.5 格式输出
   `材料：{entry_no 或材料名}｜归属人：{姓名}｜原表：{编号 表名}｜内容版本：v{n}`；
   删除块前置 danger「删除」标签；配不到材料时退化为 `表N｜{编号 表名}`。
9. 右栏标题 `compareRightPaneTitle()`：删除材料为「删除前填报内容」，其余仍是
   「修改后（在线表格）」（§12.6）；材料行按钮同步为「查看删除前填报内容」（§5.4，仍复用
   `openArchiveCompare`，**没有新接口**）。
10. `openArchiveCompare()` 若材料清单未加载会先补拉一次，保证块上身份不为空。

### 13.3 测试与门禁

| 门禁 | 结果 |
| --- | --- |
| `ruff check app tests` | All checks passed |
| `pytest tests/test_phase202_review_material_identity.py` | 20 passed（新增） |
| `pytest`（全量） | **3194 passed / 9 failed / 10 skipped** —— 9 个失败全是本机无 PostgreSQL 的 `WinError 1225` 基线，非回归 |
| `vue-tsc --noEmit` | 通过 |
| `eslint .` | 0 error（3 个既有 warning，在 `ArchiveOverviewTab.vue`，与本批无关） |
| `vitest run` | **125 文件 / 1466 通过**（新增 `phase202ReviewMaterialIdentity.spec.ts` 19 条；`phase101` 改 1 条断言） |
| `vite build` | 成功 |

反向验证：临时去掉 `prev_status` 的 `change_type == "DELETED"` 门控 →
`test_identity_prev_status_only_for_deleted` 立即 2 条红（还原后 20 passed）。

### 13.4 与方案的差异（均为收窄，无功能缺口）

1. 身份字段没用“写进 dict 字面量”，而是抽成 `review_material_identity()` 纯函数 ——
   只为可测，输出完全一致。
2. `prev_status` 门控到 `DELETED`：方案 §4.1 写的是“仅 `cancelled && prev_status` 有值”，
   本实现按“仅删除行下发”落地。
3. 项目 / 手工档案若既无 `entry_id` 又无 `form_instance_id`，对比块**不显示材料身份**，
   只显示 `表N｜表单编号 表单名` —— 宁可少显示，也不猜。
4. 材料清单为空时「本次变更」计数按钮 disabled（不弹提示、不跳页）。

