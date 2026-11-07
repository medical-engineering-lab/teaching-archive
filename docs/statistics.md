# TAMS 统计与 Dashboard 设计

> 文档状态：Phase 0 评审基线  
> 图表：ECharts  
> 数据源：`archive`、`maintenance_item`、`archive_file`、`department`
>
> **⚠️ 2026-10-05 口径变更（Phase 57 重做，以 `docs/phase57-statistics-rework.md` 为准）**：
> 统计分析已**全量改以 `maintenance_item` 为源**，旧 `archive_annual_task*` 不再参与任何统计指标
> （指标卡 / 维度表 / 趋势 / 缺失明细 / 待办 / 即将到期 / 文件类型）。本文件下方 §2、§5.2 中
> 仍写着「任务项口径」的段落属历史基线，阅读时请对照 Phase 57 文档。

## 1. 统计原则

- 所有统计先应用当前用户数据范围，再应用页面筛选。
- 档案数量以“档案记录数”为准，不把历史版本重复计数。
- 一个任务项可关联多份档案：档案总数按档案记录数计，完成率按任务项数计，两者口径分离并在页面标注。
- 已软删除、已作废（`status='void'`）档案默认不纳入业务完成率。
- 档案必须有至少一个未删除、校验有效的版本才算入“已提交”。
- 完成率以任务项为主数据来源，避免归档数量与年度要求口径不一致。
- 统计结果设定数据截止时间，前端展示“截至时间”，避免用户误以为是实时事务快照。
- 所有年度维度按**学年**计算：`year` 等于 `academic_year.start_year`，展示名使用 `label`（如 `2026-2027`）；年度边界以学年起止日期为准，不是自然年 1 月 1 日。
- 默认使用 UTC 存储，按配置业务时区（建议 `Asia/Shanghai`）进行年度和日期边界计算。

## 2. 口径定义

| 指标 | 口径 |
|---|---|
| 档案总数 | 当前数据范围内未删除且非 `void` 的档案记录数 |
| 本学年档案数 | `archive.year = selected_year`（学年起始年）的有效档案数 |
| 学院档案数 | 按 `archive.college_id` 分组计数 |
| 教研室档案数 | 按 `archive.department_id` 分组计数 |
| 栏目档案数 | 按 `archive.category_id` 分组计数；父栏目可进行树形汇总 |
| 负责人档案数 | 按 `archive.responsible_user_id` 分组计数 |
| 待提交档案 | 有效任务项中状态为 `pending/overdue` 的数量 |
| 应提交数量 | 有效任务项总数，排除 `waived/cancelled` |
| 学期任务的计数口径 | 任务按 `archive_annual_task.term` 拆分：`semester` 填报周期的栏目一学年有 2 条任务（第一/第二学期），每条的 `required_count` 独立；学年维度汇总时**两学期各自计入**（即该类栏目一学年应提交次数为 2）。例：第一学期完成、第二学期未完成 → 全年 1/2 = 50%。`annual`/`na` 栏目仍为 1 条（`term=0`），口径与升级前一致；`on_change`/`first` 栏目**不自动生成任务**，其人工触发的任务同样按 `term=0` 计入。 |
| 已提交数量 | 状态为 `submitted/reviewing/completed`（提交过且未被退回）的任务项数——**仅展示用** |
| 待审核数量 | 状态为 `submitted/reviewing` 的任务项数 |
| 已退回数量 | 状态为 `rejected` 的任务项数 |
| 已完成数量 | 状态为 **`completed`（审核通过）** 的任务项数——**完成率分子** |
| 待提交数量 | 状态为 `pending` 的任务项数（另有 `overdue` 单列） |
| 完成率 | **`completed_count / required_count * 100%`**（Phase 16.4：**提交 ≠ 完成**，只有审核通过才算完成）；required 为 0 时显示 100%，页面需明确说明 |
| 逾期数 | 状态为 `overdue`（未提交且已过截止日期）的任务项数 |
| 缺失明细 | **维护项**（`maintenance_item`）中状态为 `pending/draft` 的项（与「待处理」同源）；待审核/已退回不计入缺失，单独展示 |

> Phase 16.4 说明：任务项状态机为 `pending → submitted → reviewing → completed`，`reviewing/submitted → rejected →（重提）submitted`。统计只读持久化状态（单一口径来源 `recalculate_task`），不重复判定有效档案；提交与审核动作由 `POST .../submit`、`POST .../review` 驱动，均写操作日志（`SUBMIT`/`REVIEW`）。
| 文件类型分布 | 每个有效档案当前版本的 `file_type` 计数（2026-10-05 修复：原实现漏 join 导致笛卡尔积、计数被放大） |
| 转换成功率 | `success / (success + failed)`，不含 `not_required` |
| 平均转换耗时 | 成功任务从 `processing` 开始到 `success` 的均值 |

## 3. 维度与筛选

通用维度：

- 年度 `year`
- 学院 `college_id`
- 教研室 `department_id`
- 栏目 `category_id`
- 负责人 `responsible_user_id`
- 上传人 `uploader_id`
- 文件类型 `file_type`
- 档案状态、任务状态
- 创建/上传时间范围

筛选优先级：

1. 权限数据范围（服务端强制）。
2. 组织、年度、栏目强筛选。
3. 文件类型、人员、状态。
4. 名称/编号模糊搜索只作为辅助条件。

## 4. 页面指标与图表

### 4.1 年度统计 `/statistics/yearly`

指标：

- 档案总数
- 本学年档案数
- 待提交数量
- 完成率
- 逾期数量
- PDF 转换成功率

图表：

- 年度档案趋势折线图
- 年度完成率趋势折线图
- 年度任务状态堆叠柱状图

### 4.2 学院统计 `/statistics/college`

- 各学院档案数量柱状图。
- 各学院完成率折线/柱状组合图。
- 学院待提交数量表。
- 点击学院钻取到教研室或档案列表。

### 4.3 教研室统计 `/statistics/department`

- 选定学院下各教研室档案数量柱状图。
- 各教研室完成率。
- 责任人和缺失任务明细。
- 超级管理员未选择学院时，按学院分组后再按教研室排序，避免图例过长。

### 4.4 栏目统计 `/statistics/category`

- 各一级/二级栏目档案数量柱状图。
- 栏目完成率。
- 必交栏目缺失档案列表。
- 父栏目统计可选择“仅本栏目”或“包含后代栏目”，默认包含后代并显示口径。

### 4.5 文件类型与负责人

- 当前版本文件类型饼图。
- 负责人档案数量排行。
- 文件类型筛选后联动档案列表和转换成功率。
- 同一档案历史版本不重复计入类型分布。

### 4.6 缺失档案

- 任务项、负责人、学院、教研室、栏目、截止日期、逾期天数、状态。
- 提供“创建档案”预填入口。
- 教师只看到本人缺失任务。
- 管理员可导出 CSV/Excel，但导出仍应用数据范围。

## 5. 统计查询模型

### 5.1 档案聚合

核心分组条件：

`year + college_id + department_id + category_id + status + deleted_at IS NULL`

组合索引：

`archive(year, college_id, department_id, category_id)`

可附加：

- `(year, category_id, status)`
- `(department_id, year, category_id)`
- `(responsible_user_id, year, status)`

### 5.2 任务聚合

任务完成率直接读取 `archive_annual_task` 的汇总字段，缺失明细读取 `archive_annual_task_item`：

- `(year, status, deadline)`
- `(college_id, year, status)`
- `(department_id, year, status)`
- `(category_id, year, status)`
- `(responsible_user_id, year, status)`

任务汇总更新必须在上传、版本提交、档案软删除/恢复、任务项调整后触发，不能只依赖定时扫描。

### 5.3 文件类型聚合

从 `archive_version` 当前版本关联 `archive_file.file_type`，筛选：

- `archive.deleted_at IS NULL`
- `archive.status != 'void'`
- `version.deleted_at IS NULL`
- `file.deleted_at IS NULL`

必要时在 `archive` 保存当前版本类型快照，以降低聚合成本；首版优先依赖连接和索引，只有压测证明不足时增加冗余字段。

## 6. Dashboard 设计

### 6.1 指标卡

- 档案总数
- 本学年档案
- 待补档案
- 当前年度完成率
- 学院数量
- 教研室数量
- 人员数量

各指标按其数据范围计算：

- 超级管理员看到全局。
- 学院管理员看到本学院汇总。
- 教研室管理员看到本教研室汇总。
- 教师看到本人任务和可见档案摘要，不显示未经授权的人员总数。

### 6.2 待办事项

- “{year}年度 {category_name} 还有 {pending_count} 项未提交。”
- “{task_item_title} 将于 {deadline} 到期。”
- “{file_name} PDF 转换失败，可重试。”
- 不存在有效版本但已关联任务项的档案。
- 管理员可看到组织级待办，教师只看到本人待办。

## 7. 缓存策略

- Dashboard 和统计接口按 `user_scope_hash + filters` 缓存 30-60 秒。
- 数据更新后主动失效相关年度/组织/栏目缓存键。
- 缓存不可成为权限绕过：缓存键必须包含有效数据范围和用户/角色版本。
- 任务完成率本身是持久化汇总，不依赖 Redis 缓存。
- 图表接口返回版本/截止时间，前端可据此提示数据新鲜度。

## 8. 性能和正确性

- 使用分组聚合而不是逐行 N+1 查询。
- 父栏目汇总使用受控递归 CTE 或预计算路径；必须限制最大层级/结果集。
- 大范围导出进入 Worker，生成文件后提供短期下载。
- 超过时间阈值的统计查询记录慢查询日志和查询指纹。
- 统计 API p95 目标小于 2 秒；超过时应降级到缓存或提示异步生成。
- 统计查询、任务重算和列表查询使用同一套有效档案判定函数，避免口径漂移。

## 9. 统计验收场景

1. 创建 2026 年某教研室 5 个任务项，提交 2 项后完成率为 40%，待提交为 3。
2. 上传新版本不会使档案总数增加。
3. 软删除一个已提交档案后，任务完成率下降并记录操作日志。
4. 恢复档案后完成率回到正确值。
5. 作废档案不纳入完成率，但保留在审计和历史记录中。
6. 学院管理员只看到本学院数据，教研室管理员只看到本教研室数据。
7. 教师只能看到本人任务统计和本人可见档案。
8. 文件类型饼图只统计当前有效版本。
9. 年度、学院、教研室、栏目、文件类型、完成率和趋势图表支持筛选联动。
10. 统计接口在组合索引和缓存策略下满足目标延迟。
