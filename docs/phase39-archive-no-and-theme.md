# Phase 39：编号按「主题 = 栏目」修正 + 手动上传档案类型

> 需求来源：`C:\Users\27560\Desktop\整改建议.docx`（正文 3 句）：
> 「手动上传能选择档案类型，就是项目档案还是维护档案」、
> 「这个栏目不一样但是出后缀了，有问题，档案的主题就是栏目，选表先选主题然后选其下的表格」、
> 「表格库也按新的主题-1，2，3做」。
> 在 Phase 37 既有编号能力上**补齐**，不重新设计编号体系、不部署。

---

## 一、手动上传可选档案类型

| 层 | 改动 |
|---|---|
| `schemas/archives.py` | `ArchiveCreate` 新增 `archive_type`（`MAINTENANCE` / `PROJECT`，默认维护档案） |
| `services/archive_service.py` | `create_archive` 按 `archive_type` 落库；编号前缀随之 `M-` / `P-` |
| `migrations/versions/0034_manual_archive_type.py` | 放开 `ck_archive_project_required`：**手工上传**的项目档案允许不挂项目 |
| `frontend/src/api/archives.ts` | `ArchiveCreatePayload.archive_type`、随 `FormData` 上送 |
| `frontend/src/views/ArchivesView.vue` | 上传弹窗新增「档案类型」单选（维护档案 / 项目档案） |

### 编号与「谁能填编号」

- 编号**一律由后端生成**（`archive_code_service` 是唯一入口，页面不得拼编号）；
- 前端仍展示编号，但**只有超管**能改：输入框 `:disabled="!authStore.profile.isSuper"`；
- 后端同样强制：`create_archive` 里只有 `principal.is_super` 传的编号会被采用，
  其余角色即使传了也**忽略并重新生成**；超管覆盖写审计（`manual_code_override`）。

## 二、修正「不同栏目却出 `.I` 后缀」

### 病灶

`archive_form` 一张表可被多个栏目（主题）引用（`form_catalog_topic` 多对多）。
旧实现 `form_display_no(form_id)` **只看表自身的 `theme_code/theme_seq`**（取最小主题），
于是「同一张表选了不同栏目」拿到相同前缀 → 被当成重复 → 误加 `.I`。

### 修法（主题 = 栏目）

1. 新增 `topic_id_of_category()` / `theme_code_of_topic()`：栏目 → 所属**主题**（`level == 1` 节点）→ `S{n}`；
2. `form_display_no(session, form_id, *, category_id=...)`：**按档案所选栏目所属主题现算序号**，
   得到 `{主题编号}-{主题内序号}`（如 `S1-3`）。
   → 同一张表在不同栏目下得到**不同编号**（`S1-3` / `S2-5`），前缀天然区分栏目；
3. `generate_archive_no(..., category_id=..., allow_suffix=...)`：
   - **`allow_suffix=False`（维护档案）**：撞号 = 重复建档 → `DUPLICATE_KEY` 明确报错，**绝不加后缀**；
   - **`allow_suffix=True`（项目档案）**：才按 `.I` / `.II` 追加。

### 编号唯一键（现状 = 需求口径）

```text
{学院编号}-{教研室编号}-{表格或主题编号}-{学年编号}-{工号}
```

其中「表格或主题编号」已按**所选栏目**计算 → 不同栏目不会共用前缀，
满足「只有同人 + 同学年 + 同主题 + 同表（或无表同主题）+ 多项目档案」才追加 `.I`。

### 学年编号

第一学期 `{year}01`、第二学期 `{year}02`、全学年 `{year}00`。

## 三、与本轮未做部分的关系（如实记录）

需求【三】（所有选表处改为「先选主题再选表格」）与【四】（表格库按主题分组展示 `S1/S1-1`、
搜索支持主题/表格编号/表名、自然排序）是**纯前端交互改造**，涉及
档案中心上传 / 在线填表建档 / 教研室项目配置 / 学院项目下发 / 表格库（`ConfigCenterView`）五处 UI，
本轮未做，**建议单独一轮**；本轮已把它们的**数据基础**打好：

- 后端 `form_display_no(category_id=...)` 已能按栏目给出正确表格编号；
- `theme_code_for_category()` / `topic_id_of_category()` 可复用于「主题下拉 → 表格过滤」；
- 表库 `display_no`（Phase 37 已建）就是分组展示要用的编号。

## 四、测试

`backend/tests/test_phase39_archive_no.py`（9 条，打桩 IO、离线可跑）：

1. 学年编号三态（01 / 02 / 00）；
2. 维护档案编号 `M-C01-R02-S1-1-202601-1001`；
3. 项目档案编号 `P-C01-R02-S1-1-202601-1001`；
4. 维护档案撞号 → `DUPLICATE_KEY`（不加后缀）；
5. 项目档案撞号 → `.I` → `.II`；
6. **核心回归**：不同栏目（`S1-1` vs `S2-1`）前缀不同，第二条**不会被加 `.I`**。

## 五、不做

不部署；不删旧表/旧字段/旧编号（`form_no` 原值不动、旧档案编号不回溯）；
不重写项目档案主流程；不新增第二套编号逻辑；编号集中在 `archive_code_service.py`。
