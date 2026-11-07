# TAMS 设计文档索引

> **本页是 `docs/` 的唯一入口**（2026-10-13 按 Phase 110 重建；收录其余 **128** 份文档 + `decisions/` **9** 份，本页自身不在表内）。
> 要知道「**现在是什么**」，看 [当前口径.md](当前口径.md)；要知道「**接下来做什么**」，看 [roadmap-110-117.md](roadmap-110-117.md)。
> 要知道「这条规则**为什么**这样、和哪条旧约束**撞过**」，看 [decisions/](decisions/README.md)（**第三层 · 按主题**，见 §十）。
>
> 状态四档：`现行有效` = 照它做是对的；`已被超越` = 照它做会错（文档顶部有 ⚠️ 指针）；`历史存档` = 当时的记录；`待核` = 依据不足。
> 判据是**代码现状**，不是文档自述。

## 一、先读这三份

| 文档 | 日期 | 内容 |
|---|---|---|
| [当前口径.md](当前口径.md) | 2026-10-13 | 「现在是什么」：谁能删材料 / 谁能改归档件 / 状态机（五个档案状态）/ 提交与审核链 / 富文本口径，**每条带代码锚点** |
| [roadmap-110-117.md](roadmap-110-117.md) | 2026-10-13 | **整份剩余工作**：Phase 110–118 的依赖关系、顺序、边界，与「明确不做」清单 |
| [上线前检查清单.md](上线前检查清单.md) | 2026-10-13 | 开发期暂缓的运维三项：HTTPS（含 `COOKIE_SECURE` 前置）/ swap / 备份外置 |

## 二、现行有效 · 核心设计文档

| 文档 | 日期 | 内容 |
|---|---|---|
| [api.md](api.md) | 2026-10-08 | API 约定、端点明细、权限映射 |
| [architecture.md](architecture.md) | 2026-09-27 | 总体架构、分层、事务与部署拓扑 |
| [database.md](database.md) | 2026-10-06 | ER 设计、表结构、约束与索引（**计数已漂**，见《当前口径》§7） |
| [deployment.md](deployment.md) | 2026-09-29 | 部署与运维设计 |
| [file-storage.md](file-storage.md) | 2026-09-27 | 文件抽象、上传校验、版本与生命周期 |
| [frontend.md](frontend.md) | 2026-10-13 | Vue 架构、页面与路由（含 Phase 108/109 增量） |
| [pdf.md](pdf.md) | 2026-09-27 | LibreOffice 转换、预览与打印 |
| [rbac.md](rbac.md) | 2026-10-07 | RBAC、权限矩阵、数据范围（**计数已漂**，见《当前口径》§7） |
| [requirements.md](requirements.md) | 2026-09-27 | 立项需求基线 |
| [statistics.md](statistics.md) | 2026-10-05 | 统计口径与 Dashboard |
| [testing.md](testing.md) | 2026-09-29 | 测试分层与策略（**计数已漂**，见《当前口径》§7） |
| [archive-forms.md](archive-forms.md) | 2026-09-29 | 在线表单与 PDF 归档定稿方案（Phase 17–24） |
| [archive-forms-mapping.md](archive-forms-mapping.md) | 2026-09-28 | 85 表 → TAMS 栏目树映射 |
| [form-catalog-checklist.md](form-catalog-checklist.md) | 2026-09-29 | 85 张表配置完成度清单 |
| [archive-status-rework.md](archive-status-rework.md) | 2026-10-03 | Phase 31：档案五态收口（「未归档」降级为派生口径） |
| [maintenance-chain.md](maintenance-chain.md) | 2026-10-03 | Phase 24：教师档案维护链路（其中「新增维护项通知」已被 Phase 29 下线） |
| [manual-form-archive.md](manual-form-archive.md) | 2026-10-02 | 手工通道「在线填表建档」设计方案 |
| [form-entry-rework.md](form-entry-rework.md) | 2026-10-03 | Phase 30：表库词条整改方案 |

## 三、现行有效 · Phase 实施记录

| 文档 | 日期 | 内容 |
|---|---|---|
| [phase23-stage2-review-grant.md](phase23-stage2-review-grant.md) | 2026-10-02 | 阶段二：审核体系独立化 |
| [phase23-stage3-archive-review.md](phase23-stage3-archive-review.md) | 2026-09-29 | 阶段三：档案审核闭环与转换可见化 |
| [phase23-stage4-org-permission.md](phase23-stage4-org-permission.md) | 2026-09-30 | 阶段四：组织与权限模型 |
| [phase23-stage5-ia.md](phase23-stage5-ia.md) | 2026-09-30 | 阶段五：信息架构重构与模块合并 |
| [phase23-stage7-product-spec.md](phase23-stage7-product-spec.md) | 2026-09-30 | 阶段七：权限页面与产品规范 |
| [phase25-teacher-portal.md](phase25-teacher-portal.md) | 2026-10-03 | 教师端权限与界面整改 |
| [phase26-department-portal.md](phase26-department-portal.md) | 2026-10-03 | 教研室管理员端权限与界面整改 |
| [phase27-college-portal.md](phase27-college-portal.md) | 2026-10-03 | 学院管理员端完整改造 |
| [phase29-task-system-rework.md](phase29-task-system-rework.md) | 2026-10-03 | 任务系统重做（收口主线） |
| [phase32-teacher-notice.md](phase32-teacher-notice.md) | 2026-10-03 | 教师端「有通知、无通知中心」 |
| [phase33-department-console.md](phase33-department-console.md) | 2026-10-03 | 教研端「项目配置 + 组织只读」 |
| [phase34-archive-system-rework.md](phase34-archive-system-rework.md) | 2026-10-03 | 档案体系重构：维护档案 + 项目档案 |
| [phase35-menu-and-manual-upload.md](phase35-menu-and-manual-upload.md) | 2026-10-04 | 超管菜单收口 + 项目菜单扁平化 + 教师手动上传 |
| [phase37-archive-code-and-status.md](phase37-archive-code-and-status.md) | 2026-10-04 | 档案编号 + 未归档状态 + 归档修改申请 |
| [phase38-round4-fixes.md](phase38-round4-fixes.md) | 2026-10-04 | 项目配置闭环 + 职权标签 + 通知铃铛 + 500 修复 |
| [phase39-archive-no-and-theme.md](phase39-archive-no-and-theme.md) | 2026-10-04 | 编号按「主题 = 栏目」修正 + 手动上传档案类型 |
| [phase40-super-admin-ia.md](phase40-super-admin-ia.md) | 2026-10-04 | 超管端「组织与人员」页签 + 菜单扁平化 |
| [phase41-teacher-notice-and-menu.md](phase41-teacher-notice-and-menu.md) | 2026-10-04 | 教师通知闭环 + 删除「手动上传」菜单 |
| [phase42-form-no-and-topic-picker.md](phase42-form-no-and-topic-picker.md) | 2026-10-04 | 表格库新编号 + 统一「先主题后表格」选表 |
| [phase44-archive-no-and-manual-upload.md](phase44-archive-no-and-manual-upload.md) | 2026-10-04 | 编号后缀 / 编号可填 / 无审核人直接归档 |
| [phase45-amend-two-stage-design.md](phase45-amend-two-stage-design.md) | 2026-10-04 | 归档修改「先修改、再提交审核」两段式（**顶注「待实施」已过时**：`ARCHIVE_AMEND_DRAFT` 已落地） |
| [phase47-project-config-mode.md](phase47-project-config-mode.md) | 2026-10-04 | 项目配置闭环 ①后端：`archive_mode` 三态 + 逐表逐人 |
| [phase48-theme-by-name.md](phase48-theme-by-name.md) | 2026-10-04 | 主题编号按主题名称重排 + 表库折叠分组 |
| [phase49-maintenance-config.md](phase49-maintenance-config.md) | 2026-10-05 | 维护档案配置闭环（撤销 / 改派 / 催办 / 仅附件） |
| [phase50-project-archive-page.md](phase50-project-archive-page.md) | 2026-10-04 | 项目档案页面整改（学院 / 教研室统一工作台） |
| [phase52-docx-fixes.md](phase52-docx-fixes.md) | 2026-10-04 | 《整改.docx》五项整改 |
| [phase53-maintenance-scope-self.md](phase53-maintenance-scope-self.md) | 2026-10-05 | 维护档案配置范围修正 +「我维护的档案」 |
| [phase57-statistics-rework.md](phase57-statistics-rework.md) | 2026-10-05 | 统计分析板块重做 |
| [phase59-realtime.md](phase59-realtime.md) | 2026-10-05 | 实时更新（先只做「项目中心」） |
| [phase60-realtime-rollout.md](phase60-realtime-rollout.md) | 2026-10-05 | 把实时更新铺到其余板块 |
| [phase61-restore-fix-and-program-refactor.md](phase61-restore-fix-and-program-refactor.md) | 2026-10-05 | 修复「恢复档案撞编号」+ 程序结构优化 |
| [phase62-pdf-no-conflict.md](phase62-pdf-no-conflict.md) | 2026-10-05 | 表格 PDF 编号冲突 + 错误原文外泄 |
| [phase63-rich-text-fields.md](phase63-rich-text-fields.md) | 2026-10-06 | 在线填报表单的结构化富文本（Markdown）字段（**Phase 111 将改口径**） |
| [phase65-teacher-permission-rework.md](phase65-teacher-permission-rework.md) | 2026-10-06 | 教师端权限改造 |
| [phase67-archive-detail-ia-v2.md](phase67-archive-detail-ia-v2.md) | 2026-10-06 | 档案详情信息架构 v2（顶部单一主操作） |
| [phase68-maintenance-unlock-and-entry-attachments.md](phase68-maintenance-unlock-and-entry-attachments.md) | 2026-10-06 | 维护档案去掉「锁定」+ 非表格文件统一走年度附件 |
| [phase69-project-dispatch-field-config.md](phase69-project-dispatch-field-config.md) | 2026-10-06 | 项目档案派发整改（字段级配置 / 锁定 / 能力） |
| [phase70-teacher-ia-and-collaboration-visibility.md](phase70-teacher-ia-and-collaboration-visibility.md) | 2026-10-06 | 教师端 IA 精简 + 顶栏角色标签 + 归档协作可见性 |
| [phase71-maintenance-archive-editable-gate.md](phase71-maintenance-archive-editable-gate.md) | 2026-10-06 | 维护档案编辑闸门误判修复（`archive.status` ≠ 登记锁） |
| [phase73-maintenance-material-list.md](phase73-maintenance-material-list.md) | 2026-10-07 | 维护档案「材料列表」改造（列 + 四个操作） |
| [phase74-maintenance-detail-rework.md](phase74-maintenance-detail-rework.md) | 2026-10-07 | 维护档案详情 / 材料区整改（截止日期 · 提交新材料 · 教师可删） |
| [phase76-material-list-and-config-form.md](phase76-material-list-and-config-form.md) | 2026-10-07 | 材料清单（页签改名 / 显隐）+ 配置表自动带入 |
| [phase77-deadline-and-entry-actions.md](phase77-deadline-and-entry-actions.md) | 2026-10-07 | 材料默认截止日期 + 材料清单入口收敛 |
| [phase79-dialog-modal-and-college-project-ui.md](phase79-dialog-modal-and-college-project-ui.md) | 2026-10-07 | 弹窗点击遮罩关闭 + 学院「项目档案」界面整改 |
| [phase80-project-scope-lock-and-deadline.md](phase80-project-scope-lock-and-deadline.md) | 2026-10-07 | 项目表单单选 + 字段级锁定触发条件修正 + 填报页不再平铺 |
| [phase81-archived-write-endpoint-guard.md](phase81-archived-write-endpoint-guard.md) | 2026-10-07 | 归档态「编辑类写入」端点收口 |
| [phase83-amend-submit-in-form.md](phase83-amend-submit-in-form.md) | 2026-10-07 | 归档后修改的提交入口统一到「修改页」 |
| [phase84-vditor-swap.md](phase84-vditor-swap.md) | 2026-10-07 | 富文本编辑器 md-editor-v3 → Vditor（**Phase 111 将换 Tiptap**） |
| [phase86-override-vs-college-lock.md](phase86-override-vs-college-lock.md) | 2026-10-07 | `maintenance:override` 不得覆盖学院锁定的项目配置（内容已并入 phase90 §2.6） |
| [phase87-maintenance-list-parity.md](phase87-maintenance-list-parity.md) | 2026-10-08 | 维护档案列表对齐（立项人 · 去要求列 · 操作归位 · 孤儿补建） |
| [phase89-history-show-recent-5.md](phase89-history-show-recent-5.md) | 2026-10-07 | 历史记录「只显示最近 5 条 + 查看更多」 |
| [phase91-project-material-member-status-and-submit-gate.md](phase91-project-material-member-status-and-submit-gate.md) | 2026-10-07 | 材料清单（编号 / 提交人 / 协作人状态）+ 提交闸门 |
| [phase91b-supplement-confirm-modify-deadline.md](phase91b-supplement-confirm-modify-deadline.md) | 2026-10-07 | 确认入口 / 归档后修改 / 整档截止 / 上传文件口径 / 空档案 |
| [phase92-manual-upload-and-gap-fixes.md](phase92-manual-upload-and-gap-fixes.md) | 2026-10-08 | 手动上传改为「新建空档案 + 标准完成流程」及一批缺口修复（**定稿**） |
| [phase93-project-archive-revision-history.md](phase93-project-archive-revision-history.md) | 2026-10-08 | 项目档案「历史记录」沿用维护档案（含回退） |
| [phase96-draft-direct-detail-and-discard.md](phase96-draft-direct-detail-and-discard.md) | 2026-10-08 | 建档 → 直进详情 → 详情页内完成 → 提交 |
| [phase98-assignment-item-integrity-hotfix.md](phase98-assignment-item-integrity-hotfix.md) | 2026-10-08 | assignment ↔ item ↔ archive ↔ review 四层关系缺陷热修 |
| [phase99-material-draft-delete-and-instance-repair.md](phase99-material-draft-delete-and-instance-repair.md) | 2026-10-09 | 材料草稿删除口径 + 在线表格实例补建 + 项目档案提交链 |
| [phase100-collaborator-scope-and-bundle-download.md](phase100-collaborator-scope-and-bundle-download.md) | 2026-10-09 | 协作人确认 / 取消确认 + 材料可见性 + 整档 ZIP |
| [phase101-void-archive-and-amend-guard.md](phase101-void-archive-and-amend-guard.md) | 2026-10-09 | 作废整个维护档案 + 整档提交不得绕过 amend + 统一 `M-` 编号 |
| [phase102-maintenance-delete-and-amend-workflow.md](phase102-maintenance-delete-and-amend-workflow.md) | 2026-10-09 | 维护档案删除审核 + 材料删除真进 `ARCHIVE_AMEND` + 归档后修改工作流 |
| [phase103-maintenance-material-dedup.md](phase103-maintenance-material-dedup.md) | 2026-10-09 | 维护档案材料去重（`term` 退出幂等键） |
| [phase107-submit-precheck-hint.md](phase107-submit-precheck-hint.md) | 2026-10-11 | 维护档案「提前提交」前置提示整改 |
| [phase108-flat-material-list.md](phase108-flat-material-list.md) | 2026-10-13 | 材料清单取消展开行，四块各归其位 |
| [phase109-project-archive-bucket-and-item-status-sync.md](phase109-project-archive-bucket-and-item-status-sync.md) | 2026-10-13 | 项目档案「已归档却出现在我维护中」修复 |
| [phase110-material-status-single-writer.md](phase110-material-status-single-writer.md) | 2026-10-13 | 材料状态交界规则（✅ 已收口：review_kind amend 两态豁免；10 处直写复核后保留） |
| [phase113-doc-reconciliation.md](phase113-doc-reconciliation.md) | 2026-10-13 | 文档对账与索引重建（✅ 已完成） |
| [gate-red-realign-2026-10-13.md](gate-red-realign-2026-10-13.md) | 2026-10-13 | 门禁存量红对齐（12 红 → 0；找回 + spec 追上实现 + 能力位渲染点断言） |
| [phase118-backend-coverage-closure.md](phase118-backend-coverage-closure.md) | 2026-10-13 | 后端覆盖率盲区收敛（★ 下一批做；冻结基线 60.91% + 缺口表 + 4 条真失败定性；**只加测试**） |
| [phase114-tiptap-probe.md](phase114-tiptap-probe.md) | 2026-10-14 | Phase 114 **Tiptap 实测报告**（准入门槛 + 方法学坑 + 对 roadmap §7 的 3 条勘误；§6 已裁决 → DR-004；§9.3 前端已切换） |
| [phase124-three-year-demo-archives.md](phase124-three-year-demo-archives.md) | 2026-10-16 | 三年模拟档案脚本（清理 `clear_archives.py` + 生成 `seed_three_year_demo_archives.py`；实测 FK 图 / 规模模型 / 组织账；✅ 脚本+测试已落地，**未部署、未 apply**） |
| [phase126-admin-add-material-on-archived.md](phase126-admin-add-material-on-archived.md) | 2026-10-16 | 管理员可为**已归档维护档案**补材料（`can_add_entry` 白名单 `draft ∪ archived`；上传建材料首附件改走无闸门 `register_entry_attachment`）—— 见 [decisions/DR-007](decisions/DR-007-admin-add-material-on-archived-archive.md) |
| [phase127-toolbar-paragraph-split.md](phase127-toolbar-paragraph-split.md) | 2026-10-16 | 工具栏右侧重设计（**纯前端**）：段落三维**各自独立**（对齐 = 自绘 SVG 按钮组；缩进 / 行距 = 各自下拉）+ 下拉**图标化**（`title` 成定位契约）。**值域一个字面量没动**、后端零改动；有意**推翻 Phase 114「主栏一项不加」** |
| [phase129-archive-artifact-rendered-view.md](phase129-archive-artifact-rendered-view.md) | 2026-10-16 | 归档件从「固定快照」改为「**按当前内容渲染的视图**」（读路径渲染 + Redis 24h 缓存 + 进程内并发闸 1；提交/审核不再产 PDF，留痕仍在 `archive_revision.content_json`）—— 见 [decisions/DR-008](decisions/DR-008-archive-artifact-rendered-view.md) |
| [phase130-amend-new-material.md](phase130-amend-new-material.md) | 2026-10-16 | 归档后修改的「**本轮新增材料**」= 视为修改 → **可直接删** + 放弃修改即撤销；「建材料」也进「修改中」；「放弃修改」从「只还原本轮待删」补全为**三步**（撤新增 / 回滚内容 / 还原待删）—— 见 [decisions/DR-009](decisions/DR-009-amend-new-material.md) |
| [phase131-heading-paragraph-attrs.md](phase131-heading-paragraph-attrs.md) | 2026-10-16 | **标题也能挂段落三维**（对齐 / 缩进 / 行距）→ 落库 `<hN style="…">`，与 `<p style="…">` **同构**（同值域 / 同声明顺序 / 判空退回 `## ` 旧形态）；**纯前端 4 文件、后端零改动**（Phase 125-A2 早已支持）。顺带**颜色 10 → 50 档**（10 基色 × 5 深浅） |
| [phase132-archive-demo-maintenance.md](phase132-archive-demo-maintenance.md) | 2026-10-16 | 三年模拟档案的**维护档案**填内容并推进到**已归档**（75 份 = 2024/2025/2026 各 25）；顺带修掉**真缺陷**：`ck_notification_type` 缺 `maintenance_auto_submitted` ⇒ 「到期自动归档」从未成功过（迁移 `0059` + 两条集合相等守卫） |
| [phase133-discard-draft-on-close.md](phase133-discard-draft-on-close.md) | 2026-10-16 | **口径反转**：关闭「从未提交过的草稿」→ 弹确认 + 「放弃并离开」即**物理丢弃**（恢复 Phase 96 §3 原始口径，文案逐字沿用 §3.2）；防误删三条（只在能力位为真时弹 / 取消·X·Esc 一律继续填写 / 失败不静默关闭）。纯前端 3 文件 |
| [phase134-history-version-pdf.md](phase134-history-version-pdf.md) | 2026-10-16 | **已实施**：历史版本预览从「字段级渲染」改为**按该版本内容实时渲染 PDF**（新端点 `GET /archive-forms/revisions/{id}/pdf/render`；材料级单段 / 档案级聚合走 **DOCX 层合并**、只转一次 soffice；字段级预览弹窗整块退役，保留「材料内对比」） |
| [phase135-review-scope-and-manual-upload.md](phase135-review-scope-and-manual-upload.md) | 2026-10-16 | **已实施（四裁决 A）**：「审核中的维护档案」= **归档后修改**审核（非 bug）+ **1 真缺陷**（学院管理员提交必 400，两层口径冲突 → 按提交人层级分档豁免）/ 2 处过时文案（已改）/ 1 处状态呈现不一致（F3 两态并呈）/ 1 个数据副作用（F4 保留不退回、零代码）；F5 维护档在审并入「已提交」；**学院端免改** |
| [phase136-manual-archive-owner-member.md](phase136-manual-archive-owner-member.md) | 2026-10-16 | **已实施**：手工建档（Phase 92 §A 起恒 `PROJECT`）漏写 `archive_member` OWNER 行 → 材料清单 / 附件页签每次打开必 403；`create_archive` 建档时补 **1 行 OWNER**（与链式建档同形、无双写）；存量 archive 691 补 1 行 OWNER（**批 2 已执行 2026-10-16，新增行 `id=699`**，见文档 §9.5） |
| [phase154-material-model-convergence.md](phase154-material-model-convergence.md) | 2026-10-18 | **材料模型收敛**：材料只有**两类**（在线表格材料 / 文件材料 = 一条 active `archive_form_attachment`）；「任务附件」section、成员附件通道（`archive_member_attachment`）、行内多附件 UI **全部下线**；**审核中全链路冻结**（`archive_in_review` / `READONLY_ARCHIVE_REVIEWING`）；`ATTACHMENT_ONLY` 显示「仅文件」、成员完成 = ≥1 份有效文件材料（`_member_file_material_counts` 单一真源）；补「替换文件」端点 + 修「作废材料被复活」 |

| [phase155-material-preview.md](phase155-material-preview.md) | 2026-10-18 | **文件材料在线预览**：新增 `GET /archive-entries/{id}/material-preview`（原件 → PDF，`.pdf` 直读 / Office·图片·文本经 `conversion_engine` / 其它 415），**不产持久化 PDF**（只进 `pdf_render_cache`，key 覆盖 attachment id + 内容快照）；前端统一 `MaterialPreviewDialog` + `PdfViewer`，**禁用 `window.open(blob)` 预览 Office**；下载仍走 `material-file` 拿原件。顺带修审核弹窗「纯文件提交点进去是空的」|
| [phase156-preview-unification.md](phase156-preview-unification.md) | 2026-10-18 | **预览统一**：档案材料预览与详情抽屉共用同一套 `MaterialPreviewDialog` 入口语义，关掉逐个页面各写一份的旧路径 |
| [phase157-notification-and-dot.md](phase157-notification-and-dot.md) | 2026-10-18 | **通知与数字角标**：通知铃铛 + 各页签「待办条数」红点（**Phase 158 已推翻数字角标**，改小圆点，读它只为了解当时思路） |
| [phase158-new-dot.md](phase158-new-dot.md) | 2026-10-18 | **新增小圆点**（推翻 Phase 157 的红色数字角标）：全站不出现数字，只亮小圆点；「首次打开不亮」（`readSeen` 返回 null → 写基线），`maxArchiveId` 单调递增、`archive_id=0` 是合法值不能归一成 -1；待配置项目用**集合差**判定（项目可能早就存在、也可能改回去）；**子组件只上报、父级 TaskCenterView 独占「当前在看哪个页签」台账**；教师 `/notifications` 回落**移除**，统一一个通知中心 |
| [phase159-dashboard-and-nav.md](phase159-dashboard-and-nav.md) | 2026-10-18 | **工作台自然感 + 导航跟手感**（纯前端）：消灭「先 0 后跳 / 卡片分批冒」——`ready` 门控整页骨架、`Promise.allSettled` 一次到齐、刷新保留旧数据只转小圈、失败留旧值给重试行；4–5 张 92px 指标卡（可点、「待我处理」2/3 +「未读通知」1/3、「最近动态」单卡多页签，各 5 行）；导航 `router/loaders.ts` 单一 loader 来源 + 菜单 hover/focus/touch 预取 + 80ms 延迟 2px 进度条（重定向不起条、纯 query 变化不起条）+ `keep-alive` 三视图（Dashboard/Archives/TaskCenter，30s TTL `onActivated`）；Statistics 的 ECharts 改 `defineAsyncComponent` + `manualChunks`，路由 chunk 1047.43 kB → **11.94 kB**（gzip 348.09 → 4.61） |
| [phase160-blank-page-and-landing.md](phase160-blank-page-and-landing.md) | 2026-10-18 | **白屏热修 + 登录落地页 / 菜单选中**（纯前端）：CDP 实测定位到真凶是 `DashboardView` 的 `metrics` computed 里 `ov?.departments.filter(...)` **漏了第二个 `?.`** —— `ov` 在而 `departments` 缺时抛 `Cannot read properties of undefined (reading 'filter')`，computed 崩掉 → Vue 把整页渲染成两个空注释节点 → 侧栏还在、内容区全白（**报错的路径是 `/dashboard`，不是用户以为的 `/task-center`**）；5 处可选链全部延伸到叶子 + `normalizeOverview()` 入口归一；`landingAfterLogin()` 让登录落地按角色走（超管 `/archives`、其余 `/dashboard`），只有真深链才尊重 `redirect`（`/` 与 `/dashboard` 算默认入口，`//evil.com` 开放重定向挡掉）；`el-menu` 补 `:default-active`（query 变体按 `route.query` 重拼 index 比对）；`router.onError` → 内容区「页面加载失败 / 点击重试」（`viewKey` 重建，不用 `location.reload`）；`ArchivesView` 4 个根节点收成单根；`usePdfPreview` 返回值改 `reactive()` 消掉 `toRefs` 警告 |
| [phase161-realtime-freshness.md](phase161-realtime-freshness.md) | 2026-10-18 | **全站预览单例 + 实时刷新统一失效层**（前端为主 + 1 处事件载荷）：预览状态从 `usePdfPreview()` **函数体**提到**模块作用域**（每调用方一套 ⇒ 全站唯一那个 `<PdfPreviewDialog>` 永远不动 = 「点预览没反应」的根因），清理只由 `MainLayout` 的 `dispose()` 做；新增 `utils/realtimeQueries.ts`（注册即订阅 / 一主题一条订阅 / 不在屏只标脏 / TTL 30s / 只认最后一次 / 250ms 合并刷新 / **在飞期间的事件不算被吞**），迁移任务中心·档案中心·教师三页签·工作台·填报页，补 `onActivated` 与 `?tab=` `?archive_id=` 深链 `watch`；后端 `review-grants` 事件补 `user_ids=(grantee)`（见 DR-014） |
| [phase162-maintenance-new-cycle-after-submit.md](phase162-maintenance-new-cycle-after-submit.md) | 2026-10-19 | **提前提交后同表还能再建（新周期档案）**（纯后端 + 测试）：旧材料 `finalized/archived/completed` 时不再 `skipped`，改为新建配置；`_link_series` **只复用 `draft` 档案**，非 draft 一律另开周期档案（`series_key` 追 `:cycle=<item_id>`、`archive_no` 允许 `.I/.II`、状态 `draft`），旧 assignment / item / archive / 版本 / PDF 全只读（不复活、不改写、不删除）；`series_suffix` 只放行 `cycle=<数字>`；`assignment_find_self` 的 year/term 口径与学院下发 `create_assignments` 均未动 |
| [phase163-revoke-full-delete.md](phase163-revoke-full-delete.md) | 2026-10-19 | **撤销 = 整档物理删除**（+ Phase 163A 移除复活）：维护档案的「撤销」不再软撤销、也不再升级 `void` —— 复用 `_discard_draft_core` 唯一的整档级联，加 `delete_assignments` 开关把配置行一起删，**先取 `assignment_ids` 再删材料**（删完就取不到）；入口收敛到 `revoke_maintenance_archive_core`，`void_*` 降级为 deprecated 别名（路由保留、前端不再调）；**项目档案仍只改状态**（它承载别人下发的材料）；教师可整档撤自己的档案，**含他人材料 403**（判断在删之前）；撤销幂等（第二次 200 `already_revoked`，不 404/500）；物理文件删除失败不阻断但计 `objects_pending`；前端去掉「作废」入口、撤销文案写明「全部 N 份材料（含他人材料），不可恢复」；`canCancelRecord` 的终态护栏收窄到项目档案分支（否则已提前提交的维护档案永远撤不了）。存量 `void` 清理脚本单独一笔：默认 dry-run、`--apply` 必须带 `--backup`、逐档复用撤销核心 |
| [phase164-archive-filter-cleanup.md](phase164-archive-filter-cleanup.md) | 2026-10-19 | **高级筛选按角色精简 + 教研不给看已删除 +「已作废」改「已撤销」**（纯前端）：超管 7 项 / 学院 6 项 / 教研室 4 项 / 教师 0 项；**下线**上传人、文件类型、转换、创建起、创建止、排序（判据与「档案归谁、什么状态」无关，且导出接口不支持）；判据只写一处（`advancedFields` + `showField()`，模板不散写角色判断）；`canSeeDeleted` 与后端 `_deleted_visibility_allowed` 同口径（超管/ALL/COLLEGE），前端只是**不主动传** `include_deleted` / `status=deleted`，教研室直连仍 403；列表与导出合并成 `currentQuery()`（旧写法列表有 `archive_type` 而导出没传、导出又多塞 `created_from/to`/`sort` → 同一筛选栏导出另一份数据）；`archiveStatus.ts` 的 `void` 文案改「已撤销」但**value 不动**（项目档案撤销还在用）；材料级「已作废」（`item.status=cancelled`）不受影响 |
| [phase165-maintenance-scope-dedupe.md](phase165-maintenance-scope-dedupe.md) | 2026-10-19 | **维护档案判重收敛为 scope × 档案状态**（后端 + 前端提示）：判据从「assignment 状态」整体换成 `(教师, 表, 学院, 教研室)` 这一身份键配档案状态 —— `year`/`term` 不进键、`form_id=None` 按 0 归一、**以档案状态为准而不以 assignment 是否 cancelled 为准**；`archived`/`void`（上一轮结束）与已删档案放行，`draft`/`submitted`/`reviewing`/`rejected`/未建档/「已归档但材料没做完」/未知状态一律拦住。两个入口（学院·教研室下发 `create_assignments`、教师自建 `create_self_assignments`）共用 `find_blocking_maintenance_scope()` + `is_blocking()`，不再各自判、不再复活（`existing.status=active` / item 置 `pending` / 清 `archive_id` 全部删除）；`active + item 缺失` 仍走 Phase 98 自愈，真幂等记 `skipped`、做不成记 `blocked` 并带 `blocked_details`。`pg_advisory_xact_lock(hashtextextended(「maint_scope:...」))` 在查判重之前加锁（非 PG 跳过、锁失败不阻断）；三个建档入口统一到 `_get_or_create_item_series_archive()`（非 draft → `:cycle=<item_id>` + `.I/.II`）。前端把 `blocked` 原因写成「哪张档案 / 什么状态 / 什么时候截止」，两人面板共用一份文案 |
| [phase165h-self-create-guard.md](phase165h-self-create-guard.md) | 2026-10-19 | **教师不能自建 + 判重跑在自愈之前**（后端 + 前端兜底）：`POST /maintenance/self/assignments` 端点只有 `maintenance:self:edit`（教师本来就有），服务层加 guard —— 超管 / `maintenance:configure` / `maintenance:override` 才允许，教师直连 403 `PERMISSION_DENIED`；两个入口把 scope 判重挪到自愈**之前**（加锁 → 判重 → skipped/blocked → 自愈 → 新建），否则同一 scope 另有一条 open 档案时自愈会先补出重复材料；`except IntegrityError` 收窄到只认 `uq_maintenance_assignment`（先看 `diag.constraint_name`，退回看原文，认不出来原样抛），FK/CHECK 不再被误报成「旧任务链路不支持新周期」；前端 `blocked > 0` 但明细为空时回落到 `blockedCountNotice` 计数文案，不再弹空串 | `test_phase165h_self_create_guard.py::test_teacher_direct_self_create_is_forbidden`（+ 同文件 `::test_other_constraint_is_reraised` / `::test_self_open_archive_blocks_instead_of_self_heal`）；`phase165BlockedNotice.spec.ts::Phase 165H：只有计数、没有明细时不留空白弹窗` |
| [phase166-rejected-project-resubmit.md](phase166-rejected-project-resubmit.md) | 2026-10-19 | **已退回的项目档案不能再次提交**（只改前端一个判据）：后端本来就放行 —— `ARCHIVE_SUBMITTABLE_STATUSES = {draft, rejected}`、`submit_archive()` 状态闸只认这个集合、`can_submit_project` 只看「非审核中 + 非超管 + 可编辑」不排除 `rejected`；坏在 `projectPrimary()` 旧条件 `status === 'draft'`，`rejected` 直落兜底「查看内容」，能力位为真却没有入口。改为「draft 或 rejected + 能力位」，文案按动词分叉：草稿「提交项目 / 提交审核档案 / 提交档案」，重提「重新提交项目 / 重新提交审核档案 / 重新提交档案」；动作码复用 `submit_archive`，抽屉分发与确认框、免审直通逻辑零改动；协作人（`can_submit_project === false`）仍是「查看内容」，`submitted` / `archived` 不给入口，`amendPrimary` 优先级不动 | `phase166RejectedProjectResubmit.spec.ts`（17 例）；`test_phase67_archive_capabilities.py::test_rejected_project_owner_still_has_submit_capability`（+ 同文件 `::test_submit_gate_admits_draft_and_rejected_only`） |
| [phase167-bundle-download-layout.md](phase167-bundle-download-layout.md) | 2026-10-20 | **整档 ZIP 改为材料平铺 + manifest v3 + Blob 下载错误解包**：取消 `{材料id}_{材料名}/` 材料目录与 `attachments/`，组目录改 `用户名_负责人` / `用户名_协作人`（真实姓名 → 用户名 → #ID，同名补用户 ID），一份材料 = 组目录下一个文件，同名加 `_材料{id}`；表格材料取 PDF 不再只看 `pdf_version_id`（新数据恒 NULL → archive 704 整档 404 的根因）：最新 `submit` 存量 PDF → 否则 `render_revision_pdf()` 现渲染 → 没有 `submit` 回退 `save`（标 `fallback_save`）→ 都没有记 `missing`；文件材料写原始上传文件；单条缺失不阻断，**全部缺失**才抛 404 `该档案没有可下载的归档材料：材料 1105 …`；前端新增 `api/blobError.ts`，五个下载 / 预览入口统一 `silent: true` + `rethrowBlobError()`（整档 / 文件原件 / 历史版本 / 表格 PDF / 版本预览），页面与预览弹窗展示后端原文，不再只说「请求失败」 | `test_phase167_archive_bundle_layout.py`（17 例，含 archive 704 现场）；`test_phase100_member_scope_and_bundle.py::test_build_archive_bundle_zip_structure`（按新结构改向）；`phase167BlobDownloadErrors.spec.ts`（14 例） |
| [phase168-archive-card-actions.md](phase168-archive-card-actions.md) | 2026-10-20 | **档案级操作回到卡片**：下载 / 删除 / 恢复 / 永久删除从详情抽屉迁到 `ArchiveCompactRow` 的 `#actions`（教师端只给「已归档」）；文案只读后端能力位（`can_download` / `can_delete` / `delete_mode`），列表按页批量下发、无 N+1；抽屉删 `extraActions` / `extra-action`；下载 / 删除执行体抽成 `utils/archiveDownload.ts` / `utils/archiveDelete.ts` |
| [phase169-delete-review-view-archive.md](phase169-delete-review-view-archive.md) | 2026-10-20 | **删除审核弹窗补「查看档案」**（只改 `TaskCenterView`）：删除申请区块加一个入口，点开在**新标签页**打开 `/archives?archive_id=…&tab=content`（`router.resolve` 拼地址，不 `router.push`），审核弹窗与「通过 / 退回」状态原样保留；不把材料清单塞回弹窗。**不使用** `window.open(..., 'noopener,noreferrer')` —— 带 `noopener` 时返回值恒为 `null`，会让「被拦截」提示每次误报；改为 `opened.opener = null` |
| [phase171-archive-batch-configurator.md](phase171-archive-batch-configurator.md) | 2026-10-20 | **单教师维护档案批量配置器（V1）**：新增 `GET /maintenance/assignments/config-options`（一次下发 ~80 张表的六态快照，判据复用 `maintenance_dedupe`；`ARCHIVED`/`VOID` 可选开新周期，仓库层一次捞回候选避免 N+1）；`GET /assignments` 加 `maintenance_only` 只返回维护档案（排除 project-bound）；前端「新增配置」重做为**三栏**（主题导航 / 当前主题表 + 六态徽标 + 置灰原因（Phase 172 起界面只留四态） / 跨主题已选清单）+ 全局搜索 + 全选只勾可选 + 提交前预览 + 逐表 try/catch 提交与结果汇总；两个面板删除「必填」开关。**未部署** |
| [phase173-form-preview-and-pdf-binding.md](phase173-form-preview-and-pdf-binding.md) | 2026-10-21 | **表单结构 v2 与 PDF 模板绑定**：配置中心预览改人话（标题=表名、`表号 · 主题 · 普通类型说明` 一行、删字段标识/配置说明/必填、列「需要填写的内容」、`FormRenderer` 新增只读 `preview` 覆盖 6 种表型）；**提示语不再当字段名**（`options.ui_hint` + `pdf_label_mode=hidden`，清单 17 张 + 审计补出的表 55）；表 23/24 补齐毕业日期/主持人/时间/地点/参加人员/参加人数/讲评，表 26/28 补记录人/记录日期（v2）；`archive_form_version.layout_options` + `pdf_binding` 坐标填充 + `{{field:key}}` 段落占位；**模板填充失败丢弃模板重画合成版**，彻底去掉「原模板 + 合成页」。**未部署** |
| [phase174-simsun-unification.md](phase174-simsun-unification.md) | 2026-10-21 | **宋体统一整改**：容器装学校授权宋体（`backend/fonts/` 不入 Git，worker 阶段 `fc-cache` + 构建期 `fc-match` 断言，别名 `宋体→SimSun`）；新增 `docx_font.py` 写齐 `ascii/hAnsi/eastAsia/cs` 四件套并**删主题字体**、补扫**段落标记 `w:pPr/w:rPr`** 与新建 run；PDF 侧收成 `_save_docx_with_simsun` 单出口（合成/模板/附件清单/合并四条路径），代码块 Consolas→宋体，缓存前缀升 `v2`；模板新对象 `form-templates/{表号}/simsun/`（77/77 表离线审计通过，不覆盖 v1）；前端 `.tams-simsun` 作用域挂在填写页/渲染器/富文本正文/预览弹窗，`body` 仍雅黑。**未部署** |
| [phase175-self-maintenance-config.md](phase175-self-maintenance-config.md) | 2026-10-21 | **「我维护的档案」改单教师三栏配置器**：学院管理员与教研室管理员共用同一个组件、同一个弹窗，配置对象固定 `authStore.profile.id`（无教师选择、无配置对象下拉），组织范围仍由后端校验；从 `MaintenanceConfigPanel.vue` 抽出 `MaintenanceFormPicker.vue`（主题导航 / 四态徽标 / 跨主题搜索 / 全选只选可选行 / 已选清单）与 `useCurrentAcademicYear`；下线主题下拉、表格下拉、「不选表格 = 仅附件」与 `form_ids: []` 路径，至少一张表才能提交；新增提交前预览（按主题分组）与结果四态（created / skipped / blocked / failed）；学年只读当前学年、学期三档、截止留空按学期结束日。前端 tsc/eslint/vitest(1298)/build 全绿。**未部署** |
| [phase176-rich-text-and-pdf.md](phase176-rich-text-and-pdf.md) | 2026-10-21 | **富文本 → PDF 端到端整改**：①**P0** `_fill_placeholder_paragraph` 收到 `rich=True` 却当纯文本写 → 占位符路径改走 `_add_markdown()`（新增 `_BlockSinkAfter` 只往锚点之后追加块），HTML 源码不再进 PDF；②软换行归一：新增纯函数 `normalizeSoftLineBreaks()` + `SoftBreakNormalizer` 扩展，文本节点里的 `\n` → 空格、`hardBreak` / 代码块保留，进出双向生效；③工具栏：删「整段缩进」（`margin-left` 只留解析、不再产出），首行缩进改**增 / 减两颗按钮**（含边界置灰），对齐改下拉，行距保留下拉；④新增 `form_template_layout.py` 复制源 section 页面尺寸/边距 + 把 7.38–9.12in 的写死行高压到安全值改 `atLeast`（24 张高风险表：标题不再孤页）；⑤新增 `verify_pdf_layouts.py`（docx 层离线可跑 / PDF 层需 LibreOffice）；⑥缓存前缀 `v2 → v3`。**未部署** | `test_phase176_rich_pdf.py`（走查占位符富文本 + 页面布局 + 缓存前缀）；`phase176RichTextPdf.spec.ts`（软换行 + 工具栏新形态）；`RichTextEditor.spec.ts`（段落四维用例组按新载体重写） |
## 四、已被超越（推翻型 · 16 份）

这些文档的**部分口径已被后续 Phase 推翻**。读它们能知道「当时为什么这么决定」，但**不要拿它当行动依据** —— 每条都已指向替代文档。

| 文档 | 日期 | 内容 |
|---|---|---|
| [TAMS-整改方案.md](TAMS-整改方案.md) | 2026-09-30 | 整改输入（39 项清单）；抽核 6 项中 5 项已修，**请勿照单执行** |
| [TAMS-整改方案-对账表.md](TAMS-整改方案-对账表.md) | 2026-10-14 | **现行有效** · 39 项问题逐条核对（基准 commit 5fa5ec8）：20 项已修（51.3%）、1 项未修、12 项待核、3 项需人眼、4 项架构设计、1 项需授权 |
| [phase115-gate-measurement.md](phase115-gate-measurement.md) | 2026-10-14 | **现行有效 · 方案（未执行）** · B7 三数量法：用真实小活量三个数，判断 115/116 规模；预判「三数都好」→ 可显著缩小；三个数尚未实测 |
| [phase116-extension-unification.md](phase116-extension-unification.md) | 2026-10-14 | **现行有效 · 方案（未实施）** · 扩展名判据合一方案：三条上传路径的白名单判据清点 + 合一方案（小档/大档）+ 2 个待拍板口径问题 |
| [phase23-stage6-task-center.md](phase23-stage6-task-center.md) | 2026-09-30 | 任务中心与栏目解绑；其中「栏目解绑」经决策**不做** |
| [phase28-super-admin-portal.md](phase28-super-admin-portal.md) | 2026-10-03 | 超管端 6 项导航设计稿，已被 Phase 29 取代 |
| [phase36-project-archive.md](phase36-project-archive.md) | 2026-10-04 | 项目档案完善；§3.10–§3.13 与 Phase 37 重叠，以 Phase 37 为准 |
| [phase64-maintenance-archive-rework.md](phase64-maintenance-archive-rework.md) | 2026-10-06 | 维护档案口径部分已被 Phase 73 替换；§2.1 又被 Phase 78 变更 |
| [phase66-archive-detail-ia-rework.md](phase66-archive-detail-ia-rework.md) | 2026-10-06 | 档案详情 IA 拆分，已被 Phase 67 的 v2 取代 |
| [phase72-maintenance-material-model.md](phase72-maintenance-material-model.md) | 2026-10-06 | 相关小节已被 Phase 73 替换 |
| [phase75-maintenance-detail-v2.md](phase75-maintenance-detail-v2.md) | 2026-10-07 | §2.1「无改权限 → 「查看信息」只读弹窗」已被 **2026-10-13 用户裁决**推翻：**没有编辑权限就不给入口** |
| [phase78-archived-maintenance-visibility-and-amend.md](phase78-archived-maintenance-visibility-and-amend.md) | 2026-10-07 | §2.1 的 PROJECT 侧旧口径已被 Phase 109 推翻 |
| [phase82-project-archive-parity.md](phase82-project-archive-parity.md) | 2026-10-07 | 「协作人可读别人的表」已被 Phase 100 推翻 |
| [phase88-material-instance-link.md](phase88-material-instance-link.md) | 2026-10-07 | §2.1 已被 Phase 105 推翻；§2.6 已被 Phase 90 推翻 |
| [phase90-archive-delete-list-parity-review-diff.md](phase90-archive-delete-list-parity-review-diff.md) | 2026-10-07 | §2.7「跨院直通」已被 Phase 97 §3.7 推翻 |
| [phase92-backlog-fix.md](phase92-backlog-fix.md) | 2026-10-08 | §I.9 已被 Phase 97 §5.2 推翻；「手动上传」以定稿版为准 |
| [phase97-material-delete-review-and-consistency.md](phase97-material-delete-review-and-consistency.md) | 2026-10-08 | §3.5 两条例外已被 Phase 98 推翻 |
| [phase105-archive-planB-and-status-collapse.md](phase105-archive-planB-and-status-collapse.md) | 2026-10-13 | §三「并入展开行」已被 Phase 108 推翻 |
| [phase106-material-as-aggregation-root.md](phase106-material-as-aggregation-root.md) | 2026-10-13 | §1「展开行 = 四块」已被 Phase 108 推翻 |

### 注意型 ⚠️（4 处 · 单列一栏，**不计入上面 16 份**）

这些 ⚠️ 是**阅读提示**（命名撞车 / 实施顺序 / 下游另有真源），**不是**「原口径已被推翻」——
看它们**仍可照做**，只是别踩提示里的坑。故分栏登记，与推翻型**不混数**。

| 文档 | ⚠️ 位置 | 提示类型 |
|---|---|---|
| [phase71-archive-edit-flow-and-ia-rework.md](phase71-archive-edit-flow-and-ia-rework.md) | 顶部 | 命名撞车：`docs/` 下有两份 phase71，**是两件独立的事** |
| [phase71-maintenance-archive-editable-gate.md](phase71-maintenance-archive-editable-gate.md) | 顶部 | 同上（两份 phase71 互指说明） |
| [phase91b-supplement-confirm-modify-deadline.md](phase91b-supplement-confirm-modify-deadline.md) | 顶部 | 实施顺序：等 phase91 主实现落盘 + 门禁跑完再做本文 |
| [statistics.md](statistics.md) | 顶部 | 口径变更：统计以 `phase57-statistics-rework.md` 为准 |

## 五、历史存档（7 份）

当时的实施记录 / 复核结果 / 需求输入，不是「口径」。照它做不会出错，但它不描述现状。

| 文档 | 日期 | 内容 |
|---|---|---|
| [roadmap.md](roadmap.md) | 2026-09-29 | Phase 1–15 实施路线图（已完结；后续见 roadmap-110-117.md） |
| [phase23-整改-phase1.md](phase23-整改-phase1.md) | 2026-09-29 | Phase 23 整改 v3 第一阶段（落点已并入 stage2–stage7） |
| [phase34-review-delivery.md](phase34-review-delivery.md) | 2026-10-03 | Phase 34 审查 / 补稳 / 死代码清理交付记录 |
| [phase36-reform-requirements.md](phase36-reform-requirements.md) | 2026-10-04 | 《整改建议》需求正文（Phase 36 设计输入） |
| [form-phase22-closeout.md](form-phase22-closeout.md) | 2026-09-29 | Phase 22.6~22.10 特殊表能力与门禁收口记录 |
| [form-review-batch1.md](form-review-batch1.md) | 2026-09-29 | Phase 22.A-1 第一批人工复核结果（表 2~17） |
| [form-review-batch2-5.md](form-review-batch2-5.md) | 2026-09-29 | Phase 22.A-2~A-5 合并复核结果 |

## 六、待核（3 份）

依据不足，**不猜**。在核什么已写在各行；核完请回填状态并去掉本节。

| 文档 | 日期 | 内容 |
|---|---|---|
| [phase58-teacher-list-fixes.md](phase58-teacher-list-fixes.md) | 2026-10-05 | **待核**：全仓代码零 `Phase 58` 引用，落点需确认 |
| [phase71-archive-edit-flow-and-ia-rework.md](phase71-archive-edit-flow-and-ia-rework.md) | 2026-10-06 | **待核**：顶注写「未实施」，需确认是否已由 phase74–77 承接 |
| [phase85-config-capabilities-align.md](phase85-config-capabilities-align.md) | 2026-10-07 | **待核**：全仓代码零 `Phase 85` 引用，需确认是否已由 phase90 §2.6 承接 |

## 七、已知文档缺口

以下 Phase 在代码里有实现痕迹（注释引用），但 `docs/` 下**没有**对应文档：

`Phase 46` · `Phase 51` · `Phase 54` · `Phase 55` · `Phase 56` · `Phase 94` · `Phase 95` · `Phase 104`

（另有 `Phase 58` / `Phase 85` 有文档但代码零引用 —— 见 §六。）

## 八、当前实际计数（口径以代码为准）

各设计文档里的表数 / 权限数 / 端点数 / 用例数已随 Phase 推进漂移。**以代码为唯一真源**；
`database.md` §3、`api.md` §3、`rbac.md` §4 仍是各自领域的权威明细，但计数需按代码复核。

## 九、变更规则

- 新表、新权限、新 API、新路由：**实现前先更新 `docs/`**。
- 推翻既有口径时：在**被推翻文档顶部**加一行 `> ⚠️ 已被 Phase NNN 推翻，见 docs/xxx.md`，并在本页把它移到「已被超越」。
- 测试与文档必须与代码在**同一 Phase 内**更新。
- 本页由 Phase 110 重建；后续 Phase 收口时增量维护。

## 十、Decision Records（第三层 · 按主题 · 11 条）

`docs/` 原本只有两层，缺的正是**按主题**这一层：

| 层 | 组织维度 | 回答的问题 |
|---|---|---|
| `docs/phaseNN-*.md` | **按时间** | 「那一批做了什么」 |
| [当前口径.md](当前口径.md) | **按现状** | 「现在是什么」 |
| **[decisions/](decisions/README.md)** | **按主题** | 「这条规则**为什么**这样、和哪条旧约束**撞过**」 |

**只在「契约冲突」时写**（两个口径撞车、需要选一个）；日常功能决定归 phase 文档。
DR 的数量应随**「撞车」**增长、不随工作量增长 —— **目前 13 条（DR-001…DR-013），这不是欠账。**

| 编号 | 规则 | 守卫测试 |
|---|---|---|
| [DR-001](decisions/DR-001-material-delete-no-successor.md) | 删材料且**无接棒人** → **400 阻断**，不静默撤销配置 | `test_phase99_assignment_transfer_hotfix.py::test_transfer_without_successor_keeps_400_message` |
| [DR-002](decisions/DR-002-material-delete-owner-scope.md) | `material_delete_mode` **可**读 `responsible_user_id`，**只允许**用在「负责人不得删协作人材料」一处 | `test_phase99_delete_scope_and_review_state.py::test_material_delete_mode_owner_pair_is_item_based` |
| [DR-003](decisions/DR-003-replace-required-forms-contract.md) | `replace_required_forms` 两个未定义点**均已裁决**：重复 `form_id` → 400；409 文案必须带「表号 表名」 | `test_phase118b_replace_required_forms.py::test_replace_required_forms_rejects_duplicate_form_ids` |
| [DR-004](decisions/DR-004-rich-text-trailing-terminator.md) | 富文本字段值的**尾随段落终止符**往返后**不保留**；**段落之间的空行不得被吞**（真守卫 = 换行骨架不变） | `frontend/src/utils/tiptapRichText.roundtrip.spec.ts::连续 5 次往返`（+ 同文件 `::段与段之间的空行` / `::非空块数不减少` / `::换行骨架不变`） |
| [DR-005](decisions/DR-005-rich-text-redundant-blank-lines.md) | 富文本**正文里 ≥2 个连续空行**（原记「≥3 个连续换行」）—— 2026-10-14 裁决**单开**（不并入 DR-004）**且行为选 C 档：归一到 1 个空行**（合成口径 =《当前口径》§5.4） | `frontend/src/utils/tiptapRichText.roundtrip.spec.ts::阶梯全档`（+ 同文件 `::恰好 1 个空行` / `::归一是**幂等**的` / `::零影响证明`）；`::多余空行的折叠`（台账·成因快照） |
| [DR-006](decisions/DR-006-category-extensions-not-for-material-chain.md) | 栏目级 `archive_category.allowed_extensions` **不约束材料链**（材料附件 / 表单附件）—— 判据**只有一处来源** = 全局 `upload.allowed_extensions`（2026-10-14 用户裁决＝「有意隔离」；**项目档案主文件仍读栏目**） | `test_form_full_chain.py::test_material_whitelist_reads_global_config`（**硬标准**）；`frontend/src/phase88UploadEntry.spec.ts::扩展名白名单**前端不再持有**：组件里不得出现扩展名字面量（判据只来自后端下发）`（+ `::四个材料链调用点都传后端下发的清单`） |
| [DR-007](decisions/DR-007-admin-add-material-on-archived-archive.md) | `can_add_entry`（维护档案分支）状态判据 = 白名单 **`draft ∪ archived`** —— **管理员可为已归档维护档案补材料**（2026-10-16 用户裁决）；`void` / `submitted` / `rejected` 仍对所有人（含超管）拒，负责人仅 `draft`。**部分取代** Phase 98 §3.1；并**收窄** Phase 81 一处调用点（上传建材料首附件走无闸门 `register_entry_attachment`） | `test_phase126_admin_archived_add_material.py::test_archived_allows_all_three_admin_kinds`（+ `::test_upload_bypasses_phase81_archived_gate_for_admin`）；`test_phase98_assignment_item_integrity.py::test_can_add_entry_archived_allowed_for_admin` |
| [DR-008](decisions/DR-008-archive-artifact-rendered-view.md) | 归档件从「固定快照」改为「**按当前内容渲染的视图**」（读路径渲染 + Redis 24h 缓存 + 进程内并发闸 1）；提交/审核**不再产 PDF**，`archive_revision.pdf_version_id` 对新数据恒 `null`；留痕仍在 `content_json` | `test_phase129_render_on_demand.py::test_content_change_rerenders`（+ `::test_same_key_hits_cache` / `::test_concurrency_gate_limits_simultaneous_renders` / `::test_render_key_covers_all_inputs`） |
| [DR-009](decisions/DR-009-amend-new-material.md) | 归档后「修改中」的**本轮新增材料**（`maintenance_item.amend_round_id` = 当前轮锚点）= **视为修改**：可直接删（`draft_direct`，**矩阵之前的一条前置放行**、不改 Phase 97 矩阵）+ 放弃修改即撤销（硬删）；「建材料」也进「修改中」；「放弃修改」补全为三步（还原待删 / 撤新增 / 回滚内容）；**老材料（`amend_round_id IS NULL`）行为逐字不变** | `test_phase130_amend_new_material.py::test_a_new_material_deletable_directly`（+ `::test_d_discard_removes_new_materials` / `::test_d4_discard_rolls_back_amended_content` / `::test_i_amend_round_single_writer_invariant`）；`test_phase130_migration_structure.py::test_upgrade_adds_only_the_new_column` |
| [DR-010](decisions/DR-010-empty-reviewer-set-semantics.md) | 「审核人解析为空集」= **一律免审直通**（2026-10-17 修订）：任何层级、任何提交路径（`submit_archive` / `submit_amend` / `owner_submit_project`）空集都直接归档，**400 已全部废止**；`_review_exempt` 删除 | `test_phase135_review_scope.py::test_d1_resolve_reviewers_empty_for_terminal_levels`（+ `::test_d1_submit_archive_auto_approves_for_teacher_when_no_reviewer` / `::test_d1_level_of_college_admin_is_three`） |
| [DR-011](decisions/DR-011-close-means-discard.md) | **关闭 = 放弃，但确认框的 ✕ / Esc = 取消**（2026-10-17 裁决 = A；Phase 139 §12 收回「✕ = 放弃」）—— 抽屉 X / Esc 仍**弹**确认框（只负责**唤出**），确认框 ✕ / Esc = **取消**（不删、不关、取消导航），**只有按钮**（「放弃并离开」/「废弃本次修改」）才删 / 回滚；**反转** Phase 133 的「X·Esc = 继续」；「修改中」降为两按钮（取消 ⇒「继续修改」/ 确认 ⇒「废弃本次修改」）并移除「提交本次修改」（提交只走主按钮）；两框 `closeOnClickModal: false`；**离开页面 / 路由同样受此约束**（Phase 138：后退 / 点菜单走路由守卫、可**取消导航**且与关抽屉**共用同一个确认框**；F5 / 关标签页只**原生提示**，刷新后草稿仍在 = 已知差异） | `frontend/src/phase139ConfirmCloseMeansCancel.spec.ts::✕ / Esc 走` |
| [DR-012](decisions/DR-012-stale-draft-auto-cleanup.md) | 未提交的**手工草稿**：进「我的档案」即**物理删**（2026-10-17 裁决；**不做夜间兜底**、无阈值、零 UI）—— 只清**本人**（超管也不越权）+ **手动建档** + **从未提交**；**「修改中」（`review_kind=ARCHIVE_AMEND_DRAFT`）一律不清**；删除走 `_discard_draft_core`（唯一实现，Phase 96 的「放弃并离开」同一条链），审计记**本人名下**（`action=discard_draft_archive_auto` + `reason=on_list_load`）；单条失败保存点隔离 | `test_phase141_stale_draft_cleanup.py::test_discards_own_manual_draft`（+ 同文件 `::test_other_users_draft_is_skipped` / `::test_amend_draft_is_skipped_even_if_it_leaks_into_candidates`） |
| [DR-013](decisions/DR-013-delete-material-does-not-autosubmit.md) | 删材料**只登记待删、不自动送审**（2026-10-17 裁决；**推翻** Phase 102 §3.2）—— `review` 分支 `pending=True` / `submitted=False`，档案保持「修改中」；送审统一由详情页「提交修改并审核」一次性完成（免审档同样要点）；`_submit_material_delete_amend` 整体删除。连带修审核弹窗 0 行（`updated_at` 边界 `>` → `>=`，筛空退回全量） | `test_phase102_delete_amend_workflow.py::test_material_review_delete_only_registers_pending`（+ 同文件 `::test_material_review_delete_no_reviewer_still_waits_for_submit` / `::test_submit_material_delete_amend_removed`）；`test_phase90_delete_and_review_scope.py::test_instances_changed_since_uses_inclusive_bound`（+ 同文件 `::test_review_instances_falls_back_to_all_when_nothing_changed`） |

配套机制：`# cross-entity:` 标记（代码里标跨实体写入）+ `backend/scripts/_check_cross_entity.py`（校验格式 / 位置 / DR 绑定，并输出**标记数量**观察指标）。
**已裁决（2026-10-13）**：接棒成功时静默转移责任 → B 档告知不二次确认；删材料静默改协作人状态 → C 档可静默（**不改实现**，改《当前口径》§0.1）。见 [decisions/README.md](decisions/README.md) §8。
**已裁决（2026-10-14）**：Phase 114 富文本存储的**尾随段落终止符归一**（`"a\n"` → `"a"`）→ 转为 [DR-004](decisions/DR-004-rich-text-trailing-terminator.md)。
**已裁决（2026-10-14）**：富文本**正文里 ≥2 个连续空行** —— **单开** [DR-005](decisions/DR-005-rich-text-redundant-blank-lines.md)（**不并入** DR-004），**行为选 C 档：归一到 1 个空行**（`&nbsp;` 分支随之从根上消失；现有语料零影响，见该 DR「裁决补记①」）。
**已裁决（2026-10-14）**：栏目级扩展名白名单**不约束材料链** → 转为 [DR-006](decisions/DR-006-category-extensions-not-for-material-chain.md)（材料链判据**一处来源** = 全局 `upload.allowed_extensions`；**项目档案主文件仍读栏目**）。
**已裁决（2026-10-16）**：管理员可为**已归档维护档案**补材料 → 转为 [DR-007](decisions/DR-007-admin-add-material-on-archived-archive.md)（维护档案分支状态判据白名单 `draft ∪ archived`；`void` / `submitted` / `rejected` 仍全拒）。
**已裁决（2026-10-16）**：归档件从「固定快照」改为「**按当前内容渲染的视图**」→ 转为 [DR-008](decisions/DR-008-archive-artifact-rendered-view.md)（读路径渲染 + Redis 24h 缓存 + 进程内并发闸 1；提交/审核不再产 PDF，留痕仍在 `archive_revision.content_json`）。
**已裁决（2026-10-16）**：归档后「修改中」的**本轮新增材料** = 视为修改 → 转为 [DR-009](decisions/DR-009-amend-new-material.md)（可直接删 `draft_direct` + 放弃修改即撤销；`amend_round_id` 唯一写入口；**不改 Phase 97 矩阵**、老材料行为逐字不变）。
**已裁决（2026-10-16）**：「审核人解析为空集」的语义 = **按提交人层级分档** → 转为 [DR-010](decisions/DR-010-empty-reviewer-set-semantics.md)（超管／学院管理员空集 = 免审直通；教师／教研室管理员**首次提交**空集 = 400；`submit_amend` 与项目档案 B 通道两处同族闸门**保持**）。
**已裁决（2026-10-17）**：关闭确认框上的 X / Esc = 放弃 → 转为 [DR-011](decisions/DR-011-close-means-discard.md)（手工档 = 丢弃草稿并关闭；「修改中」= 废弃本轮修改并关闭；「修改中」确认框移除「提交本次修改」、提交只走主按钮；两框 `closeOnClickModal: false`；**Phase 139 收回「确认框 ✕ / Esc = 放弃」**：现为取消，只有按钮才删）。
**已裁决（2026-10-17）**：关浏览器 / 刷新留下的**未提交手工草稿** → 转为 [DR-012](decisions/DR-012-stale-draft-auto-cleanup.md)（**进「我的档案」即清**，只清本人 + 手动建档 + 从未提交；「修改中」不清；**不做夜间兜底**、无阈值、零 UI）。
