# Phase 186 人员导出整改：按范围给列、按筛选导数据、按规范命名

> 状态：**已部署（2026-10-23）**
> 范围：权限配置（教研管理员） + 导出服务（列/样式/文件名） + 接口响应头 + 前端按钮与筛参 + CORS 暴露头 + 测试
> 无数据库迁移；**部署后需执行 `init_db.py` 同步系统角色权限**（否则教研管理员仍然 403）。
> 一句话结论：这次不是「改一下导出的列」，而是**四层同时改**——权限、服务、接口、前端。
> 任何一层单独改都会留下一个能看见的错：只改列 → 教研管理员仍 403；只加权限 → 导出还是 12 列空字段；
> 只改后端 → 前端还在只传 `keyword`、还在写死 `users.xlsx`。

---

## 0. 核查结论：四个问题，四个根因

| # | 现象 | 根因（改前实测） |
|---|---|---|
| 1 | 导出文件里 12 列，其中 5 列全是空的，`性别` 一列还写着 `UNKNOWN` | `EXPORT_HEADERS` 写死 12 列（`user_service.py:81`），把性别/手机号/邮箱/职称/职务一起塞进去；线上 11 名有效人员这 5 个字段**一个都没维护**，`gender` 恒为枚举默认值 `UNKNOWN`，导出时未做中文映射 |
| 2 | 教研管理员点「导出」→ 弹「请求失败」（HTTP 403） | `_DEPARTMENT_ADMIN_PERMISSIONS`（`bootstrap_data.py:309`）没有 `user:export`；而前端按钮是**无条件渲染**的，点下去必然 403 |
| 3 | 组织树选中「软件教研室」后，列表只剩本室，导出却是**全学院** | `UsersView.vue:592` 导出只传 `keyword`，没带 `college_id` / `department_id`；列表走 `filters` 全参 |
| 4 | 导出的 xlsx 是一张裸表：列宽不够、翻页看不到表头、不能筛选、角色挤成一坨、空组织留白 | `export_users` 只 `ws.append()`，没有任何 `column_dimensions` / `freeze_panes` / `auto_filter` / 样式 |

第 1 条还藏着一个**契约问题**：枚举值 `UNKNOWN` 直接进了给业务人员核对的表格。导出是「给人看」的产物，
不允许把内部枚举码漏出去。

---

## 1. 最终导出格式

### 1.1 列随数据范围变

```text
data_scope = DEPARTMENT          工号 | 姓名 | 用户名 | 角色 | 状态              （5 列）
data_scope = COLLEGE / ALL       工号 | 姓名 | 用户名 | 归属 | 角色 | 状态        （6 列）
```

判定**只看 `data_scope`，不看角色 code**：自定义角色被授予 `user:export` 时，也应拿到与其范围匹配的列，
而不是靠 `roles` 里有没有 `COLLEGE_ADMIN` 去猜。

为什么教研管理员不给「归属」：他的列表已被裁到本教研室，这一列 100% 是同一个常量，纯占宽。
（同 Phase 179 列表页「所属学院 / 教研室」列的判定逻辑，保持一致。）

### 1.2 单元格规则

| 列 | 规则 | 取值示例 |
|---|---|---|
| 工号 / 姓名 / 用户名 | 原值，空 → `—` | `20230012` / `张三` / `zhangsan` |
| 归属 | `学院 / 教研室` → `学院` → `教研室` → `—` | `计算机学院 / 软件教研室` |
| 角色 | 角色名，多角色用 `、` 连接，无角色 → `未分配` | `教研室管理员、教师` |
| 状态 | `1` → `启用`，其余 → `禁用` | `启用` |

空值统一 `—`（`EXPORT_EMPTY`）：空单元格和「值为空字符串」在 Excel 里看不出区别，核对的人会以为导出漏了。

**与列表页 `orgPath()` 的有意差异**：列表里只有学院时显示 `计算机学院 / —`（保持列对齐），
导出里只写 `计算机学院` —— 清单尾部悬空的分隔符比留白更碍眼。

### 1.3 文件名由后端给

```text
人员清单_{范围标签}_{YYYYMMDD}.xlsx
```

| 范围 | 标签 | 示例 |
|---|---|---|
| DEPARTMENT | 本教研室名（取不到 → `本教研室`） | `人员清单_软件教研室_20261023.xlsx` |
| COLLEGE | 本学院名（取不到 → `本学院`） | `人员清单_计算机学院_20261023.xlsx` |
| ALL | `全校` | `人员清单_全校_20261023.xlsx` |

旧名固定 `users.xlsx`，第二次下载直接变 `users (1).xlsx`，下载目录里躺着几份时谁也分不清。

### 1.4 表格样式

| 项 | 值 | 为什么 |
|---|---|---|
| 表头 | 加粗 + 灰底 `F2F2F2` + 居中 | 一眼分辨表头与数据 |
| 冻结 | `freeze_panes = "A2"` | 几百行翻下去仍知道每列是什么 |
| 自动筛选 | `auto_filter.ref = A1:F{last_row}` | 不用自己开筛选 |
| 列宽 | 固定值（工号 16 / 姓名 12 / 用户名 18 / 归属 30 / 角色 16 / 状态 10） | 不开自动列宽：它依赖字体度量，服务端算不准，不同机器会一列宽一列窄 |
| 状态列 | 居中 | 两字短值，左对齐看着像悬空 |

---

## 2. 第 1 层：权限（教研管理员）

`backend/app/core/bootstrap_data.py`：

```python
_DEPARTMENT_ADMIN_PERMISSIONS = [
    ...
    "user:view",
    "user:export",   # Phase 186：本次 403 的根因，教研管理员必须能导出本室人员
    "user:import",   # Phase 179 起已有
]
```

`backend/docs/rbac.md` 权限矩阵同步：

```diff
-| user:export | ✓ | ✓ |  |  |
+| user:export | ✓ | ✓ | ✓（本教研室，Phase 186） |  |
```

**这次只加「能不能调接口」，能看到谁仍由 `user_scope_filter` 决定** —— 教研管理员的导出范围被裁到
`scope_org_ids = [本教研室]`，与列表完全一致。教师仍然没有 `user:export`（`test_teacher_still_cannot_export_user`
守着这条线）。

> ⚠️ 部署后必须跑 `init_db.py`：`ROLE_PERMISSIONS` 是代码里的常量，只有 `sync_role_permissions()`
> 会把它写进 `role_permission` 关联表。不跑这一步，库里教研管理员角色仍然没有 `user:export`，接口照样 403。

---

## 3. 第 2 层：导出服务（`user_service.py` 重写）

### 3.1 列定义从「一个列表」变成「两套常量 + 按名取值」

```python
EXPORT_COLUMNS_DEPARTMENT: tuple[str, ...] = ("工号", "姓名", "用户名", "角色", "状态")
EXPORT_COLUMNS_ORG: tuple[str, ...] = ("工号", "姓名", "用户名", "归属", "角色", "状态")

def export_columns_for(principal: Principal) -> list[str]:
    if principal.data_scope == DataScope.DEPARTMENT:
        return list(EXPORT_COLUMNS_DEPARTMENT)
    return list(EXPORT_COLUMNS_ORG)

def build_export_row(user, roles, org_names, columns) -> list[str]:
    values = {
        "工号": ..., "姓名": ..., "用户名": ...,
        "归属": _export_org_path(user, org_names),
        "角色": role_text or "未分配",
        "状态": "启用" if user.status == 1 else "禁用",
    }
    return [values[column] for column in columns]
```

**列名即契约**：`build_export_row` 按列名取值，不按下标。要加一列只改 `EXPORT_COLUMNS_*` 一处，
不用回头重排 `row[3]` / `row[4]` 这种下标（这正是旧代码删列时最容易错的地方）。

刻意**复用** `_export_org_path` 而不是在 `build_export_row` 里内联：三种空值形态（全空 / 只有学院 /
只有教研室）各自有兜底，摊在行构造里会变成一个难读的三元表达式嵌套。

### 3.2 筛选：与列表**同一套语义**

```python
scope = user_scope_filter(principal)          # {} / {scope_org_ids} / {user_id}
filters = dict(scope)
if college_id is not None:    filters["college_id"] = college_id
if department_id is not None: filters["department_id"] = department_id
users = await user_repository.list_all_users(session, keyword=keyword, status=status,
                                             role_id=role_id, **filters)
```

两个条件**同时下推**（数据范围 ∩ 显式筛选），与 `list_users` 完全一致。

**范围外组织不特判**：教研管理员手动传了别的教研室 id，交集自然是空集 → 只输出表头。
这与列表返回空页是同一语义；早先草稿里给「范围外」单独 `_empty_export` 早返回，等于**多造一条代码路径**，
而且和列表行为不一致，已删掉。

### 3.3 不再有「空结果」特例

旧实现里空结果会走一个单独的「给你一张只有表头的表」分支。现在没有这个分支 ——
空结果就是「查询本身是空」，`ws` 里只有表头，样式照样套（表头加粗、冻结、`auto_filter` 覆盖第 1 行）。

### 3.4 返回值变了

```diff
-async def export_users(...) -> bytes:
+async def export_users(...) -> tuple[bytes, str]:   # (xlsx 字节, 规范文件名)
```

`today: date | None = None` 只为测试可注入（生产用本地当天日期）。签名变更的唯一调用方是接口层，
已同步；`_empty_export` 已删除，无残留引用（`ruff` 无 F401/F821）。

---

## 4. 第 3 层：接口（响应头）

`backend/app/api/v1/endpoints/users.py`：

```python
content, filename = await user_service.export_users(...)
return StreamingResponse(
    BytesIO(content),
    media_type=_XLSX,
    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
)
```

为什么必须是 RFC 5987 的 `filename*=UTF-8''…`：HTTP 头是 latin-1，中文文件名直接放进去要么乱码要么
`UnicodeEncodeError`；`filename*=UTF-8''` + `quote()` 是浏览器唯一都认的标准写法，
前端 `fileNameFromHeader` 也优先读这一种，读不到才回退 `filename="…"`。

`backend/app/main.py`：

```diff
-expose_headers=["X-Request-ID"]
+expose_headers=["X-Request-ID", "Content-Disposition"]
```

**这行不改，前面全白做**：跨域请求下浏览器只把 safelist 里的响应头交给 JS，`Content-Disposition`
不在里面 → 前端读到的永远是 `null` → 文件名回退成 `人员清单.xlsx`。本地 dev（同源代理）察觉不到，
线上前后端分域部署才会暴露。

---

## 5. 第 4 层：前端（按钮 + 筛参 + 文件名）

### 5.1 按钮按权限渲染

```diff
-<el-button @click="onExport">导出</el-button>
+<el-button v-if="canExport" :loading="exporting" @click="onExport">导出</el-button>
```

```ts
const canExport = computed(() => authStore.hasPermission('user:export'))
const exporting = ref(false)
```

旧按钮是**无条件渲染**的 —— 这在权限模型下是硬错误：没有权限的人看到按钮、点下去拿 403，
用户只会记住「这个功能坏了」。`v-if` + `:loading` + `if (exporting.value) return` 三重防抖，
避免全校几千行时被连点导出好几份。

### 5.2 列表与导出共用一个查询体

```ts
function currentQuery(): { keyword?: string; college_id?: number; department_id?: number } {
  return {
    keyword: keyword.value || undefined,
    college_id: props.collegeId ?? undefined,
    department_id: props.departmentId ?? undefined,
  }
}
```

`load()` 用 `...currentQuery()`，`onExport()` 也用 `currentQuery()`。两处各写一份参数迟早会漂移 ——
这次漂移的代价就是「列表是本教研室、导出是全学院」。

> 注意 `showSearch=false` 的场景：关键字输入框不渲染，但组织筛选（props）仍然生效，所以按钮与
> `currentQuery()` 都不受 `showSearch` 影响（有专门的测试守着）。

### 5.3 API 层把文件名解出来

```ts
export async function exportUsers(params: UserExportQuery = {}): Promise<{ blob: Blob; fileName: string }> {
  const response = await http.get('/users/export', { params, responseType: 'blob' })
  const blob = response.data as Blob
  const fileName = fileNameFromHeader(
    (response.headers?.['content-disposition'] as string | undefined) ?? undefined,
    '人员清单.xlsx',
  )
  return { blob, fileName }
}
```

`onExport` 只负责 `saveBlob(blob, fileName)` + 中文成功提示 + 中文失败提示（`notifyError`）。
异常不再冒到控制台：blob 请求失败时 `response.data` 可能是 JSON 错误体，直接 `new Blob` 保存会得到一个
打不开的 `人员清单.xlsx`（Phase 167 已处理过同类问题，`http` 层对 blob 错误有统一转换）。

---

## 6. 测试

### 6.1 新增：`backend/tests/test_phase186_user_export.py`（21 条）

只 mock 仓库层（`list_all_users` / `roles_for_users` / `names_for_departments`），导出逻辑本身全真跑，
最后用 openpyxl 把内存里的 xlsx 读回来断言。

| 断言组 | 内容 |
|---|---|
| 列数 | 教研 = 5 列；学院 / 超管 = 6 列 |
| 删列 | 表头里不得出现 性别 / 手机号 / 邮箱 / 职称 / 职务 |
| 枚举泄漏 | 全表任何单元格都不得等于 `UNKNOWN`（含大小写） |
| 归属 | 三种形态：`学院 / 教研室`、只有学院（**无尾部 `/ —`**）、全空 → `—` |
| 角色 | 多角色 `、` 连接；无角色 → `未分配` |
| 状态 | `1 → 启用`、`0 → 禁用` |
| 范围 | 教研管理员只导出本室；学院管理员只导出本院 |
| 筛参 | 导出与列表**同样**把 `college_id` / `department_id` 下推（假仓库按交集语义过滤） |
| 范围外 | 传别的教研室 → 只有表头，无数据行 |
| 样式 | 冻结 A2、`auto_filter` 覆盖到末行、列宽逐列等于常量、表头加粗 + 灰底 + 居中、状态列居中 |
| 文件名 | 三种范围标签、教研室名/学院名缺失时的兜底、日期格式 `YYYYMMDD` |

### 6.2 改动：`backend/tests/test_users_roles.py`

| 测试 | 改前 | 改后 |
|---|---|---|
| `test_department_admin_cannot_export_user` | 断言 403 | **删除**，换成 `test_department_admin_can_export_user`：断言 200、`department_id` 已下推、`filename*=UTF-8''` 存在 |
| `test_teacher_still_cannot_export_user` | — | 新增：教师仍 403（权限边界不放宽） |
| `test_static_export_path_not_shadowed_by_user_id` | fake 返回 `bytes` | fake 返回 `(bytes, filename)`，并断言响应头是 RFC 5987 形式 |

静态路由不被 `/users/{user_id}` 吃掉这条守卫保留 —— 删列改格式都不该动它。

### 6.3 改动：`backend/tests/test_bootstrap_data.py`

| 测试 | 变更 |
|---|---|
| `test_department_admin_permission_surface` | 期望集合加入 `user:export` |
| `test_teacher_permission_surface` | 新增 `{"user:export", "user:import"}.isdisjoint(teacher)`（教师的权限面不能因为这个改动被顺带打开） |

### 6.4 改动：`frontend/src/views/UsersView.spec.ts`（+5 条）

| 测试 | 断言 |
|---|---|
| 无 `user:export` | 按钮**不渲染** |
| 有 `user:export` | 按钮渲染 |
| `showSearch=false` | 按钮仍渲染（组织筛选场景） |
| 导出参数 | 与列表查询同参（`keyword` + `college_id` + `department_id`），且使用后端返回的文件名 |
| 失败 | 中文提示走 `notifyError`，**不**调用 `saveBlob`（不给用户一个打不开的文件） |

`vi.mock('@/utils/download')` 改为只 mock `saveBlob`、保留真实 `fileNameFromHeader` ——
文件名解码是这次改动的一部分，mock 掉等于把这半条链路从测试里删了。

---

## 7. 门禁实测（本机，2026-10-23）

| 门禁 | 结果 |
|---|---|
| `ruff check app scripts tests` | All checks passed |
| `mypy app` | 15 errors（与基线一致，无新增） |
| `pytest tests/test_phase186_user_export.py` | **21 passed** |
| `pytest tests/test_users_roles.py tests/test_bootstrap_data.py` | 38 passed / 1 failed（`test_user_endpoints_require_auth`，无库 `ConnectionRefusedError`） |
| `pytest`（全量） | **2921 passed / 9 failed / 10 skipped**（91s）—— 9 条全是无数据库环境的 `ConnectionRefusedError`，与基线一致；相比 Phase 185 的 2899 passed 增加 22 条（21 条新测试 + 1 条拆分的导出权限测试） |
| `node node_modules/vitest/vitest.mjs run src/views/UsersView.spec.ts` | 20 passed |
| `node node_modules/vitest/vitest.mjs run`（全量） | 1453 passed / **2 failed**（120/122 文件通过） |
| `node node_modules/typescript/bin/tsc --noEmit`（vue-tsc） | exit 0 |
| `npx eslint .`（`node node_modules/eslint/bin/eslint.js .`） | exit 0（3 条 `ArchiveOverviewTab.vue` 未使用变量告警，非本次文件，既有） |

### 7.1 两条前端失败是既有基线，与本次无关

| 失败测试 | 断言 | 现状 |
|---|---|---|
| `phase151MaintenanceCardLayout.spec.ts` → 配置页：状态筛选只剩「生效中 / 已撤销」 | `expect(CONFIG).not.toContain("label: '维护中'")` | `MaintenanceConfigPanel.vue` 里仍有 `维护中` 文案 |
| `phase153ListPagingAndStatus.spec.ts` → 分发与筛选逻辑不变 | `expect(CONFIG).toContain('status: statusFilter.value \\|\\| undefined')` | 该文件已没有 `statusFilter` 变量（筛选状态改名了） |

两条都是**读源码文本**的断言（`readFileSync` + `toContain`），目标文件 `MaintenanceConfigPanel.vue`
本次**一行未改**（`git status` 里没有它），属 Phase 178/152 界面改造后测试未同步的陈旧断言。
**未在本次顺手修**：修它要判断「维护中」这两个字在当前界面里是应该删掉还是这句话本身该改，
属于维护配置页的独立整改，塞进导出整改会让本阶段的 diff 说不清。已在本阶段汇报中列出，待裁决。

---

## 8. 部署步骤（本轮未执行）

```bash
# 1) 后端
docker compose -f deploy/docker-compose.yml up -d --build backend

# 2) 同步系统角色权限（关键一步，不做则教研管理员仍 403）
docker compose -f deploy/docker-compose.yml exec backend python init_db.py

# 3) 前端
cd frontend && npm run build   # 产物按现有部署方式发布
```

`init_db.py` 的 `sync_role_permissions()` 是**对齐**而不是只增：给了就加、撤了就删，
所以这次加的 `user:export` 会在下一轮部署自动生效，不需要手工 SQL。

### 8.1 验收（三个账号各导一次）

| 账号 | 期望 |
|---|---|
| 教研管理员 | 按钮可见；点下去**不再 403**；文件 5 列（无「归属」）；文件里只有本教研室的人；文件名 `人员清单_<本教研室名>_<今天>.xlsx` |
| 学院管理员 | 6 列（含「归属」）；只有本院的人；组织树选中某教研室后，导出**也只含该教研室** |
| 超管 | 6 列；全校；文件名 `人员清单_全校_<今天>.xlsx` |
| 教师 | **看不到**导出按钮；直接调 `GET /api/v1/users/export` 返回 403 |

Excel 侧再核三件：表头冻结、有筛选箭头、列宽不用手拖；`角色` 多角色用 `、` 连接；空归属是 `—` 而不是空白。

---

## 9. 变更清单

| 文件 | 变更 |
|---|---|
| `backend/app/core/bootstrap_data.py` | 教研管理员加 `user:export` |
| `backend/docs/rbac.md` | 权限矩阵补一行 |
| `backend/app/services/user_service.py` | 列定义换成 5/6 两套；`_export_org_path` / `build_export_row` / `export_columns_for` / `export_scope_label` / `export_filename` / `_format_export_sheet` 新增；`export_users` 改为返回 `(bytes, filename)`、筛参与列表对齐、删 `_empty_export` |
| `backend/app/api/v1/endpoints/users.py` | 导出接口返回 RFC 5987 文件名 |
| `backend/app/main.py` | CORS `expose_headers` 加 `Content-Disposition` |
| `backend/tests/test_phase186_user_export.py` | **新增**（21 条） |
| `backend/tests/test_users_roles.py` | 教研管理员导出 403 → 200；新增教师仍 403；导出 fake 返回二元组 |
| `backend/tests/test_bootstrap_data.py` | 权限面断言同步 |
| `frontend/src/api/admin.ts` | `exportUsers` 返回 `{ blob, fileName }`，新增 `UserExportQuery` |
| `frontend/src/views/UsersView.vue` | `canExport` / `exporting` / `currentQuery()`；按钮 `v-if` + loading；`onExport` 重写 |
| `frontend/src/views/UsersView.spec.ts` | +5 条（Phase 186 组） |
| `docs/phase186-user-export-remediation.md` | 本文档 |

## 10. 部署实机验收（2026-10-23）

- 线上前端资源：index-8vNl3bfr.js，磁盘与 Nginx 实际下发一致。
- init_db.py 已执行，DEPARTMENT_ADMIN 的 user:export 已落库。
- 教研管理员实导：5 列、9 人，文件名 人员清单_软件教研室_20261023.xlsx。
- 学院管理员实导：6 列、10 人，文件名 人员清单_计算机学院_20261023.xlsx。
- 超级管理员实导：6 列、11 人，文件名 人员清单_全校_20261023.xlsx。
- 首页与健康检查均为 HTTP 200。
- init_db.py 按环境变量创建的临时默认管理员已清理；原有 11 名人员未变化。
