# Phase 198：档案来源筛选口径统一整改

> 状态：已实施（2026-10-23，后端；未提交、未部署）。
> 面向对象：WorkBuddy。
> 本轮只修“来源筛选/导出”与页面来源展示不一致的问题；不新增来源类型，不改档案生成逻辑。

## 一、问题现象

档案中心高级搜索：

- 档案类型：`维护档案`
- 状态：`已归档`
- 来源：`手工上传`

页面结果：

- 共显示 164 条；
- 每条卡片上的来源都写着“维护生成”；
- 页面实际没有任何手工上传档案。

这不是浏览器缓存，也不是下拉框显示错误。即使前端正确发送 `source=manual`，后端仍会返回这 164 条维护生成档案。

## 二、生产数据核验

对 `archive_type='MAINTENANCE' AND status='archived' AND deleted_at IS NULL` 的档案只读统计：

| 字段 | 数量 |
|---|---:|
| 档案总数 | 164 |
| `series_key` 非空 | 164 |
| `maintenance_item_id` 非空 | 0 |
| `project_id` 非空 | 0 |
| `task_item_id` 非空 | 0 |
| 当前 `manual` 条件命中数 | 164 |

全库未删除档案形态：

| 来源形态 | 数量 |
|---|---:|
| `series_key` 维护档案 | 243 |
| `project_id` 项目档案 | 55 |
| 真正的手工上传 | 0 |
| 仅旧任务字段 | 0 |

## 三、根因

### 3.1 展示分类和 SQL 筛选用了两套判据

页面展示调用 `archive_service.archive_source()`，当前判据为：

```text
series_key 非空                    → maintenance
maintenance_item_id 非空           → maintenance
project_id 非空                    → project
其余                                → manual
```

但数据库筛选 `archive_repository._apply_filters()` 里：

```text
maintenance → maintenance_item_id IS NOT NULL OR task_item_id IS NOT NULL
manual      → task_item_id IS NULL
              AND maintenance_item_id IS NULL
              AND project_id IS NULL
```

问题：

- `manual` 没有排除 `series_key`；
- `maintenance` 没有包含 `series_key`；
- 新版维护档案只有 `series_key`，因此被 SQL 判成手工上传，页面又判成维护生成。

### 3.2 接口来源白名单仍停留在旧口径

前端来源选项：

```text
manual / maintenance / project
```

搜索接口与导出接口的 Query 正则仍是：

```text
^(annual|adhoc|task|manual)$
```

因此：

- `source=maintenance` 被参数校验拒绝；
- `source=project` 被参数校验拒绝；
- 请求失败后页面可能保留旧列表，看起来像“筛选没生效”。

### 3.3 搜索与导出共用同一错误筛选

`GET /archives` 和 `GET /archives/export`：

- 使用同一套 `_apply_filters()`；
- 使用同样过期的 `source` 白名单。

因此如果只修列表，导出数据还会继续错。

## 四、统一口径

### 4.1 前端、列表展示、搜索、导出统一为三种来源

```text
maintenance = series_key IS NOT NULL
              OR maintenance_item_id IS NOT NULL
              OR (task_item_id IS NOT NULL AND project_id IS NULL)
project     = project_id IS NOT NULL
              AND series_key IS NULL
              AND maintenance_item_id IS NULL
manual      = series_key IS NULL
              AND maintenance_item_id IS NULL
              AND project_id IS NULL
              AND task_item_id IS NULL
```

说明：

- 当前真实数据只有 `series_key` 维护档案和 `project_id` 项目档案；
- `maintenance_item_id` 只作为存量兼容；
- 判定顺序必须是维护优先、项目其次、最后才是手工，避免一行同时带多列时列表和筛选结果漂移。

建议抽一个统一纯函数/常量：

```python
# 已落地在 `backend/app/services/archive_service.py`（与既有 SOURCE_* 常量同处）
SOURCE_MANUAL = "manual"
SOURCE_MAINTENANCE = "maintenance"
SOURCE_PROJECT = "project"
SOURCE_FILTER_PATTERN = "^(manual|maintenance|project)$"
```

如果继续保留 `annual / adhoc / task`，必须明确它们是**兼容别名**，不能盖过三种新来源口径。

### 4.2 `archive_source()` 与 SQL 必须同源

`archive_source()` 是页面显示的唯一口径。

SQL 筛选应符合：

```text
SQL 判据与 `archive_source()` **逐项等价**，权威矩阵见 §4.1（此处不再复制第二份，
两份拷贝必然漂移）。落地位置：`archive_repository._apply_filters()` 的 `source` 分支。
```

如果旧任务型 `task_item_id` 仍要归维护生成：

- `archive_source()` 也要一起把 `task_item_id` 判成 maintenance；
- SQL 和展示同步加；
- 不得只改 SQL；
- 不得只在筛选中加而不改页面来源标签。

当前生产数据没有仅任务型档案，因此本方案优先修真实数据口径，旧别名只做兼容。

## 五、后端整改

### 5.1 搜索接口

修改 `backend/app/api/v1/endpoints/archives.py` 的 `source` Query：

```text
允许：manual / maintenance / project（**仅此三值**）
拒绝：其他值（含已删除的旧别名 annual / adhoc / task，一律 422）

白名单字符串由 `archive_service.SOURCE_FILTER_PATTERN` 唯一定义，搜索与导出两处
`Query(pattern=...)` 共引用它，不得各写一份字面量。
```

同步更新 `description`，不能继续写“annual=年度任务 / adhoc=临时任务”。

### 5.2 导出接口

导出接口必须使用同一白名单、同一筛选函数、同一来源语义。

验收时同一组筛选条件下：

```text
列表 total == 导出记录数
来源分布完全一致
```

### 5.3 Repository 筛选

修改 `backend/app/repositories/archive_repository.py::_apply_filters()`：

- 把 `annual` / `adhoc` / `task` 三个旧分支**整段删除**（前端从不发送旧值，留着只会再造分叉）；
- `maintenance` / `project` / `manual` 三支按 §4.1 矩阵重写，三支**严格互斥且穷尽**；
- 不得在不同接口各复制一套 source 条件，统一在 `_apply_filters()`。

### 5.4 可选：加只读审计脚本

新增：

```text
backend/scripts/audit_archive_source_counts.py
```

输出：

```text
total / series_key / maintenance_item_id / project_id / task_item_id / true_manual
以及每个来源标签的统计数
```

用于部署前后核对来源分布。默认 dry-run，只读，不写库。

## 六、前端

前端当前 `ARCHIVE_SOURCES` 已经是正确三值，不需要改变选项。

需要做的是：

1. 确认 `currentQuery()` 继续发送 `manual/maintenance/project`；
2. 请求 422 时必须明确提示，不允许静默保留旧列表并继续显示“已选来源”；
3. 筛选栏与结果列表应在同一次查询后刷新；
4. 如果后端继续接受旧别名，前端不显示旧别名，只保留三种用户可理解的来源。

建议补充前端 spec：

- `ARCHIVE_SOURCES` 恰好为 `manual/maintenance/project`；
- 选择“手工上传”时请求参数必须是 `source=manual`；
- 选择“维护生成”时请求参数必须是 `source=maintenance`；
- 选择“项目生成”时请求参数必须是 `source=project`；
- 422 时显示中文错误，不把旧结果伪装成新筛选结果。

## 七、测试矩阵

### 后端

1. `series_key` 非空、其他三项为空 → `archive_source()` 返回 maintenance；
2. 上述记录在 `source=manual` 查询中不出现；
3. 上述记录在 `source=maintenance` 查询中出现；
4. `maintenance_item_id` 非空 → maintenance；
5. `project_id` 非空 → project；
6. 三项都为空且 `series_key` 为空 → manual；
7. 同时存在 `series_key` 与 `project_id` → 按统一优先顺序稳定分类；
8. API 接受 `maintenance`；
9. API 接受 `project`；
10. API 拒绝未知来源；
11. 搜索和导出使用同一判据；
12. `archive_type=MAINTENANCE + source=manual` 返回 0，而不是 164；
13. `archive_type=MAINTENANCE + source=maintenance` 返回 164；
14. 导出记录数与列表 total 相等；
15. 重叠组合 `series_key` + `project_id` → 只命中 maintenance；
16. 重叠组合 `maintenance_item_id` + `project_id` → 只命中 maintenance；
17. 重叠组合 `task_item_id` + `project_id` → 只命中 project；
18. 仅 `task_item_id` → 命中 maintenance（旧任务链路归维护，不得落回 manual）；
19. 任一组合下三个来源**至多命中一个**（互斥性），且并集覆盖全部形态（穷尽性）。

### 前端

1. 三个来源选项文案和值正确；
2. 查询请求参数正确；
3. 维护生成 / 项目生成不再收到 422；
4. 后端错误有中文提示；
5. 导出使用与列表相同的 `currentQuery()`。

## 八、验收标准

部署后在生产环境验证：

1. 来源选“手工上传”：
   - 维护档案列表为 0；
   - 不再出现“维护生成”行；
2. 来源选“维护生成”：
   - 返回维护档案；
   - 每行页面来源均为“维护生成”；
3. 来源选“项目生成”：
   - 返回项目档案；
   - 每行页面来源均为“项目生成”；
4. 相同筛选条件导出：
   - 导出条数与页面 total 一致；
   - 来源列与页面一致；
5. 清空来源：
   - 列表恢复全部来源。

## 九、实施顺序（WorkBuddy）

1. 先增加来源口径测试，覆盖 `series_key`；
2. 修改 repository 的 manual/maintenance/project 条件；
3. 修改搜索与导出接口的 `source` 白名单和 description；
4. 补导出一致性测试；
5. 补前端请求参数与错误提示测试；
6. 跑 backend ruff / 定向 pytest / 全量 pytest；
7. 跑 frontend vue-tsc / eslint / vitest / build；
8. 部署后端；前端仅在错误提示或参数逻辑有改动时一并部署；
9. 在生产上按 §八四项验收。

## 十、明确禁止

1. 不允许只改前端下拉框；
2. 不允许只改列表面板、不改导出；
3. 不允许只改 SQL、不改 `archive_source()` 展示口径；
4. 不允许把 `series_key` 维护档案继续算作手工上传；
5. 不允许继续保留只允许 manual 的旧参数白名单；
6. 不允许在筛选失败时把旧列表当作新筛选结果展示。

## 十一、一句话交付标准

**来源筛选、页面来源标签、搜索 total、导出记录必须使用同一套判据；选“手工上传”绝不能再出现“维护生成”档案。**

## 十二、实施记录（2026-10-23）

### 12.1 落点

| 文件 | 改动 |
|---|---|
| `backend/app/services/archive_service.py` | 新增 `SOURCE_FILTER_PATTERN = "^(manual|maintenance|project)$"`（与 `SOURCE_*` 常量同处）；来源口径注释与 `_is_maintenance_series()` docstring 写明「来源判定 ≠ 真维护档案判定」 |
| `backend/app/repositories/archive_repository.py` | `_apply_filters()`：删除 `annual` / `adhoc` / `task` 三支，`maintenance` / `project` / `manual` 按 §4.1 矩阵重写；未知来源值 `raise ValueError` |
| `backend/app/api/v1/endpoints/archives.py` | 搜索（`search_archives`）与导出（`export_archives`）两处 `Query(pattern=...)` 改引用同一常量，`description` 换成三值 |
| `backend/tests/test_phase198_source_filter.py` | 新增 35 例：12 形态 × 2（SQL 命中 + 展示口径）、互斥/穷尽、回归定点、白名单、重复副本、`build_search_filters` 透传 |
| `backend/tests/test_phase54_fixes.py` | `test_source_filter_legacy_mapping_kept` → `test_source_filter_legacy_values_rejected`（Phase 198 取代 Phase 54 的兼容口径） |

### 12.2 与方案初稿的偏差（3 处，均由用户裁定或经实测收紧）

1. **白名单不再保留旧别名**：初稿 §四.1 建议 `^(manual|maintenance|project|annual|adhoc|task)$`；用户裁定只留三值，旧参数与其 SQL 分支一并删除。
2. **判据严格互斥**：初稿只写「维护优先、项目其次」，没有写排除项。若照抄，`series_key + project_id` 会同时命中维护与项目。最终矩阵：`project` 增加 `series_key IS NULL AND maintenance_item_id IS NULL`；`manual` 增加 `task_item_id IS NULL`；`maintenance` 的 `task_item_id` 分支增加 `project_id IS NULL`。
3. **未知来源值显式拒绝**：初稿未提。仓储层 `elif source: raise ValueError` —— 静默忽略会让「筛选没生效」伪装成成功。`None` 与 `""` 视为未选择，不参与判定（前端发 `undefined`）。

### 12.3 未做（1 处，需裁定）

方案 §六.2 / §六.3 要求「422 或请求失败时不得继续展示旧列表」。**该要求与 Phase 161 §3 的既有契约直接冲突**：

- `frontend/src/phase161RealtimeFreshness.spec.ts` 有一条用例固定断言「失败：保留旧数据 + 透出原文 + 调 onError」；
- `ArchivesView.vue` 查询层注释亦写明「失败不改已有数据（后台刷新不闪空态）」。

本轮**前端零改动**：白名单修正后三个合法值不再落 422，触发面已消失。是否改成「筛选参数变化导致的失败清空列表」，需先定 Phase 161 与本方案谁优先（属契约冲突，不自行选择）。

### 12.4 门禁

| 项 | 结果 |
|---|---|
| `ruff check app tests scripts` | All checks passed |
| `mypy app` | 15 errors / 6 files（与 2026-10-21 基线一致，无新增） |
| `pytest`（全量） | 9 failed / 3043 passed / 10 skipped —— 9 条全为 `WinError 1225`（本机无 PostgreSQL），无功能回归 |
| 前端 | 零改动，未跑 |

### 12.5 反向对照（证明测试非空转）

把 `manual` 分支临时还原成旧三列写法（去掉 `series_key IS NULL`）后复跑，**恰好 3 条变红**：
`test_sql_source_filter_hits_exactly_one_source[series_key_only]`、
`test_manual_source_never_matches_new_series_archives`、
`test_no_duplicate_series_key_predicate_in_manual_branch`；还原（md5 与备份一致）后该文件全绿（35 例）。
说明这批断言真的钉住了生产事故的成因，而不是照着实现抄了一遍。
