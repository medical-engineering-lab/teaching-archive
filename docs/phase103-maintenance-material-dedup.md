# Phase 103：维护档案材料去重（`term` 退出幂等键）+ 前端材料状态派生

> 核心一句：**维护档案的材料幂等键只有 `(archive_id, year)`；已归档档案绝不自动补建 draft 材料。**

## 1. 生产现象

| 对象 | 事实 |
|---|---|
| `archive 277` | `MAINT-277`，`archive_type=MAINTENANCE`，`status=archived`，`review_kind=ARCHIVE_AMEND` |
| `item 259` | `term=1`，当前 `v11`，`submit_count=5`，**真实材料** |
| `item 291` | `term=0`，`revision_count=0`，`attachment_count=0`，`title IS NULL`，`entry_no IS NULL` — **空壳** |

用户手动新建维护档案 → 命中既有 `series_key` → 复用 `archive 277`；
打开详情时 `ensure` 用默认 `term=0` 去查材料，而真实材料是 `term=1` → 查不到 → **自动补建** `item 291`。

## 2. 根因

1. **`ensure_archive_entry_for_archive` 用 `(archive_id, year, term)` 当维护档案的幂等键。**
   `term` 对维护档案只是历史属性（同一份材料历史上可能带 `term=1`），不该参与「材料是否已存在」。
2. **已归档档案的 `ensure` 仍会创建材料** —— `archive.status=archived` 只影响能力位
   （`can_add_entry=false`），但 `ensure` 走的是自己的 `can_ensure_entry` 闸门，不看档案状态。
3. **手动新建命中已归档 series 时不拦** —— `_link_series` 只复用 `get_or_create_archive_series`
   返回的 archive，不校验其 `status`，于是往已归档档案里塞 draft 材料。

## 3. 后端修复

### 3.1 新增维护档案专用查找（`archive_entry_service.py`）

```python
async def _find_maintenance_entry(session, *, archive_id: int, year: int) -> MaintenanceItem | None
```

查询条件：`archive_id` 相同 · `year` 相同 · `status != cancelled` · `order by id asc` · `limit 1`。

**`term` 不参与** —— 这是本次修复的核心。

### 3.2 `ensure_archive_entry_for_archive` 分流

```
维护档案 → item = _find_maintenance_entry(archive_id, year)   # 忽略 term
项目档案 → item = _find_entry(archive_id, year, term)          # 口径不变
```

维护档案复用到的既有材料若 `term=1`，`target_term` 取该材料的 `term`（只读展示用），
**不会再按 `term=0` 另建一份**。

### 3.3 终态闸门（`archive_is_closed`）

`archive.status ∈ {archived, void}` 且**查不到材料**时：

- 不创建 draft 材料；只读返回 `entries` + 能力位（`created=False`、`entry_id=None`）；
- `can_add_entry` 走既有函数（终态恒 `False`）。

新增纯函数 `archive_is_closed(archive)`：兼容 Enum / 字符串 / **缺属性**（测试桩与老数据行），
缺属性按「非终态」处理。与既有 `archive_is_archived` 同源，但把 `void` 一并纳入。

### 3.4 手动新建命中终态系列 → **2026-10-19 放开**

> 用户裁决：手动「新增我的维护档案」允许命中已归档 / 已作废 series，不再返回 400。
> `ensure` 自动补建仍保留 `archive_is_closed` 闸门，避免打开详情时凭空补 draft 材料。

历史口径（已废止）：

```python
archive = await archive_entry_service.get_or_create_archive_series(...)
if archive_entry_service.archive_is_closed(archive):
    raise bad_request("该维护档案已归档，不能直接新增材料；请先发起修改", ...)
```

现在 `_link_series` 直接挂接 `archive_id`；测试 `test_self_assignments_accepts_closed_series`
钉住 archived / void 两种状态均可新增。

### 3.5 `term` 口径（写死）

| 场景 | `term` |
|---|---|
| 材料幂等键 | **不参与** |
| 新建材料（`ensure` 补建） | 统一 `0` |
| 历史属性（既有 `term=1` 材料） | 保留原值，不再另建 |
| 只读展示 | 用既有材料的 `term` |

**旧字段 `maintenance_item.status` 保留**（后端内部继续使用，不做迁移）。

## 4. 数据修复（脚本，默认 dry-run）

### 4.1 `scripts/retire_empty_series_material.py`（新增）

目标：`item 291` 空壳材料**软作废**（`status=cancelled`），**不物理删除**。

- 默认 dry-run，只打印裁定；
- `--apply` **只允许 `--item-id 291`**（其它 id 退出码 2）；
- 执行前校验：`archive_id == 277`、`revision_count == 0`、`attachment_count == 0`、
  `title is None`、`entry_no is None`；
- 任一不过 → 拒绝（exit 1），不写库；
- `status == cancelled` → 幂等（不重复执行）；
- 只改 `status` 一个字段 + 写 `operation_log`（`operation_type=retire_empty_series_material`）；
- **不触碰** `item 259`。

### 4.2 `scripts/repair_amend_bypass_to_submitted.py`（既有，不改）

Phase 101 §B 已就位：`archive 277` 由 `archived` 回退到 `submitted`，`review_kind` 保持
`ARCHIVE_AMEND`、`review_submitter_id` 保持 `6`，不生成新 PDF、不改 `item 259` 内容。

## 5. 前端材料状态（`components/ArchiveEntryContent.vue`）

展开行的「状态」**不再直接展示 `item.status`** —— `draft` 会被读成「填报中」，
而 `v11` / 5 次提交的真实材料恰恰是 `draft`。改为**派生显示**：

| 条件 | 文案 | 标签 |
|---|---|---|
| `status === 'cancelled'` | 已作废 | danger |
| `submit_count > 0` | 已提交 | success |
| 其余 | 未提交 | info |

保留：当前版本 / 提交次数 / 最近提交（提交时间列）/ 当前 PDF。数据库字段不动。

## 6. 测试

后端新增 `tests/test_phase103_material_term_idempotency.py`：

1. 同 `archive + year` 已有 `term=1` 材料 → `term=0` 的 `ensure` **不新建**；
2. 已归档 archive 的 `ensure` **不新建** draft（只读返回）；
3. 已作废 archive 同上；
4. `_link_series` 命中终态 series → **400**；
5. `security`：`item 291` 空壳可软作废（脚本纯函数矩阵）；
6. `archive 277` 修复后 `submitted + ARCHIVE_AMEND`（脚本纯函数矩阵）；
7. `_find_maintenance_entry` 的 SQL 条件（忽略 term、排除 cancelled）源码钉死。

前端 `components/ArchiveEntryContent.spec.ts`：

1. 材料列表**不再**显示「填报中」；
2. 有 submit 版本 → 「已提交」；
3. `cancelled` → 「已作废」；
4. 当前版本 `v11` / 提交次数 `5` 正常显示。

## 7. 门禁

`ruff check app tests scripts` · `mypy app` · `pytest` 全量 ·
`vue-tsc --noEmit` · `eslint .` · `vitest run` · `vite build`。

## 8. 边界

- **不新增迁移**（无表 / 列 / 约束变更）；
- 不部署；`--apply` 需用户明确授权；不修改生产数据；
- 项目档案的 `ensure` / 材料链路口径**完全不变**（只有维护档案改走新查找）。
