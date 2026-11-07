# Phase 206：按当前系统规模重建档案域

日期：2026-10-23

## 目标

用户明确要求：

1. 清空现有档案（不备份）；
2. 使用当前部署系统重新生成同等规模档案；
3. 档案必须通过系统业务流程创建；
4. 内容必须通过现有表单保存服务写入，不使用空壳或直插内容；
5. 保留用户、组织、栏目、表格、权限、学年与审核授权。

## 目标规模与最终结果

| 项目 | 数量 |
|---|---:|
| 档案总数 | 298 |
| 维护档案 | 243 |
| 项目档案 | 55 |
| 材料 | 407 |
| 内容保存版本 | 407 |
| 提交版本 | 199 |
| 已归档 | 199 |
| 草稿 | 98 |
| 审核中 | 1 |

按学年/类型：

| 学年 | 维护档案 | 项目档案 |
|---|---:|---:|
| 2024 | 81 | 18 |
| 2025 | 81 | 18 |
| 2026 | 81 | 19 |

所有 407 份材料均有：

- `archive_form_instance`；
- 至少一条 `change_type='save'` 的内容版本；
- 非空 `content_json`；
- 可通过当前 `render_instance_pdf()` 生成 PDF。

## 实施入口

脚本：`backend/scripts/rebuild_current_scale_archives.py`

默认只做 dry-run：

```bash
python scripts/rebuild_current_scale_archives.py --dry-run
```

完整清空并重建：

```bash
python scripts/rebuild_current_scale_archives.py --apply
```

不清库续跑：

```bash
python scripts/rebuild_current_scale_archives.py --resume
```

## 系统流程

- 维护档案：`create_assignments` → `start_fill_item` → `form_service.save_draft` → `submit_maintenance_archive`
- 项目档案：`create_project` → `configure_project` → `start_fill_item` → `form_service.save_draft` → 协作人确认 → `owner_submit_project` → `review_archive`
- 草稿档案同样保存真实内容，但不提交；
- 项目审核人使用现有 `review_grant`：李建国（学院管理员，学院范围）。

## 清空与存储

清空范围：

- 档案、材料、表单实例、内容版本、成员、审核记录；
- 旧项目的 `task_batch` / `department_task`；
- 旧维护配置 `maintenance_assignment`；
- 通知；
- 物理存储中的旧孤儿 PDF。

保留范围：

- 11 个用户；
- 计算机学院 / 软件教研室；
- 81 张表、90 个栏目；
- 角色、权限、学年、审核授权与系统配置。

存储清理结果：删除 165 个旧孤儿对象，保留 108 个受保护对象。

## 额外修复

生产库中表 73/74 的 10 个字段历史上把 `options` 写成了 `[null, {...}]`，而表单保存服务按对象读取，直接保存会 500。生成器在写入前把这些数组归一为对象，不改变字段定义。

## 验证

- 数据库：298 档案 / 407 材料 / 407 内容版本 / 0 空内容材料；
- 状态分布：199 已归档 / 98 草稿 / 1 审核中；
- PDF：抽查表 1、21-2、75、79-1 及项目档案均成功渲染非空 PDF；
- `ruff`：通过；
- 后端全量 pytest：3197 passed / 9 failed / 10 skipped；9 条均为本机无 PostgreSQL 的 `WinError 1225` 基线失败；
- 前端全量 vitest：1457 passed，另有 3 条在并行构建时超时，单独复跑全部通过；
- 前端 `vue-tsc`、eslint、生产构建通过。

## 已知提示

表 21-2 渲染时仍会输出既有日志 `template_fill_failed ... missing=[]`，但实际 PDF 已生成（抽查约 45 KB），属于模板 PDF 绑定回退提示，不影响本次内容与预览。
