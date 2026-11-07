# Phase 65 教师端权限改造（2026-10-06）

> 上游需求：《教师端权限改造方案》（用户提供）。
> 关联：[rbac.md](rbac.md)（权限矩阵）、[api.md](api.md) §2.20、[phase64-maintenance-archive-rework.md](phase64-maintenance-archive-rework.md)（年度记录与 ensure）。

## 1. 结论

教师的问题不是「权限太少」，而是：

> **旧权限给多了，新权限给错了**——有权限的动作进不去，真正需要的能力又被管理员权限挡住。

- 教师被授予了本不该直接使用的 `archive:create / update / delete / version:create`；
- 教师**没有** `maintenance:configure / override`，导致 `POST /archives/{自己的档案}/entries` 403，
  连自己档案的年度内容都无法生成或管理；
- 前端靠 `isSuper || hasPermission(...) || roles.includes(...)` 拼按钮，判断散落、口径漂移。

方向：**教师通过 `maintenance:self:*` 管理自己的档案内容，管理员通过 `maintenance:configure/override` 做管理动作**；
前端不再判断规则，**只按后端返回的 `can_*` 能力字段决定按钮显隐**。

## 2. 权限模型重构原则

三层，不能混：

```text
第一层 权限码     有没有资格使用这个功能        （require_permissions）
第二层 资源范围   能不能操作这个具体档案/年度/附件（服务层：负责人 / 上传人 / 数据范围）
第三层 业务状态   当前是 draft / finalized / locked / cancelled
```

判定顺序：**权限码 → 资源归属与数据范围 → 业务状态**。

后端统一返回能力字段，前端只读字段：

```json
{
  "can_edit": true,
  "can_finalize": true,
  "can_cancel": false,
  "can_reopen": false,
  "can_restore": true,
  "can_manage_attachments": true
}
```

## 3. 教师权限最终表

### 3.1 保留

```text
archive:view             查看自己的档案
archive:download         下载自己的档案
archive:preview          预览自己的档案
archive:print            打印自己的档案
archive:version:view     查看自己的历史版本
maintenance:self:view    查看自己的维护内容
maintenance:self:edit    编辑、保存、附件、回退
maintenance:self:submit  确认自己的年度内容
notification:view        查看自己的通知
department:view          查看基础组织信息（只读）
form:view                查看允许填写的表结构
```

### 3.2 移除

从 `_TEACHER_PERMISSIONS`（`backend/app/core/bootstrap_data.py`）移除：

```text
user:view            ← 教师不再读人员列表（见 §3.3 例外：仍可查「本人」）
task:view            ← 早已移除（Phase 24），本轮确认
task:submit          ← 早已移除（Phase 24），本轮确认
statistics:view      ← 早已移除（Phase 25），本轮确认
form_entry:view      ← 早已移除（Phase 25），本轮确认
```

教师种子：**17 → 16**。原子权限目录本身**不变**（仍 68 个，本轮不新增、不删码）。

### 3.3 两处派生例外（本机依赖倒推，2026-10-06 拍板）

需求原案还想移除 `archive:create / update / delete / version:create` 与 `archive_category:view`，
**但这两组正被「教师手动上传」链路使用**（Phase 35/44 明确做过的产品能力，菜单入口在档案中心右上角按钮）：

| 权限 | 谁在用 | 结论 |
|---|---|---|
| `archive:create` | `ArchivesView.vue` 手动上传按钮 → `POST /archives` | **保留** |
| `archive:update` | 上传后「提交归档」`_submit_checker` / 转换重试 | **保留** |
| `archive:delete` | 本人草稿删除 | **保留** |
| `archive:version:create` | 上传新版本 `POST /versions` | **保留** |
| `archive_category:view` | 手动上传弹窗的栏目树 `GET /archive-categories/tree` | **保留**（派生：不给它，弹窗选不了栏目） |

**`user:view` 采用「移除但放行查本人」**：

- 教师**不再**持有 `user:view`；
- `GET /users/{user_id}` 对**本人**放行（`user_id == principal.user_id` → 200），查他人仍需 `user:view`；
- 后果：教师「基础信息」页的组织名回显（走 `GET /users/{自己}`）保住；
  「本教研室成员」区块（走 `GET /users` 分页）**自然消失**——该区块按 `user:view` 显隐。

## 4. 角色能力矩阵

| 能力 | 教师 | 教研室管理员 | 学院管理员 | 超管 |
|---|---:|---:|---:|---:|
| 查看自己的档案 | ✅ | ✅ | ✅ | ✅ |
| 编辑自己的年度内容 | ✅ | ✅ | ✅ | ✅ |
| 保存版本 / 上传删除自己的附件 / 恢复自己的历史版本 | ✅ | ✅ | ✅ | ✅ |
| 确认自己的年度内容 | ✅ | ✅ | ✅ | ✅ |
| 自动补建自己的年度记录（ensure） | ✅ | ✅ | ✅ | ✅ |
| 新增别人的年度记录 | ❌ | ✅ 本教研室 | ✅ 本学院 | ✅ |
| 编辑别人的年度内容 | ❌ | ✅ 本教研室 | ✅ 本学院 | ✅ |
| 重新开放已确认年度 | ❌ | ✅ 本教研室 | ✅ 本学院 | ✅ |
| 作废已确认/锁定年度 | ❌ | ✅ 本教研室 | ✅ 本学院 | ✅ |
| 删除整个长期档案 | ❌ | ❌ | ✅ 本学院 | ✅ |
| 修改维护配置 | ❌ | ✅ 本科室 | ✅ 本学院 | ✅ |
| 维护档案审核 | ❌ | ❌ | ❌ | ❌ |

**维护档案继续不审核**；项目档案审核链**不变**。

## 5. 后端统一策略函数

`backend/app/services/archive_entry_service.py` 收敛为**两个**策略函数，业务代码不再散落
`has_permission("maintenance:override")` 之类的判断：

```python
def can_manage_own_archive_content(principal, archive, entry=None) -> bool:
    """本人维度：超管 → True；无 maintenance:self:edit → False；不在组织/数据范围 → False；
    年度记录负责人 / 档案负责人 / 档案上传人 = 当前人 → True；否则 False。"""

def can_administer_maintenance(principal, archive, entry=None) -> bool:
    """管理维度：超管 → True；maintenance:override → 本学院；maintenance:configure → 本教研室。"""
```

改造后：

| 既有函数 | 收敛为 |
|---|---|
| `can_write_entry` | `can_manage_own_archive_content(...) or can_administer_maintenance(...)`（再加 `lifecycle_status != closed`） |
| `can_ensure_entry` | 同上（§3.1.1 口径不变） |
| `can_reopen_entry` | `can_administer_maintenance(...)` |
| `can_cancel_entry` | 主要负责人仅限 `draft`；管理员 `draft/finalized/locked` |
| `can_read_entry` | 不变（本人 / 上传人 / 范围内管理员 / 有 `view_department` 系权限） |

**`can_manage_own_archive_content` 的「档案负责人 / 上传人」判定**：`archive.responsible_user_id` / `archive.uploader_id`。

## 6. 接口权限调整

文件：`backend/app/api/v1/endpoints/archive_entries.py`。

| 动作 | 路由权限 | 资源规则（服务层） |
|---|---|---|
| 查看年度列表 / 详情 | `archive:view` | 本人 / 数据范围 |
| **自动补建年度（ensure）** | `maintenance:self:edit` / `configure` / `override` | **本人档案**（负责人 / 上传人 / 范围内管理员）；**非本人只读返回、不报错** |
| 手动新增年度 | `maintenance:configure` / `override` | 管理范围 |
| 保存年度内容 | `maintenance:self:edit` / `configure` / `override` | 年度负责人 / 范围内管理员 |
| 确认年度内容 | 同上 | 同上，且 `draft` 且有 ≥1 版本 |
| 上传 / 删除附件 | 同上 | 年度负责人（`form_instance_id` 非空） |
| 恢复历史版本 | 同上 | 年度负责人，且非 `locked` / `cancelled` |
| 作废草稿 | 同上 | 年度负责人（仅 `draft`） |
| 作废已确认/锁定 | `maintenance:configure` / `override` | 管理范围 |
| 重新开放年度 | `maintenance:configure` / `override` | 管理范围 |

**ensure 端点的权限口径变化（本轮）**：由 `archive:view` 改为
`maintenance:self:edit | configure | override`；**创建权仍由服务层 `can_ensure_entry` 判**，
非负责人**不报错**、只读返回已有年度记录。

## 7. 年度记录能力字段（`can_*`）

`_entry_reads()` 每条年度记录返回（Phase 64 已有 `can_edit`，本轮补齐其余五个）：

| 字段 | 口径 |
|---|---|
| `can_edit` | `status == draft` 且 `can_write_entry` |
| `can_finalize` | `can_edit` 且 `revision_count >= 1`（否则服务端 400「尚无内容版本，请先保存」） |
| `can_cancel` | `can_cancel_entry(...)`：负责人仅 `draft`；管理员 `draft/finalized/locked` |
| `can_reopen` | `can_reopen_entry(...)` 且 `status ∈ (finalized, locked, cancelled)` |
| `can_restore` | `can_edit` 且 `revision_count >= 1` |
| `can_manage_attachments` | `can_edit` 且 `form_instance_id` 非空 |

> **内容类动作一律要求 `draft`**（`can_edit`），与 Phase 64 前端 `:disabled="!canEdit"` 逐字对齐——
> 能力位只换了「判定发生在哪里」，**没有放宽任何动作**。若让 `can_restore` 在 `finalized` 上为真，
> 负责人就能靠「回退」把已确认年度改回草稿，绕过「重新开放只有管理员能做」这条铁律。

`ensure` 响应额外返回**档案级**能力（`can_add_entry` 等），供弹窗决定是否显示「新增年度」：
**教师端因此天然看不到「新增年度」**（他没有 `configure/override`）。

## 8. 自动生成年度记录

沿用 Phase 64 §3.1.1，**入口唯一**：`POST /archives/{archive_id}/entries/ensure`（幂等；**不在 `GET` 里写库**）。

```text
创建维护任务 → 找到或创建逻辑档案 → 自动 ensure 当前年度内容
             → 自动创建 form_instance → 教师工作台出现待办
旧档案：打开档案详情 → POST /archives/{id}/entries/ensure → 没有就补建、有就直接返回
```

幂等键：`archive_id + year + term + form_id`。**教师端不显示「新增年度」按钮。**

## 9. 前端改造

**改造范围（本轮拍板）：仅「维护档案年度记录区」**——`ArchiveEntryContent.vue` / `ArchiveEntryPanel.vue`。
档案列表页与档案详情抽屉的其余按钮（编辑档案 / 删除档案 / 版本）**维持现状**，不在本轮返工。

1. `ArchiveEntryContent.vue`：保存 / 确认 / 作废 / 重新开放 / 回退 / 上传附件 / 删除附件
   一律按记录自带 `can_*` 显隐；「新增年度」按 ensure 返回的 `can_add_entry` 显隐。
2. `ArchivesView.vue`：删除 `canManageEntries` 里 `isSuper || canManage || override || configure`
   这类**角色硬判断**（不再传 `can-manage` 给内容区）。
3. `TeacherBasicInfoView.vue`：「本教研室成员」区块按 `user:view` 显隐；
   组织名回显走放行后的 `GET /users/{自己}`。
4. 教师端不再显示：手动上传以外的管理入口、`archive ID`、`form instance ID`、`revision number`、
   `review grant`、`新增年度`、`重新开放`（后两者由 `can_*` 自然为 false）。

**项目档案相关区块**（`ArchiveDetailDialog` 等）本轮不动，审核链不变。

## 10. 权限同步与迁移

`_TEACHER_PERMISSIONS` 是**唯一真源**；改完必须同步线上库：

```bash
python scripts/init_db.py
```

不执行则线上数据库残留旧授权（`user:view` 等）。前端旧的按钮判断在同步完成后一并清理。

> 本机无 PostgreSQL，`init_db` 只能在有库环境执行（见 §12）。

## 11. 测试清单

后端（教师在**自己**的档案上）：

```text
查看自己的年度记录 → 200
自动补建自己的年度记录 → 200（created 按需）
保存 / 确认自己的年度内容 → 200
上传 / 删除自己的附件 → 200
恢复自己的历史版本 → 200
```

越权（403 / 不报错口径）：

```text
教师查看别人档案年度记录 → 403
教师编辑/作废别人年度 → 403
教师重新开放已确认年度 → 403
教师删除整条长期档案 → 403
教师新增别人的年度记录 → 403
教师 ensure 别人的档案 → 不报错、只读返回（created=False）
教师查他人 user → 403；查本人 → 200
```

能力字段：`can_*` 六件套在不同状态/角色下的取值断言（草稿负责人 / 已确认负责人 / 管理员 / 只读）。
项目档案回归：项目协作人、负责人能力与审核链**不变**。

## 12. 与需求原案的差异（必须知道）

| 项 | 原案 | 本机结论 | 原因 |
|---|---|---|---|
| `archive:create/update/delete/version:create` | 移除 | **保留** | 教师「手动上传」（Phase 35/44）在用 |
| `archive_category:view` | 移除 | **保留** | 手动上传弹窗的栏目树依赖 |
| `user:view` | 移除 | **移除，但放行查本人** | 「基础信息」页组织名回显依赖 |
| `can_*` 改造范围 | 全前端 | **仅年度记录区** | 控制回归面 |
| `init_db` 执行 | 要求执行 | **本机不可执行** | 无 PostgreSQL |

未做项（需在有库环境补）：`python scripts/init_db.py` 后的线上权限核对。
