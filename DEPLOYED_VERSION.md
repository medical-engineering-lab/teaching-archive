# Deployed Version

- Code commit: c59e84499205258b9e52cc16ce3683cc1e48fdcd
- Short commit: c59e844（2026-11-07「初始导入」；**此后所有改动仍未提交**，工作区约 213 条未跟踪/修改，见体检报告 §3）
- Deployed: 2026-11-20 16:19（Phase 241：13 张表增加「佐证内容」列 —— 每行一格 PDF；填报页可见「上传 PDF」，归档 PDF 显示文件名）
- Alembic: **0067_category_entry_mode**（无新迁移；字段是数据行，不是表结构）
- Frontend asset: index-B1DLp1ik.js（sha256 b133a08524681a7feed9894199ffcd007af65d0102cd9934f933e005ad16f17d，assets 47 个 · dist-11201619）
- 改动面（Phase 241）: 前端 `FormRenderer` 重复表 attachment 列（上传/替换/删除/预览，原生 input）+ `FormFillView` 传 `:instance-id` + `utils/fieldAttachment.ts`；后端 `form_field_attachment_service`（上传/软删/读取/归属校验）+ 3 个接口 + `form_service` 保存时引用归属校验 + `form_pdf_service._plain` 只出文件名
- 数据（Phase 241）: `archive_form_field` 新增 12 条 + 表81 原「佐证」列名改「佐证内容」（表号 69/70/71/73/74/79-1/79-2/80/81/82/83/85-1/85-2，共 13 张；表 84 不在目录）
- Data: 档案 **650**（**2026 学年 326** = 当期；2027 学年 324 = 3 个教研室各 81 + 院系本身 81）；未分配池 0；`academic_year.is_current = 2026`（2026-2027）
- Data（Phase 238 回填）: `maintenance_item` **299 → 428**（+129 条无表材料，`max_id` 458 → 589）；「零材料 UPLOAD 项目档案」**129 → 0**；回滚锚点 `backups/maintenance_item-backup-phase238-20261120.json`（回填前全表 299 行，回滚=`delete from maintenance_item where id > 458`）
- 表格: `archive_form` **55 张，全部在用**（6 张历史演示表已物理删除，备份见 `backend/backups/`）；表号 = 栏目编码去 T，0 项不一致
- 字段约束: 30+ 个字段已按 `app/core/form_field_constraints.py` 收紧；表 7 实例 #146 的 `1990-1-1 → 1990-01-01`、无法解析的 `1900000000` **已清空待重填**
- 引用: 71 行分配 / 27 个维护项已改指真表 64·65·66（表 11·18-1·56）或置空（文件上传类），0 处残留指向已删表
- 模板: `backend/templates/category/*.docx` **80 份**（81 条目 - T39 教学任务书无独立物理表）
- 新接口: `POST /archives/remind`（Phase 233：按档案 id 催办，按负责人合并 + 按天去重）

## 更早的记录

- 2026-11-20 16:19 · index-B1DLp1ik.js（b133a085…）· Phase 241：13 张表增加「佐证内容」列（一格一份 PDF，归档 PDF 显示文件名）
- 2026-11-20 15:25 · index-BIgr2qYF.js（a23ba566…）· Phase 240：材料清单撤掉「+ 新增材料 ▾」（文件上传只剩行内「上传文件」）；后端补「文件上传类档案建档即铺一条材料」
- 2026-11-20 14:19 · index-B2oxSYcU.js（c84a0c0b…）· Phase 239：「我维护的档案」→「维护档案」，摘掉自配置入口与类型三段筛选，换成四张可点击状态卡（应报/待填报/审核中/已归档）
- 2026-11-20 11:25 · Phase 238 · **仅后端 + 数据回填**：上传类栏目发布时补一条无表材料（129 条存量已回填），前端产物未变
- 2026-11-20 11:03 · index-BB9vCmfG.js（8186b026…）· Phase 237：教研室主任的档案弹出页去掉「审核」（退化成「查看审核进度」）
- 2026-11-20 10:34 · Phase 236 · **仅后端**：教研室主任自己提交的本室档案由自己审核（前端产物未变）
- 2026-11-20 10:16 · Phase 235 · index-CANMGcie.js（4e52f620…）：档案中心列表整行不可点开（「取消档案标题的连接」）
- 2026-11-20 10:05 · index-CbTK95-R.js（bd19e2b9…）· Phase 234：档案中心详情只读（管理视角下非本人负责的档只看不改）
- 2026-11-20 09:24 · index-B5jibdnz.js（67ea4123…）· Phase 233：项目中心新增「当期档案」（三角色看当前学年进展 + 逐条/按教研室/全量催办）
- 2026-11-20 09:06 · index-C3tq0FCR.js（43baf8c9…）· Phase 232：教研室主任的项目中心只剩「我维护的档案 / 待我审核」
- 2026-11-20 09:01 · index-DAJmnDv3.js（6fbb4143…）· Phase 231：审核弹窗内联填报内容（去掉重复的「查看表格材料」，弹窗 1080px）
- 2026-11-20 08:31 · index-Cq0vKvBM.js（445043b3…）· Phase 230：表单字段取值约束（下拉 / 日期 / 数字 / 写法校验、序号列不再重复）
- 2026-11-20 07:52 · index-BJR7ejec.js（6d007f1c…）· Phase 229：归档件「填表人」落实际填表老师姓名（**仅后端**，前端产物未变）

- 2026-11-19 19:09 · index-zjicjiRN.js（fa3fda80…）· Phase 227：档案中心批量分配（勾选多条一次分给同一位老师）
- 2026-11-19 19:04 · index-hSMGGTVb.js（6ebe755e…）· Phase 227 中间版（批量分配首版，提示文案里 `**` 未去掉）
- 2026-11-19 18:39 · index-BgZZj6f1.js（06e22390…）· Phase 226：院系负责人在项目中心发布学年档案任务

- 2026-11-19 18:09 · index-BhEVikfs.js（5a09aa44…）· Phase 226 第一版：学年任务发布（入口临时放在档案中心）
- 2026-11-19 18:32 · index-TL4l3kAm.js（59324d50…）· Phase 226 第二版：发布入口迁至项目中心（`ArchivesView.vue` 曾被写成 CRLF，18:39 修正后重建）

- 2026-11-19 17:33 · index-DI10Rp3Z.js（70b7118d…）· Phase 224/225：主题按栏目自动带出 + 表格配置「主题」列
- 2026-11-19 15:02 · index-C0ByEEqs.js（fa4ed8cc…）· Phase 222：word 空白表模板 + 在线表格对齐 85 表
- 2026-11-19 14:31 · index-BPFBexli.js（4bd60e0b…）· Phase 221：81 个条目的填报类型落地（`entry_mode`）
- 2026-11-19 09:42 · index-DNl-4y0Q.js（a3a42b6f…）· Phase 220：下发弹窗去掉「表格」、负责人开关默认开启
- 2026-11-19 09:39 · index-CPsIQeGH.js（6d86c9f9…）· Phase 219 第一版（下发弹窗去「完成形式」+ 档案类别）
- 2026-11-19 08:40 · index-C_dnSqlc.js（af2a36f5…）· Phase 217：院系台账铺满 81 + 筛选字段改名「归属」
- 2026-10-24 · 413fdcd · alembic 0065_form_field_options · index-DftUtyXo.js
