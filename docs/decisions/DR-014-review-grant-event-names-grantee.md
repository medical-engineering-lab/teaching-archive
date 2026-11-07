# DR-014 · `review-grants` 事件必须点名被授权人

- **状态**：**现行有效**（2026-10-18，Phase 161 落地）
- **性质**：**补洞型** —— 两条既有口径各自都对，凑在一起把「被授权人」漏掉了
- **适用范围**：`topic='review-grants'` 的全部写路径 —— `create_grant` / `create_grants_batch` /
  `update_grant` / `revoke_grant`（批量逐条委托 `create_grant`，因此只有三个真正的发点）
- **不适用**：
  - **其它 topic**（`archives` / `task-center` / `notifications` 等）—— 载荷形态不变；
  - **`event_visible_to` 的规则本身** —— 本轮**不改**：教师（`DataScope.SELF`）仍然只收点名事件，
    组织广播不发教师；
  - **组织范围字段**（`college_id` / `department_id`）—— 照旧下发，本室 / 本院管理员照旧刷新；
  - **前端如何消费** —— 前端只按 topic 标脏（见 `frontend/src/utils/realtimeQueries.ts`），
    不解析 `user_ids`。

## 1. 撞的是哪两条口径

| 口径 | 出处 | 内容 |
|---|---|---|
| A | `app/core/events.py::event_visible_to` | 教师（SELF 范围）**只收点名事件** —— 组织广播一律不发（避免把「本院全部教师」的变更推给每一个人） |
| B | `review_grant_service._emit_review_grants` | 只带 `org_id`（→ `college_id` / `department_id`），**不点名** |

A + B = 「改的那个人反而是唯一收不到的人」：

```text
超管给教师甲配好（或撤销）教研室审核人
  → 事件只发给「本院管理员 / 本室管理员」
  → 教师甲自己收不到
  → 他的填报页 / 档案页仍显示「免审直通」，点提交才发现进了审核
```

这不是「事件丢了」，而是**可见性判据与载荷不匹配**：B 提供了组织维度，A 对教师只认人维度。
两边单独看都成立，凑起来在「被授权人 = 普通教师」这个交叉点上失效。

## 2. 结论

**`review-grants` 事件必须带上被点名的人（`user_ids`），且点名对象 = 被授权人 `grantee_user_id`。**

- 载荷字段沿用 `RealtimeEvent.user_ids`（`frozenset[int]`），与其它点名事件同一形状，
  不新增字段、不新增端点；
- **不传 `user_ids` 时载荷里不出现该字段**（`to_payload()` 省略空集）—— 旧调用点行为逐字不变；
- 组织范围照旧：一条事件同时服务「管理员按组织收」与「教师按点名收」。

## 3. 理由

1. **只有被授权人会因此改行为**：他的填报 / 提交是否进审核，直接取决于这条授权；
2. **不放开可见性规则**：给教师补组织广播会变成「一人一推」，扇出风险远大于收益；
3. **点名是既有机制**，`queue_event(..., user_ids=...)` + `event_visible_to` 已经支持，
   本轮只是**把已有的能力用在该用的地方**；
4. **`revoke_grant` 的顺序是硬约束**：`grantee_user_id` 必须在 `repo.soft_delete` **之前**读，
   软删后实体字段不可靠（若实现写成「先删后读」，点名会变成空集 —— 撤权通知永远发不出去）。

## 4. 副作用清单

| 用户动作 | 系统实际改动 |
|---|---|
| 超管新增一条授权 | ① 落库 + 审计（未改）；② `review-grants/created` 事件**新增** `user_ids={grantee}`；③ 组织范围照旧 |
| 超管批量授权（多教研室） | 逐条走 `create_grant` → 每条各自点名（N 条事件，与落库条数一致；未合并——管理员端的合并由前端 250ms flush 做） |
| 超管修改授权（有效期 / 状态 / 备注） | `review-grants/updated` + 点名被授权人 |
| 超管撤销授权 | 先取 `grantee_user_id`，再软删，再发 `review-grants/deleted` + 点名 |
| 同一学院的另一位教师 | **收不到**（不在 `user_ids` 里、也不满足组织范围）—— 与修复前一致 |
| 本院 / 本室管理员 | 照旧收到（组织范围未改） |
| 其它 topic 的事件 | 不受影响 |
| 前端消费 | 不变：按 topic 标脏 → 在屏的 query 合并刷新（`defineRealtimeQuery`） |

## 5. 守卫测试

后端（`backend/tests/test_phase161_review_grant_naming.py`）：

- `backend/tests/test_phase161_review_grant_naming.py::test_emit_review_grants_names_the_grantee_teacher`
  —— 载荷带 `user_ids={33}`；被授权教师 `event_visible_to` 为 True，**同室另一位教师为 False**；
  组织范围仍在
- `::test_emit_review_grants_without_naming_stays_org_only`
  —— 不传 `user_ids` 时载荷**不出现**该字段（旧行为不变）
- `::test_create_grant_names_grantee` —— 新增授权点名
- `::test_update_grant_names_grantee` —— 修改授权点名
- `::test_revoke_grant_reads_grantee_before_soft_delete`
  —— 撤销：顺序必须是「软删 → 发事件」，且点名非空（写成先删后读则此例红）

前端（本条规则的消费侧口径）：

- `frontend/src/phase161RealtimeFreshness.spec.ts` —— 主题 → 标脏 → 在屏合并刷新
- `frontend/src/phase161RealtimeFreshness.spec.ts::页签补齐了`
  —— 钉住 `TaskCenterView` 的 `REALTIME_TOPICS` 必须含 `archives` 与 `review-grants`
  （否则「被授权了但页面不动」会以另一种形式复发）

## 6. 不变式

**`review-grants` 的每条事件都必须能被「被授权人本人」看见。**
任何新增的授权写路径，只要落了 `ReviewGrant`，就必须把 `grantee_user_id` 放进
`_emit_review_grants(..., user_ids=(...))`；忘了它 = 被改的人永远不知道自己的权限变了。
