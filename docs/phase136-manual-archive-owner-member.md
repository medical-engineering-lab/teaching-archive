# Phase 136：手工建档漏写 `archive_member` OWNER 行 —— 数据不变量修复

> 交办：workbuddy（2026-10-16）。分批：**批 1 = 代码 + 测试 + 文档**（本文档主体，已实施）；
> **批 2 = 存量 archive 691 数据修复** —— **已于 2026-10-16 执行**（新增行 `id=699`，证据见 §9.5）。
> 证据等级：**代码锚点（按符号名核对）+ 生产只读实测（数据来自交办单，批 2 重跑复核）**；
> **未做 UI 实测** —— 未登录线上点击「材料清单」验证红字是否消失。

---

## 1. 现象

打开某个**手工上传**建立的档案详情 →「材料清单」或「附件」页签，**每次都弹**
「无权限访问该资源」（403）。

- 生产只读实测（交办单给定，批 2 复核）：`archive 691` = `PROJECT` / `draft` /
  `name=发展史`，`responsible_user_id=3`、`department_id=3`、`college_id=1`；
- `archive_member WHERE archive_id=691` → **0 行**；
- 该档 `maintenance_item WHERE archive_id=691` → 1 行（`id=1107`、`user_id=3`、`status=draft`）。

链路：前端 `ArchiveEntryContent.vue` 的成员状态块在**非超管**下会打
`GET /maintenance/projects/{id}/members`；服务层入口
`maintenance_chain_service._project_archive_for_member` 找不到「我是成员」的行 →
`raise forbidden("你不是该项目档案的成员", ErrorCode.DATA_SCOPE_DENIED)` →
全局拦截器弹「无权限访问该资源」。

**影响面**：全库非删除 `PROJECT` 档里缺成员行的**只有 1 个**（= 691）；227 个
`PROJECT` 档中仅此一例 —— 但**每次手动上传都会再产生一个**（这正是要修的不变量）。

---

## 2. 根因链

| 环节 | 事实 | 锚点（符号名） |
|---|---|---|
| ① 前端手工建档**恒传** `PROJECT` | Phase 92 §A 的改造 | `ArchivesView.vue` 的 `createArchive` 调用（`archive_type: 'PROJECT'`） |
| ② 服务层**接受了**类型，却从不写成员行 | `create_archive` 只写 `archive` 行 + 文件/版本 + 表单实例 + 材料，**没有任何 `ArchiveMember(`** | `archive_service.create_archive` |
| ③ 全仓 `ArchiveMember(` 只出现在维护链 | 链式建档自己建 OWNER / CONTRIBUTOR | `maintenance_chain_service.create_project_archive`（`ArchiveMember(` 唯一出现的模块） |
| ④ 读侧要求「是成员」 | 非成员 → 403 | `maintenance_chain_service._project_archive_for_member` |

即：**建档通道写了类型、没写对应的成员行**，读通道按「成员行」判权限 ⇒ 自相矛盾。

---

## 3. 口径冲突（为什么必须补行，而不是放宽判据）

- **Phase 70**（明文、仍有效）：「项目档案建档时须为 `OWNER` + `CONTRIBUTOR` 都写成员行
  （Phase 34 起即如此）」；
- **Phase 69**：负责人真源 = `archive_member.role='OWNER'`（唯一）；
- **Phase 34**：负责人提交权来自 `archive_member.role = OWNER`；
- **Phase 92 §A**：手工建档恒传 `PROJECT`（把「手工档案」事实上变成一种 `PROJECT` 档）。

两条合起来 ⇒ 手工 `PROJECT` 档**本应**有 OWNER 行。现状是 §A 只改了入参、没补齐不变量。

**不做**「`responsible_user_id == 我` → 放行」的旁路：那会造出**第二判据**，
与 Phase 69「真源 = 成员行」直接冲突。

---

## 4. 修法（批 1）

位置：`archive_service.create_archive`，在 `archive.archive_mode = requested_mode`
之后、`version` 段之前：

```python
if requested_type == "PROJECT" and payload.responsible_user_id:
    session.add(
        ArchiveMember(
            archive_id=int(archive.id),
            user_id=int(payload.responsible_user_id),
            role="OWNER",
            status="pending",
            assigned_scope=[],
        )
    )
    await session.flush()
```

- `ArchiveMember` 用本模块**已有的**模块级导入（`from app.models.archive import ...`）
  —— 交办单建议「延迟 import」，但该名在本文件顶部已导入，重复局部导入是冗余，故未加；
- 判据**唯一**：`requested_type == "PROJECT"`（入口处已算好）**且**负责人有值；
- 形状与链式建档的 OWNER 写入段**逐字一致**（`role="OWNER"` / `status="pending"` /
  `assigned_scope=[]`）。

---

## 5. 双写边界论证（为什么不会写两行）

链式建档 `maintenance_chain_service.create_project_archive` 调 `create_archive` 时，
构造的 `ArchiveCreate(...)` **不带 `archive_type` 字段**；并且它在**拿到返回值之后**才
`archive.archive_type = ArchiveType.PROJECT`，OWNER 行由它**自己**建。

⇒ 链式路径进 `create_archive` 时 `requested_type == ""`，**不触发**新分支 ⇒ **无双写**。

（此边界已用测试 ③ 钉住：`allow_plain=True` + payload 无 `archive_type` → 0 行。）

---

## 6. 副作用（已知、可接受）

- 材料清单下方会渲染「**成员确认状态**」块（1 行「负责人 / 未确认」）——
  与链式项目档**同形**（链式 OWNER 也是 `status='pending'`，同样不 ready），
  **不新增问题类**；
- **正面副作用**：`owner_submit_project` 的入口校验要求「我是 OWNER 成员行」
  （`select(ArchiveMember.user_id).where(... .role == "OWNER")`，无则
  `forbidden("只有项目负责人可以提交审核")`）。补行后，手工 `PROJECT` 档的负责人
  **才可能**走这条 B 通道提交 —— 此前是死路。

---

## 7. 测试清单（`backend/tests/test_phase92_manual_upload.py`）

| # | 用例 | 钉住什么 |
|---|---|---|
| ① | `test_manual_project_create_writes_exactly_one_owner_row` | PROJECT + 负责人 → **恰好 1 行** OWNER，逐字段断 `archive_id/user_id/role/status/assigned_scope` |
| ② | `test_manual_project_create_without_owner_skips_member_row` | 负责人为空 → **0 行**（`ArchiveCreate` 本就 `ge=1` 必填，此用例钉实现里的防御性双闸，非可达路径） |
| ③ | `test_internal_project_create_still_writes_no_owner_row` | 回归**防双写**：`allow_plain=True` + 无 `archive_type` → 0 行 |
| ④ | `test_project_archive_for_member_still_403_without_member_row` | 反向：无成员行**仍** 403（判据不许被顺手放宽） |
| ⑤ | `test_submit_gates_count_only_non_owner_members` | 提交闸门：`submit_archive` 与 `owner_submit_project` **都只把「非 OWNER 且未 ready」当未完成** ⇒ 新写的 `pending` OWNER 行不阻断提交 |

桩升级：`_FakeSession` 原本只实现 `flush`，新增 `add`（捕获 `added` 列表）——
这是本批**唯一**改动的既有桩。既有用例 payload 不带 `archive_type`，
`_new_archive` 里硬写的 `archive_type="MAINTENANCE"` 只是模拟列默认值，**不受影响**。

`test_phase96_draft_discard.py` 两处传 `archive_type="PROJECT"`，但都在
`_resolve_department` 被哨兵拦下 ⇒ 走不到新代码（已确认，见提交信息）。

---

## 8. 不做什么

- 不改 `_project_archive_for_member`（不放宽判据、不加旁路）；
- 不改 `allow_plain` 语义；
- 不动 `archive_member` 状态机（`pending` → `draft`/`ready` 的既有转换照旧）；
- 不删任何既有断言；不为迁就新用例改既有桩的语义（只加 `add`）。

---

## 9. 存量修复（批 2）

**状态：已执行（2026-10-16）** —— 执行证据（复核实值 / `RETURNING id` / 四条自检 / 回退）见 §9.5。

### 9.1 只读复核（执行前必须做；任一不符即停下）

```sql
-- ① archive 691：PROJECT / draft / responsible_user_id=3 / deleted_at IS NULL
SELECT id, archive_type, status, name, archive_no, responsible_user_id, uploader_id,
       department_id, college_id, project_id, task_item_id, series_key,
       archive_mode, config_status, review_kind, deleted_at
FROM archive WHERE id = 691;

-- ② 现有成员行数（期望 0）
SELECT id, archive_id, user_id, role, status, assigned_scope
FROM archive_member WHERE archive_id = 691;

-- ③ 材料归属人（期望 1 行：id=1107 / user_id=3 / status=draft）
SELECT id, archive_id, user_id, form_instance_id, status
FROM maintenance_item WHERE archive_id = 691;

-- ④ 影响面（期望 no_owner_row=1 / no_member_row=1 / project_total=77）
SELECT count(*) FILTER (WHERE NOT EXISTS (
         SELECT 1 FROM archive_member m WHERE m.archive_id = a.id AND m.role = 'OWNER')) AS no_owner_row,
       count(*) FILTER (WHERE NOT EXISTS (
         SELECT 1 FROM archive_member m WHERE m.archive_id = a.id)) AS no_member_row,
       count(*) AS project_total
FROM archive a WHERE a.archive_type = 'PROJECT' AND a.deleted_at IS NULL;
```

⚠️ `no_member_row > 1`（又有人手动建过档）→ **停下来问**，不自行批量补。
⚠️ 691 的 `deleted_at` 非空 / `archive_type` 非 `PROJECT` → **停下来问**。

### 9.2 写入（事务内，只这一条）

```sql
BEGIN;
INSERT INTO archive_member (archive_id, user_id, role, status, assigned_scope)
VALUES (691, 3, 'OWNER', 'pending', '[]'::jsonb)
RETURNING id, archive_id, user_id, role, status, assigned_scope, created_at;
COMMIT;
```

- `assigned_scope` **必须是 JSON 数组** `[]`（`list_project_members` 会
  `for f in (member.assigned_scope or [])` 再 `f.get("form_id")`，对象会炸）；
- `created_at` / `updated_at` 由 `server_default=now()` 自动填，**不手写**；
- **直连 SQL**，不走 `create_archive` / `configure_project` 等业务入口
  （那会带出审计 / 通知 / 状态机副作用）。

### 9.3 写后自检（四条）

1. `SELECT * FROM archive_member WHERE archive_id=691` → **恰好 1 行**，
   `role='OWNER' / user_id=3 / status='pending' / assigned_scope='[]'`；
2. 该档**其它表零变化**：`archive 691` 与 `maintenance_item 1107` 字段与 §9.1 完全一致
   （`status` / `review_kind` / `config_status` 不得被动过）；
3. 后端日志 `docker logs --since 10m tams-prod-backend-1` 不再出现
   `"status": 403`（尤其 `projects/691/members`）；
4. （可选，需登录态）用户点开该档材料清单确认红字不再出现 —— **未做则如实标「未做 UI 实测」**。

### 9.4 回退（未执行；如需撤销）

```sql
DELETE FROM archive_member WHERE archive_id=691 AND user_id=3 AND role='OWNER';
```

该档**唯一**新增行；执行前先 `SELECT` 确认 `id` 与 §9.2 的 `RETURNING id` 一致 —— 零风险。

### 9.5 执行实录（2026-10-16）

**执行者**：codex（本机持有 `DEPLOY_PWD`；WorkBuddy 侧无该凭据，故由其代执行）。

**§9.1 复核实值（执行前，硬闸全过）**

- `archive 691` = `PROJECT / draft / responsible_user_id=3 / uploader_id=3 / project_id=NULL /
  task_item_id=NULL / series_key=NULL / archive_mode=FORM_AND_ATTACHMENT /
  config_status=pending_config / review_kind=NULL / archived_at=NULL / deleted_at=NULL` ✅
- `archive_member WHERE archive_id=691` → **0 行** ✅
- `maintenance_item WHERE archive_id=691` → 1 行 `id=1107 / user_id=3 / form_instance_id=763 / status=draft` ✅
- 影响面 → **`1 / 1 / 77`**（`no_owner_row` / `no_member_row` / `project_total`）✅ 与预期逐字一致（未触发「>1 就停下问」）

**§9.2 写入结果：`RETURNING id = 699`**

```text
id=699  archive_id=691  user_id=3  role=OWNER  status=pending  assigned_scope=[]
```

**§9.3 四条自检**

1. 该档成员行**恰好 1 行**：`id=699 / role=OWNER / user_id=3 / status=pending / assigned_scope=[]` ✅
2. **其它表零变化** ✅ —— `archive 691` 与 `maintenance_item 1107` 与执行前逐字一致
   （`status=draft` / `review_kind=NULL` / `config_status=pending_config` / `archived_at=NULL`）；
3. 后端日志：近 30 分钟 `projects/691/members` **无任何记录**；全后端 `"status": 403` 计数 **0** ✅
4. **服务层对照探针（决定性证据；另起进程、容器内实跑后即删）**：

```text
[member=3（负责人本人）]    OK rows=1 [{"member_id": 699, "user_id": 3, "role": "OWNER", "status": "pending"}]
[nonmember=45（无关教师）]  RAISED BusinessError: 你不是该项目档案的成员
```

   ⇒ ① 403 **已消失**且成员可见；② 判据**没有被放宽**（非成员仍被拒）—— 对照成立。

**§9.4 回退**：语句已备好（见上），**未执行**。

**⚠️ 未做**：真人点击 UI 实测（本机无浏览器）—— **如实标注「未做 UI 实测」**；
服务层证据只到 `list_project_members` 这一层。

**顺带登记（本批发现，不改）**：`archive_member.created_at` 与模型声明**漂移** ——
模型写 `server_default=func.now()`（`app/models/base.py:20-25`），但生产该列是
**nullable 且无默认**（只有 `updated_at` 有 `now()`），而 ORM 因声明了 `server_default` 会**省略该列**
⇒ **全表 227 行 `created_at` 全为 NULL**。本次插入同为 NULL，**与存量一致、非新引入**；
且全后端**没有任何代码读 `archive_member.created_at` / `joined_at`**（grep 实测 0 命中）
⇒ **无害，登记不改**（将来若有人靠它排序会踩，届时单起一批 + 迁移）。

---

## 10. 三处「已成错的事实」顺带改准（只改注释 / 文档，不改判据）

| 位置 | 旧措辞 | 新措辞 |
|---|---|---|
| `archive_entry_service.project_member_read_scope` docstring | 「维护档案 / 手工档案没有 `archive_member` 行」 | 「维护档案没有成员行；**手工建档**自 Phase 136 起也有 OWNER 行」 |
| `archive_service._archive_capabilities`（成员查询前注释） | 「维护 / 手工档案没有 `archive_member`」 | 「维护档案没有 `archive_member`；手工建档自 Phase 136 起是真 PROJECT 且有 OWNER 行，会走本分支」 |
| `docs/phase100-collaborator-scope-and-bundle-download.md` | 「**非项目档案零查询早退**（维护 / 手工档案没有 `archive_member`）」 | 同上口径 + 指向本文档 |

> 注：`archive_entry_service` 里另有两处「维护档案没有 `archive_member` 行」
> （`_recalc_*` 类重算与旧附件通道）**仍然成立**（维护档案确无成员行），未改。

---

## 11. 相关口径落点

- `docs/当前口径.md` §3.4「档案成员真源：项目档案必有且仅有 1 行 `OWNER`」；
- `docs/README.md` 索引 +1 行（本文档）；
- 与 Phase 135 无依赖：本批新写入的行形状与手工建档新写入的形状**逐字相同**。
