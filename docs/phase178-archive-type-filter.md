# Phase 178 档案类型筛选（教师端 + 「我维护的档案」）

> 状态：**已实施**（2026-10-22，**未部署**）
> 范围：**纯前端**。不改后端接口、不改 `archive_type` 枚举、不改分页 / 学年折叠 / 撤销 / 删除记录 / 详情抽屉。

---

## 1. 要解决什么

| 页面 | 文件 | 现状 | 改成 |
|---|---|---|---|
| 教师端「我的档案」 | `TeacherArchiveTabs.vue` | 三个页签**没有**类型筛选，个人 / 项目混排 | 顶部加显式三段筛选；「全部」时按类型分组 |
| 管理端「我维护的档案」 | `MyMaintenancePanel.vue` | 有个类型 `el-select`，没设 placeholder 时显示「请选择」，入口很弱 | 换成同一个三段筛选组件 |

`MyMaintenancePanel` **同时服务教研管理员与院系管理员**（同一组件、同一份接口 `/maintenance/self/*`），
所以只改这一处，两个角色同时生效 —— 不按角色分叉。

---

## 2. 判定口径（唯一真源）

```text
archive_type === 'PROJECT'  → 项目档案
其他一切（'MAINTENANCE' / null / undefined / 未知值） → 个人档案
```

**为什么不用 `=== 'MAINTENANCE'` 严格匹配**：老数据里 `archive_type` 可能为 `null`
（Phase 34 之前创建的档案），严格匹配会把它们从「个人档案」里漏掉，也会从「全部」的
一致性上产生缺口 —— 用户看到「全部 10 条、个人 7 条、项目 0 条」，10 ≠ 7。

**「个人档案」是新的展示名，取代「维护档案」**。两处类型标签同步改：
`MyMaintenancePanel` 卡片的 `type-label`、`TeacherArchiveTabs` 的 `archiveTypeText()`。
筛选叫「个人」而卡片叫「维护」是这轮要消掉的不一致。

---

## 3. 共用件

### 3.1 `frontend/src/utils/archiveType.ts`（纯函数，唯一判定处）

```ts
export type ArchiveTypeValue = 'all' | 'personal' | 'project'
export interface ArchiveTypeCounts { all: number; personal: number; project: number }

ARCHIVE_TYPE_OPTIONS            // [{all,'全部'},{personal,'个人档案'},{project,'项目档案'}]
archiveTypeOf(row)              // 读 row.archive_type → 'personal' | 'project'
matchesArchiveType(value, row)  // value==='all' 恒真
countArchiveTypes(rows)         // → ArchiveTypeCounts
groupByArchiveType(rows)        // → [{key,label,rows}]，空组不返回
```

两个页面都从这里取判定，**不允许各写一份 `=== 'PROJECT'`**（两份迟早漂）。

### 3.2 `frontend/src/components/ArchiveTypeFilter.vue`（只负责 UI）

```ts
defineProps<{ modelValue: ArchiveTypeValue; counts?: ArchiveTypeCounts }>()
defineEmits<{ 'update:modelValue': [value: ArchiveTypeValue] }>()
```

```text
全部 (12) | 个人档案 (9) | 项目档案 (3)
```

- 默认 `all`；
- `counts` 可省 —— 不传时**不渲染括号**（不是渲染 `(0)` 或 `(undefined)`）；
- 组件内**不发任何请求**，只 `emit`；查询 / 分页 / 分组一律由调用方做；
- 用原生 `<button role="tab">` 而不是 `el-select`：三段总览本身就是筛选的可见入口，
  藏进下拉就又回到「请选择」那种弱入口；
- 选中态用 `aria-selected` + `.is-active`，方便测试和读屏。

---

## 4. 教师端 `TeacherArchiveTabs.vue`

- 筛选条放在**页签上方**，`typeFilter` 一个 ref 由三个页签共享；
- 各页签的过滤层：

```text
pendingRows      → filterByType → groupByArchiveType（全部时 2 组）
submittedRows    → filterByType → groupByArchiveType
archivedRowsFiltered（已按年）→ filterByType → groupByArchiveType
```

- **「已归档」是「年份 ∩ 类型」**：先按年（现有逻辑不动），再按类型；
- **「全部」模式分组显示**：`个人档案 (n)` / `项目档案 (n)` 小标题，空组不出现；
  单选模式不显示组标题（只有一组，标题是噪音）；
- 卡片渲染**只写一次**（用 `groups` 循环），不复制两套模板；
- 保留现有聚合（按 `archive_id` 合并）、去重（`dedupeProjectRows`）、排序、点卡片进详情；
- 计数按**当前页签**统计（切页签数字跟着变，是所见即所得）；
- 切换筛选**不调接口**（纯 computed）；只有点「刷新」/ 切页签才 `load()`。

---

## 5. 管理端 `MyMaintenancePanel.vue`

- 删掉 `TYPE_FILTERS` + 那个 `el-select`，换 `ArchiveTypeFilter`；
- `typeFilter` 类型从 `string` 改成 `ArchiveTypeValue`，默认 `'all'`；
- **计数口径**：先按「学年 + 状态」筛出候选行（`candidateRows`），再按类型统计 ——
  这样 `全部 = 个人 + 项目` 恒成立，且数字随学年 / 状态联动；
- `visibleRows` = `candidateRows` 再按类型过滤（组合关系：学年 ∩ 状态 ∩ 类型）；
- `watch([yearFilter, typeFilter, stateFilter])` 保留：回第 1 页 + 重算展开学年；
- 空态文案不变：`没有符合筛选条件的档案` / `暂无我维护的档案`；
- 卡片 `type-label`：`维护档案` → **`个人档案`**；
- 布局：`[全部 | 个人档案 | 项目档案] [全部学年] [全部状态] [刷新] [配置我的维护档案]`，
  `flex-wrap` 允许换行，类型筛选 `flex-shrink: 0` 保证不被挤扁。

---

## 6. 不改的

- 后端接口、请求参数（类型 / 学年 / 状态**都不进** query）；
- `archive_type` 数据库枚举；
- 分页、学年折叠、撤销、删除记录、详情抽屉、卡片点击；
- 教师端「已归档」按年筛选的现有行为（只做交集，不改它本身）。

---

## 7. 测试

| 文件 | 覆盖 |
|---|---|
| `ArchiveTypeFilter.spec.ts`（新） | 三段文案；计数显示；点击 emit；不传 counts 不显示括号；选中态 |
| `archiveType.spec.ts`（新，纯函数） | `PROJECT` → 项目；`MAINTENANCE` / `null` / 未知值 → 个人；`all` 计数 = 个人 + 项目；分组空组不返回 |
| `TeacherArchiveTabs.spec.ts` | 三种筛选；空 `archive_type` 归个人；已归档「年份 ∩ 类型」；切筛选不重复请求；筛选后点卡片行为不变 |
| `MyMaintenancePanel.spec.ts` | 出现三段筛选且不再有「请选择」；个人只显示个人、项目只显示项目；与学年 + 状态组合；切筛选不再调 `listSelfAssignments`；两个管理员角色（DEPARTMENT_ADMIN / COLLEGE_ADMIN）渲染一致 |

---

## 8. 验收

- 两端都显示 `全部 / 个人档案 / 项目档案`，默认「全部」；
- 切换立即生效、不发请求；
- 两个管理员角色布局与行为完全一致；
- 学年 + 状态 + 类型可组合；
- 无重复行、无漏行（`全部 = 个人 + 项目`）；
- 卡片类型标签与筛选文案一致；
- 详情 / 撤销 / 删除记录 / 分页 / 学年折叠全部不变。

---

## 9. 门禁

- 前端：`vue-tsc --noEmit`、`eslint .`、`vitest run`、`vite build`；
- 后端：**零改动，不跑**；
- **不部署**。

---

## 10. 实施记录（2026-10-22）

### 10.1 落地文件

| 文件 | 改动 |
|---|---|
| `frontend/src/utils/archiveType.ts` | **新建**：判定 / 匹配 / 过滤 / 计数 / 分组（纯函数，唯一真源） |
| `frontend/src/components/ArchiveTypeFilter.vue` | **新建**：三段按钮（`role="tab"`），`counts` 可选 |
| `frontend/src/components/TeacherArchiveTabs.vue` | 页签上方加筛选；三页签共用 `typeFilter`；`全部` 模式分组；类型文案 `维护档案 → 个人档案` |
| `frontend/src/components/MyMaintenancePanel.vue` | `TYPE_FILTERS` + 类型 `el-select` 删除，换 `ArchiveTypeFilter`；`candidateRows` / `typeCounts` / `visibleRows` 三层；卡片类型文案同步 |
| `frontend/src/utils/archiveType.spec.ts` | **新建**（14 例） |
| `frontend/src/components/ArchiveTypeFilter.spec.ts` | **新建**（6 例） |
| `frontend/src/components/TeacherArchiveTabs.spec.ts` | 追加 Phase 178 组（7 例） |
| `frontend/src/components/MyMaintenancePanel.spec.ts` | 追加 Phase 178 组（6 例）+ 角色桩改成可变 |
| `frontend/src/phase151MaintenanceCardLayout.spec.ts` | 源码契约由 `v-for="t in TYPE_FILTERS"` 改为 `ArchiveTypeFilter`（该用例钉的是**旧下拉**） |

### 10.2 与方案的两处细化（都不改口径，只是把边界说清）

1. **组标题只在 `all` 模式渲染**：单选模式即使只剩一组也不画小标题 —— 标题的作用是
   「把两类分开」，只剩一类时它是噪音。空组由 `groupByType` 直接不返回。
2. **「已归档」页签的计数含年份**：`typeCounts` 在该页签用 `archivedRowsFiltered`
   （年份 ∩ 类型）统计，这样用户年份筛过之后 `全部 = 个人 + 项目` 依然对得上。
   另外两个页签按各自桶（`pendingRows` / `submittedRows`）统计。

### 10.3 门禁结果

```text
vue-tsc --noEmit   exit 0
eslint .           0 error / 3 warning（ArchiveOverviewTab.vue 历史遗留，未触碰）
vitest run         116 files / 1354 tests 全绿
vite build         ✓ built in 35.44s
```

后端零改动，未跑、未部署。
