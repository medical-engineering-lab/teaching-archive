# Phase 30：表库词条整改方案（表格词条）

> 状态：**已落设计，代码未动**（遵「先改 `docs/` 再改代码」铁律）
> 日期：2026-10-03 ｜ 基线：40 表 / 201 端点 / 63 权限 / 迁移 head 0030
> 关联：`docs/maintenance-chain.md`（Phase 24 建表）、`docs/phase29-task-system-rework.md`（第 2 轮教师端收口）

---

## 0. 定位纠偏（本方案的核心结论）

早期把「表库词条」理解成「表格库的一层复制」是错的。**`form_entry` 才是维护口径的唯一入口**，
`archive_form` 只当字典。二者关系固定为：

```text
archive_form（表格本体）
  负责保存：表号、表名、字段、版本、模板、主题、备注
  —— 全系统只读目录，超管可在「表格库与配置」校正结构

form_entry（表格词条）
  负责保存：谁维护、怎么维护、周期、份数、是否必填、是否可在线填报、是否允许附件、父子关系
  —— 业务口径，项目发布 / 教研室配置 / 教师维护一律从这里选
```

**规则（本轮铁律）**：项目发布、教研室配置、学院直发个人、教师维护，**都不得直接选 `archive_form`**，
只能选 `form_entry`；`archive_form` 仅通过 `form_entry.form_id` 被引用（表本体只读）。

---

## 1. 页面定位

页面名统一为 **「表格词条」**（原「表库词条」，前端菜单与路由标题同步改名）。

它回答的不是「这张表长什么样」，而是：

```text
这张表
  → 谁来维护      owner_level
  → 怎么维护      maintenance_mode
  → 多久一次      frequency_override（NULL=沿用原表）
  → 是否必填      default_required
  → 默认几份      default_copies
  → 是否可在线填报 allow_online_fill
  → 是否允许附件  allow_attachment
  → 挂在谁下面    parent_entry_id
```

---

## 2. 词条列表（§二 对照）

### 2.1 列定义

| 列 | 来源 | 说明 |
|---|---|---|
| 词条编号 | `form_entry.entry_code` | 唯一键，建议默认预填原表号 |
| 原表号 | ← `archive_form.form_no` 关联 | 未关联显示「未关联原表」，**不显示 `#id`** |
| 表名 | ← `archive_form.name` 关联 | 同上 |
| 父词条 | `parent_entry_id` → 父 `entry_code` | 空显示「—」 |
| 类型 | ← `archive_form.form_type` | 显示中文（文字类/富文本类/学期表/矩阵/综合…） |
| 主题 | ← `form_catalog_topic` → `archive_category` | 多主题时取主主题（`topic_id`/`topic_name`） |
| 归属层级 | `owner_level` | 教师 / 教研室 / 学院；空显示「未设置」 |
| 维护方式 | `maintenance_mode` | 在线填报 / 上传附件 / 两者 |
| 周期 | `frequency_override` 或原表 `form_frequency` | 显示「沿用原表周期」时不落实际值 |
| 在线填报 | `allow_online_fill` | 是/否 |
| 附件 | `allow_attachment` | 是/否 |
| 默认必填 | `default_required` | 是/否 |
| 默认份数 | `default_copies` | 数字 |
| 状态 | `active` | 启用 / 停用 |
| 操作 | — | 编辑 / 停用（已引用时按钮变「停用」并禁用删除） |

### 2.2 顶部筛选（后端参数）

```text
keyword      词条编号 / 标题 / 原表号 / 表名 模糊
form_no      原表号精确（如 18-1）
topic_id     主题（栏目顶层 id）
owner_level  TEACHER | DEPARTMENT | COLLEGE
mode         ONLINE | ATTACHMENT | MIXED
frequency    annual | semester | on_change | first | na
active       true | false（沿用 active_only）
查询 / 重置
```

### 2.3 排序（验收 #2：自然序）

**不能按字符串排序**：`14-1, 15, 16, 17, 18-1…` 字符串序会把 `18-1` 排在 `180` 前面。
本轮统一按「原表号自然序」：

```sql
ORDER BY
  NULLIF(split_part(archive_form.form_no, '-', 1), '')::int ASC,   -- 主干号数值
  NULLIF(split_part(archive_form.form_no, '-', 2), '')::int ASC,   -- 后缀号数值
  form_entry.entry_code ASC                                        -- 兜底同形
```

结果：`1、2、3 … 14-1、15、16、17、18-1、18-2、18-3、18-4 … 85-1、85-2`。
未关联原表的词条排最后（`form_no` 记为 `'9999'` 哨兵）。

---

## 3. 词条编辑弹窗（§三 对照）

四组，一次呈现全部口径字段：

```
1 基础信息   词条编号 | 原表 | 标题 | 父词条
2 维护属性   归属层级 | 维护方式 | 周期
3 默认规则   默认必填 | 默认份数 | 允许在线填报 | 允许附件 | 是否启用
4 备注       来源说明 | 原文备注（= archive_form.remark，只读展示）
```

### 3.1 周期下拉去重（验收 #7）

现状前端 `FREQUENCIES` 里 `annual` 出现两次（「沿用默认（annual）」+「学年」），去掉。改为：

| value | 显示 |
|---|---|
| `null` | 沿用原表周期 |
| `annual` | 年度 |
| `semester` | 学期 |
| `on_change` | 变动时 |
| `first` | 首次 |
| `na` | 不适用 |

`frequency_override = NULL` 是**默认约定**，代表继承 `archive_form.form_frequency`，不是空值。

### 3.2 父词条（验收 #5）

- 列表新增「父词条」列；
- 编辑弹窗用「词条选择框」（按 `entry_code / title` 过滤，排除自身）；
- 后端强校验两条：
  1. `parent_entry_id != id`（不能选自己）；
  2. 从候选父向上遍历祖先链，若再次遇到本条 → `400 父子关系会形成循环`，禁止保存。

### 3.3 原表未关联（验收 #6）

`form_id IS NULL` → 表格里显示「**未关联原表**」标签（灰），不回落 `#{form_id}`。
新建词条**原表为必填**（业务要求词条必须有表本体），「未关联原表」只出现在历史脏数据上。

### 3.4 维护方式与开关强一致（验收 #8）

后端统一推导，**不接受用户任意组合**（保存时按维护方式覆盖两个开关）：

```text
ONLINE      → allow_online_fill = true,  allow_attachment = false
ATTACHMENT  → allow_online_fill = false, allow_attachment = true
MIXED       → allow_online_fill = true,  allow_attachment = true
```

落地：Service 层 `_apply_mode()` 在 create/update 时改写这两个字段；响应也回写。

### 3.5 归属层级决定可选范围（验收 #10）

| owner_level | 谁可以用它 |
|---|---|
| `TEACHER` | 教研室给教师配维护项时选 |
| `DEPARTMENT` | 学院发布项目时选（也允许教研室在承接后自用） |
| `COLLEGE` | 学院自己维护 / 直发个人时选 |

口径收敛到**一个下拉接口**，任何角色配置维护项都走它，避免各处重复实现过滤：

```text
GET /maintenance/form-entries/options?owner_level=&mode=&active_only=
  → [{ id, entry_code, title, form_id, form_no, form_name,
       owner_level, maintenance_mode, frequency_override,
       allow_online_fill, allow_attachment }]
```

### 3.6 停用不硬删（验收 #9）

引用检查（只读计数，不做删除）：

| 引用方 | 判据 |
|---|---|
| 维护配置 | `maintenance_assignment.entry_id = :id` |
| 维护项 | `maintenance_item.entry_id = :id` |

- 有引用 → `DELETE /maintenance/form-entries/{id}` 返回 `400`，message 形如
  「该词条已被 3 条维护配置引用，只能停用不能删除」；
- 无引用 → 真的删；
- 另外提供显式的「停用」能力：能被停用的始终可停用（置 `active=false`），历史数据不受影响。

---

## 4. 后端接口

```text
GET    /maintenance/form-entries               列表（§2.2 全量筛选 + 自然序）
POST   /maintenance/form-entries               新增
PUT    /maintenance/form-entries/{id}          编辑
DELETE /maintenance/form-entries/{id}          无引用删除 / 有引用拒绝
GET    /maintenance/form-entries/options       配置用下拉（新增，必须注册在 {id} 之前）
```

`FormEntryRead` 直接带出关联信息，**前端不自行拼接**（§5 要求）：

```text
form_no / form_name / form_type / form_type_label
topic_id / topic_name
parent_entry_title / parent_entry_code
effective_frequency   实际周期（override 优先，否则原表 form_frequency）
form_remark           原文备注
ref_count             { assignment: n, item: m } —— 供 UI 判断能不能删
```

权限不变：`form_entry:view`（读）/ `form_entry:manage`（写，仅超管）。
**端点总数 201 → 202（新增 options 一条）。**

---

## 5. 项目发布 / 教研室配置 / 教师维护的选择规则（§六、§七）

| 场景 | 可选词条 | 落地位置 |
|---|---|---|
| 学院发布项目（含下发教研室） | `owner_level ∈ {DEPARTMENT, COLLEGE}` 且 `active` | `CollegeDispatchPanel.vue` |
| 教研室给教师配置 | `owner_level = TEACHER` 且 `active` 且（可在线填报 **或** 可附件） | `MaintenanceConfigPanel.vue` |
| 学院直发个人 | `owner_level = TEACHER` 且 `active`（口径与教师一致） | `CollegeDispatchPanel.vue` |
| 教师维护 | 只看自己 `maintenance_item.entry_id` 指向的词条 | 档案中心「待维护」页签 |

改造点（前端两处）：`listForms()` → `listFormEntries({ owner_level, active_only: true })`，
提交时把 `entry_id` 一起带上（后端 `create_assignments` 已支持并校验「词条与表匹配」）。
`archive_form` 下拉从这两处移除，`CollegeDispatchPanel` 里「默认取表单第一条」的隐性兜底也一并删掉。

---

## 6. 数据初始化（§八）

按**实际 81 张表**建 81 条词条，不凑 85。

> 实测：`scripts/seed_forms.py` 的 `catalog_entries()` 返回 **81** 条
> （`1 … 84, 85-1, 85-2`；脚本 docstring 写的「85 张」是旧口径，以实测 81 为准）。
> 验收 #12「线上实际数量显示为 81，不显示成 85」——页面底部/空态展示 `total`，即为 81。

新脚本 `backend/scripts/seed_form_entries.py`（幂等，按需执行，不进 `init_db`，
对齐 `seed_forms.py` 的做法）：

```text
输入：catalog_entries()（表号 / 名称 / 类型 / 周期 / 栏目 code） + archive_form 现有行
规则：有实际表 → 建词条；没有实际表 → 不建空词条
     子表（18-1/18-2…）→ 独立词条，parent_entry_id 指向主表号同名词条
```

初值（**草案，部署后需超管在页面上复核**，详见 §7 待确认）：

| 字段 | 取值 |
|---|---|
| `entry_code` | 预填原表号（可人工改） |
| `parent_entry_id` | 子表挂主表；主表为 NULL |
| `owner_level` | **NULL（未设置）**，脚本不替业务拍板，页面显示「未设置」 |
| `maintenance_mode` | 见下表（按表类型草案） |
| `frequency_override` | NULL（沿用原表周期） |
| `allow_online_fill` | 随 `maintenance_mode` 推导 |
| `allow_attachment` | 随 `maintenance_mode` 推导 |
| `default_required` | false |
| `default_copies` | 1 |
| `active` | true |
| `source_note` | `Phase 30 初始化：表{form_no}《{name}》` |

`maintenance_mode` 草案（基于 `FORM_TYPE_OVERRIDES`）：

```text
DOC / RICH（文字、制度、记录框） → ATTACHMENT     纯文本没有在线填报意义
MATRIX / SEMESTER_TABLE         → ONLINE
COMPOSITE / repeating 且字段含 attachment → ONLINE
其余重复表                       → ONLINE
```

---

## 7. 待用户拍板（本方案未擅自决定的）

| # | 议题 | 本方案默认取法 |
|---|---|---|
| E1 | `owner_level` 的 81 条映射表谁定 | 初始化先留空（NULL），由超管在「表格词条」页逐条/批量确认；若你要脚本按主题批量预置，需给出「主题 → 层级」映射 |
| E2 | 学院直发个人该选 TEACHER 还是 COLLEGE 词条 | 默认选 TEACHER（最终落到教师头上，口径一致） |
| E3 | 词条编号是否需要保留手改 | 默认可改（唯一键），新建时预填原表号 |
| E4 | 未关联原表的历史脏词条是否给清理入口 | 本轮不删，界面标「未关联原表」即可 |

---

## 8. 验收对照（§九 12 条）

| # | 标准 | 落地方式 |
|---|---|---|
| 1 | 表格词条页以 `form_entry` 为唯一主对象 | 列表/筛选/编辑全部以词条为行，原表只作关联展示 |
| 2 | 表号按自然顺序排列 | §2.3 的 `split_part` 数值排序 |
| 3 | 类型和枚举全部显示中文 | 前端枚举表 + `form_type_label` |
| 4 | 支持关键词、主题、层级、维护方式、周期、状态筛选 | §2.2 |
| 5 | 支持父词条展示和编辑 | §3.2 |
| 6 | 能正确关联原表和原表号 | 后端返回 `form_no/form_name`；未关联显示「未关联原表」 |
| 7 | 周期下拉没有重复项 | §3.1 六项（含「沿用原表周期」） |
| 8 | 在线填报和附件规则由后端强校验 | §3.4 `_apply_mode()` |
| 9 | 已引用词条只能停用不能删除 | §3.6 引用计数 + 拒绝删除 |
| 10 | 学院项目、教研室配置、教师维护都从表格词条中选择 | §5 三处替换（含删除隐性兜底） |
| 11 | 原始表格库只负责表格本体和预览 | `CollegeDispatchPanel` / `MaintenanceConfigPanel` 不再出现 `listForms()` 下拉 |
| 12 | 线上实际数量显示为 81 | §6 实测 81 条初始化；页面显示 `total` |

---

## 9. 影响面 / 风险

- **零迁移**：本轮不新增列、不改 CHECK，只改查询与校验（迁移 head 仍 0030）。
- **旧数据兼容**：`maintenance_assignment.entry_id` 已有列，历史配置 `entry_id` 为 NULL 时
  列表照常显示表号/表名，不报错。
- **权限零改动**：不新增/撤销权限码（仍 63）。
- **端点 201 → 202**（仅新增 `form-entries/options`）。
- 删除 `CollegeDispatchPanel` 里「默认取第一条表单」的兜底后，**存量数据不受影响**
  （那是新建时的默认值，不是读数据）。
