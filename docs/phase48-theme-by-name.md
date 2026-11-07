# Phase 48：主题编号按主题（名称）重排 + 表库折叠分组

> 状态：**已实施，未部署**（迁移 head **0038**）。
> 需求来源：2026-10-05 部署后反馈 —— 表库分组出现
> `S1 基本建设 / S2 基本建设 / S3 基本建设 / S4 师资队伍 / S5 师资队伍 / S6 师资队伍`，
> 即"每张表被单独当成一个主题"。

## 1. 根因

迁移 0033 的回填把 `theme_code` 按**栏目节点**编号（`ROW_NUMBER() OVER (ORDER BY c.id)`），
而库里存在**多个同名的一级栏目节点**（基本建设 ×3、师资队伍 ×3）——每张表各拿一个 `S`
编号，看起来就是"每张表一个主题"。**问题不在 UI，在编号与分组逻辑的数据口径。**

## 2. 修复口径（用户拍板）

1. **主题编号按主题生成，不按表生成**：`S1` = 基本建设、`S2` = 师资队伍…，
   以一级主题**名称**去重（同名主题永远共用编号，顺序按同名节点中最小 id）；
2. 同一主题下所有表共享一个 `S` 编号，`theme_seq` 才是主题内表格序号（`S1-1`、`S1-2`…）；
3. 同一个 `theme_code` 只对应一个主题名称；
4. 不修改旧 `form_no`、不删除旧数据；无主题归属的表保持 NULL（展示回退 `form_no`）。

## 3. 后端改动

| 文件 | 改动 |
|---|---|
| **新增** `migrations/versions/0038_theme_by_name.py` | ① 清空 `theme_code`/`theme_seq`（避免半新半旧）；② 按上述口径重填（递归 CTE 沿父链到根 → 名称去重 → `MIN(c.id)` 定序 → 主题内按 `archive_form.id` 排序取 `theme_seq`）；③ 新增部分唯一索引 `uq_form_theme_seq(theme_code, theme_seq)`（仅 `theme_code` 非空行参与） |
| `models/form.py` | `ArchiveForm` 同步声明 `uq_form_theme_seq`（部分唯一索引），ORM 与库一致 |
| `services/archive_code_service.py` | 新增 **`build_theme_catalog(rows)` 纯函数**（名称 → `S{n}`，可单测）+ `_theme_catalog()`；`theme_code_of_topic` / `topic_id_of_category` 改为**沿父链到顶层主题**再按名称映射；**`form_display_no` 简化为读库内回填值**（删除按栏目现算的 `_form_seq_in_topic`）——编号只此一份真源，运行时与回填不再可能漂移 |

> **为什么 `form_display_no` 可以简化**：旧实现"按栏目现算序号"是为了修「不同栏目误加 .I」。
> 现在按主题名称去重后，**不同主题前缀天然不同、同主题内 `theme_seq` 唯一**，
> 编号键 `(学院, 教研, 表格编号, 学年, 工号)` 唯一性由 `uq_form_theme_seq` 兜底，
> `.I` 后缀只会在"同人同学年同表多份"时出现——语义不变，实现更简单。

## 4. 前端改动

| 文件 | 改动 |
|---|---|
| **新增** `utils/naturalSort.ts` | `natCompare()`（按数字段数值比较，`S1 < S2 < S10`、`S1-1 < S1-2 < S1-10`）+ `themeNoOf()`（`S{n}` 数字位） |
| `views/ConfigCenterView.vue` | **一个主题一个折叠区**（`el-collapse`，默认只展开第一个主题，提供展开/收起全部）；分组标题 `S1 基本建设（12 张）`；**删除表格里的"主题"列**（主题只在标题出现一次），列只留 表号 / 表名 / 类型 / 操作；搜索命中时**自动展开命中的主题**且只保留命中主题与表格；分组与表内排序全部自然序（主题按 S 序号、主题内按 `theme_seq`） |
| `components/ProjectConfigPanel.vue` | 主题下拉与表列表按 S 序号 / `theme_seq` 数字排序（选表两步口径不变） |
| `components/MaintenanceConfigPanel.vue` | 同上 |
| `views/ArchivesView.vue` | 在线建档的主题下拉同口径排序 |

> 关于「左侧主题导航」：本轮用**折叠区 + 展开/收起全部 + 搜索自动展开**实现
> "不一次铺开所有主题所有表"；如仍需左侧主题列表导航，可在下一步加（布局改动独立）。

## 5. 顺带修复的一个回归（重要）

复跑全量 pytest 发现 `test_phase23_stage3::test_manual_upload_blocked_when_no_reviewer` 红：
`submit_archive` 里 **Phase 35 的「手工上传 + 未配审核人」拦截块丢失**（`archive.manual_require_review`
配置因此完全失效，开关开了也拦不住）。已恢复该拦截块：手工上传 + 无审核人 + 非超管 +
配置为 true → `PERMISSION_DENIED`；false（当前默认）→ 免审直通归档；超管兜底照旧写审计。

## 6. 门禁（2026-10-05）

| 门禁 | 结果 |
|---|---|
| 后端 ruff | `All checks passed` |
| 后端 pytest | **9 failed（本机无 PG 环境类）/ 485 passed / 10 skipped**（新增 Phase 48 测试 9 条） |
| 后端 mypy | **19 条（历史欠债，新增 0）** |
| 迁移链 | `alembic heads` → 单 head **0038_theme_by_name** |
| 前端 vue-tsc / eslint | **0 / 0** |
| 前端 vitest | **19 files / 104 tests 全绿** |
| 前端 build | **15.05s** |

新增测试 `backend/tests/test_phase48_theme_by_name.py`（9 条）：同名去重、按最小 id 定序、
空白名跳过、双位数主题、`display_no` 回退、`uq_form_theme_seq` 声明、迁移在链上且含关键逻辑、
学年编号口径不变。

## 7. 部署注意

1. `alembic upgrade head`（0037 → **0038**）会**重排** `archive_form.theme_code/theme_seq`：
   - 已生成的**档案编号不回溯**（`archive.archive_no` 原值保留），只有**新建档案**用新编号；
   - 表库展示编号会从 `S1/S2/S3…（每表一个）` 变为 `S1-1/S1-2…（同主题共享）`——这是本次要的效果；
2. `init_db` 照常跑（无新增权限/配置）；
3. 部署后如栏目树有增删，重跑迁移不会自动再回填——如需重排，可手动执行迁移内的
   `_BACKFILL_SQL`（先 `_RESET_SQL`）。

## 8. 剩余

- 左侧主题导航（本轮用折叠区替代，见 §4 说明）；
- 「主题」编辑入口（`openTopicDialog`）保留，管理员仍可调整表 ↔ 主题挂接；改挂后需重跑回填 SQL 才会重排编号。
- 未部署；未删旧表旧数据；`form_no` 原值未动。
