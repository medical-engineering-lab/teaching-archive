# Phase 179 教研管理员「人员」页简化 + 导入模板精简

> 状态：**方案待确认（未改任何代码）**（2026-10-22）
> 范围：**P0 后端越权修复** + 教研管理员页面瘦身 + 导入模板按角色拆分 + 学院/超管人员列表补「所属学院 / 教研室」列。
> 明确不做：不改数据库、不加字段、不删 11 列模板、不动学院管理员与超管的组织页、不改角色权限码、不改组织数据范围规则。

---

## 0. 本轮代码核查结论（与原始描述的差异，先对齐）

方案里的判断**基本成立**，但有 4 处需要按代码实况修正，否则实施时会走弯路：

| # | 原始描述 | 代码实况 | 处理 |
|---|---|---|---|
| 1 | 导入没有复用 `_check_role_assignment()` | **成立**。`import_users()`（`user_service.py:945`）只做 `parse → validate_import_row → create_user`，`validate_import_row()`（828）对「角色编码」**只查是否存在**（888-892），不查可分配性。`_check_role_assignment`（303）在整个仓库里**只有一个调用点**：`_ensure_assignable`（325），而 `_ensure_assignable` 只被 `create_user` / `update_user` / `replace_roles`（经 `_validate_roles`）调用 | 导入链路补校验，**复用同一条规则**而不是另写一份 |
| 2 | 正常建人走的是 `_check_role_assignment()` | 不完全。正常建人走的是 **`_ensure_assignable()`**，它是「`_check_role_assignment()`（角色码规则）**+** 自定义角色的『目标权限 ⊆ 操作者权限』子集检查」两层 | 导入也要两层都过，否则学院管理员能把「比他还高」的自定义角色导进来 |
| 3 | 模板由 `build_template()` 生成，按角色区分 | `build_template()`（762）**无参数**，`GET /users/import/template`（`endpoints/users.py:135`）直接裸调；`parse_import_rows()`（796）用 `header[:11] != IMPORT_HEADERS` **硬卡 11 列表头**（807-810），3 列模板现在会直接 400 | 签名改为 `build_template(principal=None)`（默认仍是完整 11 列，老测试与老调用不破）；解析器支持两种表头 |
| 4 | 「所属学院 / 教研室」需要后端返回值 | **不需要改后端**。`UserRead` 已有 `college_name`（`schemas/users.py:114`）/ `department_name`（116），`list_users()`（411-451）通过 `names_for_departments()` 填充；前端 `UserRow` 也已声明 `college_name?` / `department_name?`（`api/organization.ts:31-32`） | 纯前端加列 |

另外两条实施时要知道的现状：

- `IMPORT_HEADERS` 共 **11 列**（`工号 / 姓名 / 用户名 / 性别 / 手机号 / 邮箱 / 职称 / 职务 / 学院编码 / 教研室编码 / 角色编码`，`user_service.py:87`）。
- 导入模板下载与导入动作的权限门都是 `user:import`（`endpoints/users.py:46` `_import_checker`），教研管理员持有该权限 —— 这就是 P0 的前提。

---

## 1. 问题清单

### 1.1 P0：Excel 导入可越权造出「学院管理员 / 超管」

现行攻击路径（**已按代码确认可行**）：

```text
教研管理员（持 user:import）
  → 下载模板（11 列）
  → 某一行填：工号=E999 姓名=张三 用户名=zs 角色编码=SUPER_ADMIN
  → 「校验预览」通过（role 只查存在）
  → 「确认导入」
  → 库里多一个 SUPER_ADMIN（数据范围 ALL，全校可见可改）
```

变体：`角色编码=COLLEGE_ADMIN` + `学院编码=自己学院` → 得到一个完整的学院管理员。
根因是**后端**：前端隐藏列只是障眼法，改 xlsx 就绕过。**必须后端强制**。

### 1.2 教研管理员进了「组织页」，看到的是一堆用不上的东西

`OrgPermissionView.vue` 对教研管理员渲染：统一搜索卡片 + 左侧组织树 + 「本教研室成员 / 组织信息」两个页签。
但教研管理员的组织是**固定的一院一室**，树只能点自己这一支、组织信息是只读、搜索命中的组织也只有自己 —— 三个控件都是纯噪声，还把唯一有用的「人员」挤到 18 栅格。

### 1.3 人员列表里还有第二个搜索框

`UsersView.vue` 顶部「关键字 + 查询」。教研管理员进来先看到页面级搜索、再看到列表级搜索，两个都搜人，语义重复。

### 1.4 菜单名叫「人员与组织」，但点进去没有组织了

页面瘦身后菜单文案必须跟着改，否则「人员与组织」名不副实。但**不能全局改名** —— 学院管理员和超管的组织页还在。

### 1.5 导入模板对教研管理员过重

11 列里教研管理员真正要填的只有 3 个（工号 / 姓名 / 用户名），其余 8 列要么由他的身份决定（学院、教研室、角色），要么是空（手机 / 邮箱 / 职称 / 职务）。填错「学院编码」还会被「学院超出数据范围」打回。

### 1.6 学院管理员 / 超管看人员列表，看不出这人属于哪个学院 / 教研室

列表只有姓名 / 用户名 / 工号 / 状态。学院管理员看的是**整个学院**的人，超管看的是**全校**的人，缺这一列就得逐行点「权限预览」才知道归属。

---

## 2. 角色判定口径（唯一真源）

新增一个纯函数，放在已有的 `frontend/src/utils/roles.ts`（该文件已经有 `ROLE_ORDER`，权级顺序恰好就是方案要求的 超管 > 学院 > 教研 > 教师）：

```ts
/** 纯教研管理员：有 DEPARTMENT_ADMIN，且没有更高权级的 COLLEGE_ADMIN / SUPER_ADMIN。 */
export function isDepartmentOnlyAdmin(roles?: string[] | null): boolean {
  if (!roles || roles.length === 0) return false
  const set = new Set(roles)
  return set.has('DEPARTMENT_ADMIN') && !set.has('COLLEGE_ADMIN') && !set.has('SUPER_ADMIN')
}
```

**三处共用这一个函数**（不允许各写一份 `includes` 组合）：

| 用处 | 文件 |
|---|---|
| 页面瘦身 | `OrgPermissionView.vue` |
| 菜单文案 | `menuMatrix.ts`（`resolveOrgMenuTitle`） |
| 人员列表列显隐 | `UsersView.vue`（`showOrgColumn`，用 `roles.includes('SUPER_ADMIN') \|\| roles.includes('COLLEGE_ADMIN')`） |

多角色账号的裁定（与方案一致）：

| 角色组合 | 菜单文案 | 人员页形态 |
|---|---|---|
| 仅 `DEPARTMENT_ADMIN` | **人员** | 精简（无搜索卡 / 无树 / 无页签） |
| `DEPARTMENT_ADMIN` + `COLLEGE_ADMIN` | 人员与组织 | 完整（按学院口径） |
| `DEPARTMENT_ADMIN` + `SUPER_ADMIN` | 组织与人员 | 完整（超管口径） |
| `COLLEGE_ADMIN` / `SUPER_ADMIN` | 不变 | **完全不动** |
| `TEACHER` | 不变（本来无此菜单） | 不动 |

---

## 3. 后端改造

### 3.1 模板拆两套

```python
IMPORT_HEADERS       = [11 列]              # 不动
SLIM_IMPORT_HEADERS  = ["工号", "姓名", "用户名"]   # 新增（3 列）
```

`build_template()` 改签名为 `build_template(principal: Principal | None = None) -> bytes`：

| principal | 表头 | 「填写说明」sheet |
|---|---|---|
| `None`（默认 / 老调用） | 11 列 | 现文案 |
| `data_scope == DEPARTMENT` | **3 列** | 三字段必填；学院 = 本人学院、教研室 = 本人教研室、角色固定「教师」、性别「未知」、其余留空 |
| 其他 | 11 列 | 现文案 |

> 用 `data_scope` 而不是角色码判：数据范围是后端已经解析好的判定结果，和「能看见哪些人」同一口径。
> `principal=None` 保留默认 11 列，是为了 `tests/test_users_roles.py:262` 这类老调用与「给前端兜底」的场景不破。

端点只改一行：`user_service.build_template(principal)`（`endpoints/users.py:135`）。

**兼容性硬要求**：11 列模板**继续可用**，两种表头都收。

### 3.2 解析器支持两种表头（归一化到 11 键）

```python
class ImportLayout(str, Enum):
    FULL = "FULL"
    SLIM = "SLIM"

def parse_import_sheet(content: bytes) -> tuple[ImportLayout, list[tuple[int, dict[str, Any]]]]
def parse_import_rows(content: bytes) -> list[tuple[int, dict[str, Any]]]   # 薄包装，老签名不变
```

关键做法：**精简模板的行也归一化成 11 个键**（缺的列补 `None`）。
这样 `validate_import_row()` 里 `values.get("手机号")` 之类**一行都不用改**，两条模板走同一条校验路径 —— 不会出现「精简模板漏校验、完整模板又校验一遍」的两套逻辑。

表头不匹配的报错文案保持不变（`模板表头不匹配，请下载最新模板`）。

**精简模板只给教研管理员用**：`import_users()` 解析后，若 `layout == SLIM` 且 `principal.data_scope != DEPARTMENT`，直接 400：
`精简版模板仅适用于教研室管理员，请下载完整模板`
（否则学院管理员传 3 列模板会造出「无学院、无角色」的账号，比现状更糟。）

### 3.3 `ImportContext` 补 4 个字段（全部带默认值，老测试不破）

```python
@dataclass
class ImportContext:
    ...  # 现有 6 个字段不动
    default_college_id: int | None = None
    default_department_id: int | None = None
    default_role_ids: list[int] = field(default_factory=list)
    assignable_role_ids: set[int] | None = None   # None = 不限制（超管）
```

`_build_import_context()` 里按 `principal.data_scope` 填：

| principal | default_college_id | default_department_id | default_role_ids | assignable_role_ids |
|---|---|---|---|---|
| SUPER / `DataScope.ALL` | None | None | `[]` | **None** |
| `DataScope.COLLEGE` | None（**保持现状**，不从文件补） | None | `[]` | 「可分配角色」全集 |
| `DataScope.DEPARTMENT` | `principal.college_id` | `principal.department_id` | `[TEACHER.id]` | 「可分配角色」全集 |
| `DataScope.SELF` | None | None | `[]` | 空集（本来也没 `user:import`） |

> 学院管理员**故意不给默认值**：方案要求「学院管理员保持现状」，一旦给他补默认学院，他导入时的行为就变了。学院/超管继续「缺列=空」。

### 3.4 越权修复（P0）：预计算「可分配角色」

新增内部函数，**复用 `_ensure_assignable` 本体**，不另写规则：

```python
async def _assignable_role_ids(
    session: AsyncSession, principal: Principal, roles: list[Role]
) -> set[int] | None:
    """导入用：把「这个人能不能分配这个角色」预先算成集合（超管返回 None = 不限制）。

    逐个角色跑 `_ensure_assignable()`，被拒的记进「不可分配」。
    覆盖两层规则：① `_check_role_assignment` 的角色码规则；② 自定义角色的权限子集检查。
    """
```

- 超管：`_check_role_assignment` 立即 return，子集检查 `principal_rank is not None` 且目标是内置角色时也 return → 天然全部放行，返回 `None` 省掉逐行判断。
- 其余：`try: await _ensure_assignable(...) except BusinessError: 跳过`，只吞 `BusinessError`（不要让 DB 异常被误判成「不可分配」）。

在 `validate_import_row()` 里，角色解析完（现 892 行之后）追加：

```python
if ctx.assignable_role_ids is not None:
    for role in roles:
        if role.id not in ctx.assignable_role_ids:
            _err("角色编码", f"不能分配高于自己权限的角色：{role.code}")
```

产物是**行级错误**（`UserImportError`），所以「校验预览」就会把越权行标红，`dry_run` 与正式导入行为一致 —— 不会出现「预览说没问题、确认导入却炸」。

### 3.5 `validate_import_row()` 的默认值填充

只改「组织解析」这一段，其余原样：

```python
effective_college_id = college.id if college else (ctx.default_college_id if not college_code else None)
```

| 判定 | 改前 | 改后 |
|---|---|---|
| 有教研室、无学院 | 恒报「填写教研室时必须填写其所属学院编码」 | 先用 `effective_college_id`；仍为空才报错 |
| 教研室不属于所选学院 | `room.parent_id != college.id` | `room.parent_id != effective_college_id` |
| 落库学院 | `college.id if college else None` | `effective_college_id` |
| 落库教研室 | `room.id if room else None` | `room.id if room else (ctx.default_department_id if not room_code else None)` |
| 落库角色 | `[r.id for r in roles]` | `[r.id for r in roles] or list(ctx.default_role_ids)` |

对**学院 / 超管完全等价**（他们的三个默认值都是空 → 表达式退化成原样）。

### 3.6 保留不动的部分

- `create_user` / `update_user` / `replace_roles` 的角色校验链路（`_validate_roles → _ensure_assignable`）。
- `user_scope_filter` / `_ensure_user_manage_scope` / 数据范围推导。
- 导出（`EXPORT_HEADERS` 12 列）、审核授权、组织树接口。
- 统一初始密码、`must_change_password=True`、导入后的 `_emit_users_org_changed` 实时信号。

---

## 4. 前端改造

### 4.1 `OrgPermissionView.vue`：教研管理员只剩「人员」

```ts
const isDepartmentOnly = computed(() => isDepartmentOnlyAdmin(authStore.roles))
```

| 行为 | 改法 |
|---|---|
| 顶部搜索卡片 | `v-if="!isDepartmentOnly"` |
| 左侧组织树 + `el-row/el-col` 布局 | 整块 `v-if="!isDepartmentOnly"` |
| 页签（本教研室成员 / 组织信息） | 不渲染；教研管理员直接渲染 `<UsersView>`（它自带卡片，**不再套一层 `el-card`**，避免双框） |
| `OrganizationView` | 不挂载（连组件都不 import 到模板里） |
| 人员筛选条件 | `:college-id="authStore.profile.collegeId"` `:department-id="authStore.profile.departmentId"`（**来自登录态，不来自树**） |
| `/departments/tree` | `onMounted` 里 `if (!isDepartmentOnly.value) void loadTree()`，**不发这个请求** |
| 实时刷新 | `scheduleOrgRefresh` 里同样跳过 `loadTree()`；只调 `usersViewRef?.reload?.()` |
| `?tab=org` 旧链接 | `activeTab` 初值在 `isDepartmentOnly` 时恒为 `'members'`（页签都没了，不该留在 org 语义上） |
| `selectedCollegeId/selectedDepartmentId` | 教研管理员不再赋值（无树可点，赋了只会误导后来人） |

其余角色（学院 / 超管 / 教师）**模板一行为不变**。

### 4.2 `UsersView.vue`：加 `showSearch` 开关

```ts
const props = withDefaults(defineProps<{
  collegeId?: number | null
  departmentId?: number | null
  searchKeyword?: string
  showSearch?: boolean          // 新增，默认 true
}>(), { collegeId: null, departmentId: null, searchKeyword: '', showSearch: true })
```

- 「关键字」`el-form-item` 与「查询」按钮：`v-if="showSearch"`。
- 导出 / Excel 导入 / 导入模板 / 新增人员**全部保留**（教研管理员仍然要能建人要能导）。
- `keyword` 与 `searchKeyword` 的联动、`load()` 的入参都不动 —— 只是按钮藏了，数据链路没断。
- `listColleges()` / `listRooms()` 保留调用：`新增人员` 弹窗要用它们显示「所属组织：X 学院 / Y 教研室」，且本来就是 `silent` + 失败容忍。

### 4.3 `UsersView.vue`：新增「所属学院 / 教研室」列

```ts
const showOrgColumn = computed(
  () => authStore.roles.includes('SUPER_ADMIN') || authStore.roles.includes('COLLEGE_ADMIN'),
)

function orgPath(row: UserRow): string {
  const college = (row.college_name ?? '').trim()
  const dept = (row.department_name ?? '').trim()
  if (college && dept) return `${college} / ${dept}`
  if (college) return `${college} / —`
  if (dept) return dept                 // 异常数据兜底：有室无院，只显示室
  return '—'
}
```

列插在**工号之后、状态之前**（`<el-table-column v-if="showOrgColumn" label="所属学院 / 教研室" min-width="220">`）。
教研管理员 / 教师看不到这一列 —— 列表已经被后端裁到本室，这一列是常量，纯占宽。

### 4.4 菜单文案动态化

`menuMatrix.ts` 新增导出（矩阵本体**一个字不改编**）：

```ts
export const ORG_MENU_INDEX = '/org-permission?tab=members'
export const ORG_MENU_TITLE = '人员与组织'        // 学院 / 超管 / 多角色
export const DEPARTMENT_ORG_MENU_TITLE = '人员'    // 纯教研管理员
export function resolveOrgMenuTitle(roles: string[]): string {
  return isDepartmentOnlyAdmin(roles) ? DEPARTMENT_ORG_MENU_TITLE : ORG_MENU_TITLE
}
```

`MainLayout.vue` 的 `menus` computed 在 **merge 之后**做一次标题改写：

```ts
return Array.from(merged.values())
  .filter(itemVisible)
  .map((item) =>
    item.index === ORG_MENU_INDEX ? { ...item, title: resolveOrgMenuTitle(authStore.roles) } : item,
  )
```

**为什么放在 merge 之后**：现有 merge 用 `merged.has(item.title)` 去重（`MainLayout.vue:109`），
超管项的标题是「组织与人员」、其余是「人员与组织」，本来就各留各的。
若在矩阵里就把标题散成「人员」，去重键会跟着变，多角色账号可能出现两项。
merge 之后改写，去重语义完全不变。

---

## 5. 必补测试

### 5.1 后端 `backend/tests/test_phase179_import_scope.py`

| # | 用例 | 断言 |
|---|---|---|
| 1 | `build_template()` 无参 | 表头 == `IMPORT_HEADERS`（11 列）—— 老调用兼容 |
| 2 | `build_template(教研管理员 principal)` | 表头 == `["工号","姓名","用户名"]`；填写说明提到 3 个必填字段 |
| 3 | `build_template(学院管理员)` / `(超管)` | 表头 == 11 列 |
| 4 | `parse_import_sheet` 解析 3 列文件 | `layout == SLIM`；行字典已归一化成 11 键，`values["手机号"] is None` |
| 5 | `parse_import_sheet` 解析 11 列文件 | `layout == FULL`；`parse_import_rows()` 包装返回值与改前一致 |
| 6 | 表头乱写 | `BusinessError`，文案含「表头不匹配」 |
| 7 | 教研 ctx + 3 列行 → `validate_import_row` | `college_id/department_id` == 默认值，`role_ids == [TEACHER]`，`gender == UNKNOWN`，`phone/email/title/position is None` |
| 8 | 教研 ctx + 11 列行（学院/教研室/角色留空） | 一样被补成本院 / 本室 / TEACHER |
| 9 | 教研 ctx + 11 列行 `角色编码=COLLEGE_ADMIN` | 行级错误，字段 `角色编码`，文案含「不能分配」 |
| 10 | 教研 ctx + `角色编码=SUPER_ADMIN` | 同上（**P0 回归锚点**） |
| 11 | 教研 ctx + `学院编码=别的学院` | 「学院超出数据范围」（现有行为，防回归） |
| 12 | 教研 ctx + `教研室编码=别的教研室` | 「教研室超出数据范围」 |
| 13 | 学院 ctx + 11 列行 | 结果与改前**逐字段相同**（college/dept/roles 全部来自文件） |
| 14 | 超管 ctx + `角色编码=COLLEGE_ADMIN` | 通过（超管本来就能分配） |
| 15 | `import_users`：学院管理员传 3 列文件 | 400，文案含「仅适用于教研室管理员」 |
| 16 | 3 列文件里工号 / 用户名重复 | 仍然报「工号已存在」「用户名已存在」（默认值不能把唯一性校验短路） |
| 17 | `_assignable_role_ids` 对自定义高权角色 | 学院管理员不算「可分配」（子集检查生效，不只是角色码规则） |

### 5.2 前端

| 文件 | 用例 |
|---|---|
| `views/OrgPermissionView.spec.ts` | ① 纯教研：无 `.search-bar`、无组织树、无「组织信息」页签；② 纯教研：**不调** `fetchDepartmentTree`；③ 纯教研：`UsersView` 收到 `show-search=false` 且 `college-id/department-id` == profile 值；④ 纯教研：收到 `org-users` 实时事件时仍不拉树、但调 `reload`；⑤ 学院 / 超管 / 教师：结构不变（树在、页签在、`showSearch` 为默认） |
| `views/UsersView.spec.ts`（新建） | ① `showSearch=false` → 无「关键字」输入框、无「查询」按钮；② 默认 → 两者都在；③ 导出 / Excel 导入 / 导入模板 / 新增人员**仍在**；④ 超管 / 学院管理员 → 出现「所属学院 / 教研室」列；⑤ 教研 / 教师 → 没有该列；⑥ 格式化：`计算机学院 / 软件教研室`、`计算机学院 / —`、`—`、有室无院 → 只显示室 |
| `layouts/menuMatrix.spec.ts` | `resolveOrgMenuTitle`：纯教研 → 「人员」；教研+学院 → 「人员与组织」；教研+超管 → 「人员与组织」；学院 / 超管 / 教师 → 「人员与组织」；矩阵里四个角色的 `ORG_MENU_INDEX` 项仍在 |
| `utils/roles.spec.ts`（若无则新建） | `isDepartmentOnlyAdmin`：纯教研 true；空 / 教师 / 教研+学院 / 教研+超管 false |

**必须同步修改的既有测试**：

- `OrgPermissionView.spec.ts:132`「教研室管理员端仍显示『本教研室成员』」—— 页面已无页签，该断言必须改写为「教研管理员端不渲染页签、只渲染人员列表」。这是**预期失效**，不是回归。
- `test_users_roles.py:262` `build_template()` 裸调 —— 靠 `principal=None` 默认值继续通过，不改。

---

## 6. 验收标准

| # | 验收点 |
|---|---|
| 1 | 教研管理员登录 → 菜单显示「**人员**」（不是「人员与组织」） |
| 2 | 点进去**没有**顶部搜索卡片、**没有**左侧组织树、**没有**页签 |
| 3 | 人员列表**全宽**，页面不请求 `/departments/tree` |
| 4 | 列表顶部**没有**「关键字 / 查询」，但**有**导出 / Excel 导入 / 导入模板 / 新增人员 |
| 5 | 表格列：姓名 / 用户名 / 工号 / 状态 / 操作（**无**「所属学院 / 教研室」列） |
| 6 | 下载的模板是 **3 列**：工号 / 姓名 / 用户名 |
| 7 | 用它导入 3 个人 → 自动落在**本人学院 + 本人教研室**，角色**教师**，状态启用，首登改密 |
| 8 | 用 3 列模板导入，若把表头改成 11 列（旧模板）→ **仍然导入成功**，行为与改前一致（本院本室 TEACHER） |
| 9 | 教研管理员用 11 列模板把「角色编码」写成 `COLLEGE_ADMIN` 或 `SUPER_ADMIN` → **校验预览就报行级错误**，导不进去 |
| 10 | 教研管理员把「学院编码 / 教研室编码」写成别人的 → 报「超出数据范围」 |
| 11 | 学院管理员 / 超管：菜单仍「人员与组织」/「组织与人员」，组织树、页签、搜索卡片**全部照旧** |
| 12 | 学院管理员 / 超管：人员列表**多出**「所属学院 / 教研室」列，格式 `计算机学院 / 软件教研室` |
| 13 | 学院管理员 / 超管：导入模板仍是 11 列，导入行为不变 |
| 14 | 教师：一切不变 |
| 15 | 门禁：后端 `pytest` / `ruff` / `mypy` 全绿；前端 `vue-tsc` / `eslint` / `vitest` / `vite build` 全绿 |

---

## 7. 明确不做（防止顺手扩大）

- ❌ 不改数据库结构、不加字段、不写迁移。
- ❌ 不删 11 列模板、不改 `IMPORT_HEADERS` 顺序或列名。
- ❌ 不改任何角色权限码、不改 `user:import` 的授权范围。
- ❌ 不动学院管理员 / 超管的组织页布局与页签文案。
- ❌ 不改数据范围推导（`resolve_data_scope`）、不改 `user_scope_filter`。
- ❌ 不做「只隐藏前端角色字段」的假修复 —— 后端校验是主修复，前端模板是体验优化。
- ❌ 不重构 `validate_import_row` 的整体结构（只加默认值与越权两处）。
- ❌ 不改导出（`EXPORT_HEADERS` 12 列）。

---

## 8. 实施顺序（确认后按此推进，每步跑门禁并停下汇报）

1. **后端 P0**：`_assignable_role_ids` + `ImportContext` 字段 + `validate_import_row` 越权校验 → 先让第 9/10 条测试变绿（**安全修复优先，与页面改造解耦**）。
2. **后端模板**：`SLIM_IMPORT_HEADERS` / `build_template(principal)` / `parse_import_sheet` / 默认值填充 / 端点传 principal。
3. **后端测试**：`test_phase179_import_scope.py` 全 17 条 + 既有 `test_users_roles.py` 回归。
4. **前端页面**：`utils/roles.ts` 加函数 → `OrgPermissionView` 瘦身 → `UsersView` 加 `showSearch` 与组织列。
5. **前端菜单**：`menuMatrix.ts` 加 `resolveOrgMenuTitle` → `MainLayout` merge 后改写。
6. **前端测试**：新建/改写 4 个 spec，跑四项门禁。
7. 汇总汇报，**不部署**。

---

## 9. 实施记录（本轮已按 1–7 全部落地，**未部署**）

提交：`08d59a0`（后端）、`3ea6509`（前端）。

### 9.1 与方案的落地差异（都是为了让两条模板共用一份校验）

| 项 | 方案原写法 | 实际落地 | 原因 |
|---|---|---|---|
| 模板表头识别 | `parse_import_rows` 里判 `layout` | 新增 `parse_import_sheet(content) -> (ImportLayout, rows)`，`parse_import_rows` 退化为只取 `rows` 的薄包装 | 端点需要同时拿到 `layout`（决定是否拒绝非教研管理员上传精简模板），旧签名塞不进去 |
| 精简行校验 | 计划写一条精简专用校验 | 精简行**归一化成 11 键**（缺列填 `None`），复用同一个 `validate_import_row` | 避免第二套校验逻辑；默认值只在「列空且未给编码」时生效 |
| 默认值填充 | 未明确触发条件 | 只在 `principal.data_scope == DataScope.DEPARTMENT` 时填（学院 / 教研室 + 教师角色） | 与「学院管理员行为保持现状」的约束一致 |
| 组织列 | 拟定后端补字段 | **纯前端**：`UserRead.college_name / department_name` 早已存在 | 已核实 `list_users` 已填充，`UserRow` 也已有可选字段 |

### 9.2 门禁实值

- 后端：`ruff check` 干净、`mypy` 干净；新增 `backend/tests/test_phase179_import_scope.py` **24 例全绿**；
  全量 `pytest` **2814 passed / 10 skipped / 9 failed**。
- 前端：`vue-tsc --noEmit` 0 错、`eslint --max-warnings 0` 0 错；
  `vitest run` **1385 passed / 1 failed**（118 个 spec 文件）；`vite build` ✓。

### 9.3 两条**既有**红（不是本轮引入，验收时可跳过）

1. `frontend/src/phase158NewDot.spec.ts:269` 断言 `ProjectArchiveBoard.vue` 含
   `row.project_status === 'pending_config'`；但该组件在 `f5ea275`（配置态与归属拆分）已改成
   `projectNeedsConfig(row)`，spec 最后修改停在 `bb757d0`。**自 `f5ea275` 起就是红的**，
   与本轮改动的文件零交集（`git status` 中该组件未出现）。
2. 后端 9 个 failed 全是 `ConnectionRefusedError: [WinError 1225]`（本机无 Postgres），
   与 Phase 177/178 记录的基线同一批用例。

