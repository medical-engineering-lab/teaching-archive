# Phase 107 — 维护档案「提前提交」前置提示整改

> 一句话：**提交前就把「为什么不能提交」告诉用户** —— 详情下发一条阻塞原因，
> 按钮据此置灰并 tooltip 说明；材料行同时标出「未填写」。文案只有**一份**实现。

本轮**无迁移、无表结构变更、无数据写入、无回填**。只改维护档案提交前置 / 详情主操作 /
材料清单标记 + 文案与注释。

---

## 1. 修的是什么（4 个现场问题）

| # | 现象 | 根因 |
|---|---|---|
| 1 | 空表格材料阻塞提交时**文案写错** | `submit_maintenance_archive` 里两处**硬编码**文案：`"没有材料无法提交（还有 N 份材料未填写）"`（前半句与事实相反）、`"没有材料也无法提交"`（用于「仅附件型无附件」） |
| 2 | 「提前提交」必然被拦却**仍可点** | `can_attempt_submit_maintenance` 只看状态 + 身份（**设计如此，不改**），而 `ArchiveDetail` **完全没有**阻塞原因字段 → 前端无从置灰 |
| 3 | 提交失败**不说哪条材料未填写** | `maintenance_submit_precheck` 早已算出 `missing_revision_ids`，但只被 `len()` 用来拼句，且未下发 |
| 4 | 材料列表**没有「未填写」标记** | `_entry_reads` 已下发 `form_id` / `revision_count`，前端未渲染 |

---

## 2. 后端

### 2.1 唯一文案函数（`archive_entry_service`）

```python
def submit_maintenance_blocked_reason(precheck: Mapping[str, Any]) -> str | None:
```

三态（**只看 `precheck`，不新造判据**）：

| 条件 | 文案 |
|---|---|
| `precheck["items"]` 为空（无未作废材料） | `还没有材料，无法提交` |
| 有表格材料且 `missing_revision_ids` 非空 | `还有 N 份材料未填写，无法提交` |
| 无表格材料（仅附件型）且 `has_attachments` 为假 | `还没有上传附件，无法提交` |
| 其余 | `None`（可提交） |

`submit_maintenance_archive` 的 400 **改为调它**：

```python
precheck = await maintenance_submit_precheck(session, archive=archive)
blocked = submit_maintenance_blocked_reason(precheck)
if blocked:
    raise bad_request(blocked, ErrorCode.INVALID_PARAMETER)
```

> 「最终提交接口必须复用同一文案函数」—— 本函数是**唯一真源**，禁止再手写第二份。

`maintenance_submit_precheck` **本身不改**（三布尔 + `missing_revision_ids` 已满足需求）。

### 2.2 详情下发（`archive_service.get_archive`）

```python
if archive_entry_service.can_submit_maintenance(principal, archive):
    precheck = await archive_entry_service.maintenance_submit_precheck(session, archive=archive)
    reason = archive_entry_service.submit_maintenance_blocked_reason(precheck)
    capabilities["submit_maintenance_blocked_reason"] = reason
    capabilities["submit_maintenance_missing_entry_ids"] = (
        list(precheck["missing_revision_ids"]) if reason else []
    )
```

- **只在维护档案 + 有提交资格时**才查库（`can_submit_maintenance` 已内含
  `status ∈ {draft, rejected}` + `lifecycle_status == active` + `review_kind` 为空）；
- **不放进 `_archive_capabilities`** —— 那个函数被大量「只实现 `scalar`」的轻量假 session 直测，
  在里面多查一次库会打挂既有单测（同 Phase 99 `archive_review_state` 的处置）；
- 其余情况两个字段保持默认（`None` / `[]`），前端回落本地规则。

### 2.3 Schema（`schemas/archives.py::ArchiveDetail`）

```python
submit_maintenance_blocked_reason: str | None = None
submit_maintenance_missing_entry_ids: list[int] = []
```

只读、仅 `GET /archives/{id}` 装配。

---

## 3. 前端

| 文件 | 改动 |
|---|---|
| `api/archives.ts` | `ArchiveDetail` 补两个字段类型 |
| `utils/archiveActions.ts` | `maintenancePrimary` 给 `submit_maintenance` 附 `disabled = Boolean(detail.submit_maintenance_blocked_reason)` 与 `disabledReason`（`ArchiveAction` 已有这两位） |
| `components/ArchivePrimaryAction.vue` | `disabled && disabledReason` 时外面包 `el-tooltip`（`confirm` / `unconfirm` 两个既有 disabled 动作一并受益） |
| `components/ArchiveDetailDrawer.vue` | 把 `detail.submit_maintenance_missing_entry_ids` 透传给 `ArchiveContentTab` |
| `components/ArchiveContentTab.vue` | 透传 `missingEntryIds` |
| `components/ArchiveEntryContent.vue` | 材料行新增「未填写」标签 |

**「未填写」标记规则**：

```
表格材料（form_id 非空）∧ revision_count === 0 → 标「未填写」
若详情下发了非空 missingEntryIds → 只标 id 命中的那几条
```

- **常态显示**（含 `archived` / `void` 档案）—— 便于回溯旧档案时一眼看出哪条从未填过；
- 附件型材料（`form_id` 为空）**不标**；
- **不改** 修改 / 删除 / 预览 / 下载入口。

---

## 4. 注释清理（只改注释与文案，不改行为）

清理对象 = **断言了「已不存在的东西」的当前口径注释**：`归档文件页签`（Phase 105 退役）、
`ArchiveOutcomeTab`（组件已删）、`maintenanceStatusText`（draft → 进行中旧别名，已删）。

范围：`.py` / `.ts` / `.vue` 里的**代码注释** + `docs/frontend.md` 的**当前口径段**
（`/archives` 页面表、档案详情 IA 两段）。

**不动**：`docs/phaseNN-*.md` 历史设计文档（它们是当时的记录，改了失真）、
`*.spec.ts` 里钉当前行为的断言（如 `not.toContain("import ArchiveOutcomeTab")`）。

---

## 5. 数据清理

只新增**只读调查脚本** `backend/scripts/inspect_empty_form_materials.py`：

- 统计「空表格材料」= `form_id` 非空 + `revision_count = 0` + 无未软删附件；
- 按档案聚合打印（档案号 / 状态 / 材料 id / 归属人 / 创建时间），支持 `--archive-id` 过滤
  （便于单独核对生产档案 **518** 的材料 **#769**）；
- **不写任何数据**（无 `--apply`、无 `INSERT`/`UPDATE`/`DELETE`）。

> 本轮**不新增清理脚本、不执行任何修复**。若后续要清理，按 Phase 103

> **修复（2026-10-11，已上线）**：本脚本初版 `collect()` 把 `MaintenanceItem` / `Archive`
> 的 **ORM 实例**直接返回出会话，而 `run()` 在会话内 `rollback()`（只读保证）会**过期**
> 这些实例 —— 会话一关再读属性即 `DetachedInstanceError`，**生产实跑必崩**（假会话单测
> 掩盖了它）。现改为**在会话内投影成纯值字典**（`item_view` / `archive_view`），并补
> `tests/test_phase107_inspect_empty_form_materials.py`（7 例 —— 用「过期后属性访问即抛错」
> 的假行复现原崩溃，旧实现下必失败）。
> `retire_empty_series_material.py` 的范式（默认 dry-run / `--apply` 才写 / 只处理
> `draft`·`rejected` / 不碰 `archived`·`void` / 必写审计）另开一轮。

---

## 6. 测试

**后端**（`tests/test_phase107_submit_precheck_hint.py`）

1. 文案函数三态：无材料 / 有表格材料未填写（N 条）/ 仅附件且无附件；
2. 可提交时返回 `None`；
3. 「完全没有材料」优先于「仅附件无附件」；
4. `submit_maintenance_archive` 的 400 文案 = 同一函数（**源码审查**：函数里不再出现硬编码的那两句）；
5. `get_archive` 下发 `blocked_reason` / `missing_entry_ids`；
6. `can_attempt_submit_maintenance × blocked_reason` 组合矩阵（无资格 → 两字段均为默认值）；
7. 非维护档案不下发（保持默认）；
8. 维护档案非 `draft`/`rejected`（如 `submitted`）不下发。

**前端**（`src/phase107SubmitPrecheckHint.spec.ts`）

1. `blocked_reason` 有值 → `submit_maintenance` 动作 `disabled=true` + `disabledReason` = 原因；
2. `blocked_reason` 为 `null` → 可点、无 reason；
3. `ArchivePrimaryAction`：disabled + reason → 包 tooltip 且按钮 disabled；
4. 材料行 `form_id` 非空 + `revision_count=0` → 显示「未填写」；
5. 附件型材料（`form_id` 空）不显示；
6. `missingEntryIds` 非空 → 只标命中的；
7. 回归：材料行 修改 / 预览 / 下载 / 删除 入口不受影响。

---

## 7. 门禁

```
后端：ruff check app tests scripts / mypy app / pytest -q
前端：vue-tsc --noEmit / eslint . / vitest run / vite build
```

要求：mypy **不新增**；pytest / vitest 通过数**不减少**；提交 / 审核 / 附件 / 历史链路不回归。

---

## 8. 风险与边界

1. `get_archive` 对「维护档案 + 有资格」多打 ~3 次查询（`maintenance_submit_precheck`）——
   仅详情接口、且只在该条件下发生，可接受。
2. `can_attempt_submit_maintenance` **语义不变**（仍只看状态 + 身份）→ 管理员在别人的档案上
   也会看到置灰 + 原因，这是预期的（管理员同样不该白点）。
3. 生产档案 **518 / 材料 #769** 本轮**只报告**，不自动处理。
