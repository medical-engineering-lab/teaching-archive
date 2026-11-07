# Phase 23 · 整改方案 v3 第一阶段（主流程解锁 A1–A4）

> 依据 `TAMS-整改方案.md` v3（2026-09-29 定稿）。本阶段**不动数据模型**，
> 目标：让「教师填报 → 提交 → 审核 → 归档」第一次端到端跑通。

## 范围

| # | 问题 | 根因（已逐行核实） | 改动 |
|---|---|---|---|
| A1 | 教师（SELF）无法上传档案 | `archive_service._ensure_org_in_scope`（482-497）只有 ALL/COLLEGE/DEPARTMENT 分支，无 SELF → 一律 403；而 637 行本就写了 SELF 自校验 | 新增 SELF 分支：组织等于本人所属才放行 |
| A2 | 填表永远提示「请先填写内容再提交」 | `FormFillView.vue:240` 判据取 `instance.value.content`（打开时的快照），用户改的是 `content.value`；保存后不回写 → 先存草稿再提交同样被拦 | 判据只看 `content.value`；保存/提交成功回写 `instance.content` |
| A3 | 审核按钮是死代码 | `task_service.my_tasks`（518-527）只取 `pending/overdue` 且 `list_items_for_user` 只查本人负责项；审核按钮要求 `submitted/reviewing` → 两者不可能同时成立 | `MyTasksResult` 增加 `review_items`（待我审核）；新增仓储查询按数据范围 + 状态过滤，排除本人负责项 |
| A4 | 「转换」列与版本链永远空白 | `ArchiveRead` 无转换状态字段（前端绑 `current_version?.conversion_status`）；`ArchiveDetail` 无 `versions` 字段 | `ArchiveRead.current_version_status`（批量装配避免 N+1）、`ArchiveDetail.versions`；前端改绑并渲染 |

## 契约变更

**`GET /archive-tasks/my` 响应（`MyTasksResult`）新增字段**

```jsonc
{
  "tasks": [...],          // 我负责任务项所属的任务（不变）
  "items": [...],          // 我的待办（pending/overdue，不变）
  "review_items": [...]    // ★ 新增：待我审核（submitted/reviewing，数据范围内、非本人负责）
}
```

- 过滤规则：任务项状态 ∈ {submitted, reviewing}；任务落在调用者数据范围内
  （ALL 全部 / COLLEGE 本学院 / DEPARTMENT 本教研室 / SELF 为空）；
  **排除本人负责项**（服务端本就禁止自审）。
- 未持有 `task:review` 权限时返回空数组（前端同时按权限码隐藏该区块）。

**档案契约新增字段**

- `ArchiveRead.current_version_status: str | null` —— 当前版本的转换状态（pending/processing/success/failed）
- `ArchiveDetail.versions: VersionBrief[]` —— 版本链（版本号倒序），供详情页渲染

## 第二阶段预留（本阶段不做）

第 4 章的 `review_grant` 审核授权表落地后，`review_items` 的过滤将由
「按提交人层级解析出的审核人」替换当前的「数据范围 + 权限位」口径；
本阶段为解锁主流程的过渡实现，接口形状不变，第二阶段可平滑替换内部实现。

## 验收（第一阶段）

1. 教师登录 → 上传 `.docx` 到本科室 → 成功（负责人选他人仍被拒）
2. 在线填表 → 新建即填 → 提交不再被误拦（含"先存草稿再提交"）
3. 教师提交后 → 教研室/学院审核人在任务中心「待我审核」看到 → 可受理/通过/退回
4. 档案列表「转换」列显示真实状态；详情页显示版本链
