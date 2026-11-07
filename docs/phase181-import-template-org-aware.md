# Phase 181 导入模板再设计：3 列 / 5 列 / 5 列 + 下拉选择

> 状态：**方案待确认（本轮未改任何代码）**（2026-10-22）
> 范围：导入模板从「两档（3 列 / 11 列）」扩展为「三档（3 列 / 5 列 / 5 列）」，5 列模板用 Excel 下拉选「归属」与「角色」；同步前端模板提示、下载文案、校验预览。
> 明确不做：**不删 11 列模板里的任何字段**、不改导出、不改数据库、不改角色权限码、不绕过 `_assignable_role_ids`。

---

## 0. 为什么要重做（不是「字段太多」这么简单）

Phase 179 已经拆出「教研 3 列 / 其他 11 列」。但 11 列对学院管理员和超管**依然过重**，而简单砍列会出问题：

| 砍掉什么 | 后果 |
|---|---|
| 砍「学院编码 / 教研室编码」 | 导进来的人**没有组织**，学院管理员建的账号在自己的组织树里查不到；审核授权、数据范围全部落空 |
| 砍「角色编码」 | 账号**没有任何角色**，登录后无菜单、无权限，等于半废账号 |

所以正确做法不是删列，而是**换一种填法**：把「编码」换成「可读名称」，再用下拉把可选项限制在操作者权限之内。字段数量从 11 → 5，但组织与角色信息**一个都没丢**。

---

## 1. 本轮代码核查结论（与原始方案的 6 处差异，先对齐）

| # | 方案描述 | 代码实况 | 处理 |
|---|---|---|---|
| 1 | 5 列模板的「归属 / 角色」用下拉 | `build_template()`（`user_service.py:799`）是**同步纯函数**，不接 session；而下拉候选要查 `department` / `sys_role` 表，还要算「可分配角色」 | **保持它是同步纯函数**，新增关键字参数由端点注入数据（`roles` / `colleges` / `rooms` / `assignable_role_ids`）。无参调用 `build_template()` 行为逐字不变，`test_phase179_import_scope.py:158` 这类裸调零破坏 |
| 2 | 「角色」填中文名 | `Role.name` **没有唯一约束**（`models/user.py` 的 `Role` 只有 `uq_role_code`），自定义角色可能与内置角色重名 | 名称解析必须先判重名：同名里**唯一**一个 `is_system` 才采用，否则报行级错误并提示改填编码。**不做「随便挑一个」** |
| 3 | 「归属」填 `学院 / 教研室` | `Department.name` 同样**没有唯一约束**（只有 `uq_department_code`），「软件教研室」在多学院下重名是常态 | 两段式解析：学院段按名字唯一命中 → 再限定在该学院子节点里找教研室；重名一律报错，**不做模糊匹配** |
| 4 | 校验预览显示归属 / 角色 | `UserImportResult`（`schemas/users.py`）只有 `total/valid/created/errors`，**没有任何行明细** | 新增可选字段 `preview: list[UserImportPreviewRow]`，只在 `dry_run=true` 且有效行 ≤ 200 时返回。**向后兼容**（老客户端忽略即可） |
| 5 | 前端按角色切换文案 | `authStore.dataScope` 已存在，`UsersView.vue:80` 就在用（`isDepartmentScope`） | 纯前端加文案，**不需要新接口、不需要新工具函数** |
| 6 | 4 个 sheet | `parse_import_sheet()` 取的是 **`wb.active`**（`user_service.py:868`），不是按名字取 | 必须改成「按名字优先取『人员导入』，取不到回退 active」。否则用户停在「示例」sheet 保存后，**示例行会被当成真人员导入** —— 这正好是方案最想避免的脏数据 |

另外三条现状（实施时直接用）：

- 组织 / 角色查询现成：`organization_repository.list_scoped(session, DepartmentType.COLLEGE | ROOM)`、`role_repository.list_roles(session)`。
- `_assignable_role_ids()`（Phase 179 已落地）就是「这个操作者能分配哪些角色」的**唯一真源**，模板下拉与导入校验必须共用它。
- 模板下载端点是 `GET /users/import/template`（`endpoints/users.py:131`），目前**没有 session 依赖**，要补。

---

## 2. 三档模板总览

| 操作者 | 表头 | 列数 | 组织 / 角色怎么来 | sheet |
|---|---|---|---|---|
| 教研管理员（`data_scope == DEPARTMENT`） | 工号 / 姓名 / 用户名 | 3 | 服务端按登录态补齐（本院 + 本室 + 教师） | 人员导入 / 填写说明（**维持现状**） |
| 学院管理员（`COLLEGE`） | 工号 / 姓名 / 用户名 / **归属** / **角色** | 5 | 表格里选，候选 = 本学院 + 其下教研室；角色候选 = 他可分配的 | 人员导入 / 填写说明 / 示例 / 选项（**新增**） |
| 超管（`ALL`） | 同上（表头完全一致） | 5 | 表格里选，候选 = 全校组织；角色候选 = 全部 | 同上 |

> 学院与超管**共用一套表头**（`ImportLayout.ORG_AWARE`），差别只在下拉候选的数据范围。所以后端只多一种布局，不是两种。

**旧模板全部继续可用**（硬要求）：

| 文件 | 布局 | 行为 |
|---|---|---|
| 旧 11 列（含编码） | `FULL` | 逐字段与现在**完全一致**，包括「角色留空 = 无角色」 |
| 旧 3 列 | `SLIM` | 与现在一致（本院 + 本室 + 教师），且仍只允许教研管理员上传 |
| 新 5 列 | `ORG_AWARE` | 新增 |

---

## 3. 后端改造

### 3.1 常量与布局枚举

```python
#: Phase 181：学院 / 超管的「可读名称」模板 —— 组织与角色都不丢，只是换成下拉选。
ORG_IMPORT_HEADERS = ["工号", "姓名", "用户名", "归属", "角色"]

class ImportLayout(str, Enum):
    FULL = "FULL"
    SLIM = "SLIM"
    ORG_AWARE = "ORG_AWARE"   # 新增
```

`IMPORT_HEADERS`（11 列）与 `SLIM_IMPORT_HEADERS`（3 列）**一个字都不改**。

### 3.2 `build_template()` 保持同步纯函数，候选由端点注入

```python
def build_template(
    principal: Principal | None = None,
    *,
    roles: list[Role] | None = None,
    colleges: list[Department] | None = None,
    rooms: list[Department] | None = None,
    assignable_role_ids: set[int] | None = None,
) -> bytes:
```

| principal | 表头 | 下拉 |
|---|---|---|
| `None`（老调用 / 兜底） | 11 列 | 无（与现在**逐字一致**） |
| `data_scope == DEPARTMENT` | 3 列 | 无（sheet 结构也不变） |
| 其他 | **5 列** | D 列「归属」、E 列「角色」 |

**为什么不做成 `async def`**：模板的「结构」是纯函数能决定的，「候选值」必须查库。拆成「端点查库 → 纯函数渲染」两层，既保住无参老签名（既有测试与既有调用方零改动），也让新测试能用**手搓的列表**覆盖下拉逻辑，不需要数据库。

端点（`endpoints/users.py:131`）改成：

```python
@router.get("/users/import/template", summary="下载导入模板")
async def download_import_template(
    session=Depends(get_session),
    principal: Principal = Depends(_import_checker),
) -> StreamingResponse:
    roles = await role_repository.list_roles(session)
    colleges = await organization_repository.list_scoped(session, DepartmentType.COLLEGE)
    rooms = await organization_repository.list_scoped(session, DepartmentType.ROOM)
    buffer = BytesIO(
        user_service.build_template(
            principal,
            roles=roles,
            colleges=colleges,
            rooms=rooms,
            assignable_role_ids=await user_service.assignable_role_ids_for(
                session, principal, roles
            ),
        )
    )
    ...
```

`_assignable_role_ids` 加一个公开别名 `assignable_role_ids_for = _assignable_role_ids`（端点不该 import 私有名），**函数本体一行不改**。

### 3.3 5 列模板的 4 个 sheet

| sheet | 内容 |
|---|---|
| `人员导入` | 表头 5 列；D/E 两列挂数据验证；列宽、表头加粗 |
| `填写说明` | 逐字段说明（见下） |
| `示例` | 1 行**明显是示例**的数据：工号 `E00000`、姓名 `张三（示例，请删除整行）`、用户名 `zhangsan`、归属 `计算机学院 / 软件教研室`、角色 `教师` |
| `选项`（隐藏） | A：学院名；B：`学院 / 教研室` 完整路径；C：角色名 |

**示例必须放独立 sheet**，绝不能塞进「人员导入」—— 否则用户直接点导入就把示例当真人建了账号。

「填写说明」的文案（学院 / 超管版）：

```text
工号 / 姓名 / 用户名   必填，工号与用户名在活动数据内唯一
归属                  必填。从下拉选择；可只填学院，也可填「学院 / 教研室」
                      例：计算机学院 / 软件教研室
角色                  选填。从下拉选择；留空视为「教师」。多个角色用英文逗号分隔
密码                  不在此模板填写；导入时由操作者提供统一初始密码，首次登录强制修改
```

### 3.4 下拉的实现（两个坑，必须按这个写）

```python
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation

opts = wb.create_sheet("选项")
opts.append(["学院", "归属路径", "角色"])
...  # 逐行填充候选
opts.sheet_state = "hidden"

# 坑 1：跨 sheet 的 list 验证在 Excel 里必须走「定义名称」，直接写 ='选项'!$A$2:$A$50 部分版本会报错
wb.defined_names["归属选项"] = DefinedName("归属选项", attr_text="'选项'!$B$2:$B$200")
wb.defined_names["角色选项"] = DefinedName("角色选项", attr_text="'选项'!$C$2:$C$50")

# 坑 2：showDropDown 语义是反的 —— False 才显示下拉箭头，True 反而隐藏
dv_org = DataValidation(type="list", formula1="=归属选项", allow_blank=True, showDropDown=False)
dv_org.error = "请从下拉列表中选择归属，或按「学院 / 教研室」格式填写"
dv_org.errorTitle = "归属不合法"
ws.add_data_validation(dv_org)
dv_org.add("D2:D500")

dv_role = DataValidation(type="list", formula1="=角色选项", allow_blank=True, showDropDown=False)
ws.add_data_validation(dv_role)
dv_role.add("E2:E500")
```

> openpyxl 是 3.1.x（`requirements.txt:18`），`defined_names` 是 dict 语义，用下标赋值；实施时先用一段脚本「生成 → 读回 `ws.data_validations` / `wb.defined_names`」自测一遍，确认下拉真的挂上了再往下走。
> WPS 对定义名称下拉的兼容性一般，**下拉只是辅助，后端解析才是硬校验**（下面 3.6）。

候选集合：

| 选项 | 来源 | 过滤 |
|---|---|---|
| 归属路径 | `colleges` × 其 `rooms`（`room.parent_id == college.id`） | 只 `status == 1`；先列「学院名」再列每间教研室的完整路径 |
| 角色 | `roles` | `status == 1` **且**（`assignable_role_ids is None` 或 `role.id in assignable_role_ids`）；按 `ROLE_MANAGE_RANK` 降序，教师最后 |

**学院管理员的下拉里天然不会出现「学院管理员 / 超管」**，因为 `_assignable_role_ids` 只给「严格更低等级」的角色。这是「模板即权限边界」的第一层，后端校验是第二层。

### 3.5 解析：按名字取 sheet + 5 列归一化

```python
ws = wb["人员导入"] if "人员导入" in wb.sheetnames else wb.active
```

（`read_only=True` 下 `wb.sheetnames` 可用，`wb["人员导入"]` 也支持。）

表头识别顺序：`FULL` → `SLIM` → `ORG_AWARE`，都不匹配仍报 `模板表头不匹配，请下载最新模板`。

5 列行归一化 —— **不拆成编码，原样保留两个可读列**：

```python
values = {name: None for name in IMPORT_HEADERS}     # 11 键基座
values["工号"], values["姓名"], values["用户名"] = ...
values["归属"] = raw[3]      # 新增键（不在 IMPORT_HEADERS 里，单独塞）
values["角色"] = raw[4]
```

于是「3 列 / 5 列 / 11 列」三条路径共用同一个 `validate_import_row()`，没有第二套校验。`IMPORT_HEADERS` 本身不动（导出、前端、老测试都指着它）。

### 3.6 `ImportContext` 补名字索引

```python
#: Phase 181：可读名称 → 组织 / 角色。同名冲突在构建时就记下来，报错时给出明确指引。
college_by_name: dict[str, Department] = field(default_factory=dict)
duplicate_college_names: set[str] = field(default_factory=set)
room_by_college_and_name: dict[tuple[str, str], Department] = field(default_factory=dict)
duplicate_room_names: dict[str, set[str]] = field(default_factory=dict)  # 室名 → 所属学院名集合
role_by_name: dict[str, list[Role]] = field(default_factory=dict)
#: 5 列模板「角色」留空时的兜底（教师）。11 列布局不使用它。
org_layout_fallback_role_ids: list[int] = field(default_factory=list)
```

`_build_import_context()` 里顺手填（数据源就是现在已查的 `colleges` / `rooms` / `roles`，**不增加任何查询**）：

```python
for c in colleges:
    key = c.name.strip()
    if key in college_by_name and college_by_name[key].id != c.id:
        duplicate_college_names.add(key)
    else:
        college_by_name[key] = c
for r in rooms:
    parent = college_name_by_id.get(r.parent_id)
    room_by_college_and_name[(parent, r.name.strip())] = r
    duplicate_room_names.setdefault(r.name.strip(), set()).add(parent)
for role in roles:
    role_by_name.setdefault(role.name.strip(), []).append(role)
```

### 3.7 「归属」解析规则（**不模糊匹配**）

```python
def resolve_affiliation(
    text: str, ctx: ImportContext
) -> tuple[Department | None, Department | None, str | None]:
    """返回 (学院, 教研室, 错误文案)。只做精确名称匹配。"""
```

| 输入 | 规则 | 失败文案 |
|---|---|---|
| `计算机学院` | `college_by_name["计算机学院"]` | 不存在 → `归属中的学院不存在：X`；重名 → `存在多个同名学院「X」，请联系管理员改用编码模板` |
| `计算机学院 / 软件教研室`（含全角 `／`，两侧空格随意） | 先学院 → 再在 `room_by_college_and_name[(学院, 室)]` 里找 | 学院不存在 → 同上；该学院下无此室 → `「X」学院下没有教研室「Y」`；室名在该学院下重名 → `该学院下存在多个「Y」教研室` |
| `软件教研室`（单段，但不是学院） | **不接受** | `「归属」请写成「学院」或「学院 / 教研室」，例如：计算机学院 / 软件教研室` |
| 三段及以上（`A/B/C`） | 不接受 | 同上 |
| 空 | 5 列布局下必填 | `归属不能为空` |
| 同时填了「归属」与「学院编码」 | 拒绝 | `「归属」与「学院编码 / 教研室编码」不能同时填写` |

解析出的组织**仍然走现有的数据范围校验**（`allowed_college_ids` / `allowed_department_ids`），所以学院管理员即使手填了别院名字，也会被 `学院超出数据范围` 拦下 —— 与改前同一道闸门。

### 3.8 「角色」解析规则

```python
def resolve_roles(text: str, ctx: ImportContext) -> tuple[list[Role], list[tuple[str, str]]]:
```

1. 分隔符：`,` `，` `、` 空格 都当分隔（比现状只认英文逗号宽松，用户从下拉选多角色时更顺）。
2. 每段先按 **`role_by_name` 精确名**匹配：
   - 命中 1 个 → 用；
   - 命中多个 → 其中若**恰好一个** `is_system`，用它；否则报 `角色名称「X」不唯一，请改填角色编码`；
3. 名字没命中再按 **`role_by_code`** 匹配（容错，老习惯仍可用）；
4. 都没有 → `角色不存在：X`；
5. 空 → 按 §3.9 的布局规则兜底。

解析完**照旧跑** `ctx.assignable_role_ids` 那条越权校验（`user_service.py:981`），一个字不改。

### 3.9 `validate_import_row()` 的改动（仅三处）

```python
def validate_import_row(
    row_no, values, ctx, seen_usernames, seen_employee_nos,
    *, layout: ImportLayout = ImportLayout.FULL,      # 新增，带默认值 → 既有测试不破
) -> tuple[dict[str, Any] | None, list[UserImportError]]:
```

| 处 | 改法 |
|---|---|
| 组织 | 若 `values["归属"]` 有值 → `resolve_affiliation()`；否则照旧读 `学院编码 / 教研室编码`。两条路最后汇到同两个变量 `effective_college_id` / `effective_department_id`，其后的「范围校验 / 父子一致性」全部复用 |
| 角色 | 若 `values["角色"]` 有值 → `resolve_roles()`；否则照旧读 `角色编码`。多角色结果合并去重 |
| 角色兜底 | ```python
role_ids = [r.id for r in roles]
if not role_ids:
    if layout is ImportLayout.ORG_AWARE and values.get("归属") is not None:
        role_ids = list(ctx.org_layout_fallback_role_ids)   # 教师
    elif layout is ImportLayout.SLIM:
        role_ids = list(ctx.default_role_ids)               # 教师（现状）
    # FULL：保持空（现状，不改）
``` |

> **11 列模板「角色留空 = 无角色」这条现状不动**。理由：那是既有行为、既有测试按它写、导出回填也按它走；这次只让新模板更严格，不顺手改老模板语义。

### 3.10 `import_users()` 的布局守卫与预览

```python
if layout is ImportLayout.SLIM and principal.data_scope != DataScope.DEPARTMENT:
    raise bad_request("精简版模板仅适用于教研室管理员，请下载完整模板", ...)   # 现状
if layout is ImportLayout.ORG_AWARE and principal.data_scope == DataScope.DEPARTMENT:
    raise bad_request("5 列模板适用于学院管理员与超级管理员，请下载教研室管理员模板", ...)
```

预览（`dry_run=True` 时填）：

```python
preview: list[UserImportPreviewRow] = []
if dry_run and len(valid_rows) <= 200:
    for row_no, data in zip(valid_row_nos, valid_rows, strict=True):   # 行号要跟着带
        preview.append(UserImportPreviewRow(
            row=row_no,
            employee_no=data["employee_no"],
            real_name=data["real_name"],
            username=data["username"],
            org_path=_format_org_path(data["college_id"], data["department_id"], ctx),
            role_names=_format_role_names(data["role_ids"], ctx),
        ))
```

`org_path` 用 ctx 里的 `id → name` 反查（`_build_import_context` 顺手多建两份 `college_name_by_id` / `room_name_by_id`），格式与列表页一致：`计算机学院 / 软件教研室`、`计算机学院`、`—`。

> `valid_rows` 现在没带行号，需要把循环改成 `list[tuple[int, dict]]`，或在 `validate_import_row` 返回里带上 `row_no`。选前者，**不动校验函数的返回值**。

### 3.11 schema

```python
class UserImportPreviewRow(BaseModel):
    row: int
    employee_no: str
    real_name: str
    username: str
    org_path: str
    role_names: str

class UserImportResult(BaseModel):
    ...
    preview: list[UserImportPreviewRow] = Field(default_factory=list)   # 新增，默认空 → 老客户端零感知
```

---

## 4. 前端改造（全在 `UsersView.vue`）

### 4.1 下载按钮文案

```ts
const templateLabel = computed(() =>
  isDepartmentScope.value ? '导入模板（3 列）' : '导入模板（5 列）',
)
```

### 4.2 下载前提示

```ts
async function onTemplate(): Promise<void> {
  await ElMessageBox.alert(
    isDepartmentScope.value
      ? '模板只有 3 列：工号 / 姓名 / 用户名。学院、教研室、角色由系统按你的身份自动补齐。'
      : '模板 5 列：工号 / 姓名 / 用户名 / 归属 / 角色。「归属」「角色」请用单元格下拉选择，不要改表头。',
    '导入模板说明',
    { confirmButtonText: '下载模板', type: 'info' },
  ).catch(() => undefined)      // 关掉弹窗也要取消下载 → 只在确认后继续
  const blob = await downloadImportTemplate()
  saveBlob(blob, fileNameFromHeader(undefined, 'user-import-template.xlsx'))
}
```

> `alert` 只有「确定」一个按钮，若用户点右上角关掉，`catch` 后仍会下载 —— 所以要么用 `ElMessageBox.confirm`（取消即 return），要么像上面这样**无论关不关都下载**。方案选**无论关不关都下载**：提示是说明，不是拦截，少一次误操作焦虑。

### 4.3 导入弹窗里的提示块

```html
<el-alert :closable="false" type="info" show-icon>
  <template #title>
    {{ isDepartmentScope ? '本模板只有 3 列，学院 / 教研室 / 角色将由系统补齐' : '「归属」与「角色」请从下拉选择，留空角色默认「教师」' }}
  </template>
</el-alert>
```

### 4.4 校验预览加两张表

现有只有「错误明细」。改为：

```html
<el-table v-if="importResult?.preview?.length" :data="importResult.preview" size="small" border max-height="240">
  <el-table-column prop="row" label="行" width="60" />
  <el-table-column prop="employee_no" label="工号" width="110" />
  <el-table-column prop="real_name" label="姓名" width="100" />
  <el-table-column prop="username" label="用户名" width="120" />
  <el-table-column prop="org_path" label="归属" min-width="200" />
  <el-table-column prop="role_names" label="角色" width="140" />
</el-table>
```

> 只在 `dry_run` 有值；「确认导入」后后端返回空 preview，表格自然消失。类型定义同步加 `preview?: UserImportPreviewRow[]`。

---

## 5. 兼容 / 越权边界（逐条钉住）

| # | 约束 | 怎么保证 |
|---|---|---|
| 1 | 旧 11 列模板继续能用 | `ImportLayout.FULL` 分支不动；表头识别顺序把它放第一位 |
| 2 | 旧 3 列模板继续能用 | `SLIM` 分支不动 |
| 3 | 11 列模板行为逐字段不变 | `validate_import_row` 只在 `layout is ORG_AWARE` 时走新的归属/角色分支；`FULL` 全走老分支 |
| 4 | 不删 11 列的任何字段 | `IMPORT_HEADERS` 字面量不改（有测试断言） |
| 5 | 导出不变 | `EXPORT_HEADERS`（12 列）完全不碰 |
| 6 | 学院不能导超管 | 三层：下拉不含 → `_assignable_role_ids` 行级错误 → 端点仍是 `user:import` |
| 7 | 角色留空不产生无角色账号 | `ORG_AWARE` 布局下兜底 TEACHER；`归属` 留空直接判错（也不产生无组织账号） |
| 8 | 组织仍在数据范围内 | 解析出的组织继续过 `allowed_college_ids` / `allowed_department_ids` |
| 9 | 不改数据库 | 只用 `department` / `sys_role` 现有字段 |
| 10 | 自定义角色不进模板 v1 | 下拉候选**只放 `is_system`**；手填自定义角色名/编码时按现状允许（受可分配集合限制），不额外放开也不额外禁止 |

---

## 6. 必补测试

### 6.1 后端 `backend/tests/test_phase181_import_org_template.py`（新文件，无需数据库）

| # | 用例 | 断言 |
|---|---|---|
| 1 | `build_template()` 无参 | 表头 == `IMPORT_HEADERS`，sheet 仍是 2 个（老调用零变化） |
| 2 | `build_template(教研)` | 3 列表头，2 个 sheet |
| 3 | `build_template(学院, roles/colleges/rooms/assignable 注入)` | 5 列表头；sheet 名集合 == `{人员导入, 填写说明, 示例, 选项}`；`选项` 为 hidden |
| 4 | 同一模板的 D/E 列 | `ws.data_validations.dataValidation` 有 2 条，`formula1` 指向定义名称；`wb.defined_names` 含 `归属选项` / `角色选项` |
| 5 | 学院模板的角色候选 | 含「教师 / 教研室管理员」，**不含**「学院管理员 / 超级管理员」；含自定义高权角色时也不含 |
| 6 | 超管模板的角色候选 | 含四个内置角色 |
| 7 | 归属候选 | 只含 `status == 1` 的组织；路径格式 `计算机学院 / 软件教研室` |
| 8 | `parse_import_sheet` 读 5 列文件 | `layout == ORG_AWARE`；`values["归属"] == "计算机学院 / 软件教研室"`；`values["手机号"] is None` |
| 9 | 读 11 列 / 3 列文件 | layout 分别 `FULL` / `SLIM`（回归） |
| 10 | sheet 名不是「人员导入」的自制文件 | 回退 `wb.active`，仍能解析（保证既有 `_workbook()` 夹具不破） |
| 11 | 文件里第一个 sheet 是「示例」但存在「人员导入」sheet | **读「人员导入」**，示例行不被导入 |
| 12 | `归属=计算机学院` | `college_id == 10`，`department_id is None` |
| 13 | `归属=计算机学院 / 软件教研室`（全角 `／`、多余空格） | 正常解析 |
| 14 | `归属=软件教研室`（单段非学院） | 行级错误，`field == "归属"`，文案含「学院 / 教研室」 |
| 15 | `归属=不存在的学院` | 「学院不存在」 |
| 16 | 两个学院同名（构造重名） | 「存在多个同名学院」 |
| 17 | `归属=外语学院 / 软件教研室`（室属于计算机学院） | 「没有教研室」 |
| 18 | 学院模板 + `归属=外语学院`（超范围） | 「学院超出数据范围」（原有闸门） |
| 19 | `角色=教师` | `role_ids == [TEACHER]` |
| 20 | `角色` 空 | `role_ids == [TEACHER]`（兜底） |
| 21 | `角色=教师,教研室管理员` | 两个角色 id |
| 22 | `角色=超管`（学院模板） | 行级错误「不能分配高于自己权限的角色」 |
| 23 | `角色` 重名（内置 + 自定义同名） | 采用内置那个；两个都是自定义同名 → 「名称不唯一，请改填角色编码」 |
| 24 | `角色=TEACHER`（填编码） | 容错通过 |
| 25 | `归属` 空 | 「归属不能为空」 |
| 26 | `归属` + `学院编码` 同时填 | 「不能同时填写」 |
| 27 | 教研上传 5 列文件 | 400，文案含「适用于学院管理员」 |
| 28 | 5 列文件工号 / 用户名重复 | 仍报「已存在」（兜底不短路唯一性校验） |
| 29 | `dry_run` 返回 preview | 每行含 `org_path == "计算机学院 / 软件教研室"`、`role_names == "教师"` |
| 30 | 非 dry_run | `preview == []` |

### 6.2 前端 `UsersView.spec.ts`（在既有文件追加）

| # | 用例 |
|---|---|
| 1 | 教研（`dataScope=DEPARTMENT`）→ 按钮文案「导入模板（3 列）」 |
| 2 | 学院 / 超管 → 「导入模板（5 列）」 |
| 3 | 点下载 → 先出现说明弹窗，确认后调 `downloadImportTemplate` 并 `saveBlob` |
| 4 | 导入弹窗 → 教研看到 3 列提示；学院看到「留空角色默认教师」 |
| 5 | `importResult.preview` 有值时渲染 6 列预览表（含「归属」「角色」） |
| 6 | `preview` 为空 → 不渲染预览表（老响应体兼容） |

**预期失效并需要同步改的既有测试**：

- `test_phase179_import_scope.py:184`「学院管理员模板是 11 列」→ 改为 5 列 + 断言 `ORG_IMPORT_HEADERS`。这是**方案变更导致的预期失效**，不是回归。
- 同文件若有 `build_template(学院)` 相关断言需同步。

---

## 7. 验收标准

| # | 验收点 |
|---|---|
| 1 | 教研管理员下载模板 → 3 列，2 个 sheet |
| 2 | 学院管理员下载模板 → 5 列（工号/姓名/用户名/归属/角色），4 个 sheet，「选项」sheet 隐藏 |
| 3 | 超管下载 → 同样 5 列 |
| 4 | 打开模板，D 列点单元格出现下拉：先列学院，再列「学院 / 教研室」完整路径 |
| 5 | E 列下拉：学院管理员只看到「教师 / 教研室管理员」等自己可分配的角色，**看不到「学院管理员」「超级管理员」** |
| 6 | 学院管理员用 5 列模板导 3 个人，归属填「计算机学院 / 软件教研室」→ 校验预览显示 `计算机学院 / 软件教研室` + `教师`，确认后入库 |
| 7 | 角色留空 → 入库为「教师」，不是无角色 |
| 8 | 归属留空 → 校验预览报行级错误，导不进去 |
| 9 | 手填「软件教研室」（单段）→ 报错并提示写成「学院 / 教研室」 |
| 10 | 手填别院学院名 → 「学院超出数据范围」 |
| 11 | 用旧 11 列模板导入 → 行为与 Phase 179 完全一致（含「角色留空 = 无角色」） |
| 12 | 用旧 3 列模板（教研）→ 行为不变 |
| 13 | 把「示例」sheet 停在那里直接保存再导入 → 只解析「人员导入」，示例行不会变成账号 |
| 14 | 门禁：后端 `ruff` / `mypy` / `pytest`（9 条 DB 基线除外）全绿；前端 `vue-tsc` / `eslint` / `vitest` / `vite build` 全绿 |

---

## 8. 明确不做

- ❌ 不删「学院编码 / 教研室编码 / 角色编码」—— 11 列模板原样保留。
- ❌ 不改 `IMPORT_HEADERS` / `EXPORT_HEADERS` 的顺序与列名。
- ❌ 不改数据库、不加字段、不写迁移。
- ❌ 不改角色码规则、不改 `_check_role_assignment` / `_ensure_assignable` 本体。
- ❌ 不给 3 列模板加示例/选项 sheet（减少变化面）。
- ❌ 不做「中文名 → 编码」的模糊匹配（拼音、简称、包含匹配一律不做）。
- ❌ 不放自定义角色进下拉（v1）。
- ❌ 不重构 `validate_import_row` 整体结构（只加归属/角色两条分支 + 布局参数）。
- ❌ 不改导出、不改审核授权、不改数据范围推导。

---

## 9. 实施顺序（确认后按此推进，每步跑门禁并停下汇报）

1. **后端模板**：`ORG_IMPORT_HEADERS` / `ImportLayout.ORG_AWARE` / `build_template` 关键字参数 / 4 sheet + 下拉（先写一段 20 行脚本验证下拉真的能读回）。
2. **后端解析**：按名字取 sheet / 5 列归一化 / `ImportContext` 名字索引 / `resolve_affiliation` / `resolve_roles` / `validate_import_row` 分支 / 布局守卫。
3. **后端预览**：`UserImportPreviewRow` + `UserImportResult.preview` + `import_users` 组装。
4. **端点**：补 session 依赖、查组织与角色、`assignable_role_ids_for`。
5. **后端测试**：`test_phase181_import_org_template.py` 30 条 + 修 `test_phase179_import_scope.py` 的预期失效。
6. **前端**：按钮文案 / 下载前提示 / 弹窗提示块 / 预览两张表 / 类型。
7. **前端测试**：`UsersView.spec.ts` 6 条。
8. 汇总汇报，**不部署**。

---

## 10. 实施记录（已按 §9 落地，**未部署**）

提交：`0b20e6d`（后端 + 前端 + 测试），本文件随后的 docs 提交补本文。

### 10.1 与方案的落地差异（都是为了让老行为零漂移）

| 项 | 方案原写法 | 实际落地 | 原因 |
|---|---|---|---|
| 角色兜底判定顺序 | 按布局分支：`ORG_AWARE` → 组织模板兜底；`SLIM` → `default_role_ids` | **先看 `ctx.default_role_ids`**（教研管理员，任何布局），再按布局兜底 | Phase 179 有测试钉住「11 列模板给教研也补 TEACHER」（`test_full_row_with_empty_org_and_role_gets_dept_defaults`）。按布局分支会把这条变成回归 —— 那条测试是对的，教研建人本来就不该留无角色账号 |
| 角色下拉候选 | 启用 + 可分配 | 再加 `is_system` 过滤 | §5.10「自定义角色不进模板 v1」。不加过滤时超管（`assignable=None`）会把自定义角色放进下拉 |
| 角色多值 | 未提去重 | `resolve_roles` 结果按 id 去重 | 从下拉粘贴「教师,教师」不该给同一人挂两遍 |
| `validate_import_row` 签名 | 新增 `layout` 参数 | 做成**关键字参数 + 默认 `FULL`** | 既有 20 多处调用（含测试）一行都不用改 |
| 归属错误字段名 | 未明确 | 5 列布局报 `归属`，11 列仍报 `学院编码` | 别让用户去 11 列模板里找「学院编码」那一列 |
| 教研上传 5 列 | 未明确 | 400 拒绝（文案指向 3 列模板） | 教研的组织由登录态决定，模板里选了也不算，越早拒越省事 |
| 模板端点契约测试 | 未提 | `test_users_roles.py::test_import_template_download` 打桩三个查询 | 端点新增 `session` 依赖后，本机无 Postgres 会让这条**契约**测试从绿变红（基线 9 → 10）。打桩后回到 9 条纯 DB 基线 |

### 10.2 下拉实现的两个坑（已在代码里注明，防后人踩）

1. **`showDropDown=False` 才是显示下拉箭头**（Excel 语义是反的）。
2. **跨 sheet 的 list 验证必须走定义名称**：`wb.defined_names["归属选项"] = DefinedName(...)`（openpyxl 3.1 是 dict 语义），`formula1="=归属选项"`。直接写 `='选项'!$B$2:$B$9` 在部分版本会报错。

落地前先用一段 20 行脚本「生成 → 读回」验证过：定义名称、隐藏 sheet、`data_validations` 的 `sqref` 与 `showDropDown` 都能正确读回。

### 10.3 示例 sheet 与「按名字取 sheet」

模板多了「示例」sheet 后，`parse_import_sheet` 改成**按名字优先取「人员导入」、取不到回退 `active`**：

- 用户停在「示例」页保存 → 仍然只解析「人员导入」，示例行不会变成账号；
- 既有测试自建的 workbook（sheet 名是默认 `Sheet`）走回退分支，行为不变（Phase 179 的 5 条解析测试全绿可证）。

### 10.4 门禁实值

- 后端：`ruff check` 干净、`mypy` 干净；
  新增 `backend/tests/test_phase181_import_org_template.py` **37 例全绿**；
  `test_phase179_import_scope.py` + 新文件 **61 例全绿**；
  全量 `pytest` **2853 passed / 10 skipped / 9 failed** —— 9 条全是 `ConnectionRefusedError [WinError 1225]`（本机无 Postgres），与 Phase 179 同一批基线。
- 前端：`vue-tsc --noEmit` 0 错、`eslint --max-warnings 0` 0 错；
  `UsersView.spec.ts` **15 例全绿**（原 9 + 新增 6）；
  `vitest run` 全量 **1405 passed / 2 failed**（119 个 spec 文件）；
  `vite build` ✓ 34.05s。

### 10.5 两条**既有**红（不是本轮引入）

`phase151MaintenanceCardLayout.spec.ts` 与 `phase153ListPagingAndStatus.spec.ts` 各 1 条，
断言 `MaintenanceConfigPanel.vue` 源码里存在 `statusFilter` 与状态筛选选项 ——
但 `095857e fix(config): hide revoked maintenance assignments from role panels` 已把状态筛选删掉，
两个 spec 没跟着改。**自 `095857e` 起就是红的**，本轮改动的 8 个文件与它们零交集
（`git status` / `git diff` 可证）。留给该提交的作者裁决：是「有意删筛选」（回补 spec）还是「误删」（回补代码）。

### 10.6 需要人工验收的三件事（本机无 DB / 无 Excel 客户端，只能你点）

1. 学院管理员下载模板 → 打开 Excel，点 D 列单元格**是否真的出下拉**（定义名称在 Excel / WPS 的渲染差异只能眼见为实）。
2. E 列下拉里**是否看不到「学院管理员」「超级管理员」**（权限边界的第一层）。
3. 填两行、用「校验预览」→ 预览表里的「归属 / 角色」是否符合预期，再「确认导入」看落库组织与角色。
