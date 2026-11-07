# Phase 52：《整改.docx》五项整改（2026-10-05）

> 需求源：`C:\Users\27560\Desktop\整改.docx`（正文 7 句 + 7 张截图）。
> 已与需求方确认三个方向：①去掉栏目、按主题选表；②学院统一用项目档案页签；③配置教师改**单选圆点**。
> 状态：已实施，**未部署**。无新迁移、无新权限码。

## 1. 主题与栏目是一个东西（图1）

- **上传档案弹窗**（ArchivesView）：
  - 在线填表（选表建档）：删掉栏目选择，**栏目随所选表格自动带出**（`onFormSelect` 写 `form.category_id`），
    界面显示只读「随所选表格自动带出」；表格列表不再用栏目收窄（只用主题过滤）。
  - 文件上传：没有主题概念，**保留栏目选择**（唯一例外）。
- **新增项目档案表单**（ProjectArchiveBoard）：表格模式栏目随第一张表带出（`toggleForm` / `submitCreate`），
  无表格模式仍需选栏目。

## 2. 超管自由修改、不用审核（图2）

- 后端 `submit_archive`：超管提交**不再受「仅草稿/已退回可提交」限制**——已归档/已作废档案被超管
  直接编辑后，提交免审即时生效（`auto_approved` 对超管恒真：状态保持 archived、`review_kind` 清空、
  `edit_pdf_dirty` 时同步新 PDF 版本）。`ensure_can_edit_archive` 原本已放行超管编辑归档件。
- 前端 ArchivesView：超管对归档/作废档案直接显示「编辑信息 / 编辑原表」；`canSubmitArchive`
  对超管放开 draft/rejected/archived/void 四态；超管**不再显示「申请修改」**（canRequestAmend 排除超管）。

## 3. 下载 .bin 修复（图2/3）

- **根因在前端**：`ArchivesView.onDownload` 硬编码 `saveBlob(blob, `${archive_no}.bin`)`——
  无论原文件是什么（本例 PNG），下载出来都叫 `.bin`。后端 `download_target` 本就返回
  `version.file_name`（原始文件名）并通过 Content-Disposition 下发。
- 修复：`downloadArchive()` 改为返回 `{ blob, fileName }`，文件名从 **Content-Disposition**
  解析（复用 `fileNameFromHeader`），头缺失时回退调用方缺省名；三处调用方
  （ArchivesView / TaskCenterView / TeacherArchiveTabs）同步更新，不再硬编码扩展名。
- **图片原件预览**：原 PNG 塞给 PDF 查看器只会渲染禁止图标。`onPreview / onPreviewVersion`
  按 `ticket.file_type` 判断，图片类型（png/jpg/jpeg/gif/webp/bmp）改用 `<img>` 图片预览区。

## 4. 学院不用「项目下发」界面（图4/5）

- **删除** TaskCenterView 的「项目下发」页签与 `ProjectDispatchPanel.vue`（含其 spec）；
  学院与教研室统一用「项目档案」页签的「新增项目档案」直建（图5 界面）。
- DashboardView「最近下发项目」卡片跳回 `?tab=projects`；旧 `?tab=dispatch` 深链落「项目档案」。
- 后端 `create_project` 的 `use_director` / `department_ids` 直发通道**保留不删**（已测、数据兼容），
  只是前端不再有入口。

## 5. 配置教师改单选圆点（图6/7）

- `MaintenanceConfigPanel`「配置教师」：搜索多选 + 全选 → **平铺本室成员的单选圆点**
  （`el-radio-group`，`pickedUserId` 单值），一次配一位教师；学院端仍先选教研室再列成员。
  新增维护档案弹窗里「配置教师」显示同步改单值；载荷 `user_ids=[一位]`。
- 范围：仅维护档案配置（图6 所指）；项目配置的协作人多选保持不变。

## 测试与门禁

- 后端：`submit_archive` 超管旁路为源码审查 + 既有 536 条回归（ruff 全绿、mypy 19 条历史欠债新增 0）。
- 前端：`business.spec.ts` 增下载文件名契约 2 条（Content-Disposition 解析 + 回退）；
  vue-tsc 0 / eslint 0 / vitest 23 files·125 / build 见门禁记录。
- 需真实库验证（部署后）：超管对归档件改完提交的端到端、下载头在 nginx 下的透传（同源，无需 CORS 暴露）。
