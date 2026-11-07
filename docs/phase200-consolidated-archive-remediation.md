# Phase 200：档案整档下载、跨标签登录、审核退回与状态机综合整改

> 状态：实施中 —— 第 1 步（后端审核退回与状态机）与第 2 步（2A 前端状态语义 / 2B 新标签页认证 /
> 2C 整档 ZIP + 2C.1 `current_version` 去重）均已完成并提交；部署分两批：**2A + 2B 先上**，
> 2C + 2C.1 待确认后与后端一起上。
> 面向对象：WorkBuddy。
> 本方案整合四类已确认问题：整档 ZIP 结构、新标签页登录、审核退回约束错误、取消“已退回”档案状态。
> 现有 Phase 197 正在改历史记录与文件版本对比，本方案不与其并行修改同一批前端文件。

## 一、总目标

1. 整档 ZIP 每份材料只出现一次，目录名称与内容一致；
2. 已登录用户点击“查看档案”开新标签页时，不因 sessionStorage 不共享而误跳登录；
3. 删除申请退回不再触发 `reviewer_id=NULL` 数据库约束错误；
4. 档案状态机取消 `rejected / 已退回` 作为长期业务状态：
   - 项目档案首次提交审核退回 → `draft`；
   - 归档档案修改审核退回 → 取消本轮修改，恢复到修改前，仍是 `archived`；
   - 删除申请退回 → 恢复删除前状态，通常是 `archived`；
5. 审核退回事实、原因和审核人仍完整留痕，不能因为取消状态而丢记录；
6. 所有改动无数据丢失、无权限放宽、无库表结构破坏。

## 二、当前生产事实

### 2.1 整档下载

档案 285：

```text
current_version_id = 18
file_name = 2025-2026_全学年_81_发表科技论文、译文_王海峰.pdf
source_ref = {"form_pdf_id": 18, "form_instance_id": 415}
```

材料 432：

```text
title = 发表科技论文、译文
user_id = 王海峰
form_instance_id = 415
```

结论：档案 285 的 `current_version` 实际是材料 432 的 PDF，不是整档汇总件。当前 ZIP 又把它复制到 `档案文件/`，形成重复。

### 2.2 新标签页登录

“查看档案”使用：

```text
window.open('/archives?archive_id=284&tab=content', '_blank')
```

新标签页的 `sessionStorage` 不一定继承原页 Access Token。前端当前在 `app.use(router)` 后才执行 `authStore.bootstrap()`，路由守卫先看到未登录并立即跳：

```text
/login?redirect=/archives?archive_id=284&tab=content
```

之后即使 Refresh Cookie 恢复成功，路由已经停在登录页。

### 2.3 删除申请退回报错

档案 284：

```text
status = submitted
review_kind = ARCHIVE_DELETE
review_submitter_id = 6
deleted_at = NULL
```

它不是已删除档案。失败日志：

```text
NotNullViolationError:
null value in column "reviewer_id" of relation "review_record"
```

原因：`review_archive()` 先清空 `archive.review_submitter_id`，随后 `_reject_project_members()` 尝试用这个已清空的值写 `review_record.reviewer_id`。

另外，删除申请被退回时也不应调用 `_reject_project_members()`；该函数只负责普通提交退回后的成员状态。

### 2.4 “已退回”状态

当前生产库无任何 `status='rejected'`：

```text
archived  198
draft      98
submitted   1
rejected    0
```

因此现在正是取消该状态的最佳窗口。

## 三、目标状态机

### 3.1 正常状态流

```text
项目档案：
draft
  → submitted
  → archived

首次提交被退回：
submitted
  → draft
```

归档后修改：

```text
archived
  → archived + review_kind=ARCHIVE_AMEND_DRAFT
  → submitted + review_kind=ARCHIVE_AMEND
  ├─ 通过 → archived，review_kind=NULL
  └─ 退回 → archived，回滚本轮修改，review_kind=NULL
```

删除审核：

```text
archived
  → submitted + review_kind=ARCHIVE_DELETE
  ├─ 通过 → 软删除 deleted_at 非空
  └─ 退回 → archived，review_kind=NULL
```

### 3.2 不再作为状态写入的值

`rejected` 不再作为新档案状态写入。

保留位置：

- `ReviewRecord.action = reject`：审核动作留痕；
- 通知 / 流转记录：退回事实与原因；
- `ArchiveMember.status = returned`：项目协作人仍可保留该成员状态，表示需要重新修改；
- 历史数据兼容：若有存量 `rejected`，迁移或读取时归一为 `draft`。

## 四、整改 A：整档 ZIP 结构与重复文件

> 详细背景见 `docs/phase199-archive-bundle-layout-remediation.md`，本节为 Phase 200 执行口径。

### 4.1 目标结构

```text
{archive_no}_{archive_name}/
├── manifest.json
├── 材料/
│   ├── {姓名}_{角色}/
│   │   ├── 材料A.pdf
│   │   └── 原件B.docx
└── 整档归档件/                    ← 可选
    └── {archive_no}_{archive_name}_整档归档.pdf
```

`档案文件/` 目录彻底删除。

### 4.2 current_version 去重

在追加 `archive.current_version_id` 之前：

1. 读取 `archive_version.source_ref`；
2. 若其中 `form_instance_id` 命中当前有效材料的 `form_instance_id`：
   - 该版本是材料 PDF；
   - 不加入 `整档归档件/`；
   - manifest 写 `current_version_omitted`；
3. 若 `source_ref.scope == "archive"`：
   - 作为真正整档归档件；
4. 若没有材料映射且无 `scope`：
   - 作为 legacy archive file，放 `整档归档件/`；
5. 无材料档案才允许用 current_version 兜底。

### 4.3 manifest v4

必须记录：

```json
{
  "schema_version": 4,
  "materials": [],
  "archive_files": [],
  "current_version_omitted": {
    "version_id": 18,
    "reason": "duplicate_material_file",
    "material_id": 432
  },
  "missing": []
}
```

### 4.4 验收

档案 285 只能有：

```text
王海峰、刘芳、周海燕三份材料 PDF
```

不得再出现：

- `档案文件/`
- 王海峰材料 PDF 的第二份副本
- 空的 `整档归档件/`

## 五、整改 B：新标签页恢复登录态

### 5.1 目标

新标签页直接打开受保护深链时：

```text
恢复 Refresh Cookie
→ 获取 Access Token
→ 拉取 /auth/me
→ 通过路由守卫
→ 进入原深链
```

### 5.2 推荐实现

不要在 `app.use(router)` 之前让守卫先跑。

调整为：

```text
创建 app
→ 安装 Pinia
→ 安装认证会话处理器
→ 初始化 authStore.bootstrap()
→ 安装 router
→ await router.isReady()
→ app.mount()
```

或在 router 中增加统一 `authReady` Promise：

```text
beforeEach:
  if first navigation
    await authReady
  then check auth
```

只选一种，不能两套同时做。

### 5.3 登录页特例

初始 URL 是 `/login` 时：

- 仍执行 `authStore.reset()`；
- 不自动用 Refresh Cookie 把用户登回去；
- 保留现有“选择登录入口”的产品语义。

### 5.4 验收

1. 已登录点击“查看档案”：
   - 新标签页进入材料清单；
   - 不显示登录页；
2. 直接刷新 `/archives?...`：不跳登录；
3. Refresh Cookie 真正过期：
   - 才跳 `/login?redirect=...`；
4. 两个标签页同时启动：
   - 只刷新一次；
   - Refresh Cookie 不互相踢下线。

## 六、整改 C：审核退回后端分支

### 6.1 拆分三种退回

`review_archive()` 中按 `review_kind` 明确分三类：

```text
A. ARCHIVE_DELETE
B. ARCHIVE_AMEND
C. 普通首次提交 / ARCHIVE_SUBMIT / EDIT
```

### 6.2 删除申请退回

```text
archive.status = archive.prev_status or archived
archive.review_kind = None
archive.review_submitter_id = None
archive.prev_status = None
```

要求：

- 不调用 `_reject_project_members()`；
- 不修改项目协作人状态；
- 写一条 `ReviewRecord`：
  - `action=reject`
  - `reviewer_id=principal.user_id`
  - `from_status=submitted`
  - `to_status=archived`
  - `reason=退回原因`

### 6.3 归档修改退回

```text
archive.status = archived
执行本轮修改回滚
archive.review_kind = None
archive.review_submitter_id = None
archive.prev_status = None
```

本轮修改回滚必须包含：

- 待删材料恢复；
- 待删文件版本恢复；
- 本轮新增材料删除；
- 本轮修改内容回滚到修改前快照；
- 当前归档版本保持修改前版本；
- 不生成新的项目归档 PDF。

### 6.4 首次提交退回

```text
archive.status = draft
archive.review_kind = None
archive.review_submitter_id = None
archive.prev_status = None
```

项目成员：

- 负责人恢复可编辑；
- 协作人可按现有成员流程置 `returned`；
- 不产生 `archive.status=rejected`。

### 6.5 ReviewRecord 唯一写入口

建议抽出：

```text
_record_review_decision(
  session,
  archive,
  reviewer_id=principal.user_id,
  action="reject",
  from_status=...,
  to_status=...,
  reason=...,
)
```

禁止：

- 从已清空的 `archive.review_submitter_id` 取 reviewer；
- `_reject_project_members()` 再插第二条 ReviewRecord；
- reviewer_id 为 NULL；
- 退回失败后档案状态已被部分修改。

所有状态变更、ReviewRecord、通知、审计必须在同一事务内完成。

## 七、整改 D：取消“已退回”档案状态

### 7.1 后端

移除新写入：

- `archive.status = REJECTED`
- `_sync_project_items_status()` 不再把 material 写为 rejected
- `ARCHIVE_SUBMITTABLE_STATUSES` 由 `{draft, rejected}` 改为 `{draft}`
- `_DOWNLOAD_BLOCKED_STATUSES` 由 `{draft, rejected}` 改为 `{draft}`

兼容处理：

- 存量 `rejected` 查询时归一到 `draft`；
- 或提供一次性迁移脚本把 `rejected` 改为 `draft`；
- 当前生产数量为 0，脚本可 dry-run 后快速完成。

### 7.2 前端

从状态筛选移除：

```text
<el-option label="已退回" value="rejected" />
```

从常规状态映射移除 `rejected`，仅保留历史兼容读取。

审核成功提示按场景分流：

- 首次提交退回：`已退回草稿，请继续修改后重新提交`
- 归档修改退回：`已取消本轮修改，档案保持已归档`
- 删除申请退回：`删除申请已退回，档案保持已归档`

### 7.3 审核记录仍保留

不删除：

- `ReviewRecord.action = reject`
- `reason`
- `reviewer_id`
- 通知记录
- 流转记录

“已退回”不再作为档案状态，但审核动作必须完整留痕。

## 八、数据修复

### 8.1 档案 284

当前：

```text
status=submitted
review_kind=ARCHIVE_DELETE
review_submitter_id=6
prev_status=archived
deleted_at=NULL
```

修复步骤：

1. 部署退回修复；
2. 审核人重新点“退回”；
3. 期望结果：
   - `status=archived`
   - `review_kind=NULL`
   - `review_submitter_id=NULL`
   - `prev_status=NULL`
   - `deleted_at=NULL`
   - `review_record.reviewer_id=7`
   - 协作人状态不变。

不要直接在数据库里手工改档案状态。

### 8.2 档案 285

已软删除，属于另一条数据；本方案不自动恢复。
是否恢复由用户通过“含已删除 → 恢复”决定。

### 8.3 存量 rejected

先只读审计：

```text
archive.status='rejected'
```

当前为 0；若未来发现非 0：

- 项目档案 → `draft`
- 归档后修改历史 → `archived` + 回滚本轮（需逐条判断）

不得无脑批量改成 draft。

## 九、测试矩阵

### 9.1 整档下载

1. current_version 是材料 PDF → 不重复；
2. 真正整档汇总件 → 进入 `整档归档件/`；
3. 无材料档案 → current_version 兜底；
4. 每份材料只出现一次；
5. `档案文件/` 路径不存在；
6. manifest v4 字段完整。

### 9.2 登录恢复

1. 新标签页深链 + 有效 Refresh Cookie → 直接进入；
2. 直接刷新受保护页 → 不跳登录；
3. Refresh Cookie 失效 → 跳登录并保留 redirect；
4. 多标签同时刷新 → 单飞锁生效。

### 9.3 审核退回

1. 删除申请退回：
   - 返回 200；
   - `review_record.reviewer_id` 非空；
   - 档案 `archived`；
   - 协作人状态不变；
2. 归档修改退回：
   - 档案 `archived`；
   - `review_kind=NULL`；
   - 本轮新增材料删除；
   - 待删材料恢复；
   - 内容回到修改前；
3. 首次提交退回：
   - 档案 `draft`；
   - 无 `rejected`；
   - 责任人可继续修改；
4. 所有退回都有通知、审计、审核记录。

### 9.4 状态筛选

1. 状态下拉不再出现“已退回”；
2. 新数据不会产生 `rejected`；
3. 历史数据兼容可读；
4. “未归档” = `draft + submitted`。

## 十、实施顺序

### 第 0 步：前置提交（已完成）

原方案写的「工作区有 Phase 197 前端改动」**已过期**：Phase 197 已于 `97dce66` 提交
（15 个前端文件，含 `ArchiveEntryContent.vue` / `ArchiveHistoryTab.vue`），工作区无前端改动。
真正需要先落盘的是 **Phase 198（来源筛选）** 的后端改动 —— 它同样改 `archive_service.py`，
已于 `5678929` 提交（含 `SOURCE_FILTER_PATTERN` / 来源判据互斥矩阵 / 35 例测试）。

1. ~~等 Phase 197 完成并提交~~ → 已完成（`97dce66`）；
2. Phase 198 已提交（`5678929`），与第 1 步的改动区域（`review_archive` / `_review_amend`）不重叠；
3. 第 1 步在此基础上叠加，未混入其他未提交改动。

### 第 1 步：后端审核退回与状态机（已完成 · `3f2f1b3`）

1. 先补失败测试：
   - 删除申请退回 reviewer_id NULL；
   - 归档修改退回没有真正回滚；
   - 首次提交退回写 rejected；
2. 拆分 `review_archive()` 三分支；
3. 抽 `_record_review_decision()`；
4. 删除 `_reject_project_members()` 内的 ReviewRecord 写入；
5. 归档修改退回接入完整回滚；
6. 首次提交退回改 draft；
7. 移除新写入 rejected。

### 第 2 步：前端状态语义（已完成 · `4e8b961`）

1. ~~移除“已退回”筛选~~ → 保留一个**只读的“已退回”入口**：它不再按档案状态值过滤，
   而是等价于「最新一条审核记录是 `reject` / `amend_reject` 且档案仍在 `draft` / `archived`」；
2. 更新状态映射与提示文案（含退回通知文案三分流，见 §14.3）；
3. 更新 Phase 105/109/110 等旧断言；
4. 增加 Phase 200 定向测试。

### 第 3 步：新标签页认证（已完成 · `1b2b5a7`）

1. 改启动顺序或 authReady；
2. 保留登录页 reset 语义；
3. 补新标签深链测试。

### 第 4 步：整档 ZIP（已完成 · `8142707`）

1. 实现 Phase 199 的目录结构与去重；
2. manifest 升 v4；
3. 更新 phase100 / phase167 测试。

### 第 5 步：数据与部署

1. 跑后端 ruff / 定向 pytest / 全量 pytest；
2. 跑前端 vue-tsc / eslint / 定向 vitest / 全量 vitest / build；
3. 部署 backend + frontend；
4. 重建 backend / worker / beat / frontend，不重建数据库；
5. 无数据库迁移时保持当前 alembic head；
6. 验收档案 284、285 和整档下载。

## 十一、明确禁止

1. 不允许档案已删除时仍按 submitted 审核；
2. 不允许 reviewer_id 使用已清空的 review_submitter_id；
3. 不允许删除申请退回时改协作人状态；
4. 不允许归档修改退回只清 review_kind、不回滚内容；
5. 不允许项目首次提交退回继续写 rejected；
6. 不允许前端只删“已退回”选项而不修后端状态；
7. 不允许继续生成 `档案文件/` 重复目录；
8. 不允许用 sessionStorage 存长期令牌来绕过新标签页登录；
9. 不允许先修改状态再发现约束错误导致半提交；
10. 不允许无测试直接部署。

## 十二、最终验收标准

- 新标签打开档案不再跳登录；
- 删除申请退回成功，不再出现“数据约束冲突”；
- 档案状态只剩：`draft / submitted / archived / void`（历史 `rejected` 清理后）；
- 项目首次提交退回后是草稿；
- 归档修改退回后是已归档且回到修改前；
- 整档 ZIP 不再有 `档案文件/`，每份材料只出现一次；
- 所有退回原因、审核人、通知、流转记录可追溯。

## 十三、实施记录 —— 第 1 步（2026-10-23）

### 13.1 落点

| 文件 | 改动 |
|---|---|
| `backend/app/services/archive_service.py` | 新增 `RejectPlan` + `plan_reject_outcome()`（三类退回终态的纯函数）、`_record_review_decision()`（审核结论唯一写入口）、`_arm_amend_rollback()`、`_discard_amend_pending_version()`；重写 `review_archive()` 的 approve/reject 分支；`_review_amend()` 退回改为「取消本轮修改」；`_reject_project_members()` 去掉 ReviewRecord 写入；`_sync_project_items_status()` 映射 `draft→draft`、移除 `rejected`；`delete_or_request()` 的 `prev_status` 加守卫 |
| `backend/tests/test_phase200_reject_state_machine.py` | 新增 26 例：终态矩阵、`rejected` 永不被规划、审核记录 reviewer 断言、成员重置守卫、回滚顺序守卫、`prev_status` 覆盖守卫 |
| `backend/tests/test_phase23_stage3.py` | `test_review_reject_returns_to_rejected` → `..._returns_to_draft`（Phase 200 取代 Phase 31）；`FakeSession` 补 `add()` |
| `backend/tests/test_phase109_project_item_status_sync.py` | `test_review_amend_reject_keeps_material_amend_state` → `..._cancels_round_and_keeps_archived`（推翻 2026-10-13 裁决）；「无映射」用例的样本状态由 `draft` 改 `void`（`draft` 现在有映射） |
| `backend/tests/test_phase100_member_scope_and_bundle.py` | 整档下载挡板矩阵去掉 `rejected` |
| `backend/tests/test_phase168_card_capabilities.py` | 同上（并移除不再使用的 `_REJECTED` 常量） |
| `backend/tests/test_phase67_archive_capabilities.py` | 提交闸集合断言 `{draft, rejected}` → `{draft}` |

### 13.2 关键实现细节（方案没写透、实施时才落地）

1. **归档修改退回要真回滚，必须先把 `review_kind` 置回「修改中」**。
   `_settle_amend_products(settle=False)` 里「撤本轮新增材料」「回滚内容」两条链都以
   `archive_entry_service.current_amend_round_id()` 为判据，而该函数在
   `review_kind=ARCHIVE_AMEND` 时**恒返回 None**（Phase 130 §C-断言 c 的保护）。
   所以方案 §6.3 的「执行本轮修改回滚」如果照字面直接调 settle，会**一条都不回滚**。
   实现上先用 `_arm_amend_rollback()` 临时置回 `ARCHIVE_AMEND_DRAFT`，settle 完再统一清空。
2. **`prev_status` 被两个流程共用**（删除申请 + 归档修改申请）。`delete_or_request()` 原先
   无条件 `archive.prev_status = status`，重复申请/双击时第二次读到的 status 已是 `submitted`，
   覆盖后「退回」会把档案还原成 `submitted`（永久卡住）。改为与 `delete_archive()` 同款守卫：
   只在 `prev_status is None` 时记录。
3. **首次提交退回落到 `draft`，材料也必须跟着回 `draft`**。`_sync_project_items_status()`
   原来没有 `draft` 映射（`draft` 时返回 0），若不补，会出现「档案是草稿、材料显示已提交」
   —— Phase 109 §1.1 那类漂移的镜像。已补 `str(ArchiveStatus.DRAFT): "draft"`。
4. **退回事件名保留 `rejected`**。终态不再是 `rejected`，但 `_emit_archives` 的事件名是前端
   实时刷新分流的依据，不能跟着改；改为按 `action == "reject"` 判断而不是按状态值判断。

### 13.3 与方案的偏差（2 处）

1. **approve 不新增审核记录**：§6.5 要求「ReviewRecord 唯一写入口」，实现里 `_record_review_decision()`
   确实是唯一写入口，但只在**退回**分支调用。通过分支原本就不写 `review_record`（留痕走审计 +
   `_record_project_final_revision`），本轮不新增行，避免改变既有审核记录列表的语义。
2. **`_reject_project_members()` 名称保留**（只删掉 ReviewRecord 写入与 `reject_reason` 参数），
   避免牵连其它测试与调用点。

### 13.4 门禁

| 项 | 结果 |
|---|---|
| `ruff check app tests scripts` | All checks passed |
| `mypy app` | 15 errors / 6 files —— 与基线同一批（仅行号漂移），无新增 |
| `pytest`（全量） | 见 §13.5 |
| 前端 | 零改动，未跑 |

### 13.5 反向对照（证明测试非空转）

把 `plan_reject_outcome()` 的首次提交分支改回 `rejected`、并删掉 `_arm_amend_rollback(archive)` 一行 →
`test_phase200_reject_state_machine.py` **恰好 6 条变红**（4 条 `first_submit_reject_lands_on_draft`、
`no_branch_ever_plans_rejected`、`amend_reject_rearms_round_anchor_before_settle`）；
还原（md5 与备份一致）后 26/26 全绿。

### 13.6 未做 / 遗留

1. ~~**退回通知文案未分流**~~ → **已在第 2 步（2A，`4e8b961`）完成**：`notify_archive_rejected()`
   增加 `reject_scope`（`submit` / `delete` / `amend`）三分流，见 §14.3。
2. **存量 `rejected` 未治理**：生产为 0 条，本轮只停止新写入与读取侧映射，未写迁移脚本。
3. **档案 284 的线上修复**仍按 §8.1：部署后由审核人重新点「退回」（不手工改库）。

## 十四、实施记录 —— 第 2 步（2026-10-23）

按裁定拆成三笔独立提交，互不混杂：

| 子步 | 提交 | 范围 |
|---|---|---|
| 2A 前端状态语义 | `4e8b961` | 后端 rejected 过滤判据 + 通知文案三分流 + 前端状态映射与文案 |
| 2B 新标签页认证 | `1b2b5a7` | 启动顺序：先 `bootstrap()` 再 `app.use(router)` |
| 2C 整档 ZIP | `8142707` | 目录口径 + manifest v4 |

### 14.1 2A：`rejected` 从「状态」降级为「审核结论」

1. **筛选入口保留，判据换掉**。前端 `已退回` 这个选项**没有删**（删掉会让已有深链变成
   无效筛选），但它不再按档案状态值过滤，而是走新的
   `ArchiveRepository.rejected_by_latest_review()`：
   - 档案状态 ∈ `{draft, archived}`（`rejected` 已不是状态，`submitted` 也没有「被退回」可言）；
   - 且**最新一条** `review_record`（`max(id)` 按 `archive_id` 分组）的 `action ∈ {reject, amend_reject}`。
2. **相关子查询必须显式 `.correlate(Archive)`**。不写的话 SQLAlchemy 会把 `archive`
   自动拉进子查询自己的 FROM，`stmt.whereclause` 单独渲染出来是 `FROM review_record, archive`
   —— 笛卡尔积，任何有过退回记录的草稿都会命中。已加两条守卫测试：
   `test_rejected_filter_sql_is_correlated_not_cartesian`、
   `test_rejected_filter_does_not_leak_across_archives`。
3. `_UNARCHIVED_ARCHIVE_STATUSES` 由 `(draft, submitted, rejected)` 收敛为 `(draft, submitted)`；
   `_REJECTED_VISIBLE_STATUSES = (draft, archived)` 单独表达「看得见退回」的范围。
4. 前端：`archiveStatus.ts` 删掉 `rejected: '已退回'` 与对应 tag 类型；
   `archiveActions.ts` 去掉 `isResubmit` 与「重新提交」动词（退回后档案本身就是草稿，
   首提 / 重提不再区分文案）；`TeacherArchiveTabs.vue` 的 `PROJECT_OPEN_STATUSES` 回到 `['pending','draft']`。

### 14.2 2A 附带的既有断言重写

`phase166RejectedProjectResubmit.spec.ts` 原先整篇建立在「退回 = `rejected` 状态 + 重新提交按钮」
之上，按新语义重写为「退回即草稿，直接走提交入口」，并保留存量 `rejected` 行的
`view_content` 行为断言（只读兼容，不报错）。

### 14.3 2A：退回通知文案三分流

`notify_archive_rejected(..., reject_scope=)`，取值 `submit`（默认）/ `delete` / `amend`：

| scope | 文案要点 |
|---|---|
| `submit` | 档案被退回，请修改后重新提交 |
| `delete` | 删除申请被退回，档案保持原样，未做任何删除 |
| `amend` | 归档后修改被退回，本轮修改已撤销，档案内容未变，仍是已归档 |

未知 scope 回落到 `submit`；渠道禁用时不发送（有测试覆盖两种情况）。
调用点：`review_archive()` 按 `reject_scope="delete" if ... else "submit"`，
`_review_amend()` 固定 `"amend"`。

### 14.4 2B：新标签页先恢复会话、再首次导航

`app.use(router)` 本身会**立即触发首次导航**，所以在它之前 `bootstrap()` 必须已经 `await` 完。
`main.ts` 改为：`bootstrapAndMount()` 内 `await authStore.bootstrap()` → `app.use(router)` →
`await router.isReady()` → `app.mount('#app')`。

同时补了「显式登出后不要在新标签页里自动复活旧会话」：`authSession.ts` 增加
`tams.auth.ended` 标记，只在 `reason === 'logout'` 时写入；`bootstrap()` 读到该标记就直接
`reset()` 返回，不发 `/auth/refresh`；`markSessionActive()` 清除标记。
登录页分支**不走** `bootstrap()`（原有语义保留）。

### 14.5 2C：整档 ZIP 目录口径

1. `档案文件/` 这一层**整体取消**（Phase 167 只取消了「材料名目录」与 `attachments/`）。
2. 档案级那份文件的落点按「是不是真正的全档汇总件」分两档：
   - **有材料组 且 产物是 PDF** → `{档案目录}/整档归档件/{name}`；
   - 其余（无材料的纯文件档、非 PDF 原件） → `{档案目录}/{name}` 直接放根目录。
   判据刻意不看 `archive_type`：维护档案「整档提交」后同样产汇总 PDF。
3. 人员目录仍为**根级**（v3 口径不动），不新增层级。
4. manifest：`schema_version` 3 → 4；`groups` 数组结构**一字未改**；新增
   `archive_file`（与 `current_archive_file` 同值，兼容 v3 客户端）、
   `archive_file_is_aggregate`、
   `layout{version, people_dirs:"root_level", aggregate_dir, removed_dirs:["档案文件"]}`。
5. 判据抽成两个纯函数 `bundle_archive_file_is_aggregate()` / `bundle_archive_file_path()`，
   边界由 `test_phase200_bundle_layout.py`（14 条）覆盖，另有一条源码级守卫
   `test_service_never_builds_legacy_archive_dir` 防止 `档案文件/` 路径被重新拼出来。

### 14.6 与方案的偏差（2 处，均在 2C）

1. ~~**§4.2 的 `current_version` 去重未实现**~~ → **由 2C.1（§15）补上**。
   2C 单笔落地时确实没动 `source_ref`（当时裁定只要求删 `档案文件/`），
   结果是档案 285 的副本从「`档案文件/` 下」挪到了「根目录 / `整档归档件/` 下」，
   **仍然与材料目录那一份重复**。这一点已作为 2C 的上线前置条件单独补齐。
2. **`archive_file` 与 `current_archive_file` 并存**，而不是改名。改名会打断老客户端读取，
   留兼容字段更稳；两个键在 v4 里恒等。

### 14.7 第 2 步门禁

| 项 | 2A | 2B | 2C |
|---|---|---|---|
| 后端 `ruff` | All checks passed | 未涉及 | All checks passed |
| 后端 `pytest`（全量） | 3091 passed / 9 env-fail / 10 skipped | 未涉及 | 3105 passed / 9 env-fail / 10 skipped |
| 前端 `vue-tsc` | 0 error | 0 error | 未涉及 |
| 前端 `eslint` | 0 error | 0 error | 未涉及 |
| 前端 `vitest`（全量） | 1437 passed（124 文件） | 1447 passed（124 文件） | 未涉及 |

> 9 条 env-fail 全部是 `WinError 1225`（本机无 PostgreSQL），与本轮改动无关，
> 与第 1 步是同一批。

### 14.8 反向对照

2C 把 `has_groups=bool(manifest_groups)` 改成 `has_groups=True` 后
`test_phase200_bundle_layout.py` 恰好红 1 条（无材料档的落点），
还原（md5 与备份一致）后 14/14 全绿 —— 判据确实被测试咬住。

### 14.9 未做 / 遗留

1. ~~**§4.2 `current_version` 去重**~~ → **已在 §15（2C.1）补上**。
2. **部署**：2A / 2B 前端可一起部署；2C 是后端改动，需与前端 manifest 读取逻辑同时上线
   （前端目前只读 `groups` / `current_archive_file`，v4 兼容，可先上后端）。
3. **档案 284**：部署后由审核人重新点「退回」验证（§8.1）。
4. **存量 `rejected`**：生产 0 条，仍不写迁移脚本。

## 十五、实施记录 —— 2C.1（2026-10-23）

### 15.1 为什么拆出来

2C 落地后仍有一个「两份」问题：档案 285 的 `current_version_id = 18` 本身就是
材料 432 的 PDF（`source_ref.form_instance_id = 415`），2C 只是把 `档案文件/` 那层删了，
这份副本从「`档案文件/` 下」挪到了「档案根目录 / `整档归档件/` 下」，
**与材料目录里的那一份仍然重复**。所以先补本步，2C 才具备上线条件。

### 15.2 判据

`backend/app/services/preview_service.py`：

```text
bundled_instances: form_instance_id → material_id
  只在**材料真的写进 ZIP 之后**登记（不是「档案里有这份材料」）

bundle_archive_file_duplicate_material(source_ref, bundled_instances) -> material_id | None
  命中 → 档案级文件整条跳过，manifest 写 current_version_omitted
  未命中 → 照 2C 的落点规则处理
```

三条刻意的取舍：

1. **锚在「已打包」而不是「档案里有」**：材料 PDF 渲染失败时，`bundled_instances`
   里没有它，档案级文件就会保留 —— 宁可多一份副本，也不能让内容凭空消失。
2. **判定发生在 `files_by_ids()` 之前**：命中就直接跳过，连文件表都不查
   （有测试 `test_service_consults_source_ref_before_touching_the_file` 守顺序）。
3. **不看 `source_ref.scope`**：方案 §4.2-3 写了「`scope == "archive"` 视为真正汇总件」，
   但实测写入方（`form_pdf_service` 建档 PDF 时）只写
   `form_id` / `form_instance_id` / `revision_no`，**从不写 `scope`**；
   给一个不存在的键加分支只会多一个无人验证的路径。将来真引入 `scope` 时，
   它必须排在去重判定**之前**（显式声明优先于推断）。

### 15.3 manifest / 审计

```json
"current_version_omitted": {
  "version_id": 18,
  "reason": "duplicate_material_file",
  "material_id": 432,
  "form_instance_id": 415
}
```

未触发时恒为 `null`（老客户端读到 null 不受影响）。
`operation_log.detail` 同样带上这个字段，整档下载审计里能直接看出「这次少放了一份」。

### 15.4 档案 285 的精确结构测试

`tests/test_phase200_bundle_dedup.py`（19 条）：

| 用例 | 断言 |
|---|---|
| `test_archive_285_exact_structure` | ZIP 条目**逐个相等**：`王海峰_负责人/发表科技论文、译文.pdf`、`刘芳_协作人/科研项目.pdf`、`周海燕_协作人/学术交流.pdf`、`manifest.json`；**没有** `整档归档件/`、没有第二份 `2025-2026_…_王海峰.pdf`；`current_version_omitted` 四字段精确匹配；跳过时 `files_by_ids` **一次都没被调用** |
| `test_archive_285_keeps_current_version_when_duplicate_material_failed` | 材料 432 渲染失败 → 档案级文件保留在 `整档归档件/`，`current_version_omitted` 为 null |
| `test_current_version_without_form_instance_id_is_kept` | 只有 `form_pdf_id` 的 legacy 版本照旧进 `整档归档件/`（不过度去重） |
| `test_duplicate_detection_needs_material_entry_not_just_membership` | `form_instance_id` 命中但那份材料不在本档案 → 保留 |
| `test_duplicate_material_matrix`（13 例） | `None` / 非 dict / 缺键 / 字符串数字 / 0 / 负数 / 命中但未打包 |

### 15.5 门禁与反向对照

| 项 | 结果 |
|---|---|
| `ruff check app tests scripts` | All checks passed |
| `pytest`（全量） | 见下 |
| 反向对照 | 把 `return bundled_instances.get(instance_id)` 改成 `return None` → **恰好 4 条红**（3 条矩阵 hit 用例 + `test_archive_285_exact_structure`），还原后 19/19 全绿（md5 与备份一致） |

### 15.6 仍未做

1. **`source_ref.scope`**：见 §15.2-3，等真有写入方再接入。
2. **2C / 2C.1 的部署**：已与 2A / 2B 合并，按 HEAD 一次性部署（见 §16）。

## 十六、部署记录 —— Phase 200 全量（2026-10-23 21:03）

- 发布代码：HEAD `5c5c7b7`（2A / 2B / 2C / 2C.1 全部包含）；
- 后端镜像：`tams-backend:phase200-20261023_210220`；
- Worker / Beat 镜像：`tams-worker:phase200-20261023_210220`；
- 前端镜像：`tams-frontend:phase200-20261023_210220`；
- 回滚镜像：`tams-backend:pre-phase200-20261023_210220`、`tams-worker:pre-phase200-20261023_210220`、`tams-frontend:pre-phase200-20261023_210220`；
- 数据库快照：`/root/tams-pre-phase200-20261023_210220.dump`；
- `.env` 备份：`/root/tams-env-pre-phase200-20261023_210220.bak`；
- 部署包 SHA256：`4a85ec12d621eafbb764c5873afea35d0131a23d9f4c83da72bd61a8f7333e8f`；
- 无数据库迁移，`alembic current` 保持 `0063_pdf_bindings (head)`；
- 仅重建 backend / worker / beat / frontend 并重启 nginx，未重建 PostgreSQL、Redis 与数据卷。

运行态验收：

- 首页 `200`，健康检查 `status=ready`，PostgreSQL / Redis / storage 均为 `true`；
- frontend 容器 `healthy`；
- 前后端资源哈希一致，当前入口 `index-CiuVQm5Y.js`；
- 容器内 `preview_service.BUNDLE_SCHEMA_VERSION=4`；
- 容器内存在 `bundle_archive_file_duplicate_material`；
- 容器内存在 `plan_reject_outcome`、`_record_review_decision`；
- 容器内存在 `_REJECT_NOTICE_BY_SCOPE`；
- backend 日志出现 `Application startup complete`，worker 已连接 Redis 并 ready。

部署后待人工验证：

1. 审核人对档案 284 的删除申请重新点一次「退回」；
2. 预期：返回成功、档案恢复 `archived`、`review_record.reviewer_id` 为实际审核人、协作人状态不变；
3. 不手工修改数据库。
