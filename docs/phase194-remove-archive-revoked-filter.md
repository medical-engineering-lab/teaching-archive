# Phase 194：档案中心移除“已撤销”状态筛选

> 状态：已实施，已于 2026-10-23 部署。本批只改前端；WorkBuddy 的材料预览改动未纳入。

## 一、需求

档案中心的状态筛选下拉中不再提供“已撤销”。学院管理员与超级管理员原来看得到这一项，撤销实际又不留筛选记录，保留该项只会得到没有业务价值的空结果。

## 二、修改范围

文件：

- `frontend/src/views/ArchivesView.vue`
- `frontend/src/phase164ArchiveFilterCleanup.spec.ts`

具体变化：

1. 状态下拉删除 `<el-option label="已撤销" value="void" />`；
2. 管理端 `?tab=void` 深链映射同步删除，避免旧链接绕过下拉重新筛出 `void`；
3. `frontend/src/utils/archiveStatus.ts` 中 `void → 已撤销` 的**展示映射保留**，历史项目档案仍可能需要显示该状态；
4. 后端状态枚举、查询接口和历史数据均不改。

## 三、口径

- “已撤销”不再作为档案中心的可选筛选条件；
- 历史档案若 `status=void`，其状态标签仍正常显示“已撤销”；
- 教师端页签、材料级“已作废”状态不受影响；
- 不新增接口，不做数据库迁移。

## 四、测试与门禁

定向测试：

```text
frontend/src/phase164ArchiveFilterCleanup.spec.ts
19 passed
```

全量门禁：

| 项目 | 结果 |
|---|---|
| vue-tsc | 通过 |
| eslint | 0 error；3 条既有 `ArchiveOverviewTab.vue` warning |
| vitest | 122 files / 1412 tests 全通过 |
| vite build | 通过，51.69s |

## 五、部署影响

仅需部署前端产物，无数据库迁移。验收：学院管理员或超级管理员打开档案中心高级搜索，状态下拉中不再出现“已撤销”。
