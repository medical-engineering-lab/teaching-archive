# Phase 85：配置能力位与写入闸门同源（修「学院配了，教研还能改」）

> 落档日期：2026-10-07 | 来源：用户"学院配置了，教研还能改" + 线上实证 | 状态：**已拍板，待实施** | **无数据库迁移**

## 0. 一句话

`project_config_capabilities`（决定前端显不显示可编辑）**没按 `config_json.sources` 算**，
而写入闸门 `_assert_field_writable` 是按它算的 → **两套判据**，前端全放开、教研能改。
修法：**抽唯一判据 `_config_field_locked(archive, field)`，能力位与闸门都调它**。

## 1. 线上实证（2026-10-07，教研管理员账号）

**archive 222**（学院已下发 `P-C-JX-R-JX-RJ-S1-202600-121243.I`）：
```
config_json.sources:
  remark: ADMIN   deadline: ADMIN   form_ids: ADMIN   category_id: ADMIN   archive_mode: ADMIN
```
（`CONFIG_LOCKING_SOURCES = {COLLEGE, ADMIN, OVERRIDE}` → 全部应锁）

但 `GET /maintenance/projects/222/config`（**教研**身份）返回：
```json
{ "can_edit_mode": true, "can_edit_category": true, "can_edit_form_scope": true,
  "can_edit_form_assignment": true, "can_edit_owner": true, "can_edit_members": true,
  "can_edit_deadline": true, "can_edit_remark": true }
```
→ **八个全 true，一个都没锁**（archive 218 同样）。前端按能力位渲染 ⇒ **教研界面全可编辑**。

## 2. 判据现状（两套，问题所在）

| 谁 | 判据 | 结论 |
|---|---|---|
| 写入闸门 `_assert_field_writable` | `config_field_source(archive, field) in CONFIG_LOCKING_SOURCES` | ✅ 按 `sources`（正确） |
| 前端能力位 `project_config_capabilities` | **未按 `sources`**（大概率沿用旧口径：创建人角色 / `college_locked`） | ❌ 与闸门不一致 |

> 这是本项目反复出现的同型病：**同一事实两处实现**（"同一事实只留一处副本"）。

## 3. 修法（一处改，治本）

**新增唯一判据**（放 `maintenance_chain_service`，与 `config_field_source` / `_can_override_config` 并列）：

```python
def _config_field_locked(archive: Archive, field: str) -> bool:
    """字段是否被学院侧锁定 —— **唯一判据**，能力位与写入闸门都必须调它。"""
    return config_field_source(archive, field) in CONFIG_LOCKING_SOURCES
```

**`_assert_field_writable` 改调它**（行为不变，去重）：
```python
def _assert_field_writable(archive, principal, *, field, label):
    if _can_override_config(principal):
        return
    if _config_field_locked(archive, field):
        raise forbidden(f"{label}已由学院设置，不能修改", ErrorCode.FORBIDDEN)
```

**`project_config_capabilities` 改为逐字段映射**：
```python
def project_config_capabilities(archive, principal) -> dict[str, bool]:
    if _can_override_config(principal):          # 学院 / 超管 / override
        return {k: True for k in ALL_CAPS}

    return {
        "can_edit_mode":            not _config_field_locked(archive, "archive_mode"),
        "can_edit_category":        not _config_field_locked(archive, "category_id"),
        "can_edit_form_scope":      not _config_field_locked(archive, "form_ids"),
        "can_edit_deadline":        not _config_field_locked(archive, "deadline"),
        "can_edit_owner":           not _config_field_locked(archive, "owner_user_id"),
        "can_edit_remark":          not _config_field_locked(archive, "remark"),
        # 以下两位**不对应任何 sources 字段**（成员/逐表分配不是学院锁的维度）→ 保持原口径
        "can_edit_form_assignment": True,
        "can_edit_members":         True,
    }
```

**字段 ↔ 能力位映射表**（实现与测试都用这张表）：

| sources 字段 | 能力位 | 含义 |
|---|---|---|
| `archive_mode` | `can_edit_mode` | 完成形式（在线填表/仅附件） |
| `category_id` | `can_edit_category` | 主题 |
| `form_ids` | `can_edit_form_scope` | 表格范围 |
| `deadline` | `can_edit_deadline` | 截止日期 |
| `owner_user_id` | `can_edit_owner` | 项目负责人 |
| `remark` | `can_edit_remark` | 给教师的说明 |
| —（无对应） | `can_edit_form_assignment` / `can_edit_members` | 逐表分配 / 成员，**不参与学院锁** |

## 4. 前端（如仍有一处不一致，一并收）

- `ProjectConfigPanel.vue` **只读 `capabilities`** 渲染 disable（不自己拼判据）；被锁字段统一显示「**已由管理员设置**」标注
- ⚠️ 上一轮发现**负责人那一行没有标注**（也没 disable）→ 本次一并补上（数据来自 `can_edit_owner`）

## 5. 测试清单

- **能力位矩阵**（新）：对 `archive_mode/category_id/form_ids/deadline/owner_user_id/remark` 逐个
  「sources 里有 → capability=false；没有 → capability=true」；管理员/学院/override → 全 true
- **判据同源**（关键）：断言 `_assert_field_writable` 与 `project_config_capabilities` **对同一字段给出同向结论**
  （锁 → capability false **且** 写入 403；未锁 → true **且** 写入通过）
- **回归**：学院留空字段仍可改；`can_edit_form_assignment` / `can_edit_members` 保持 true
- 前端：`ProjectConfigPanel.spec.ts` 断言"capability=false → 控件 disabled + 有标注"

## 6. 门禁

```bash
cd frontend && npx vue-tsc --noEmit && npx eslint . && npx vitest run && npx vite build
cd backend && ./.venv/Scripts/python.exe -m ruff check app tests
cd backend && ./.venv/Scripts/python.exe -m mypy <本次改动文件>   # 13 条基线、零新增
cd backend && ./.venv/Scripts/python.exe -m pytest -q            # 允许 9 条 WinError 1225
```
> 本机 `npm run` 被拦 → **直调 node 二进制**。

## 7. 端到端验收（线上复验口径）

1. **教研**拉 `GET /maintenance/projects/{id}/config`：被锁字段的 `can_edit_*` = **`false`**（不再是全 true）
2. 教研端界面：**模式 / 主题 / 表格范围 / 截止日期 / 负责人 / 说明**全部**置灰**且显示「已由管理员设置」
3. **直调保存**改被锁字段 → **403**「…已由学院设置，不能修改」；**与 capability 一致**（不再出现"能改成功"）
4. 学院**留空**的字段 → capability `true`、可改、保存通过
5. 学院 / 超管 / override 仍能改**任何**字段（回归）

## 8. 风险 / 不做

| 项 | 说明 |
|---|---|
| 风险 1 | 改 `project_config_capabilities` 会让**存量**被锁字段从"可编辑"变"置灰" → 属**预期修复**；若某些老项目 `sources` 记错，会出现"不该锁却锁" → 建议先跑只读核对（列出 `sources` 与"学院实际下发值"的差异） |
| 风险 2 | 若 `_assert_field_writable` 的调用点**漏了某个字段**，capability 会 false 但写入不拦 → §5 的"判据同源"测试专门兜这个 |
| 不做 | 不改 `CONFIG_LOCKING_SOURCES` 集合；不改谁算"学院侧"（`_can_override_config` 口径不动）；`can_edit_form_assignment` / `can_edit_members` 本轮不接判据（见 §3 注释） |
