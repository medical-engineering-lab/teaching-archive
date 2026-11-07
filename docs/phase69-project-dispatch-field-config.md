# Phase 69：项目档案派发整改（字段级配置 / 字段级锁定 / 字段级能力）

> 落档日期：2026-10-06
> 上游：Phase 47（项目档案模式三态 + 逐表逐人）、Phase 50（项目派生状态）、
> Phase 51（学院下发 `use_director` / `department_ids`）、Phase 68（维护档案去锁定 + 年度附件）
> 状态：**已落档 + 已拍板，代码未动**（侦察 → 拍板 → 落档，等确认后开工）

## 0. 一句话定稿

> 学院和教研室不再共同修改同一个大对象：改成**字段级配置 + 字段级来源（`config_sources`）+ 字段级能力（`capabilities`）**，
> 配置真源落在 **`archive`**（不是 `task_batch`），配置保存**渐进生成**维护项、齐全时置 `config_status=configured`，
> 前端按 `capabilities` 逐字段显隐，不再拼 `config_locked / themeLocked / formsLocked / remarkLocked`。

---

## 1. 四项拍板结论

| # | 议题 | 结论 |
|---|---|---|
| 1 | 配置真源落哪张表 | **落在 `archive`**（新增 `config_json` / `config_status`）。理由见 §3.1 |
| 2 | 生成维护项的时机 | **渐进生成 + 齐全置 `configured`**（保留现状「保存即生成」，不动 Phase 37/51 建档链路） |
| 3 | 教研室改学院已锁字段的错误码 | **403 `forbidden`**（按方案 §5.2），同步改前端提示与既有断言 |
| 4 | 本轮执行范围 | **全做**（迁移 0053 + 后端 + 前端重写 + 存量回填 + 废弃旧锁字段） |

---

## 2. 现状实测表（侦察结论，全部带 `文件:行`）

### 2.1 锁定逻辑：一个「创建人角色」推整个项目

| 现状 | 位置 |
|---|---|
| `_batch_created_by_college(session, batch)`：**按 `task_batch.created_by` 的角色码 ∈ {`COLLEGE_ADMIN`,`SUPER_ADMIN`}** 返回 bool，用于「锁定学院已定的主题、模式和截止日期」 | `backend/app/services/maintenance_chain_service.py:3142-3155` |
| 列表行 `config_locked`：取立项人角色集合 & `{COLLEGE_ADMIN,SUPER_ADMIN}` | `maintenance_chain_service.py:3014-3017` |
| 详情 `config_locked`：`await _batch_created_by_college(session, batch)` | `maintenance_chain_service.py:3667` / 输出 `:3681` |
| 负责人锁：`current_owner_member` 存在 + 改了人 + 非超管 + 无 `maintenance:project:dispatch` + 学院创建 → `forbidden`（**这是唯一一处 403**） | `maintenance_chain_service.py:4503-4510` |
| 模式/截止日期锁：学院创建 + 教研室改 → **`bad_request` 400**（两条） | `maintenance_chain_service.py:4521-4534` |
| 表格范围锁：`task_batch.form_ids` 非空 + 教研室提交集合不等 → **`bad_request` 400**「学院/立项时已固定主题与表格」 | `maintenance_chain_service.py:4535-4550` |
| 说明锁：`_project_config_remark` 非空 + 学院创建 + 内容不同 → **`bad_request` 400** | `maintenance_chain_service.py:4651-4656` |
| 主题锁（隐含）：学院只定主题未勾表时，教研室**最多只能选 1 张表** | `maintenance_chain_service.py:4554-4560` |
| 主题内选表校验：学院创建 + 有 `category_id` + 无锁定表 → 只能选该 `theme_code` 下的表 | `maintenance_chain_service.py:4580-4615` |

### 2.2 三套表格概念

| 概念 | 真源 | 现状 | 位置 |
|---|---|---|---|
| `form_ids` | `task_batch.form_ids`（JSONB，学院下发时选定） | 学院侧真源；**教研室的选择不写回**（2026-10-05 修复，注释就在现场） | `models/maintenance.py:148-150`；`maintenance_chain_service.py:4561-4564` |
| `selected_form_ids` | 从 `maintenance_item.form_id` 派生 | **已是只读回显**，不带真源语义 | `_selected_form_ids` `maintenance_chain_service.py:3158-3171`；输出 `:3020` `:3683` |
| `form_items` | 请求载荷 `ProjectConfig.form_items` | 逐表逐人；旧口径 `form_ids × user_ids` 笛卡尔兼容 | `schemas/maintenance.py:570-610`；`_normalize_form_items` `maintenance_chain_service.py:4413-4443` |

> **结论**：方案 §4.1/§4.2 的「保留 `form_ids` 与 `form_items` 不同职责 + `selected_form_ids` 降级为只读回显」
> 在后端**已经基本成立**——`selected_form_ids` 早已是派生回显。真正要改的是把它在前端**当成锁来用**
> （`ProjectConfigPanel.vue:187` `formsLocked = form_ids.length > 0`）。

### 2.3 说明锁是「有没有维护项」推的（典型派生锁）

- `remark_locked` → `_project_config_locked()`：查是否存在 `source_reason='项目档案成员配置'` 的维护项
  （`maintenance_chain_service.py:3197-3216`；输出 `:3023`）。
- 2026-10-05 已修过一次：旧口径「有说明就锁」会把学院下发写进 remark 的描述当成「已配置」。
- **这正是方案 §2.6「配置状态主要靠维护项是否存在推断」所指**。

### 2.4 配置接口与载荷

| 项 | 现状 |
|---|---|
| 配置端点 | 只有 `POST /maintenance/projects/{archive_id}/config`（`endpoints/maintenance.py:952-965`） |
| 权限 | `_project_config = require_permissions("maintenance:project:config")`（`endpoints/maintenance.py:766`）；写路径还有 dispatch/override 三路（`:773-778`） |
| 载荷 | `ProjectConfig`（`schemas/maintenance.py:585-610`）：`archive_mode` / `owner_user_id` / `member_ids` / `form_items` / 旧口径 `form_ids`+`user_ids` / `entry_id` / `year` / `term` / `copies` / `required` / `deadline` / `remark` |
| 前端提交 | `ProjectConfigPanel.vue:358-368` **同时**发 `form_ids` + `user_ids` + `form_items: []`（form_items 恒空！） |
| 生成 | `configure_project` 每次保存都生成：`_upsert_member`（`:4781-4785`）+ 维护项（`:4718-4757`）+ 无表成员补可见项（`:4758-4780`） |
| 幂等 | 按 `(archive_id, user_id, form_id)` + `status != cancelled`（`:4693-4712`） |
| 唯一 OWNER | 改派时把原 OWNER 降 `CONTRIBUTOR`（`:4787-4798`） |

### 2.5 项目状态（已有派生，不可重复造）

- `_project_status(status, *, has_owner)`：`draft` → `in_progress` / `pending_config`；
  `submitted|reviewing` → `submitted`；`void` → `cancelled`（`maintenance_chain_service.py:2765-2778`）。
- 前端 `ProjectStatus` 六态（`api/maintenance.ts:736-742`）与之一一对应。
- **方案 §4.4「只增加配置状态，不要再复制一整套项目状态」与此一致**：`config_status` 是新维度，
  与 `project_status` 并列，**不动 `_project_status`**。

### 2.6 前端拼锁（方案 §2.3 / §6.3 指的那批）

| 拼锁 computed | 位置 | 用在哪 |
|---|---|---|
| `collegeConfigLocked = config_locked === true` | `ProjectConfigPanel.vue:185` | `:52`(canChangeOwner) `:461` `:498` `:198`(singleFormPick) |
| `formsLocked = (form_ids?.length ?? 0) > 0` | `:187` | `:145` `:347` `:548` `:557` |
| `themeLocked = collegeConfigLocked && category_id != null` | `:188-191` | `:150` `:511` `:530` `:563` |
| `remarkLocked = remark_locked === true` | `:193` | `:480` `:484` |
| `canChangeOwner`（拼 `iAmProjectOwner` + `collegeConfigLocked` + 权限） | `:49-55` | `:451` |
| `singleFormPick = collegeConfigLocked && !formsLocked` | `:197-198` | `:348` `:524` `:560` |
| `singleFormId`（get/set，强表单选） | `:200-205` | 表格选择区 |

> 另：学院侧 `CollegeProjectPanel.vue:83-91` 下发表单 = `title/year/term/department_ids/use_director/deadline/description`
> + 组件内 `theme`/`selectedFormIds`（学院**已经**能选主题和表），提交走 `createProject`（`:169-183`）。
> 抽屉宿主：`ProjectArchiveBoard.vue:836-841`。

### 2.7 未打平的存量概念

- `use_director`（`schemas/maintenance.py:534`；`maintenance_chain_service.py:3304`；前端 `CollegeProjectPanel.vue:88/161/177/341`）
  —— 学院下发时由系统取各室主任任负责人，属**「学院预设负责人」的第三条路径**。
- `archive.responsible_user_id`（`models/archive.py:57-59`）+ `archive_member.role='OWNER'` + `owner_user_id`
  —— 负责人三处真源，配置时统一以 `OWNER` 成员为准并回写 `responsible_user_id`（`:4511-4512`）。

---

## 3. 目标配置模型

### 3.1 配置真源：`archive` 表（**与方案 §4.3 文字不同，已拍板**）

方案写的是 `task_batch`。实测：

- `_project_admin_batch()` 注释明确「**手工上传的项目档案可能没有**」`task_batch`（`maintenance_chain_service.py:2784-2787`）；
- `archive.project_id` 可空（`models/archive.py` 未标 NOT NULL 的 project 关联语义 + 上述注释）；
- 而 **`archive` 行对项目档案恒存在**（手工上传、学院下发、教研室直建都要落 archive）。

⇒ 落在 `task_batch` 会让「手工上传的项目档案」拿不到字段来源、`capabilities` 全开，等于退回现状。
⇒ **落 `archive`**，`task_batch.form_ids` 继续只作「学院下发时固定的表格集合」这一既有真源，**不新增列**。

### 3.2 三层配置与字段责任

沿用方案 §3（三层：项目基本信息 / 项目配置 / 人员与分工）。

字段责任表**原样采用方案 §3.2**，并补一条实现说明：

| 字段 | 学院 | 教研室 | 落地说明 |
|---|---|---|---|
| 项目名称 / 学年学期 / 下发教研室 | 可设，设置后锁 | 不可改 | 这三个是 `archive` 的固有列（`name`/`year`/`department_id`），**不进 `config_json`**；锁由「项目已下发 + 非 dispatch/超管」在服务层判（现状 `update_project` 已如此） |
| 截止日期 `deadline` | 可预设，设置后锁 | 学院未设时可补 | 真源 `task_batch.deadline`，来源记进 `config_sources.deadline` |
| 档案模式 `archive_mode` | 可预设，设置后锁 | 学院未设时可补 | 真源 `archive.archive_mode`（`models/archive.py:108`） |
| 主题 `category_id` | 可预设，设置后锁 | 学院未设时可补 | 真源 `archive.category_id` |
| 表格范围 `form_ids` | 可预设，设置后锁 | 学院未设时可补 | 真源 `task_batch.form_ids` |
| 负责人 `owner_user_id` | 可预设，设置后锁 | 学院未设时**必须**配置 | 真源 `archive_member.role='OWNER'`（唯一），回写 `archive.responsible_user_id` |
| 协作人 `member_ids` | 不配置 | 教研室配置 | 真源 `archive_member.role='CONTRIBUTOR'` |
| 逐表负责人 `form_items` | 不配置 | 教研室配置 | 真源 `maintenance_item(form_id,user_id)` |
| 给教师说明 `remark` | 可写初始值 | 可补充，首次配置后锁 | 真源 `maintenance_assignment.remark` / `maintenance_item.remark` |

**统一规则**：`config_sources[field].source` 决定谁能改；**没有来源记录 = 可改**（存量回填安全默认）。

### 3.3 来源类型

```text
COLLEGE     学院下发时设定     → 锁
DEPARTMENT  教研室配置时设定   → 教研室自己可继续改，学院不能覆盖
ADMIN       超管 / override    → 覆盖写，记审计
SYSTEM      系统兜底（如 _deadline_default 生成的截止日期） → 不锁
OVERRIDE    管理员改派/延期    → 覆盖写，记审计
```

> 方案 §4.3 列的是 `COLLEGE / DEPARTMENT / ADMIN / OVERRIDE / SYSTEM`，本轮**五种全实现**，
> 但只有 `COLLEGE` 与 `ADMIN/OVERRIDE` 产生锁定；`SYSTEM` 明确**不锁**（用于回填兜底值）。

### 3.4 配置状态 `config_status`（新维度，不动 `project_status`）

```text
pending_config   学院已下发、教研室一次都没保存过配置
configuring      保存过但「模式 + 负责人 + 表格范围/表格分配 + 截止日期」未齐全
configured       四项齐全
```

- 与既有 `project_status`（`pending_config/in_progress/submitted/rejected/archived/cancelled`）**并列不冲突**：
  前者是**配置维度**，后者是**流程维度**；前端列表继续读 `project_status`。
- ⚠️ **命名撞车**：`_project_status()` 也会产出 `"pending_config"`（无负责人时）。
  ⇒ 落档决定：`config_status` 只在**新的 `GET /config`** 与 `ProjectRow.config_status` 上暴露，
  **不参与 `_project_status()` 计算**，也不改名 `project_status` 的 `pending_config`
  （改名会打断列表/看板/已有多条测试）。差异表 §10 第 3 条登记。

---

## 4. 数据模型整改

### 4.1 `archive` 新增两列

| 列 | 类型 | 约束 |
|---|---|---|
| `config_json` | `JSONB` | 可空，`server_default '{}'::jsonb`；结构见 §4.2 |
| `config_status` | `varchar(20)` | 可空，`default 'pending_config'`；`CHECK config_status IN ('pending_config','configuring','configured')` |

- `archive` 已有 JSONB 先例（`assigned_scope` `models/archive.py:220`、`metadata_json` `:303`），写法可直接照抄。
- **不加索引**：`config_json` 只按主键点查；`config_status` 只是回显/派生，暂无列表筛选需求（有需求再加）。

### 4.2 `config_json` 结构（按方案 §4.3，去掉冗余）

```json
{
  "values": {
    "archive_mode": "FORM_ONLY",
    "category_id": 10,
    "form_ids": [1, 11],
    "deadline": "2026-12-31",
    "owner_user_id": 8,
    "remark": "请按模板填写"
  },
  "sources": {
    "archive_mode": { "source": "COLLEGE", "by": 12, "at": "2026-10-06T07:00:00Z" },
    "deadline":     { "source": "SYSTEM",  "by": 0,  "at": "2026-10-06T07:00:00Z" },
    "owner_user_id":{ "source": "DEPARTMENT", "by": 8, "at": "2026-10-06T08:00:00Z" }
  }
}
```

与方案的两处差异：

1. **不落 `form_items` 到 `values`** —— 逐表负责人真源是 `maintenance_item(form_id,user_id)`，
   存一份 JSON 会漂移（维护项可被改派/作废）。`GET /config` 返回时**实时从 `maintenance_item` 聚合**。
2. **不落 `member_ids` 到 `values`** —— 同上，真源是 `archive_member`。
3. `sources` 只记**有锁定语义**的 6 个字段（`archive_mode` / `category_id` / `form_ids` / `deadline` /
   `owner_user_id` / `remark`）。`form_items` / `member_ids` 是教研室专属，**永不锁**，不需要来源记录。

### 4.3 迁移 `0053_project_field_config`

| 步 | 操作 | 说明 |
|---|---|---|
| 1 | `ADD COLUMN config_json JSONB DEFAULT '{}'::jsonb` | 可空 |
| 2 | `ADD COLUMN config_status varchar(20) DEFAULT 'pending_config'` | 可空 |
| 3 | `ADD CONSTRAINT ck_archive_config_status` | 三值 CHECK |
| 4 | **存量回填**（见 §8） | 只对 `archive_type='PROJECT'` 的行；`task_batch.form_ids` 不删不改 |
| 5 | downgrade：drop constraint → drop 两列 | 无需守卫（新列可空，无孤儿风险） |

- 迁移头：`0052_maintenance_unlock_attach` → **`0053_project_field_config`**（须保持单头）。
- 离线渲染校验：`alembic upgrade 0052:0053 --sql` 与 `downgrade 0053:0052 --sql` 双向都要出正确 DDL。

---

## 5. 接口整改

### 5.1 新增 `GET /maintenance/projects/{archive_id}/config`

返回（**按方案 §5.1**）：

```json
{
  "archive_mode": "FORM_ONLY",
  "category_id": 10,
  "form_ids": [1, 11],
  "form_items": [{ "form_id": 1, "user_id": 8 }],
  "owner_user_id": 8,
  "member_ids": [8, 9, 10],
  "deadline": "2026-12-31",
  "remark": "请按模板填写",
  "config_status": "configured",
  "config_sources": { "archive_mode": { "source": "COLLEGE", "by": 12, "at": "..." } },
  "capabilities": {
    "can_edit_mode": false,
    "can_edit_category": false,
    "can_edit_form_scope": false,
    "can_edit_form_assignment": true,
    "can_edit_owner": true,
    "can_edit_members": true,
    "can_edit_deadline": true,
    "can_edit_remark": true
  }
}
```

- `form_items` / `member_ids` **实时聚合**（不落库，见 §4.2）。
- 权限：复用 `_project_config`（`maintenance:project:config`）+ 允许负责人本人（与 `ProjectArchiveBoard.vue:117-120` 口径一致）。

### 5.2 新增 `PATCH /maintenance/projects/{archive_id}/config`

- 只更新 `model_fields_set` 里**实际提交**的字段（方案 §5.2）。
- 逐字段判定：
  1. 字段 `source == COLLEGE` 且请求方不是学院/超管/override → **403 `forbidden`**；
  2. 字段无来源或 `source == SYSTEM` → 允许对应角色补充；
  3. `ADMIN` / `OVERRIDE` 修改 → 写审计 + 更新 `source=ADMIN/OVERRIDE`。
- 与 `POST` 共用同一个 service（`configure_project`），`POST` 语义保持「全量合并」（旧行为不变）。

### 5.3 端点数量

`docs/api.md` §3 合计 **212** → 本轮 **+2 = 214**（Maintenance 19 → 21）。

---

## 6. 后端逐文件改造清单

| 文件 | 改动 |
|---|---|
| `app/models/archive.py` | 新增 `config_json` / `config_status` 两列 + `ck_archive_config_status` CHECK |
| `migrations/versions/0053_project_field_config.py` | 新建，见 §4.3 |
| `app/services/maintenance_chain_service.py` | ① 新增 `_project_config_sources()` / `_apply_config_sources()` / `_project_capabilities()`；② `configure_project` 内部锁定判断从 `_batch_created_by_college` 切到**逐字段 `sources`**，三处 400 → 403；③ 新增 `get_project_config()`（GET）与 `patch_project_config()`（PATCH，共用 service）；④ 保存后按齐全度写 `config_status`；⑤ `create_project` 下发时把学院设定写进 `config_sources`（`archive_mode`/`category_id`/`form_ids`/`deadline`/`owner_user_id(use_director)`/`remark` → `COLLEGE`） |
| `app/schemas/maintenance.py` | 新增 `ProjectConfigRead`（GET 返回）、`ProjectConfigPatch`（PATCH 载荷，字段全可选）、`ConfigSource` / `ProjectCapabilities`；`ProjectConfig` 保留不动 |
| `app/api/v1/endpoints/maintenance.py` | 注册 `GET/PATCH /projects/{archive_id}/config`（`:952` 附近） |
| `app/services/maintenance_chain_service.py`（废弃） | `_batch_created_by_college` → **只保留给存量回填用**，业务判断全部下线；`_project_config_locked`（说明锁）→ 由 `sources.remark` 取代 |

### 6.1 `capabilities` 计算口径

```text
can_edit_mode            sources.archive_mode 不是 COLLEGE/ADMIN/OVERRIDE，或请求方是学院/超管/override
can_edit_category        同理（category_id）
can_edit_form_scope      同理（form_ids）—— 注意：即使范围被锁，逐表分配仍可改
can_edit_form_assignment 恒 true（教研室专属，永不锁）+ 需要写权限
can_edit_owner           sources.owner_user_id 非 COLLEGE/ADMIN/OVERRIDE，或请求方是学院/超管/override
can_edit_members         恒 true（教研室专属）+ 需要写权限
can_edit_deadline        同理（deadline），且 SYSTEM 来源视为「未设」→ 可补
can_edit_remark          sources.remark 非 COLLEGE/ADMIN/OVERRIDE，或请求方是学院/超管/override
```

> 另加两个**流程闸门**（方案 §9「项目提交审核 → 不允许普通教研室修改配置」）：
> `archive.status ∈ (submitted, reviewing, archived)` 时，`can_edit_*` **全部 false**（超管/override 除外）。
> 现状 `configure_project:4467-4471` 已有该闸门（400），本轮保留并搬到 capabilities。

### 6.2 配置齐全判定（置 `configured`）

```text
archive_mode 有值
AND owner_user_id 有值（archive_member 存在 OWNER）
AND (form_ids 非空 或 存在非取消的 maintenance_item)     # ATTACHMENT_ONLY 允许无表
AND deadline 有值且来源不是 SYSTEM                        # 系统兜底不算「已配置」
⇒ config_status = 'configured'
```

---

## 7. 前端逐文件改造清单

| 文件 | 改动 |
|---|---|
| `src/api/maintenance.ts` | 新增 `ProjectConfigRead` / `ProjectConfigPatch` / `ProjectCapabilities`；新增 `getProjectConfig()` / `patchProjectConfig()`；`ProjectRow` 补 `config_status`；`ProjectConfigPayload` 注释标注「旧 POST 兼容保留」 |
| `src/components/ProjectConfigPanel.vue`（812 行） | **删** `collegeConfigLocked`/`formsLocked`/`themeLocked`/`remarkLocked`/`canChangeOwner`/`singleFormPick`/`singleFormId`；改为挂载时拉 `GET /config`，把 `capabilities` 存成 `caps` ref，模板里所有 `:disabled` 换读 `caps.can_edit_*`；提交改走 `PATCH`（只发实际改动的字段）；403 错误提示走「学院已设置，不可修改」文案 |
| `src/components/CollegeProjectPanel.vue`（485 行） | 下发区加提示「已填写内容将对教研室锁定；未填写内容由教研室补充」；`use_director` 标注为「学院预设负责人」的一种 |
| `src/components/ProjectArchiveBoard.vue`（920 行） | 抽屉标题与「配置/配置成员」按钮文案按 `config_status` 区分；其余不动 |
| `src/utils/` | 新增 `projectCapabilities.ts`（纯函数：`resolveFieldEditable(caps, field)` + 提示文案），配 `*.spec.ts` |

### 7.1 拼锁映射表（方案 §6.3）

| 旧拼锁 | 新能力位 |
|---|---|
| `collegeConfigLocked`（负责人区） | `can_edit_owner` |
| `formsLocked` | `can_edit_form_scope` |
| `themeLocked` | `can_edit_category` |
| `remarkLocked` | `can_edit_remark` |
| `canChangeOwner` | `can_edit_owner` |
| `singleFormPick` / `singleFormId` | **删除**（「学院只定主题 → 最多选 1 张表」的限制见 §10 第 5 条） |
| 模式下拉 disabled | `can_edit_mode` |
| 协作人多选 disabled | `can_edit_members` |
| 逐表分配 disabled | `can_edit_form_assignment` |
| 截止日期 disabled | `can_edit_deadline` |

---

## 8. 存量回填（无 git、无本机 PG，保守）

只回填 `archive_type='PROJECT'` 且 `config_json` 为空的行：

| 现存内容 | 回填 `source` |
|---|---|
| `_batch_created_by_college(batch)` 为真 且 字段有值 | `COLLEGE`（锁） |
| 字段有值但立项人不是学院/超管 | `DEPARTMENT`（不锁，教研室可继续改） |
| `deadline` 等于 `_deadline_default` 兜底值 / 无 batch | `SYSTEM`（**不锁**） |
| 无法判断 | **不写来源**（= 可改，待管理员确认） |

- `values` 只回填**当前实际有值**的字段；没有值的字段不写 key。
- 一行都不删；`task_batch.form_ids`、`selected_form_ids`、`remark_locked` 全部**保留原样**。

---

## 9. 测试清单

### 后端（新增 `tests/test_phase69_project_field_config.py`）

| 组 | 用例 |
|---|---|
| 模型/迁移 | `archive` 有 `config_json`/`config_status`；CHECK 三值；`alembic heads` 单头 `0053`；upgrade/downgrade 离线 DDL 结构断言 |
| 来源写入 | 学院下发 → 6 个字段 `source=COLLEGE`；`use_director` → `owner_user_id=COLLEGE`；教研室保存 → `DEPARTMENT`；系统兜底 deadline → `SYSTEM` |
| capabilities | 学院设了模式 → 教研室 `can_edit_mode=false`；学院没设 → `true`；学院设了表格 → `can_edit_form_scope=false` 但 `can_edit_form_assignment=true`；`submitted` 状态 → 全 false；超管/override → 全 true |
| 403 | 教研室改学院锁定的 mode / deadline / form_ids / remark / owner → `ErrorCode.PERMISSION_DENIED`（403），且**不改库** |
| PATCH | 只发 `form_items` → 只动逐表分配；只发 `remark` → 只动说明；空 `model_fields_set` → 不写库 |
| 幂等 | 同一张表 + 同一个人保存两次 → `created=0, skipped=N`；`config_status` 不变 |
| 兼容性 | 旧 `POST` 全量载荷仍可用；`selected_form_ids` 仍是派生回显；`_project_status` 输出不变 |

### 前端

| 文件 | 用例 |
|---|---|
| `utils/projectCapabilities.spec.ts`（新） | 8 个能力位的显隐映射 + `submitted` 全关 |
| `components/ProjectConfigPanel.spec.ts`（新/改） | 学院已设置字段 disabled + 显示「学院已设置」；未设置字段可编辑；改锁定字段 → 403 提示文案；提交走 PATCH 且只发改动字段；无 `singleFormPick` 残留 |
| `api/maintenanceProject.spec.ts` | `getProjectConfig` / `patchProjectConfig` 的 URL 与载荷 |

---

## 10. 与用户方案的差异表

| # | 方案原文 | 本轮做法 | 理由 |
|---|---|---|---|
| 1 | §4.3 `config_json`/`config_status` 加到 `task_batch` | **加到 `archive`** | 手工上传的项目档案没有 `task_batch`（`maintenance_chain_service.py:2784-2787` 注释实证），落 batch 会漏掉这类项目 |
| 2 | §4.3 `config_json.values` 含 `form_ids` + `form_items` | `values` 只存 6 个**有锁定语义**的字段；`form_items`/`member_ids` 实时从 `maintenance_item`/`archive_member` 聚合 | 真源在业务表，存 JSON 必然漂移（维护项可被改派/作废） |
| 3 | §4.4 `config_status: pending_config/configuring/configured` | 新增列，但**不参与 `_project_status()`**；`project_status` 的 `pending_config` 不改名 | 两者同名不同义；改名会打断列表/看板/已有多条测试 |
| 4 | §5.2 锁定冲突返回 403 | 采纳 403；**现状三处是 400** → 需同步改前端提示与 `test_phase47` 等地断言 | 已拍板 |
| 5 | §7「配置完成才生成维护项」 | **渐进生成 + 齐全置 `configured`** | 现状保存即生成，且 `_ensure_project_member_visibility_item` 承担「教师端可见性」；改成严格会打断 Phase 37/51 建档链路 |
| 6 | §6.3 替换清单列 7 个能力位 | **实现 8 个**（补 §5.1 JSON 里的 `can_edit_category`，§6.3 漏列） | `category_id`（主题）在 §3.2 责任表里明确要锁 |
| 7 | §4.2 `selected_form_ids` 降级为只读回显 | **已成立**，无需改数据；要改的是前端拿它当锁（`ProjectConfigPanel.vue:187`） | 后端 `_selected_form_ids` 本就是派生 |
| 8 | §3.2 未提「学院只定主题 → 教研室最多选 1 张表」 | 随 `singleFormPick` 一起**删除**该限制（现 `maintenance_chain_service.py:4554-4560`） | 该限制是拼锁时代的产物，字段级锁定后由 `can_edit_form_scope` 自然表达 |
| 9 | §8 存量回填「无法判断 → 不锁」 | 采纳；并明确 `SYSTEM` 来源的 deadline **不算已配置**（不置 `configured`） | 否则所有老项目的截止日期都是系统兜底 → 全部误判为已配置 |
| 10 | §10 第 9 步「废弃旧锁字段」 | `config_locked` / `remark_locked` **前端删除**，后端**保留输出一版**再下线（下轮） | 避免一次性打断可能存在的其它消费方；本轮前端已不读 |

---

## 11. 执行顺序

1. 模型 + 迁移 `0053`（离线渲染双向校验）
2. 服务层：`config_sources` 读写 + `capabilities` + GET/PATCH service
3. 端点注册（+2 → 214）+ schema
4. `configure_project` 内部锁定从「创建人角色」切到「逐字段来源」，400 → 403
5. `create_project`（学院下发）写入 `COLLEGE` 来源
6. 存量回填（迁移内一次性）
7. 前端：`api/maintenance.ts` → `utils/projectCapabilities.ts` → `ProjectConfigPanel.vue` 重写渲染层 → 两个面板文案
8. 废弃前端 6 个拼锁 computed
9. 全量门禁 + 真机 PG 验收

---

## 12. 验收清单

### 12.1 本机（无 PG）

- `ruff check app tests migrations scripts` 全绿
- `mypy app`：**19 条存量、零新增**
- `pytest -q`：基线 **801 passed / 9 failed（无 PG 环境红）/ 10 skipped**，本轮只增不减
- `alembic heads` 单头 `0053`；`upgrade 0052:0053 --sql` / `downgrade 0053:0052 --sql` 双向正确
- `vue-tsc --noEmit` / `eslint .` 通过；`vitest` 基线 **308 passed / 47 files**，只增不减；`vite build` 通过

### 12.2 真机（有 PostgreSQL）

1. `alembic upgrade head` 成功；抽查若干项目档案 `config_json` 回填合理、`config_status` 为三值之一
2. 学院下发一个「只设模式 + 表格」的项目 → 教研室打开配置页，模式/表格显示「学院已设置」且不可改
3. 教研室改协作人 + 逐表分配 → PATCH 成功，维护项按 (archive_id,user,form) 幂等生成
4. 教研室强行改模式 → 403，且库中模式未变
5. 四项齐全后 `config_status=configured`，再次保存 `created=0`
6. 项目提交审核后，教研室 `capabilities` 全 false
7. 手工上传的项目档案（无 task_batch）也能拿到 `config_json` 与 `capabilities`
8. 旧 `POST /config` 全量载荷仍可用，行为与改造前一致

---

## 13. 风险与已知缺口

| 风险 | 处置 |
|---|---|
| `config_status` 与 `project_status` 都有 `pending_config` | 已在 §3.4 明确分工；前端列表继续读 `project_status`，配置页读 `config_status` |
| 403 改造会动既有断言 | 落档 §6 已列；开工时先跑 `test_phase47_project_config.py` 摸影响面 |
| 前端 `ProjectConfigPanel.vue` 812 行重写渲染层 | 只改「disabled/提示/提交」三处，**不动**数据加载与成员列表逻辑 |
| 存量回填无法判断来源的项目 | 不写来源 = 可改（最保守），真机验收时人工抽查 |
| Phase 67/68 遗留缺口（作废档案列表入口、`can_manage_archive` 无消费方、教师端 E2E 无） | 继续登记，本轮不动 |
