# Phase 23 · 阶段二：审核体系独立化（整改方案 v5 第 4 章）

> 对应 `TAMS-整改方案.md` v5 第 4 章。目标：**审核不再默认堆给超管**，
> 谁提交由他的"上一级单位"审；未配审核人时超管兜底但**必须告警**。

## 4.1 三个概念（必须解耦）

| 概念 | 回答 | 挂在哪 |
|---|---|---|
| 角色（功能点） | 能不能做这个动作 | 角色权限矩阵（`task:review` / `archive:review`） |
| 数据范围 | 能看到谁 | 用户 × 组织节点 |
| **审核授权**（新增） | 这件事该由谁审 | 组织节点 → `review_grant` |

审核一个对象必须同时满足：① 有功能点 ② 在数据范围内 ③ **在该对象的审核方组织上有授权**。
超管有 ① 有 ②，但**没有 ③** → 不再默认收到全部待审。

## 4.2 审核规则（决策 4/5/6）

| 提交人 | 审核方组织 | 审核人来源 |
|---|---|---|
| 教师 | 教研室 | `task_item.department_id` 上的授权 |
| 教研室管理员 | 学院 | `task_item.college_id` 上的授权 |
| 学院管理员 | 超管审核池 | 全部超管 |
| 超级管理员 | — | **免审直通** |

## 4.3 数据模型（迁移 `0010_review_grant`）

```sql
review_grant(
  id, grantee_user_id → sys_user, org_id → department,
  target_type VARCHAR(16),            -- TASK_ITEM | ARCHIVE | BOTH
  also_handles_lower BOOLEAN DEFAULT FALSE,
  can_reject BOOLEAN DEFAULT TRUE,
  granted_by → sys_user,              -- 必须是超管
  effective_from DATE NULL, effective_to DATE NULL,
  status SMALLINT DEFAULT 1, remark VARCHAR(255),
  created_at, updated_at, deleted_at
)
UNIQUE (grantee_user_id, org_id, target_type) WHERE deleted_at IS NULL
```

不引入 `review_level`（层级由提交人推导），不引入"学校级"节点。

## 4.4 解析算法

```python
LEVEL = {TEACHER:1, DEPARTMENT_ADMIN:2, COLLEGE_ADMIN:3, SUPER_ADMIN:4}

resolve_review_org(item, submitter)   # 教师→department_id / 教研室管理员→college_id / 学院管理员→SUPER_POOL / 超管→None
resolve_reviewers(item, submitter)    # 命中授权 − {提交人, 负责人}；空 → 告警 + 超管兜底
```

- 提交人层级取**最高角色**（多角色取并集后的最高层级）；
- 免审（超管提交）时返回空且**不发告警**；
- `also_handles_lower` 为真的上级授权可代审下级未配置的环节（默认关）。

### 4.4.1 审核链规则 v2（2026-10-02 修订，代码已实施）

> 业务口径变更：**审核授权是"有没有设"的问题，不是"缺人就往上推"的问题**。

| 提交人层级 | 解析顺序 | 结果 |
|---|---|---|
| 超管（4） | — | **免审直通** |
| 学院管理员（3） | — | **免审直通（终审权，不再上交超管）** |
| 教研室管理员（2） | 学院级授权 → 空则**免审** | 命中 = 学院审核；未设 = 免审，**不兜底** |
| 教师/其他（≤1） | 教研室级授权 → **空则跳学院级** → 空则**免审** | 只设了院系 = 直接交院系；全未设 = 免审 |

> ⚠️ **Phase 236（2026-11-20）起有一条档案通道的例外**：**教研室主任提交「本教研室」的档案
> → 审核人就是他自己**（不再按上表落到学院级授权）。口径与实现见
> [`当前口径.md`](当前口径.md) §7.13 —— 判定必须走 `_principal_room_lead_self_review()` /
> `_room_lead_self_review()`，不要在别处另写一套；教师自审仍禁止。

三条硬规则：

1. **取消超管兜底**：任何层级解析不到审核人时，结果就是"无人审核"，不再把超管当作默认审核人
   （`_super_fallback` 下线；`on_missing` 钩子仍在，但 `fallback=[]`）；
2. **跳级而非兜底**：教师提交时若教研室级未设授权，**直接上溯到学院级**（这是"院系设了、
   教研室没设"的正确语义），两级都没有才免审；
3. **无人审核 = 免审直通**（不是卡在 submitted）：任务项提交后直接 `completed` 并走
   成果归档；档案提交后直接 `archived`。提交动作本身依然写审计与通知（无收件人则不发）。

影响面：`task_service.submit_item` 的 `auto_approved` 判定由
`not reviewers and level >= 4` 改为 **`not reviewers`**；
`archive_service.submit_archive` 由 `principal.is_super` 改为**审核链为空即直通**。

配套两条（免审直通必须闭环，否则材料停"待归档"不进档）：

1. **任务项免审 → 直接入库**：`submit_item` 调 `_archive_on_approve(..., auto_archive=True)`，
   审核链为空时目标状态由 `submitted` 改为 `archived`（配置项
   `archive.auto_archive_on_task_approve` 只在"有审核人、审核通过后"才生效，不参与免审链路）；
2. **新增端点 `GET /review-grants/my-reviewers?target=TASK_ITEM|ARCHIVE`**（登录即可用，不新增权限码），
   返回 `{has_reviewer, exempt}` 供前端区分「提交」/「提交并审核」两种按钮与确认文案。

## 4.5 通知改造（修复"静默丢件"）

- `notify_submitted` 收件人改为 `resolve_reviewers(...)`；
- **废弃** `notification_repository.reviewer_user_ids`（按角色 data_scope 猜审核人）——
  它是"审核都上到超管"的代码根因；
- 收件人为空（非免审）→ 写 `review_chain_missing` 通知给**全部超管** + 审计，绝不静默。

## 4.6 新增权限码与端点

| 权限码 | 说明 | 默认授予 |
|---|---|---|
| `review:grant:view` | 查看审核授权 | 超管（其余角色仅可读自己的） |
| `review:grant:manage` | 建/改/撤授权 | **仅超管** |

```
GET    /review-grants                列表（超管全部 / 他人仅自己）
POST   /review-grants                新增（仅超管）
PUT    /review-grants/{id}           修改（仅超管）
DELETE /review-grants/{id}           撤销（软删 + 在途重解析 + 补发通知）
GET    /review-grants/mine           我的审核范围
GET    /review-grants/resolve?...    解析某对象的审核人（排查用）
GET    /review-grants/health         审核链体检：缺审核人的组织清单
```

新增通知类型 `review_chain_missing`（级别 WARNING，发给超管）。

## 4.7 兜底纪律（三件事同批交付）

1. **告警**：未配审核人 → `review_chain_missing` 通知 + 审计
2. **体检页**：`/review-grants/health` 列出缺审核人的组织（超管可见）
3. **任务生成前置校验**：生成任务前校验涉及节点，缺审核人则**阻断**（可由配置 `task.require_reviewer` 关闭）

## 4.8 安全规则

- 只有超管能建/改/撤；学院管理员只能"提名"（本阶段不实现提名，接口直接 403）
- 同一人 + 同组织 + 同对象唯一
- **审核人不得是负责人或提交人**（解析时剔除，写入时亦校验）
- 变更写审计日志
- `ARCHIVE` 审核权**不含**归档/作废

## 4.9 列表展示口径修正（2026-10-02，前端 `ReviewGrantsView.vue`）

- **口径**：审核范围列必须按 `review_grant.scope_level` 分开渲染——
  `COLLEGE_ADMIN` 出「学院：X（审全院教研室管理员）」，`ROOM_TEACHER` 出「X 教研室：…」。
- **修掉的 bug**：旧代码对同一组 collegeEntries 无条件先打一条绿色「学院：X」标签，
  于是「只审指定教研室教师」的配置也被显示成"带了学院"，看着像被默认给了学院层权限。
  现改为按 `scope_level` 派生 `scopeTags`，学院标签**仅在确有学院层授权时**出现；
  历史授权（`scope_level` 为空）按 `org_type == 'COLLEGE'` 兜底判定。
- **默认值变更**：新增弹窗的学院块默认 `scope_mode` 由 `COLLEGE` 改为 **`ROOM`**。
  原先默认"只审全院教研室管理员"，选完学院手滑直接保存就会静默多建一条学院层授权
  （该审核人会把全院教研室管理员的提交全收走）。`ROOM` 必须显式勾教研室，
  保存时前端还会校验"至少选一个教研室"，误配成本更高。
- **清理既有脏授权**：多余学院层授权无需改库——在列表点「编辑」→ 单选"只审指定教研室的教师"
  → 勾上需要的教研室 → 保存即可（`PUT /review-grants/by-user/{id}` 走 replace，
  会软删该学院及其教研室下的旧授权并重建）。

## 4.10 验收（10 条）

1. 超管配"软件教研室→张三""计算机学院→李四"
2. 教师提交 → 只有张三收到
3. 教研室管理员提交 → 只有李四收到
4. 学院管理员提交 → 超管收到
5. 超管提交 → 免审直通（无通知）
6. 撤销张三授权 → 在途待审重新路由
7. 未配审核人的节点被提交 → 超管收到告警（不静默）
8. 任务生成时缺审核人 → 阻断并列出清单
9. 同人同组织同对象重复授权 → 409
10. 非超管调写接口 → 403
