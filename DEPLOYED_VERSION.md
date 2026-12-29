# Deployed Version

## 表37 实例 263 清空（内容 + 已上传 PDF）（2026-12-23 16:59）

- 用户：「表格３７的内容有问题清空表格＋已经上传的ＰＤＦ」；选型「清空内容 + 删已上传 PDF（仅 263）」。
- `scripts/clear_form37_instance263.py --apply --actor 1`：
  - `archive_form_data`（id=104）content → `{"rows": []}`（180 行清除；键结构保留）；
  - `archive_form_attachment`（instance 263）20 个 col8 PDF 软删（deleted_at=now, deleted_by=1）；
  - `archive_revision`（archive_id=410，3 条）保留；其它表附件未动（91 个在用）。
- 脚本已同步：容器 `/app/scripts/` + 远端宿主 `/data/tams/backend/scripts/`。

## Phase 353：表37 佐证 PDF「同一个人连续几行共用一份合集」（2026-12-23，10.100.3.5）

- 用户口径：「上传的ＰＤＦ这是一个合集，同一个人连续的几行都共用一个ＰＤＦ作为佐证」（选型：上传后自动共享到同组行）。
- 前端（`dist-12231619`，入口 `index-Dy4GFwW3.js`，`FormRenderer-C6rVzYAZ.js` 含 `share_group_field`）：
  - `utils/fieldAttachment.ts` 新增 `shareGroupKeyOf` / `contiguousShareGroup` / `isSharedAttachment`；
  - `FormRenderer.vue` 读附件列 `options.share_group_field` 分组列：上传后把同一份
    `{attachment_id,file_name,file_size}` 引用复制给**同组连续行**；组内替换不传 `replace_attachment_id`
    （旧附件可能还被别的行引用）；删除 = 清整组引用、组外无人引用才调删除接口；
    首行显示「共用 N 行」角标，非首行只读展示首行那份、不给删除按钮。
- 后端（`form_field_attachment_service.py`，容器内已 cp 并 restart）：
  - 新增 `_shared_attachment_ids(session, instance_id)`：content 里被多处引用的 `attachment_id`；
  - `upload_pdf` 的 `replace_attachment_id`、`delete_attachment` 对被共享的附件**跳过软删**
    （`delete` 返回 `{"deleted": false, "shared": true}`）；保存归属校验 `collect_attachment_ids` 返回 set → 多行共享天然通过。
- 数据：`scripts/set_form37_share_group.py --apply` 给 T37 `col8.options` 补 `share_group_field="col7"` + note；
  `scripts/sync_form37_shared_evidence.py --apply` 把实例 263 第 2~8 行补成引用附件 137（原第 1 行刘跃娟组）；
  `scripts/fix_rev616_shared_evidence.py --apply` 把 revision 616 快照第 1~8 行同步成共享态。
- 测试：`frontend/src/phase353ShareGroupEvidence.spec.ts`（14 例）、
  `backend/tests/test_phase353_share_group_evidence.py`（4 例，容器内跑通）；全量前端 186 文件 / 1907 例通过；
  `vue-tsc --noEmit` 0；eslint 改动文件 0。

## 表37 听课登记与记录 增加「佐证内容」列（每行一份 PDF）（2026-12-23，10.100.3.5）

- 用户截图（T37 填报页，8 行重复表 7 列全文本）：「需要增加一个佐证功能，每个人每学期多行记录对应一个ＰＤＦ文件」。
- 改动：新脚本 `scripts/add_evidence_to_form37.py --apply`（幂等，dry-run 默认）——
  往 form 37（id=34）在用版本 version 29 追加 `archive_form_field`：
  `key=col8`、`label=佐证内容`、`field_type=attachment`、`required=false`、`sort_order=8`、
  `options={"accept":"application/pdf","max_mb":20,"note":"听课记录佐证，PDF 格式，每行一份"}`。
- 复用 Phase 241 佐证通道（按 field_type 通用，无需改代码）：`POST /archive-forms/instances/{id}/field-attachments`
  每行一格一份 PDF（替换软删旧行）、删除软删；归档 PDF 单元格显示文件名；
  `FormRenderer` 重复表 attachment 列自动出「上传 PDF / 文件名 / 删除」。
- 验证：`archive_form_field` version 29 共 8 列（col1..col7 text/number + col8 佐证内容 attachment）；
  实例 263 的 `GET /archive-forms/instances/263` 返回字段含 `col8 佐证内容 attachment`；
  脚本二次执行幂等显示「已有佐证列，无需改动」；新增 `tests/test_phase352_t37_evidence_column.py`（3 例）。
- 不改历史内容（已有 8 行记录原样）；存量实例无佐证列值，空。

## T39 教学任务书 停用（按「去掉当前的表39教学任务书」口径，2026-12-23）

- 用户截图（我的档案卡片 `T39 教学任务书`）：「去掉当前的表３９教学任务书」。
- 同 T18-4 先例：**停用栏目 T39**（`archive_category.status=0`）+ 表单本就不存在（T39 无在线表）→
  所有列表（我的档案 / 档案中心 / 工作台统计 / 档案检查）按停用栏目自动过滤，不再显示。
- 脚本 `scripts/t39_disable.py`：T39（id=51）status 1 → 0。
- 数据保留：5 份 T39 档案（138/230/317/412/507）+ 5 条材料（420/512/599/694/789）仍在库，未删；
  启用（status=1）即可恢复显示。
- 验证：张家兴（195）`/archives?responsible_user_id=195` 37 条不含 T39；`/maintenance/mine` 37 条不含 T39；
  T39 status=0。T38（教学任务书管理制度与任务书）保持启用。

## T40 同行专家评价制度 档案名改为「表39同行专家评价制度」（2026-12-23，10.100.3.5）

- 用户截图（我的档案卡片 `T40 同行专家评价制度`）：「名称改为表３９同行专家评价制度」。
- 口径（只改档案名 / 材料标题 / 栏目描述里的表号；栏目 code 与栏目名不动）：
  - 栏目 T40（id=52）下 5 份档案（139/231/318/413/508）`archive.name` →「表39同行专家评价制度」；
  - 对应 5 条维护项 `maintenance_item.title`（421/513/600/695/790）同步；
  - 栏目 `description` 的「对应纵表：表40」→「对应纵表：表39」；
  - 表单 `archive_form` form_no=T40 名称不动。
- 脚本 `scripts/rename_t40_archive.py`（幂等，dry-run 默认）已 `--apply`。
- 验证：库内 5 档案 + 5 材料标题均为「表39同行专家评价制度」；栏目 description 表号 39；状态不变。

## T47 毕业生工作表现信息反馈表 改为文件上传类型（2026-12-23，10.100.3.5）

- 用户口径：「表T08 毕业生工作表现信息反馈表改为文件上传类型」（T08 是表单编号，对应栏目 T47）。
- 改动（与 T32 先例一致）：
  - `app/core/category_entry_modes.py`：补录 `"T47": ("UPLOAD", False)`（原表无 T47 键）→
    counts 变 UPLOAD 28 / FORM 54 / AUTO 1 / evidence 17，共 83 项；
  - 新脚本 `scripts/change_t47_to_upload.py --apply`：栏目 T47(id=93) `entry_mode=FORM→UPLOAD`、
    `allowed_extensions=['.doc','.docx']`；4 份存量档案（147/326/421/516）`archive_mode` →
    `ATTACHMENT_ONLY`；
  - 新脚本 `scripts/change_t47_materials_to_file.py --apply`：4 条存量材料（429/608/703/798）
    `form_id: 110→NULL` / `form_instance_id: 93/205/266/327→NULL`（表单实例留档不删），
    材料清单出现「上传文件」入口；
  - 测试 `test_phase221_category_entry_modes.py`：82→83 项、分布 28/54/1、抽样加 T47。
- 表单 `archive_form` id=110（form_no=T08）保持 status=1（与 T32 改 UPLOAD 后的处理一致）。
- 验证：库内 T47 `entry_mode=UPLOAD` / allowed [".doc",".docx"]；4 档案 ATTACHMENT_ONLY；
  4 材料 form_id/form_instance_id 皆 NULL；counts 28/54/1/17；13/14 契约测试通过（1 条容器内无
  前端目录读 ConfigCenterView.vue 的老问题，非本次回归）。

## 修复「T29 仍标逾期」—— /maintenance/mine 回填材料 title（2026-12-23，10.100.3.5）

- 用户截图（2025-2026 学年，T29 已合并成 1 条但带「逾期」红标、截止 2026-08-31）：
  「为什么还标注已逾期」。
- 根因：上一轮前端按 `item.title` 识别「佐证材料」行、优先取正文材料，但后端
  `MaintenanceItemRead` **没有 title 字段**（`_item_read` 也没回填）→ 前端拿到的每个材料
  title 都是 undefined → 正文优先失效 → 又取到了佐证行（deadline 2026-08-31 → overdue）。
- 修复（后端 2 文件）：
  - `app/schemas/maintenance.py`：`MaintenanceItemRead` 增加 `title: str | None = None`；
  - `app/services/maintenance_chain_service.py`：`_item_read` 回填 `title=getattr(item, "title", None)`。
- 验证（负责人 194）：`/maintenance/mine` 现在返回 685「T29 教案书写制度及教案」（deadline 空、
  overdue False）+ 849「佐证材料」（deadline 2026-08-31、overdue True，带 title）；
  前端合并取正文 → 行截止「按学年周期」、无逾期红标。
- 部署：后端 `maintenance.py` / `maintenance_chain_service.py` cp + restart。

## 「我的档案」同一档案多条材料只出一行（2026-12-23，10.100.3.5）

- 用户截图（教师端「我的档案」2025-2026 学年）：「为什么有 2 条？当期档案不是只有一个吗」——
  同一份 `T29 教案书写制度及教案` 显示成 2 条（一条「截止：按学年周期」、一条「2026-08-31 逾期」）。
- 根因：T29 档案 403 下有两条材料（正文「T29 教案书写制度及教案」+ 佐证行「佐证材料」，后者 deadline
  2026-08-31）；`utils/myArchives.ts` 的 `buildMyArchiveRows` 按 `archive_id` 用 `Map` 只留**最后一条**
  材料挂到档案上，另一条被当「没有档案的材料」走 `buildFromItem` 又出一行 → 同一档案两条同名卡。
- 修复（`frontend/src/utils/myArchives.ts`）：按 `archive_id` **归组**——一条档案只出一行，组内所有
  材料记为已用（不再流入独立材料行）；代表材料优先取**正文材料**（标题不含「佐证」），
  逾期/截止按正文材料判断（不再随机取最后一条）。
- 类型：`frontend/src/api/maintenance.ts` `MaintenanceItem` 补 `title?: string | null`（后端已下发）。
- 测试：新增 `frontend/src/utils/myArchives.spec.ts`（3 例：多条材料只出一行 / 逾期按正文材料 /
  多材料 + 无档案材料各一行）；相关 spec（245/109/246/255）32 例通过；vue-tsc / eslint 0 错。
- 部署：`dist-12231445` → `index-BhYDmWMI.js`（`currentAcademicYear-BG2B8kxj.js` 含归组+正文优先代码）。
- 数据侧核对（未改数据）：陈函岐 T29 2025 学年 1 份（403，现状态 submitted，用户 14:38 提交）、
  2026 学年 1 份（308）；403 下材料 685（正文）+ 849（佐证）。页面刷新后应只剩 1 条。

## 佐证压缩包 100MB 真正生效（50MB 残留拦截修复）（2026-12-23，10.100.3.5）

- 用户反馈：「提示上传压缩包大小超过50M，上传压缩包大小限制改为100M」。
- 根因：上一轮只改了 `form_attachment_service.validate_evidence_upload`（100MB）与
  `upload_policy_service`（策略下发 100MB），但落库入口 `archive_entry_service.
  register_entry_attachment` 仍对所有材料统一调 `validate_upload`（全局白名单 + 50MB）——
  佐证行 60MB 压缩包在落库校验处被拒「文件超过大小上限（50MB）」。前端策略/预检已是 100MB。
- 修复：`register_entry_attachment` 按 `item.title == EVIDENCE_TITLE` 分流——
  佐证行走 `validate_evidence_upload`（zip/rar/7z + 100MB），其余材料仍走 `validate_upload`（50MB）。
- 测试：`tests/test_phase350_t29_evidence_archive.py` 加 `test_register_entry_attachment_uses_evidence_validator`
  （9 例本地通过）。
- 部署：后端 `archive_entry_service.py` cp + restart。
- 验证（负责人 2316820143）：佐证行 849 传 60MB zip → 200（`file_size=62914564`，revision_no=1）；
  101MB zip → 413「上传文件超过大小限制」；`.txt` → 400「佐证材料只接受压缩包（.7z/.rar/.zip）」；
  验证附件/版本/对象文件已删、entry_no 还原。

## 表29 教案/佐证上传提示 + 佐证行下载按钮（2026-12-23，10.100.3.5）

- 用户截图（档案 403 T29 材料清单）：「教案上传成功与否没有提示信息，也没有看到下载的按钮」。
- 根因（前端）：
  - 上传成功提示只有「已替换文件（生成 vN）」—— 不带文件名、易看漏；选择器未按策略设 accept
    （佐证行看不到只选压缩包的过滤）。
  - 佐证材料行：上传后下载按钮被上一轮「佐证行可编辑态隐藏下载」的守卫藏掉了（只剩「更换压缩包」）。
- 改动（`frontend/src/components/ArchiveEntryContent.vue`）：
  - `onReplaceFile` 成功提示：空行 →「上传成功：<文件名>（生成 vN）」，已有文件 →「已替换文件：<文件名>（生成 vN）」；
  - `triggerReplaceFile` 给原生 file input 设 `accept`（取后端下发的策略扩展名，佐证行=压缩包清单）；
  - 佐证行下载恢复：`v-if="canDownloadRow(row) && !isEmptyFileMaterial(row)"`（去掉证据行例外），
    与「更换压缩包」并存；操作列宽 420 → 480 容纳两按钮。
- 同步契约：`phase234ArchiveCenterReadonly.spec.ts` 下载条件断言更新（删掉证据行例外断言）。
- 测试：`vue-tsc` 通过、4 个相关 spec 46 例通过、eslint 0 错。
- 部署：`dist-12231426` → `index-DvHs_mNa.js`（`ArchiveDetailDrawer-J1ooiyPY.js` 含「上传成功」）。
- 验证（探针后已还原）：佐证行 849 传 `.txt` → 400「佐证材料只接受压缩包（.7z/.rar/.zip）」；
  传 zip → 200 `revision_no=1`；正文 685 传 docx → 200 `revision_no=2`；探针产生的附件/版本已删、
  685 旧附件 6 的 deleted_at 已恢复、entry_no 已还原。

## 停用栏目的存量档案「各个端」隐藏（2026-12-23，10.100.3.5）

- 用户截图（教师端「我的档案」仍显示 `T18-4 外聘教师任课情况`）：「还是能看到？」——
  T18-4 栏目/表单已停用（status=0），但 5 份存量档案仍在列表里。
- 口径（用户选型）：**全站列表/统计过滤停用栏目**（不改数据，不删档案）。
- 改动（后端 4 个文件）：
  - `app/repositories/maintenance_repository.py`：`item_page` 排除「所属档案的栏目停用」的材料项
    （经 `archive.category_id` 关联 `archive_category.status=1 and deleted_at is null`），
    孤儿材料（archive_id 为空）不拦 → 教师端「我的档案」(`/maintenance/mine`)、工作台 `my_summary` 同步隐藏；
  - `app/repositories/archive_repository.py`：`_apply_filters` 默认 `include_inactive_category=False`
    → 档案搜索/列表默认只含启用中栏目的档案；`archive_counts_by_responsible` 同口径；
  - `app/services/archive_service.py`：`search_archives` / `build_search_filters` 透传 `include_inactive_category`;
  - `app/services/archive_check_service.py`：检查统计分母 + 评分列表排除停用栏目档案；
  - `app/repositories/statistics_repository.py`：`_archive_conditions` 加同样过滤（工作台指标 / 统计页 / 缺失清单）。
- 验证（教师 2316820203 / 李子佳，以及超管）：
  - `/maintenance/mine` 46 → 44；`/archives?responsible_user_id=193` 46 → 44，均不再含 T18-4；
  - `/archives`（超管）464，不含外聘；`/archives/status-summary?year=2026` total 95；
  - `/archive-check/scores/statistics?year=2026` total 95（与列表同源）；
  - 直达详情仍可读（`/archives/296/entries` 200）—— 隐藏列表，不删数据。
  - 5 份 T18-4 档案（117/212/296/486/391）仍保留在库；启用栏目后可恢复显示（status=1）。
- 测试：`backend/tests/test_phase351_inactive_category_hidden.py`（5 例契约）。

## 表29 佐证压缩包上限 50MB → 100MB（2026-12-23，10.100.3.5）

- 用户口径：佐证压缩包「单文件上限为 100MB」（上传非压缩包仍 400 提示
  「佐证材料只接受压缩包（.7z/.rar/.zip）」不变）。
- 后端：
  - `form_attachment_service.EVIDENCE_MAX_BYTES = 100 * 1024 * 1024`（佐证专用；
    材料链其它文件仍 `MAX_ATTACHMENT_BYTES = 50MB`）；
  - `validate_evidence_upload()` 超限文案「文件超过大小上限（100MB）」；
  - `upload_policy_service.policy_for_purpose('evidence')` 返回
    `(['.7z','.rar','.zip'], 104857600)`；
  - 其它：`upload.max_file_size`（系统配置 100MB）/ nginx `client_max_body_size 120m` 不变，100MB 佐证可传。
- 前端：`utils/attachment.ts` `attachmentUploadError` 新增第 4 参 `maxBytes`（取上传策略
  `max_bytes`，缺省回退 50MB 常量）；`ArchiveEntryContent.vue` 预检传入
  `policy?.allowed_extensions` + `policy?.max_bytes`；契约 `phase88UploadEntry.spec.ts` 同步、
  `attachment.spec.ts` 加 3 例 100MB 用例。
- 测试：后端 `test_phase350_t29_evidence_archive.py` 加 `EVIDENCE_MAX_BYTES` 断言（8 例通过）；
  前端全量相关 spec 通过；vue-tsc / eslint 0 错。
- 部署：前端 `dist-12231205` → `index-YiesOpof.js`；后端 2 文件 cp + restart。
- 验证（负责人 2316820143）：`/uploads/policy?entry=material&purpose=evidence` →
  `max_bytes=104857600`；佐证行传 `.txt` 400（文案不变）、传 zip 200；验证数据已删。

## T02-2 档案名统一为「T02-2 教研室负责人」（2026-12-23，10.100.3.5）

- 用户口径：`T02-2 的档案名也统一改成「T02-2 教研室负责人」`；选型：**只改档案名 + 材料标题**，
  栏目名（仍「T02-2 教研室历届负责人」）与表单标题（仍「学院、教研室历届负责人」）不动。
- 新脚本 `scripts/rename_t02_2_archive.py`（幂等，dry-run 默认）：
  T02-2 栏目下 5 份档案 `archive.name` →「T02-2 教研室负责人」；
  对应 5 条维护项 `maintenance_item.title` 同步；已 `--apply` 提交（5 份档案 / 5 条材料）。
- 结果：档案 98/193/277/372/467、材料 380/475/559/654/749 均为「T02-2 教研室负责人」；
  栏目 T02-2 名称保持「T02-2 教研室历届负责人」不变；T02-1（107）仍「T02-1 院系历届负责人」。

## T02 两栏目改名（2026-12-23，10.100.3.5）

- 用户口径：「T02 院系、教研室历届负责人名称改为 T02-1 院系历届负责人；T02-1 学院负责人名称改为 T02-2 教研室历届负责人」；
  选型：**前缀严格对应**（前缀与 code 一致，只改名称、code 不动）。
- 线上执行 `scripts/rename_t02_leaders.py --apply`（幂等，dry-run 默认）：
  - 栏目 `T02-1`（id=107，原「学院负责人」）→ 名称「T02-1 院系历届负责人」；
  - 栏目 `T02-2`（id=11，原「院系、教研室历届负责人」，拆后名「教研室负责人」）→ 名称「T02-2 教研室历届负责人」；
  - 同步 10 份档案名（561-565 / 98/193/277/372/467）与 10 条维护项标题（843-847 / 380/475/559/654/749）为新栏目名；
  - 表单标题（archive_form.name「学院、教研室历届负责人」）保持不动。
- 同步脚本/种子：`scripts/seed_demo.py` T02-1/T02-2 名称、`scripts/split_t02_leaders.py`
  NEW_CATEGORY_NAME/KEEP_CATEGORY_NAME、`app/core/category_entry_modes.py` 注释、
  `tests/test_phase221_category_entry_modes.py` 注释。
- 说明：之前已向用户提过的 T02-2 旧名问题随本次一并对齐；库内 `code` 与 `form_no`
  的对应（T02-1→表单 112、T02-2→表单 12）未改。

## 表26 / 表28「时间」列改文本、不做格式校验（2026-12-23，10.100.3.5）

- 用户口径（截图：T04 集体备课记录 4 行全报「第 N 行「时间」必须是日期（YYYY-MM-DD）」）：
  「表26.28 不用时间格式了就是用文本显示，不检查格式了」。
- 根因：表 T04（Word 表 26 集体备课记录）/ T05（Word 表 28 教学法活动记录）的
  `date`「时间」列 `field_type=date` → 后端 `form_service._check_value` 做日期校验、
  前端 `FormRenderer.vue` 弹日期控件；之前只能靠放宽 `_normalize_date` 兜更多写法。
- 改动（改字段定义，唯一真源）：
  - 新脚本 `scripts/convert_t04_t05_date_to_text.py`（幂等，dry-run 默认）：
    T04/T05 活跃版本「时间」`date` → `text`，并清掉 `options.pattern/placeholder`；
  - `scripts/fix_form_t04_columns.py` / `fix_form_t05_columns.py` 的 TARGET `date` 列同步 `text`
    （以后重跑建列脚本不会又变回 date）。
  - 线上执行 `--apply`：T04 版本64 / T05 版本65 的 `date` 字段 → `text`（options=null）。
  - 效果：前后端都按 text 走（文本框、无格式校验、不归一日期），存量值照常显示。
  - 其它 `date` 字段（如 T02-1/2、T04/T05 以外）不受影响。
- 测试：`tests/test_form_date_normalization.py` 新增 `test_t04_t05_date_field_is_text_no_format_check`
  （文本列接受 `2025年11月28日（周五）下午` 等任意文本、不归一）；4 例全通过。
- 验证：负责人 194 打开实例 259（T04）`date` 字段为 text；把第 1 行改成
  `2025年11月28日（周五）下午` 保存 200（v8），读回一致；验证后已删除 v8 并还原实例内容
  （v7 为之前测试残留的 4 行，未动）。

## 表29 佐证材料（压缩包）材料行（2026-12-23，10.100.3.5）

- 用户口径：「表29 教案书写制度及教案，需要上传一个佐证，格式为压缩包」。
  选型：**加一条「佐证材料」材料行**（正文仍收 word，佐证行只收压缩包）。
- 后端：
  - `archive_entry_service`：`EVIDENCE_TITLE='佐证材料'` / `EVIDENCE_CATEGORY_CODE='T29'` /
    `EVIDENCE_EXTENSIONS={.zip,.rar,.7z}` / `ENTRY_PURPOSE_EVIDENCE='evidence'`；
    `validate_evidence_filename()`；`_entry_reads` 对佐证行下发 `entry_purpose='evidence'`；
    `replace_material_file` 对佐证行只收压缩包（先于权限/状态闸，给明确 400）；
    `ensure_evidence_material()` 幂等补行（只对 T29 生效，已有同名未作废行则跳过）。
  - 三条链接上：`archive_service.create_archive`（ATTACHMENT_ONLY 分支）、
    `upload_archive_entry_with_file`、`annual_task_service`（年度任务铺材料链）。
  - `form_attachment_service.EVIDENCE_EXTENSIONS` + `validate_evidence_upload()`；
    `upload_policy_service.policy_for_purpose()`；
    `GET /uploads/policy?entry=material&purpose=evidence` → `[.7z,.rar,.zip]` + 50MB。
  - `scripts/backfill_t29_evidence_rows.py`（幂等，dry-run 默认）：存量 5 份 T29 档案各补
    一行「佐证材料」（维护项 848-852，对应档案 498/403/308/129/221，归属人同各档案负责人）。
- 前端：`src/api/uploads.ts` 加 `purpose` 参数；`utils/uploadPolicy.ts` 的 `getUploadPolicy`
  支持 purpose（分开缓存）；`ArchiveEntryContent.vue`：`evidencePolicy` 预取、`isEvidenceRow`、
  `uploadPolicyFor(row)` 预检、佐证行已上传时显示「更换压缩包」（普通行仍无二次上传入口）、
  佐证行可编辑态隐藏「下载」（只读态仍可下载）。
- 测试：`backend/tests/test_phase350_t29_evidence_archive.py`（8 例）；前端契约同步
  `phase156PreviewUnification`（放行带 `isEvidenceRow` 前缀的更换入口）、`phase88UploadEntry`
  （预检第三参 `uploadPolicyFor(row)`）、`phase234ArchiveCenterReadonly`（下载条件追加证据行例外）。
- 部署：前端 `dist-12231210` → `index-OdF0SMZc.js`（`ArchiveDetailDrawer-UQtfAK3u.js` 含 `entry_purpose`）；
  后端 6 文件 cp + restart；回填 `backfill_t29_evidence_rows.py --apply` 新增 5 行。
- 验证（负责人 2316820143 / 194）：`GET /archives/308/entries` → 590 正文行 + 850「佐证材料」
  （`entry_purpose=evidence`）；`policy?purpose=evidence` 返回压缩包白名单；
  佐证行传 `.txt` → 400「佐证材料只接受压缩包（.7z/.rar/.zip）」；传 `教案佐证.zip` → 200
  + revision v1；验证数据已清理（附件 89/90、revision 583/587、entry_no 850 已还原）。
- 前端全量测试：184 文件 / 1890 例通过（vitest 偶发 EPERM 临时目录告警不影响结果）。

## 教师端补 T02-1「学院负责人」档案/维护项（2026-12-23，10.100.3.5）

- 用户截图：「教师端录入档案时只有一个 T02 院系、教研室历届负责人，看不到 2 个表」。
- 根因：T02 拆成 T02-1 学院负责人 + T02-2 教研室负责人 后，旧 T02 改号复用 T02-2
  （历史档案/维护项都在 T02-2），**T02-1 是全新栏目、没有任何历史档案与维护项** →
  教师端「我的档案」（`listMyMaintenanceItems`，来源 `maintenance_item`）只看到 T02-2 一条。
- `scripts/backfill_t02_1_archives.py`（幂等，dry-run→`--apply`）：按「每个学年 + 组织的
  T02-2 档案」为基准，若该 (year, department_id) 下没有 T02-1 档案，就调
  `archive_service.create_archive(form_id=112)` 补一份：
  档案名 `T02-1 学院负责人`、category=107、同 year/college/department、负责人同 T02-2、
  archive_type=PROJECT、archive_mode=FORM_AND_ATTACHMENT；`create_archive` 自带
  在线实例 + `maintenance_item` + OWNER 成员。
- 执行结果：新增 5 份 T02-1 档案（2024/2025/2026 各 1 + 2027 两份）及 5 条维护项
  （id 843-847）与 5 个表单实例（357-361）：
  | 学年 | 组织 | 负责人 | 档案 id | 维护项 |
  |---|---|---|---|---|
  | 2024 | 学院(1) | 176 贾哲 | 561 | 843 |
  | 2025 | 学院(1) | 193 李子佳 | 562 | 844 |
  | 2026 | 学院(1) | 193 李子佳 | 563 | 845 |
  | 2027 | 学院(1) | 176 贾哲 | 564 | 846 |
  | 2027 | 教研室2 | 170 刘跃娟 | 565 | 847 |
- 验证：教师 2316820203 登录 →「我的档案」2025-2026 学年同时显示
  「T02-1 学院负责人」与「T02 院系、教研室历届负责人」（T02-2 旧名，未改名）。

## 上传文件大小上限 20MB → 50MB（2026-12-23，10.100.3.5）

- 用户口径：「修改上传文件大小限制为 50M」。
- 改动（20MB 相关全部放宽到 50MB）：
  - `form_attachment_service.MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024`（材料/表单附件链），
    文案「文件超过大小上限（50MB）」；
  - `form_word_import_service.MAX_WORD_BYTES = 50 * 1024 * 1024`（上传 Word/PDF 导入）；
  - `frontend/src/utils/attachment.ts`：`ATTACHMENT_MAX_BYTES = 50 * 1024 * 1024`，
    预检文案「附件超过大小上限（50MB）」；
  - 相关注释同步（upload_policy_service / archive_entry_service / forms.ts）；
  - 测试同步：`test_form_full_chain.py`、`test_phase116_upload_policy.py`（50 * 1024 * 1024）、
    `frontend/src/utils/attachment.spec.ts`（50MB 文案）。
- 不动：`upload.max_file_size`（系统配置 100MB）与 `settings.MAX_FILE_SIZE`（100MB）—
  主档案文件链/amend 入口的上限保持 100MB；nginx `client_max_body_size 120m` 仍够。
- 验证：容器内 `MAX_ATTACHMENT_BYTES` / `MAX_WORD_BYTES` = 52428800、`validate_upload` 50MB 过、50MB+1 拒；
  `policy_for(material/attachment).max_bytes` = 52428800；前端产物含「附件超过大小上限（50MB）」。
  前端 `dist-12231135` → `index-CjXo1u07.js`；后端 4 文件 cp 并 restart。

## 表18-1「起止时间」格式放宽（2026-12-23，10.100.3.5）

- 用户截图：「表18-1 时间格式改为和上传文件一致」—— 5 行报
  「起止时间 格式不正确，格式：2020-09 至 2024-06（在任填「至今」，可只写年月）」，
  框里显示的值是 `2026.02-2026.` 这种。
- 根因：上传的「表18-1 教师任课情况」PDF 里「起止时间」列写作 `2025.08-2025.12` /
  `2026.02-2026.07`（**点号分隔年月、起止用 `-`**），而 `_PERIOD_PATTERN` 的 `_DATE_PART`
  只认 `-` 分隔（`\d{4}(-(...))`）→ 整表被拒。
- `form_field_constraints.py`：`_DATE_PART` 的年月/日期分隔符由 `-` 放宽为 `[-.]`
  （`-` 仍收、存量不变；`/` 仍拒）。影响「起止时间」「起止年月」同源 pattern 的 10 张表：
  14-1 / 18-1 / 21-2 / 3 / 4 / 5 / 6 / 7 / 79-1 / 8。
- 写库：容器内 `scripts/constrain_form_fields.py --apply`（10 个字段 options.pattern 更新）。
- 测试：`tests/test_form_field_constraints.py` 增加 `2025.08-2025.12` 等点号接受用例；
  `2020/09`、`1900000000`、`2020-13` 等仍拒。
- 验证：库里读出的 18-1 字段规格跑 `validate_content`：`2025.08-2025.12`、`2026.02-2026.07`
  通过，`1900000000` 仍报格式不正确；浏览器（负责 2316820203）打开实例 249 新增一行、
  起止时间填 `2026.02-2026.07` → 保存成功，`col6` 原样落库；测试行已删除恢复原状。
  后端 1 文件 cp 入容器并 restart。

## 表26/28「时间」日期校验再放宽（2026-12-23，10.100.3.5）

- 用户截图：「表26,28 时间格式错误，不能保存」—— 4 行全部报
  「第 N 行 「时间」必须是日期（YYYY-MM-DD）」，但框里显示的是 `2027-08-14` 这类值。
- 排查：线上日志 02:53~03:06 UTC 有一批 `instances/259/draft`（T04）与 `instances/249/draft`
  的 400；而 12-22 的 `_normalize_date` 只认 `-/ .` 分隔与 ISO，**不认**全角横线、
  中文年月日、无分隔、括号星期、JS `Date.toString()` 等写法，这些写法被整表拒掉。
  手输 `2027-08-14` 可保存（已验证 200），说明触发的值不是标准格式。
- `form_service._normalize_date` 再放宽（新增 `_DATE_SEPARATORS` / `_DATE_MONTH_NAMES`）：
  · 全角 / 长横线 / 中文年月日：`2027－08－14`、`2027—08—14`、`2027年08月14日`、`2027年8月`（补 1 日）；
  · 无分隔 `20270814`；带星期/括号后缀 `2027-08-14（周一）`、`2027-08-14星期一`；
  · JS `Date` 串：`Mon Aug 14 2027 00:00:00 GMT+0800 (中国标准时间)`、`Aug 14, 2027`。
  仍用 `dt.date(...)` 做真实日历校验（`2027-02-30`、`1900000000` 继续拒绝）。
- 测试：`tests/test_form_date_normalization.py` 增加 wide/chinese 形态用例。
- 验证（线上）：容器内 25 种写法全部按预期归一/拒绝；浏览器以档案 400 负责人身份打开实例 259，
  **上传 Word 导入**（时间列分别写 `2027年08月14日`、`2027－01－14`、`2027.07.15`、`2027-11-10（周三）`）
  → 导入后 4 行日期显示为标准值 → 保存成功，库里落成 `2027-08-14` / `2027-01-14` /
  `2027-07-15` / `2027-11-10`；随后把该实例数据恢复成测试前那 1 行。
  后端 1 文件 cp 入容器并 restart。

## T02 拆成 T02-1 学院负责人 + T02-2 教研室负责人（2026-12-23，10.100.3.5）

- 用户口径：「现有的 T02 学院负责人和教研室负责人，改为制作 2 个表：T02-1 学院负责人、
  T02-2 教研室负责人，表格标题还是和之前一样」。用户在选型里确认：
  **旧 T02 改号复用**（T02-2 占旧 T02 的 id=11 与 5 条历史档案），**表标题保持原样**。
- `scripts/split_t02_leaders.py`（幂等，dry-run→`--apply`）：
  - 旧栏目 id=11：`code T02 → T02-2`、`name「院系、教研室历届负责人」→「教研室负责人」`；
  - 旧表单 id=12：`form_no 2 → T02-2`，`name` 保持「学院、教研室历届负责人」；
    字段/版本/实例/已填内容不动；
  - 新建栏目 T02-1 学院负责人（id=107，同父 S1 基本建设）；
  - 新建表单 T02-1（id=112，form_no=T02-1，name=「学院、教研室历届负责人」），
    复刻旧表单 7 字段（序号/姓名/性别/出生年月/职称/职责/任职起止时间）。
- 其他配套：
  - `category_entry_modes.py`：`T02 → T02-1/T02-2`；`seed_demo.py`：T02 拆为 T02-1/T02-2；
    `seed_forms.py`：表号 `2` 保留 + 新增 `2-1`/`2-2`（同字段集）；
  - `templates/category/T02-1.docx`、`T02-2.docx`（复制 T02.docx）；T02.docx 保留（历史遗留）；
  - S1 栏目排序调整为 T01(0) → T02-1(1) → T02-2(2) → T03(3)；
  - 给 T02-1 复制一条年度要求（GLOBAL/FIXED/1，同旧 T02），使其能被学年任务下发；
  - 测试同步：`test_phase221`（82 项、27/54/1/17）、`test_phase222`（模板 82 份）、
    `test_forms_seed`（82 条）、`test_form_docx_source`（82 条）。
- 实测：配置中心显示「T02-1 学院负责人 → 表格 T02-1 学院、教研室历届负责人」「T02-2 教研室负责人 →
  表格 T02-2 学院、教研室历届负责人」；档案中心历史档案仍挂 T02-2 且内容可读；
  模板下载路径 T02-1/T02-2 都存在；年度任务叶栏目含 T02-1/T02-2。

## 隐藏表18-4（外聘教师任课情况）（2026-12-23，10.100.3.5）

- 用户口径：「隐藏表18-4，暂时不用」。
- 做法：走系统自带的「停用条目」/「停用表格」（软删，status=0，**不删数据**，可随时在
  「含已停用」里启用回来）：
  - `archive_category` id=30 `T18-4` 外聘教师任课情况 → `status=0`
  - `archive_form` id=27 `form_no=18-4` 外聘教师任课情况 → `status=0`
- 效果（已实测）：
  - 配置中心「表格配置」默认不显示 T18-4（搜 `T18-4` 也提示「没有匹配的表格」）；
  - 勾「含已停用」可见，带「已停用」标记 + 「启用」按钮，可一键恢复；
  - 学年任务不再下发该条目（`annual_task_service._leaf_categories` 只取 `status=1`）；
  - 档案中心「选表建档」下拉（`listForms({status:1})`）不再出现该表；
  - 历史档案保留：category_id=30 的 5 条 PROJECT 档案（id 117/212/296/391/486）仍可读。
- 说明：其余 T18-1/18-2/18-3 不受影响；`table_status` 停用不涉及数据删除，可逆。

## 表格分页条显示规则修正（2026-12-23，10.100.3.5）

- 用户反馈（两张截图）：「待我审核」15 条时「实现分页功能」；随后 61 条时「现在超过 20 条也没有显示分页？」。
- 根因：`TablePager` 旧规则 `visible = props.total > pageSize.value`（不满一页隐藏），
  且每页条数存在 localStorage（跨会话记住）—— 用户浏览器里记着 `100 条/页`，
  61 条被误判为不满一页 → 分页条消失（实测复现：localStorage 设 100 后 `.table-pager` 隐藏）。
- 修复（`TablePager.vue`）：`visible = props.total > 0` —— 有数据就渲染分页条，至少能看到
  「共 N 条」与「N 条/页」入口并随时切回 20 条/页；0 条才隐藏。
- 修复（`utils/tablePager.ts`）：每页条数持久化从 localStorage 改为 **sessionStorage**
  （同一标签页切表/刷新保持、重开浏览器回默认 20），并在初始化时清掉旧的 localStorage 键
  `tams:table-page-size`，让历史记住的 100 不再干扰。
- `TaskCenterView.vue`：去掉工具栏里重复的「共 N 条」计数（分页条已显示）。
- 测试同步：`phase264TablePagination.spec.ts`（分页条有数据即渲染 / 存储改 sessionStorage）、
  `phase255TeacherArchivePager.spec.ts`、`phase343PagerUnification.spec.ts`、
  `phase327ArchiveCheck.spec.ts`（默认排序改由 useServerTableSort 持有）。
- 线上实测：曾记 100 的浏览器刷新后 `localStorage=null`、分页条显示「共 61 条 20条/页 1 2 3 4」，
  第 2 页可翻；小数据表（学年 6 条）显示「共 6 条 20条/页 1」。
  前端 `dist-12230659` → `index-bnATx3ep.js`。
- 后续全量回归 3 个旧契约失败（与本轮新增排序按钮/文案冲突），已同步修正：
  `phase156PreviewUnification` / `phase240RemoveAddMaterialEntry`（「可重新上传文件」→「可上传文件」，
  Phase 161 禁止「重新上传」字样）、`phase92MemberStatusRelocate`（成员表纯展示断言放行
  排序箭头 `caret-wrapper` 与分页按钮）；`phase327ArchiveCheck` 默认排序断言改为 `useServerTableSort`。
  重新构建 `dist-12230708` → `index-BA4rLAaE.js`。

## 全站表格排序与搜索筛选（2026-12-23，10.100.3.5）

- 用户口径：「为现有的表格选择表格插件，实现排序，搜索筛选等功能，审核功能表格也是相同要求」；
  选型确认：**所有 el-table 页面** + **服务端排序** + **档案检查页与审批待办都要**。
- 表格插件选型：沿用 Element Plus 自带 `el-table` 的 `sortable="custom"` + `@sort-change`，
  不引第三方库（避免与现有 20 行分页 / 编辑态 / 佐证列耦合）；新增 composable
  `frontend/src/composables/useTableSort.ts`（`useServerTableSort` / `useClientTableSort` /
  `filterRowsByKeyword` / `orderFromElement`），按数据源分两类：
  - **服务端分页**（档案检查 / 人员 / 日志 / 统计教师）→ 排序写 `sort_by`/`sort_order` 重查，
    绝不「只排当前 20 行」；
  - **前端全量**（审批待办 / 审核授权 / 评级统计 / 材料清单 / 学年 / 角色 / 组织 / 配置等）→
    对全量行排序/筛选后再交给 `slicePage` 切片。
- 后端排序白名单（禁止字符串拼 ORDER BY）：
  - `archive_repository.py`：`SORTABLE_COLUMNS` 扩 `responsible_name` / `department_name` /
    `check_level`，配 `_SORT_JOINS` 条件性 `outerjoin`（`sys_user` / `department` /
    `archive_check_score`），无关联档案不被过滤；`archives.py` 端点原已透传 `sort_by`/`sort_order`。
  - `user_repository.py` `SORTABLE_USER_COLUMNS` + `user_service.py` + `users.py`：
    `real_name`/`username`/`employee_no`/`status`/`created_at`/`last_login_at`。
  - `log_repository.py` `SORTABLE_OPERATION_COLUMNS` / `SORTABLE_LOGIN_COLUMNS` +
    `log_service.py` + `logs.py`：操作日志与登录日志双表。
  - `maintenance_stats_service.py` `teacher_rows` + `statistics.py`：聚合列排序白名单。
- 前端接入 17 个视图/组件（含审核检查 `ArchiveCheckView`、待我审核 `TaskCenterView`、
  审核授权 `ReviewGrantsView`、评级统计 `ArchiveCheckStatsView`、材料清单 `ArchiveEntryContent`、
  用户 / 日志 / 统计 / 学年 / 角色 / 组织 / 系统配置 / 配置中心 / 部门进展 / 成员与历史 / 材料清单等），
  同时补关键字搜索筛选入口。
- 测试：`frontend/src/useTableSort.spec.ts`（5 例）+ `frontend/src/phase348TableSort.spec.ts`（18 例源码契约）
  全通过；`npx vue-tsc --noEmit` 通过；`backend/tests/test_phase348_archive_sort.py` 锁定白名单与 JOIN SQL。
- 线上实测：档案检查页 `sort_by=responsible_name`、`sort_by=check_level` 均 200，关键字「发展史」95→1；
  审核授权表排序（白雪峰↔朱江）与搜索（7→0）通过；日志 `sort_by=created_at` 200；
  人员 `sort_by=employee_no` 200。
  前端 `dist-12230631` → `index-DMR4gd_C.js`；后端 9 文件 cp 入容器并 restart。

## 表34（T34 教师授课质量调查表）删除已上传内容（2026-12-22，10.100.3.5）

- 用户截图：T34 档案点「删除」报「该档案只剩一份材料，不能删除；如需清空，请删除整个档案」。
  仅附件型（ATTACHMENT_ONLY）档案天生只有一份文件材料，Phase 95 §4「至少留 1 份材料」把它挡住了，
  用户想要的是**清掉已上传文件**再重新上传。
- `archive_entry_service.delete_maintenance_material`：新增分支 —— 当 `_is_last_live_material`
  （档案只剩这一条未作废材料）且 `_clear_last_file_material` 判定为「仅附件型 + 文件材料
  （form_id IS NULL）」时，**不删材料行**，改为软删其名下 `archive_form_attachment`
  （`deleted_at`）并返回 `cleared: true`；在线表格材料仍按原口径 400。
- 前端 `ArchiveEntryContent.vue` 识别 `cleared` → 提示「已清空该材料的上传内容，可重新上传文件」；
  `api/archiveEntries.ts` 类型补 `cleared?`。
- 验证：负责人 2316820143 打开 T34 档案 407 → 材料清单点「删除」→ 确认 → 提示成功，
  附件 9 的 `deleted_at` 置位、材料 689 保留且行内出现「上传文件」按钮（截图见验证记录）；
  测试后已把附件 9 的 `deleted_at` 清回 NULL，档案恢复原状。
  前端 `dist-12221929` → `index-DqUxGqLg.js`；后端镜像重建切换。

## 表52（T09 考试记录）「时间」格式校验放宽（2026-12-22，10.100.3.5）

- 用户截图：T09 保存弹「第 N 行 「时间」格式不正确，格式：2026-05-11 15:30-17:00（日期 + 起止时间）…」。
- 根因：T09 的「时间」字段 pattern 只接受 `HH:MM`，老师手输带秒的 `15:30-17:00:00` 或全角冒号等会被整表拒绝。
  且 T09 字段 label 是「时间」而非「考试时间」，`constrain_form_fields.py` 按 label 匹配不到，改真源也不会自动更新库。
- `form_field_constraints.py` 放宽 `_EXAM_DATETIME_PATTERN`：允许首尾空白、时间带秒（`:SS` 可选）、
  全角冒号「：」与波浪线「～」分隔符、末尾括号说明（如「（理论）」）；`2026-13-01`、`25:00` 仍拒绝。
- `scripts/update_t09_time_pattern.py`（幂等）把新 pattern 写到 version=102 / exam_date 字段并落库。
- 验证：库内新 pattern 测试 5 种写法全通过；负责人账号在实例 267 填入 `2026-05-11 15:30-17:00:00` 保存成功；
  测试值已改回原 `2026-05-11 15:30-17:00`。后端镜像重建并切换。

## 表23 / 表24 增加「佐证内容」列（2026-12-22，10.100.3.5）

- 用户口径：「表23，表24需要佐证材料列」。
  表23 → `T23 新教师试讲记录` → 表单 `T02`（form_id=69 / version=62）；表24 → `T24 新内容试讲记录` → 表单 `T03`（version=63）。
- T03 已有 `evidence`「佐证内容」attachment（复核跳过）；T02 原 5 字段（序号/姓名/时间/地点/试讲内容）无佐证列。
- `backend/scripts/add_evidence_to_t02_t03.py`（幂等，dry-run→`--apply`）给 T02 追加
  `evidence`「佐证内容」attachment（required=False，sort=6）；5 个实例中 1 个有内容（2025 学年），旧内容未动。
- 验证：库内 T02 6 字段；线上 instance 257 列头出现「佐证内容」；T03 instance 258 佐证列正常（已有附件显示文件名、空行「上传 PDF」）。
  截图 `tmp/t02-evidence-20261222.png`、`tmp/t02-t03-evidence-20261222.png`。前端无需重建。

## T32 教师授课通知记录改为「文件上传」类型（2026-12-22，10.100.3.5）

- 用户口径：「表32改为直接上传的文件类型」。
- `app/core/category_entry_modes.py`：`"T32": ("FORM", False)` → `("UPLOAD", False)`（唯一真源同步改）。
- `scripts/change_t32_to_upload.py`（幂等，dry-run→`--apply`）：
  · `archive_category`（code=T32）`entry_mode='UPLOAD'`、`allowed_extensions=['.doc','.docx']`；
  · 该栏目 5 份存量档案 `archive_mode` → `ATTACHMENT_ONLY`（131/223/310/405/500）。
- 存量材料仍是绑定表单 32 的在线表格材料（`form_id=32 / form_instance_id` 非空），材料清单没有「上传文件」入口；
  `scripts/change_t32_materials_to_file.py`（幂等）把这 5 条 `maintenance_item` 的 `form_id` /
  `form_instance_id` 置 NULL，改成「文件材料」（历史实例/数据保留不删）。
- 验证：T32 栏目 `entry_mode=UPLOAD`、5 份档案 `archive_mode=ATTACHMENT_ONLY`、5 条材料
  `form_id=NULL / form_instance_id=NULL`；以负责人 2316820143 打开档案 310 材料清单，行内出现「上传文件」按钮；
  截图 `tmp/t32-upload-file-20261222.png`。前端无需重建；后端镜像已重建切换。

## T04 集体备课「时间」保存报错修复（2026-12-22，10.100.3.5）

- 用户截图：表26 集体备课记录（T04）保存时弹「第 1 行 「时间」必须是日期（YYYY-MM-DD）…第 5 行」。
- 根因：`date` 字段校验用 `dt.date.fromisoformat(str(value))`，前端日期控件在手输 / 粘贴 /
  浏览器回填时可能传出 `2027-3-30`、`2027/03/30`、`2027-03-30 `（尾随空格）、
  `2027-03-30T00:00:00+08:00` 等写法 —— 界面上看着是合法日期，后端却整张表拒掉。
- `form_service.py`：
  · 新增 `_normalize_date()`：去空白、取 `T`/空格前日期段、接受 `- / .` 分隔的
    `YYYY-M-D`、按真实日历校验（`2027-02-30` 拒绝）；
  · `_check_value()` 的 date 分支改用它；
  · 新增 `normalize_date_fields()`：保存草稿通过校验后把日期统一成 `YYYY-MM-DD` 再落库。
  落库形态统一，避免下次回显日期控件认不出。
  新增 `tests/test_form_date_normalization.py`（2 例）。
- 验证：容器内直接测 7 种写法（4 种非标准全部通过并归一为 `2027-03-30`，`1900000000` 仍被拒）；
  以档案负责人 2316820143 在 T04 实例 198 上填 `2025/09/03` → 保存成功，库里落成 `2025-09-03`；
  测试行已清理（该实例恢复无数据）。后端镜像重建并切换。

## PDF 导入修复：表18-1 教师任课情况只加载部分行（2026-12-22，10.100.3.5）

- 用户上传「表18-1教师任课情况(本科)-2025-2026学年（25-26-2 25-26-1倒序合并）.pdf」（14 页、175 行）+ 截图：
  导入后只加载了少量行。根因：该 PDF 由 Word 转换，每页主表把 8 个逻辑列拆成 16~22 个物理子列
  （中心列 + 两侧空壳列，且各页列数不一），表头分两行（「序/号」「起止时/间」），单元格跨行续写；
  旧解析按单行表头 + 单行数据切，只匹配到 4 列（姓名/课程/职称/对象），产出 360 行、多数为空。
- `form_word_import_service.py` 修复（Word 导入不变，PDF 生效）：
  · `_column_groups_from()` 按「互斥性」归并物理列：整列为空的列丢弃；与上一个逻辑列主列
    **没有任何一行同时有值** → 视为同一逻辑列的续行子列，否则新开一列；
  · 逐表本地算列块（不跨页复用），各页排版差异互不影响；
  · `_merge_header_rows()` 把跨多行的表头区（<=3 行）按列拼成一行逻辑表头；
  · `_merge_wrapped_rows()` 把没有序号/首列值的续行并入上一行同名字段。
- 验证：解析结果 175 行 × 8 列全匹配（无未匹配列、无缺失字段，无空行）；
  浏览器上传弹窗「解析到 175 行」「匹配列：序号、姓名、课程、职称、对象、起止时间、学时（理论/实验）、授课形式」；
  替换后表格「共 175 行」，首行 艾伯 / 生物芯片与高通量测序技术 / 助理研究员…正确；未保存（刷新后共 0 行）。
  截图 `tmp/form18-1-pdf-import-20261222.png`。后端镜像已重建并切换（`up -d backend worker beat`）。
  注：修改容器内文件后需 `docker compose restart backend` 才生效（热改文件不会自动加载）。

## 表14-1「教师在岗培训和进修情况」增加佐证内容列（2026-12-22，10.100.3.5）

- 用户「表13 增加佐证功能」：系统 `archive_form` 无 T13（教师培养情况栏目为 ATTACHMENT_ONLY 纯附件归档）；
  与「13 教师培养情况」对应的可填报重复表是 **14-1 教师在岗培训和进修情况**（form_id=22 / version=17）。
- `backend/scripts/add_evidence_to_form14_1.py`（幂等，dry-run→`--apply`）追加
  `evidence`「佐证内容」attachment（required=False，sort=7）；5 个实例中 1 个有内容（2025 学年），内容未改。
  `seed_forms.py` 的 "14-1" 定义同步追加该字段。
- 验证：只读 instance 246 末列「佐证内容」显示「—」；可编辑 instance 73 新增一行后末列有「上传 PDF」按钮；
  截图/测试行未保存（共 0 行）。前端无需重建。

## 批量补佐证列 + 表69 Word 上传验证（2026-12-22，10.100.3.5）

- 用户「表格7,8,9,10需要佐证列」「表24增加佐证功能」「表23增加佐证功能」：
  7/8/9/10 与 T03（表24）此前已加 `evidence`「佐证内容」attachment，复核均在库。
- 「表26 集体备课记录」「表28 教学法活动记录」截图要求加佐证：`add_evidence_to_zc_t03_t05.py`
  给 T04（version=64）、T05（version=65）各追加 `evidence`「佐证内容」attachment sort=6
  （T03 已有则跳过）；5 个实例均无内容。线上 instance 259/260 列头「佐证内容」已出现。
- 「表69 使用教材需要实现通过 word 上传内容」：69 是 repeating，通用「上传 Word 导入 / 上传 PDF 导入」
  按钮已存在；用 2 行样例 Word 实测：解析 2 行、9 列匹配（佐证内容为空属正常提示），追加后 23 行，
  未保存已刷新丢弃（回到 21 行）。样例 `tmp/t69_sample.docx`。
- 「表13 增加佐证功能」：系统 `archive_form` 仅 64 张（无 13/23/24 表号；T13 教师培养情况为
  ATTACHMENT_ONLY 附件型归档，没有表单可挂佐证列），待与用户确认具体指代表单。
- 前端无需重建；后端镜像已切换至含 pdfplumber 的新镜像（`up -d backend worker beat`）。

## 重复表导入同时支持 PDF（2026-12-22，10.100.3.5）

- 用户要求：现有「上传 Word 填表」同时支持上传 PDF 填表。
- 后端 `form_word_import_service.py` 重构出共享 `_parse_tables()`，新增 `parse_pdf_rows()`：
  `pdfplumber` 提取文字版 PDF 表格（带框线；跨页表头自动跳过并合并数据），表头按字段 label 匹配
  （去空白/星号/全半角括号）；单元格多行智能拼接（中文/日期直接拼，英文词间补空格）。
  扫描件/无框线 PDF 返回可读 400 提示。
- 新增端点 `POST /archive-forms/instances/{instance_id}/import-pdf`（与 import-word 同口径：只解析不写库、要求可编辑）。
  `requirements.txt` 增加 `pdfplumber>=0.11,<0.12`。
- 前端 `api/forms.ts` 新增 `importPdfRows()`；`FormFillView.vue` 在行表上方增加「上传 PDF 导入」按钮与
  `.pdf` 隐藏 input，复用同一确认弹窗（标题/未匹配文案按来源显示「Word」或「PDF」），追加/替换逻辑不变。
- 验证：用带框线样例 PDF（T09 表头 6 列 + 2 行）实测：弹窗「从 PDF 导入」解析 2 行、6 列全匹配；
  追加后共 4 行，时间 `2026-05-11 15:30-17:00`、地点/年级/监考教师正确；未保存，刷新后回到 2 行。
  前端 `dist-12220956` → `index-CXyiUpWI.js` 已部署。后端镜像因新增依赖重装 LibreOffice 层耗时较长，
  期间已把代码 + pdfplumber 装入运行容器并重启生效；镜像构建完成后切换。

## 表5「历届学科带头人」增加佐证列 + T02 标题复核（2026-12-22，10.100.3.5）

- 用户截图：T02 新教师试讲记录（左）vs Word 表23（右），要求检查列标题是否一致 —— 查库与线上页面均为
  序号 / 姓名 / 时间 / 地点 / 试讲内容，与 Word 完全一致，无需修改；截图是旧缓存页（Ctrl+F5）。
- 用户截图：归档「T05 历届学科带头人」（系统 form_no=5 / name=历届学科带头人）有「佐证」文件夹，要求无佐证则增加。
  查库 form_id=15 / version=10 原有 9 字段（序号/姓名/性别/起止年月/最后学历/毕业学校/职称/社会职务/省及国家学术地位），
  无 attachment 字段。
- `backend/scripts/add_evidence_to_form5.py`（幂等，dry-run→`--apply`）追加
  `evidence`「佐证内容」attachment（required=False，sort=10）；5 个实例中 2 个有内容，旧内容未动。
  `seed_forms.py` "5" 单独使用 `_LEADER_FIELDS + evidence`（表4/6 不变）。
- 验证：只读 instance 238 末列「佐证内容」显示「—」；可编辑 instance 65 末列有「上传 PDF」按钮；共 1 行。
  前端无需重建。

## 单账号单终端登录（2026-12-22，10.100.3.5）

- 用户口径：「当前用户只能一个终端登录，不能同时登录」；选型确认：**新登录挤掉旧登录**。
- 方案：Access Token 增加 `sid` 会话声明；Redis `tams:login:session:{user_id}` 保存当前有效 sid，
  `tams:login:refresh:{jti}` 记录 Refresh jti → sid 映射。新登录覆盖 sid → 旧 Access Token 立即 401；
  旧 Refresh 同时被撤销，无法续命。Refresh 轮换沿用同一 sid（同终端多标签不互踢）。
  Redis 不可用时放行（fail open），上线前无 sid 的旧令牌等自然过期。
- 改动文件：`app/core/errors.py`（新增 `SESSION_REPLACED=40106`）、`app/core/security.py`、`app/core/auth.py`、
  `app/core/session_store.py`（新增）、`app/services/auth_service.py`；新增 `tests/test_single_session.py`。
  前端：`utils/error-message.ts`、`api/http.ts`（40106 不再刷新，专属文案）、`api/authSession.ts`（40106 以 `replaced` 结束会话）、
  `main.ts`（专属提示）、对应两个 spec 新增用例。
- 验证：vue-tsc 通过；http.spec 15 例、authSession.spec 16 例通过；容器内 py_compile + token sid 往返通过。
  实测两个独立浏览器同时用 GM 登录：第二个登录后第一个访问业务页即被踢回登录页，第二个可正常使用；
  Redis 中只有一个 `tams:login:session:34`。
- 部署：后端镜像重建并 up -d backend/worker/beat；前端 `dist-12220832` → `index-DoOp9RH6.js`，
  重建 frontend 镜像并 reload nginx。旧 dist 备份 `dist.old`。

## 院系管理员可见表格统一分页（2026-12-22，10.100.3.5）

- 用户要求「院系管理员账号下所有以表格形式呈现内容的都增加分页功能」。
  梳理 MENU_MATRIX：学院管理员可见 统计分析 / 评级统计 / 项目管理 / 档案中心 / 人员与组织 / 表格配置；
  原有档案中心、人员、日志、通知、配置中心主表、填报页已有 `TablePager`，本轮补齐其余列表表。
- 新增 `frontend/src/composables/usePagedRows.ts`：复用 `useTablePageSize` + `slicePage` + `clampPage`，
  每个表各自持有页码，默认 20 行、可选 20/50/100，数据变化后自动夹回合法页。
- 补分页的表格：统计分析维度表/缺失清单、评级统计两张表、待我审核、学院项目面板
  （部门总表 / 展开档案表 / 发布结果 / 发布预览）、本院及下级教研室表、档案概览成员表、
  历史记录展开组版本表、岗位配置表、学年表、角色表、审核授权表、配置中心字段预览/编辑表。
  编辑类表格把 `$index` 删除改为 `indexOf(row)`，避免分页后删错行。
- 前端类型检查通过；相关 60 个 spec / 761 例全部通过；新增 `phase347CollegeAdminPaging.spec.ts` 源码契约 2 例通过。
  产物 `dist-12220759` → `index-BKWFQs9t.js`，服务器替换 dist、重建 frontend 镜像、reload nginx。
  以学院管理员 079059 逐页复核，页面与原有分页（统计 47 条 / 待审 48 条 / 档案 95 条 / 人员 26 条）均正常。
  旧 dist 备份 `/data/tams/frontend/dist.old`。后端/数据库未改。

## 表21-2 增加「佐证内容」列（2026-12-22，10.100.3.5）

- 用户截图（归档详情中的 T21-2 大学生创新基地科研项目 + 公示 PDF）问「这个有佐证列吗？没有加上」。
  库中确认 form_id=31 / version=26 原 6 字段（序号/科研项目名称/指导教师/学生名单/起止时间/学时数）无佐证列。
- `backend/scripts/add_evidence_to_form21_2.py`（幂等，dry-run→`--apply`）追加
  `evidence`「佐证内容」`attachment`（required=False，sort=7；每行一格 PDF，前端上传入口通用，options 留空）。
  4 个实例中 1 个已有内容，内容未改。`seed_forms.py` 的 "21-2" 定义同步追加该字段。
- 验证：库内 7 字段；只读实例 256 末列显示「—」，可编辑实例 195 新增一行后末列出现「上传 PDF」按钮；
  截图 `tmp/form21-2-evidence-20261222.png`。测试行未保存，刷新后回到「共 0 行」。前端无需重建。

## 表52 / T09 时间字段复核与 nginx 上游刷新（2026-12-22，10.100.3.5）

- 用户截图询问表52「时间」是否已改：Word 为 `2026-05-11 15:30-17:00`，系统旧缓存页仍显示旧列。
- 库中确认 12-21 的改动仍在：`exam_date` label「时间」`text` + 日期/起止时间 pattern + placeholder；
  列头已为 序号/课程/时间/地点/年级/监考教师；**存量 2 行内容仍是纯日期 `2026-05-11`**（未改数据、未改 Word 原件）。
- 复核中登录 API 报 502：nginx 缓存了重建前的 backend IP；`docker compose exec nginx nginx -s reload` 恢复。
  浏览器复核 instance 267 正常显示新列头与时间输入框；截图 `tmp/t09-time-check-20261222.png`。

## 表21-1「实验（实习）项目」Word 导入验证与表头兼容增强（2026-12-22，10.100.3.5）

- 用户截图：表21-1（form_id=30 / version=25 / form_type=`semester_table`）希望「通过上传 Word 文件录入内容」。
  填报页的「上传 Word 导入」按钮对 `repeating` 与 `semester_table` 都可编辑时显示（表56 的实现是通用的），
  实例 255 上确认按钮存在；用户截图中没有按钮是因为浏览器仍显示旧缓存页面，强制刷新即可。
- 增强 `backend/app/services/form_word_import_service.py` 的 `_norm()`：匹配表头时同时去除全角/半角括号，
  因此 Word 的「实验（实习）项目名称」可以匹配系统字段「实验实习项目名称」（也兼容「投入资金（元）」与「(元)」）。
- 后端镜像已重建并切换：`docker compose build backend worker` → `up -d backend worker beat`（构建命中缓存，约 1 分钟）。
  新容器内验证 `_norm()` 归一化生效。
- 实测：用 3 行样例 Word（含「实验（实习）项目名称」表头、是/否下拉、未开出原因）上传，
  弹窗显示「解析到 3 行」且 5 列全部匹配；点击「追加到末尾」后表格显示 3 行，序号/名称/授课对象/是否开出/原因全部正确。
  未点击保存，刷新后回到「共 0 行」；库中 instance 255 无数据写入。
  截图 `tmp/form21-1-word-import-20261222.png`；样例 `tmp/t21_1_sample.docx`。前端无需重建。

## T62 教室状况列按 Word 表62 对齐（2026-12-21，10.100.3.5）

- 用户截图：Word「表 62 教室状况」列 = 序号 / 教室名称 / 专业班级 / 容纳人数；
  系统 T62（form_id=40 / version=35）原为 序号 / 教室名称 / 使用面积（M2） / 容纳人数。
- `backend/scripts/fix_form_t62_columns.py`（幂等，dry-run→`--apply`）：
  `col3`「使用面积（M2）」→「专业班级」（保留 key=col3，类型 text、非必填；当前实例该列为空，无迁移问题）。
- 验证：库内 4 字段（col1 序号 / col2 教室名称 / col3 专业班级 / col4 容纳人数）；
  浏览器 instance 272（2025 学年 · 全学年）列头与 Word 一致；截图 `tmp/form62-columns-20261221.png`。
  前端无需重建；seed_forms 无表62定义，无需同步。

## 表6~10 增加「佐证内容」列（2026-12-21，10.100.3.5）

- 用户要求「系统中表6,7,8,9,10 增加佐证列」。
  表号：6 学术骨干 / 7 硕士生导师 / 8 博士生导师 / 9 培养硕士研究生 / 10 培养博士研究生
  （form_id 16~20，form_type=repeating，各自一个在用版本 11~15）。
- `backend/scripts/add_evidence_to_forms_6_10.py`（幂等，dry-run→`--apply`）给每个版本追加一列：
  `evidence`「佐证内容」`attachment`（Phase 241 每行一格 PDF，前端固定 accept=PDF；options 留空即可）。
  某表已有佐证列 / attachment 字段则跳过；不改旧内容、不删版本/实例。
- 库内新增字段 id 594（表6 sort=10）、595（表7 sort=9）、596（表8 sort=9）、597（表9 sort=9）、598（表10 sort=9）；
  各表 5 个实例中有 2 个已有内容，佐证列为空不影响。
- 验证：表9 实例 242（只读）末列「佐证内容」显示「—」；实例 69（可编辑）末列显示「上传 PDF」按钮；
  截图 `tmp/form6-10-evidence-20261221.png`。前端无需重建；seed_forms 无这 5 张表的专用定义，无需同步。

## T05 教学法活动记录列按 Word 表28 对齐（2026-12-21，10.100.3.5）

- 用户截图：Word「表 28 教学活动记录汇总表」列 = 序号 / 主讲人 / 时间 / 地点 / 内容；
  系统 T05（form_id=72 / version=65）原为 日期* / 主题 / 主讲人 / 参加人员 / 记录内容 / 记录人。
- `backend/scripts/fix_form_t05_columns.py`（幂等，dry-run→`--apply`）：
  新增 `seq`「序号」、`location`「地点」；`speaker`「主讲人」不变（顺序提到第 2）；
  `date`「日期」→「时间」（保留 date 类型，required 置 False 去掉 `*`）；`topic`「主题」→「内容」；
  删除 `attendees`「参加人员」、`content`「记录内容」、`recorder`「记录人」。
- 该表 5 个实例均无已有内容；旧键值（如有）留 JSON 不删；seed_forms 无 T05 定义，无需同步。
- 验证：库内 5 字段（id 592 seq / 469 speaker / 467 date / 593 location / 468 topic）；
  浏览器 instance 260（2025 学年）列头 序号/主讲人/时间/地点/内容 与 Word 一致；
  截图 `tmp/form-t05-columns-20261221.png`。前端无需重建。

## T04 集体备课记录列按 Word 表26 对齐（2026-12-21，10.100.3.5）

- 用户截图：Word「表 26 集体备课记录汇总表」列 = 序号 / 主持人 / 时间 / 地点 / 内容；
  系统 T04（form_id=71 / version=64）原为 日期* / 主题 / 主讲人 / 参加人员 / 记录内容 / 记录人。
- `backend/scripts/fix_form_t04_columns.py`（幂等，dry-run→`--apply`）：
  新增 `seq`「序号」、`location`「地点」；`speaker`「主讲人」→「主持人」；
  `date`「日期」→「时间」（保留 date 类型，required 置 False 去掉 `*`）；`topic`「主题」→「内容」；
  删除 `attendees`「参加人员」、`content`「记录内容」、`recorder`「记录人」。
- 该表 5 个实例均无已有内容；旧键值（如有）留 JSON 不删；seed_forms 无 T04 定义，无需同步。
- 验证：库内 5 字段（id 590 seq / 463 speaker / 461 date / 591 location / 462 topic）；
  浏览器 instance 259（2025 学年）列头 序号/主持人/时间/地点/内容 与 Word 一致；
  截图 `tmp/form-t04-columns-20261221.png`。前端无需重建。

## T03 新内容试讲记录列按 Word 表24 对齐 + 佐证列（2026-12-21，10.100.3.5）

- 用户截图：Word「表 24 新内容试讲记录汇总表」列 = 序号 / 姓名 / 职称 / 试讲内容 / 所属教研室；
  要求「与 word 标题一致，增加佐证列」。系统 T03（form_id=70 / version=63）原为
  日期* / 主题 / 主讲人 / 参加人员 / 记录内容 / 记录人。
- `backend/scripts/fix_form_t03_columns.py`（幂等，dry-run→`--apply`）：
  新增 `seq`「序号」、`title`「职称」**select**（选项取 `form_field_constraints` 的「职称」choices）、
  `office`「所属教研室」、`evidence`「佐证内容」**attachment**（Phase 241 的每行一格 PDF）；
  `speaker`「主讲人」→「姓名」；`topic`「主题」→「试讲内容」；
  删除 `date`「日期」、`attendees`「参加人员」、`content`「记录内容」、`recorder`「记录人」。
- 该表 5 个实例均无已有内容；旧键值（如有）留 JSON 不删；seed_forms 无 T03 定义，无需同步。
- 验证：库内 6 字段（id 586 seq / 457 speaker / 587 title / 456 topic / 588 office / 589 evidence）；
  浏览器 instance 258（2025 学年）列头 序号/姓名/职称/试讲内容/所属教研室/佐证内容，
  新增一行后「佐证内容」列出现「上传 PDF」按钮、职称列为下拉；截图 `tmp/form-t03-columns-20261221.png`。前端无需重建。

## T02 新教师试讲记录列按 Word 表23 对齐（2026-12-21，10.100.3.5）

- 用户截图：Word「表 23 新教师试讲记录汇总表」列 = 序号 / 姓名 / 时间 / 地点 / 试讲内容；
  系统 T02（form_id=69 / version=62）原为 日期* / 主题 / 主讲人 / 参加人员 / 记录内容 / 记录人。
- `backend/scripts/fix_form_t02_columns.py`（幂等，dry-run→`--apply`）：
  新增 `seq`「序号」、`location`「地点」；`speaker`「主讲人」→「姓名」；`date`「日期」→「时间」
  （保留 date 类型，required 置 False 去掉列头 `*`）；`topic`「主题」→「试讲内容」；
  删除 `attendees`「参加人员」、`content`「记录内容」、`recorder`「记录人」。
- 该表 5 个实例均无已有内容；旧键值（如有）留在 JSON 不删；seed_forms 无 T02 定义，无需同步。
- 验证：库内 5 字段（id 584 seq / 451 speaker / 449 date / 585 location / 450 topic）；
  浏览器 instance 257（2025 学年）列头 序号/姓名/时间/地点/试讲内容 与 Word 一致；
  截图 `tmp/form-t02-columns-20261221.png`。前端无需重建。

## 表60 列按 Word 原表对齐（2026-12-21，10.100.3.5）

- 用户截图：Word「表 60 教学投入（百元以上项目）」列 = 序号 / 单位 / 投入资金（元）/ 用途 / **数量** / 时间 / **资金来源**；
  系统 60（form_id=38 / version=33）原为 序号 / 单位 / 投入资金 / 用途 / 时间 / **效果**。
- `backend/scripts/fix_form60_columns.py`（幂等，dry-run→`--apply`）：
  `col3`「投入资金」→「投入资金（元）」；新增 `quantity`「数量」number、`fund_source`「资金来源」text；
  删除 `col6`「效果」；排序调整为 1..7。key 不变（col1..col5 保留）→ 旧行值照常显示，
  被删的「效果」旧值留在 JSON 里不删；不删版本/实例/内容。
- 验证：库内 7 字段（id 231..235 + 582 quantity + 583 fund_source）；浏览器 instance 270（2025 学年）列头
  序号/单位/投入资金（元）/用途/数量/时间/资金来源，旧行数据（医学信息实验中心 / 798000 / 购买医学图像处理教学平台 / 2026.05.28）
  保留；截图 `tmp/form60-columns-20261221.png`。前端无需重建。

## 表19 拆成「上半年 / 下半年」两组（2026-12-21，10.100.3.5）

- 用户口径「表19 分为上半年和下半年，有2个表格」；Word 表19（本科/专科）实测：一学年两个学期各一套 ——
  第一学期 8月—次年1月＝**下半年**（2025-2026 第一学期即此类）、第二学期 2月—7月＝**上半年**；
  每套＝人数表 + 学时表 + 学期/层次/授课人员/授课学时（Word 原文「注：每学期统计一次」）。
- `backend/scripts/fix_form19_two_halves.py`（幂等，dry-run→`--apply`）把 form 28 / version 23 的 6 个字段
  扩成 12 个：`h1_*`（上半年）与 `h2_*`（下半年）各 6 个（semester/level/teachers/stats_persons/total_hours/stats_hours），
  字段 label 带「（上半年）」「（下半年）」；矩阵列名不变（`正高职-人数`/`正高职-人数%`/…/`合计`、`-学时` 版），
  **行名加「上半年-」「下半年-」前缀**（cells 键 `行__列` 才不冲突；合计/% 规则按列名算，不受行前缀影响）。
- 旧内容迁移：instance 253 的 `semester/level/teachers/total_hours/cells(54 格)` → 搬到 `h2_*`，cells 行加「下半年-」前缀；
  上半年留空。旧 content 备份 `/data/backup/form19-content-before-two-halves.json`；旧 col1..col20 键已清掉。
  `seed_forms.py` 的 "19" 同步成 12 字段结构。
- 前端 `FormRenderer.vue`：矩阵「项目」列宽按行名长度自适应（最长 ≥7 字 → 112px），
  「上半年-理论课」一行显示不换行。产物 `dist-12211721` → `index-C53V4TLb.js`。
- 后端镜像（tams-backend / tams-worker）重建完成并 `docker compose up -d backend worker beat` 切到新镜像
  （此前 `docker compose cp` 的临时同步已并入镜像）。
- 验证：12 字段入库（id 570..581）；content h2_semester=2025-2026学年第一学期 / h2_total_hours=3668 /
  cells 54 格（下半年-理论课__合计=20、下半年-合计__合计=27、正高职%=15）；页面 4 个矩阵块 + 8 个字段，
  下半年数据 3/15/5/25/7/35/5/25/20 显示正常、上半年为空待填；截图 `tmp/form19-two-halves-20261221.png`。

## 表 21-2 增加「学时数」列（2026-12-21，10.100.3.5）

- 用户截图：Word「表 21-2 大学生创新基地科研项目一览」最后一列是 **学时数**；
  系统 21-2（form_id=31 / version_id=26）只有 序号/科研项目名称/指导教师/学生名单/起止时间 五列。
- `backend/scripts/add_form21_2_hours.py`（幂等，dry-run→`--apply`）给 version=26 新增
  `hours`「学时数」`number`（required=False，sort_order=6，排在「起止时间」之后）。
  `form_field_constraints.COUNT_LABELS` 本就收录「学时数」→ number，口径一致；
  `seed_forms.py` 的 "21-2" 定义同步补该字段（避免重新播种丢列）。
- 库：`archive_form_field.id=569`。前端不用改（number 类型走既有 `el-input-number`），无需重建；
  存量实例行里 `hours` 为空，显示空输入框。
- 验证：浏览器打开 2025 学年 21-2（instance 256）列头为 序号/科研项目名称/指导教师/学生名单/起止时间/学时数；
  截图 `tmp/form21_2-hours-20261221.png`。

## 表56 学生奖励记录：上传 Word 导入（2026-12-21，10.100.3.5）

- 用户截图：Word「医学信息学系学生奖励记录」有 561 行（表头 序号/姓名/年级/专业/受何奖励/等级/时间），
  页面只能一行行手填 → 做「上传 Word 导入」。
- 后端：新增 `backend/app/services/form_word_import_service.py`（python-docx 解析：按字段 **label** 去空白匹配
  表头；横向合并单元格去重；序号按导入顺序重写；空行/跨页重复表头跳过；上限 20MB / 5000 行）。
  新增端点 `POST /api/v1/archive-forms/instances/{instance_id}/import-word`（multipart `file`；
  **只解析不写库**，要求 `editable`；失败返回 400 可读文案）。
- `form_service.MAX_ROWS` 200 → **2000**（561 行保存不能被上限挡掉；`test_form_engine` 用相对断言不受影响）。
- 前端：`api/forms.ts` 加 `importWordRows()`；`FormFillView.vue` 在可编辑的行表上方加「上传 Word 导入」按钮 +
  确认弹窗（解析 N 行 / 当前 M 行 / 匹配列 / 未匹配列 / 缺失字段；「追加到末尾」「替换现有内容」），
  并入 `content.rows` 后仍走原「保存」流程。产物 `dist-12211635` → `index-DjHmnmUR.js`。
- 验证：容器内解析样例 docx → 561 行、7 列全匹配（首行 戴佳欣、末行 杨鑫）；真实 API HTTP 200 total=561；
  浏览器上传 → 弹窗「解析到 561 行数据」→ 替换 → 表格「共 561 行」（每页 20 行）；**未点保存**（档案数据未动）；
  561 行 `validate_content` 0 错；填报页相关前端契约测试 78 例通过。

## T09 考试记录列按 Word 表52 对齐（2026-12-21，10.100.3.5）

- 用户截图：Word「表 52 考试记录」列为 **序号 / 课程 / 时间 / 地点 / 年级 / 监考教师**；
  系统 T09 是 `课程 / 考试时间 / 考试形式 / 班级 / 人数 / 监考人`（缺序号、地点；多考试形式、人数）。
- `backend/scripts/fix_form_t09_columns.py`（幂等，dry-run→`--apply`）改 version=102 字段：
  新增 `seq`「序号」（前端按行号自动回写，PDF 才有值）、`location`「地点」；
  `exam_date`「考试时间」→「时间」（**保留**上一轮的日期+起止时间 pattern/placeholder，不碰 options）；
  `class_name`「班级」→「年级」；`invigilator`「监考人」→「监考教师」；
  删除 `exam_form`「考试形式」、`student_count`「人数」。最终顺序 1..6 = 序号/课程/时间/地点/年级/监考教师。
- 旧内容 `archive_form_data.id=45` 按 key 存（exam_date/class_name/invigilator 均保留 key）不受影响，
  被删字段旧值留在 JSON 里不删；不删版本/实例、不清内容。
- 浏览器验证 instance 267（2025 学年）：表头与 Word 一致、序号列自动 1/2、旧数据（数字电子技术/2026-05-11/魏环宇,邓玉 霞）仍在；
  截图 `tmp/t09-columns-20261221.png`。前端无需重建（字段配置来自 DB）。

## 表19 教师授课情况汇总改双矩阵（2026-12-21，10.100.3.5）

- 用户截图：T19 页面是 20 个平铺 text（`col1..col20`），授课人员名单塞进「类别」、人数/学时混成一维；
  参考 Word「2025年9月—2026年1月医学信息学系教师授课情况」重做为 4 个表头字段 + 2 张矩阵。
- 字段改造（`backend/scripts/fix_form19_matrix.py`，幂等，dry-run→`--apply`）：
  删 `col1..col20`，新增 `semester`(学期)/`level`(层次)/`teachers`(授课人员, textarea)/
  `stats_persons`(人数矩阵)/`total_hours`(授课学时, number)/`stats_hours`(学时矩阵)。
  矩阵行 = 理论课/实验实习/合计；列 = 正高职-人数、正高职-人数%、副高职…初级…、合计（学时版 `-学时`/`-学时%`/`合计-学时`）。
  ⚠️ 两矩阵共享 `cells` 扁平键，`%` 列必须带「-人数% / -学时%」后缀（原 `seed_forms.py` 两边都叫 `正高职-%` 会撞键）。
- `seed_forms.py` 的 "19" 同步改成新结构（4 平铺 + 2 矩阵），避免重新播种又退回平铺。
- 旧内容迁移（`backend/scripts/migrate_form19_legacy.py`，幂等）：instance=253 / archive=392
  `col2..col9`→人数、`col12..col19`→学时（每职称连续两列 = 理论课/实验实习）、`col1`→teachers、
  `col11`→total_hours；缺的「合计行」职称数字（人数 5/7/9/6、学时 428/942/1446/852）与学期/层次
  按 Word 原表补齐。**合计列与 % 列一并算好写入 cells**（PDF 渲染不重算）；
  旧键 col1..col20 原样保留；旧 content 备份 `/data/backup/form19-legacy-content-46-20261221.json`。
- 前端（`FormRenderer.vue`）：矩阵列宽自适应（列数 ≥9 时列宽 78、项目列 88；≥8 时 90；否则原 110/140），
  9 列不再挤出容器；重建 `dist-12211602` → `index-C6qs_ymL.js`，server 已替换 + 重建 frontend 镜像；
  旧 dist 备份 `/data/backup/frontend-dist-before-20261221.tar.gz`。
- 验证：浏览器实测 T19 页面双矩阵 + 4 字段渲染、数据与 Word 逐格一致
  （理论课 3/15/5/25/7/35/5/25/20；合计 5/18.5/7/25.9/9/33.3/6/22.2/27；学时合计 428/11.7/942/25.7/1446/39.4/852/23.2/3668）；
  截图 `tmp/form19-redesign-20261221.png`。

## 考试时间格式调整（2026-12-21，10.100.3.5）

- 用户截图：表 9 / T09「考试记录」的「考试时间」在在线填表里弹纯月历（`field_type=date`），
  而归档件同列写的是 `2026-05-11 15:30-17:00`（日期 + 起止时间）。
- 改法：沿用「起止时间」的既有套路 —— `text` + `options.pattern` + `options.placeholder`，
  不动前端（`FormRenderer.vue` 的 text 分支已支持 placeholder + 后端 `form_service._check_value` 硬校验）。
- 约束真源 `backend/app/core/form_field_constraints.py` 新增「考试时间」约束：
  `_EXAM_DATETIME_PATTERN` 接受 `YYYY-MM-DD`（兼容存量）、`YYYY-MM-DD HH:MM`、
  `YYYY-MM-DD HH:MM-HH:MM`（分隔符 `-~—至` 均可），拒绝 `25:00`、`2026/05/11`、`1900000000` 等；
  placeholder = `格式：2026-05-11 15:30-17:00（日期 + 起止时间）`。
- 服务器：宿主机源码 + backend 容器内约束文件已同步；`scripts/constrain_form_fields.py --apply`
  改 `archive_form_field.id=526`（`form_no=T09` / `key=exam_date`）`date → text` + options，影响 1 个字段；
  存量 `archive_form_data.id=45` 的 `exam_date: "2026-05-11"` 未改动，仍能通过校验。
- 验证：容器内用 `specs_from_fields` + `_check_value` 实测新/旧/非法写法，结果与预期一致。

## 账号口令统一（2026-12-19，10.100.3.5）

- **根因（030744 此前登不进）**：`030744` 建于 2026-12-03，单建用户未传口令时
  `user_service.py:619` 落到兜底 `hash_password(raw_password or "123456")`（6 位，
  低于 `DEFAULT_PASSWORD_MIN_LENGTH=10`，单建路径不校验长度、导入路径校验）；
  而库里另外 19 个账号共用同一份哈希 = `1234567890`。12-07 `db_transfer_json.py`
  整表搬迁 `sys_user` 把这个孤立口令带到服务器；按 `1234567890` 登录必然 `40101`。
  `must_change_password` 只在 `/auth/me` 作展示字段返回，登录接口与前端都无拦截，
  所以「首次登录强制改密」既没兜住也没额外阻止登录。
- 已用容器内 `app.core.security.hash_password()` 重新生成 `1234567890` 的 Argon2id 哈希，
  **全表 31 个账号**（含 11 个 `must_change_password=t`）统一：
  `password_hash` 一致、`password_changed_at=now()`、`must_change_password=false`。
  校验：`count(distinct password_hash)=1`、`verify('1234567890')=True`、`verify('123456')=False`。
  抽查 GM(SUPER_ADMIN) / 079059(COLLEGE_ADMIN) / 030744(ARCHIVE_INSPECTOR 等)
  三个角色均登录成功、`/auth/me` 正常。
- 备份（可回滚）：`/data/tams/sys_user-before-20261219.dump`（pg_dump -Fc，data-only）
  + `/data/tams/sys_user-before-20261219.csv`（含原哈希明文清单）；
  更早的单账号备份 `/data/tams/030744.password_hash.bak`。
- 连带影响：`password_changed_at` 变化使**已签发的 Access Token 全部失效**；
  `sys_refresh_token` 的 817 个活跃会话**未主动撤销**，前端会自动刷新续期，在线用户不掉线。
  需强制全员重新登录时再执行 `update sys_refresh_token set revoked_at=now() where revoked_at is null`。

## 服务器部署（2026-12-07，10.100.3.5）

- 访问：**http://10.100.3.5**（Ubuntu 26.04.1 LTS，Docker Compose，项目目录 `/data/tams`）
- 镜像：`tams-backend` / `tams-worker`（python:3.13-slim + LibreOffice + 宋体）· `tams-frontend`（nginx + dist）
- 前端产物：`index--Z35quKV.js`（= Phase 343 全站分页统一那版，取自本机 `/opt/tams/dist`；
  仓库里的 `frontend/dist` 是 11-01 的旧构建，已同步）
- 数据：`backend/scripts/db_transfer_json.py` 搬迁 **44 表 / 5420 行**（archive 179、category 105、sys_user 26，
  逐表与源库核对一致）；文件 `form-attachments` 等 88M 灌入 `tams-prod_storage-data` 卷
- 迁移：补 `0068_department_kind`（`department.kind` 当年靠直接改库、没有迁移文件）
- 配置：`.env` 走 `ALLOW_INSECURE_HTTP=true`（内网明文 HTTP，Secure Cookie 回传不了 → CSRF 会全盘失效）；
  镜像拉取走 `docker.m.daocloud.io` / `docker.1ms.run`
- Docker 数据根目录改到 `/data/docker`（3.3T 分区）
- 运行手册：`deployment/SERVER_RUNBOOK.md`（服务器上同名 `/data/tams/SERVER_RUNBOOK.md`）


- Code commit: c59e84499205258b9e52cc16ce3683cc1e48fdcd
- Short commit: c59e844（2026-11-07「初始导入」；**此后所有改动仍未提交**，工作区约 213 条未跟踪/修改，见体检报告 §3）
- Deployed: 2026-12-09 13:13（Phase 346/347 上线到服务器 10.100.3.5：**只换代码，不动档案数据**）
- 迁移：`0069_archive_check_score`（新建检查台账表）+ `0070_archive_check_drop_score`（删该表的 score 列），
  两者只碰新表；`alembic_version` 已到 0070。
- 权限：`scripts/seed_archive_inspector_role.py`（只增不减）补 `archive:check` / `archive:check:statistics`
  两个权限 + `ARCHIVE_INSPECTOR` 角色（id=5，6 条权限），并给 SUPER_ADMIN / COLLEGE_ADMIN 补挂。
- 数据核验：升级前后 `archive=179 / archive_form_data=11 / archive_category=105 / sys_user=26` 完全一致；
  `max(archive.updated_at)=2026-12-05`（本次部署未改动任何一条档案记录）。
- 备份：`/data/backup/tams-before-20261209.dump`（pg_dump -Fc，470K）+ `.env` 副本。
- 前端：`index-BvVhQYS7.js`（含档案检查打分/统计、检查员登录入口）。
- Deployed: 2026-12-07 18:28（Phase 345：登录页**去掉测试账号快捷登录**）
- 前端改动（Phase 345）: `views/LoginView.vue` 整块删除「测试账号（联调专用）」——
  模板、`QUICK_ACCOUNTS` 真实花名册、`onQuickLogin()`、`QUICK_LOGIN_ENABLED` 开关、
  `.quick-login*` 样式一并清掉（不留开关 = 不留后门）。登录页只剩四个角色卡片 → 各自进
  `/login/{super|college|department|teacher}`。用例 `phase345RemoveQuickLogin.spec.ts`（3 例）；
  删掉只为该功能服务的 `views/LoginView.spec.ts`，`phase160` 的「两处登录」断言改为「唯一登录路径」。
  `index-DqNSUIQe.js`（本机 /opt/tams/dist 与服务器 10.100.3.5 同步）
- Deployed: 2026-12-06 08:38（Phase 343：**全站分页统一成 TablePager**）
- 前端改动（Phase 343）: 8 处裸 `<el-pagination>`（档案中心 / 人员 / 日志 / 通知 / 统计分析 /
  维护配置 / 维护档案 / 教师端我的档案）全部换成 `TablePager`；写死的 `PAGE_SIZE=10|20` 退场，
  每页条数统一走 `useTablePageSize()`（默认 20，20/50/100 全站共享 + localStorage 记住）。
  `TablePager` 非受控模式补 `update:pageSize` 事件（服务端分页「换条数要重查」靠它，页码没越界时
  不会有 `update:page`）；服务端四页同时监听两个事件。用例 `phase343PagerUnification.spec.ts`（6 例）；
  同步更新 `phase151`/`phase255`/`phase335` 里钉旧实现的三处断言。`index--Z35quKV.js`（三方 sha256 一致）
- Deployed: 2026-12-05 16:18（Phase 342：项目中心页签「项目档案」→「**项目发布**」）
- 前端改动（Phase 342）: `TaskCenterView.vue` 只改页签**文案**；`name="projects"` 深链键、
  `availableTabs` / `firstAvailableTab()` / `LEGACY_TABS` / 能力位一律不动。
  用例 `phase342ProjectPublishTab.spec.ts`（3 例）。`index-C7jGEiHx.js`（三方 sha256 一致）
- Deployed: 2026-12-05 15:52（Phase 341：发布学年任务弹窗**去灰字 + 教研室模版一键分配**）
- 前端改动（Phase 341）: `CollegeProjectPanel.vue` 删掉三处灰色说明（学年提示 / 下发对象那段 / alert 里的
  「新建的是草稿…」段，汇总数字保留）；「栏目范围」块新增 **教研室模版** 按钮 —— 每个已选教研室切成
  「自定义」并勾上模版栏目（排除表号 47/55/56/57/68/20/21/60/61/63，按**主号**匹配，`T21-1`/`T21-2` 一起排除），
  实测库里 95 个在用栏目 → 勾 84 项。规则抽成 `utils/annualTaskRoomTemplate.ts`（纯函数）。
  用例 `phase341RoomTemplateSelect.spec.ts`（10 例）。`index-BZ8s1pmf.js`（三方 sha256 一致）
- Deployed: 2026-12-05 15:43（Phase 340：**全站统一**档案状态配色）
- 前端改动（Phase 340）: `utils/archiveStatus.ts` 成为唯一真源 —— `ARCHIVE_STATUS_TAGS` 补
  `reviewing: primary`、`void: info`；`archiveStatusTag()` **删掉「未归档一律 info」的压缩**（草稿 info /
  审核中 warning 终于不同色）；新增 `archiveStatusTagEffect()`（void → plain）与 `isVoidStatus()`。
  `ArchiveCompactRow` 加 `statusEffect` / `statusStruck` 两个可选 prop（其他状态域默认 light/false 不变）；
  接通四处：档案中心卡片行、当期档案面板、详情抽屉、档案检查页（检查页只保留更细文案 + `rejected` 兜底红）。
  用例 `phase339ArchiveCheckStatusColors.spec.ts` 重写为 5 例。`index-BaZZGoqe.js`（三方 sha256 一致）
- Deployed: 2026-12-05 15:33（Phase 339：档案检查**状态列按状态取色**）
- 前端改动（Phase 339）: `ArchiveCheckView.vue` 状态列由裸 `<el-tag>`（默认恒 primary 蓝）改为
  `:type="statusTagType(row.status)"` —— 草稿 info / 待审核 warning / 审核中 primary / 已归档 success /
  已退回 danger / 已作废 info+plain+删除线；**不共用** `archiveStatusTag`（那把 draft 与 submitted 并成 info）。
  用例 `phase339ArchiveCheckStatusColors.spec.ts`（3 例）。`index-Dk7HLRwP.js`（三方 sha256 一致）
- Deployed: 2026-12-05 15:29（Phase 338：档案检查「查看内容」弹窗增**预览 / 下载 / 打印**）
- 前端改动（Phase 338）: `ArchiveContentViewer.vue` 每条材料标题行右端加「预览 / 下载 / 打印」——
  在线表格材料走归档件 PDF（`fetchFormPdfBlob` / `downloadFormPdfRendered`），文件材料预览+打印走
  `material-preview`（原件转 PDF）、下载仍取原件；新增 `src/utils/printPdf.ts`（隐藏 iframe +
  `contentWindow.print()`，不开新标签）；用例 `phase338ContentViewerActions.spec.ts`（5 例）。
  `index-D1kKCe7o.js`（dist-12051529，三方 sha256 一致）
- Deployed: 2026-12-05 14:50（Phase 335：「维护档案」列表按**档案编号升序**，修 T05→T01 倒序）
- Alembic: **0067_category_entry_mode**（无新迁移）
- 前端改动（Phase 335）: 新增 `src/utils/archiveOrder.ts`（`leadingNumber` / `compareArchiveLabel`，
  取首段数字做自然排序，避免 T10 排到 T2 前）；`MyMaintenancePanel.vue` 的 `visibleRows` **先排序再分页**
  （学年倒序 → 同年内部编号升序）；用例 `phase335ArchiveNoOrder.spec.ts`（8 例）
- 数据变更（Phase 337）: 「**出生年月**」字段 `date` → **`text` + pattern**（只到年月），5 个字段（field id 31/38/73/81/105，version 7/8/12/13/16）+ 24 格存量数据（`1971-02-01` → `1971.02`，实例 62/63）；脚本 `backend/scripts/birth_month_to_text.py`（幂等、默认 dry-run）。前端产物**未变**（字段类型由数据驱动）
- 数据变更（Phase 336）: 表 **2**（form 12）实例 62 写入 **6 行**（历届负责人）、表 **3**（form 13）实例 63 写入 **18 行**（教学管理人员）；脚本 `backend/scripts/fill_form2_dept_leaders.py` / `fill_form3_teaching_staff.py`（均幂等、默认 dry-run、`--force` 覆盖）。清洗口径：姓名去对齐空格；`出生年月` 转 `YYYY-MM-DD`（date 字段强制）；**表 3 的 `起止时间` 带 pattern，点号非法**，须转 `YYYY-MM`，开放式补 `~至今`（`2022-04~` 会被拒）
- 数据变更（Phase 257）: `sys_role_permission` 给 `DEPARTMENT_ADMIN` 补 `user:delete`（40 → 41 条）；前端产物未变（`index-B81yYfhu.js`），后端常量 `app/core/bootstrap_data.py` 同步
- 数据变更（Phase 258）: 表 **79-1 / 79-2** `form_type` composite → **repeating**；`archive_form_data` 1 行 + `archive_revision` 4 行 content 包成 `{"rows":[…]}`；迁移脚本 `backend/scripts/migrate_79_composite_to_repeating.py`（幂等，回滚锚点 `backend/backups/bk79_*.json`）；前端产物仍未变
- 数据变更（Phase 263）: 表 77 四份 2027 档案（实例 132/187/242/297）各写入 **304 行**图书目录；补 `seq 序号` 字段（PDF 才有序号列，界面仍由行号表达）。脚本 `import_book_catalog_77.py` / `add_seq_field_77.py`（均幂等、默认 dry-run）；两处脏日期已修（`2019..09`→`2019.09`、`月刊`→空）
- 数据变更（Phase 262）: 表 **77**（form 55 / version 50）字段**重设计**为 名称/主编/出版社/出版日期/种类 5 个（原 11 个扁平字段删除）；`seed_forms.py` 同步；`FIELD_BINDINGS` 删 77 的双矩阵绑定；旧测试内容 1 行已备份 `backend/backups/bk77_content_132.json` 后清除
- 数据变更（Phase 261）: 表 **77 图书资料**（id 55）`form_type` composite → repeating（库里是 11 个文本字段，不是矩阵；0 条内容需迁移）；`migrate_79_composite_to_repeating.py` 的 `TARGET_FORM_NOS` 已含 77
- Frontend asset: index-BLHa8RZr.js（dist-12051450）
- Prev asset: index-jTR4f2NU.js（dist-12051213）
- Prev asset: index-D80B6BGd.js（dist-12051015）
- 改动面（Phase 256）: 前端新增 `components/MaterialContentTable.vue`；`ArchiveEntryContent.vue` 删成员状态块 + 按选中材料拉实例并渲染内容表；`ArchiveOverviewTab.vue` 加成员确认状态（`listProjectMembers`，仅项目档案且未终结）。后端零改动
- 数据（Phase 256）: 无写入。实景 030546 档案 1047（T79-2）：材料清单见内容表 1 行（成果1/作者/1/2026.2.10/省级/PDF 文件名），概览页签见成员确认状态
- Data: 档案 **653**（未删；含已删共 662）。**2027 学年 320** = 当期；2026 学年 333 = 上学年留档；未分配池 0；`academic_year.is_current` 指向 **2027-2028**（id=3；旧记录写的「2026」已过期）
- Data（Phase 241）: `archive_form_field` 新增 12 条 + 表81 原「佐证」列名改「佐证内容」（表号 69/70/71/73/74/79-1/79-2/80/81/82/83/85-1/85-2，共 13 张；表 84 不在目录）
- Data（Phase 238 回填）: `maintenance_item` **299 → 428**（+129 条无表材料，`max_id` 458 → 589）；「零材料 UPLOAD 项目档案」**129 → 0**；回滚锚点 `backups/maintenance_item-backup-phase238-20261120.json`（回填前全表 299 行，回滚=`delete from maintenance_item where id > 458`）
- 表格: `archive_form` **55 张，全部在用**（6 张历史演示表已物理删除，备份见 `backend/backups/`）；表号 = 栏目编码去 T，0 项不一致
- 字段约束: 30+ 个字段已按 `app/core/form_field_constraints.py` 收紧；表 7 实例 #146 的 `1990-1-1 → 1990-01-01`、无法解析的 `1900000000` **已清空待重填**
- 引用: 71 行分配 / 27 个维护项已改指真表 64·65·66（表 11·18-1·56）或置空（文件上传类），0 处残留指向已删表
- 模板: `backend/templates/category/*.docx` **80 份**（81 条目 - T39 教学任务书无独立物理表）
- 新接口: `POST /archives/remind`（Phase 233：按档案 id 催办，按负责人合并 + 按天去重）

## 更早的记录

- 2026-12-05 12:15 · **配置变更**（Phase 336）：新增 T34 教师授课质量调查表（上传文档类）
- 2026-12-05 10:05 · **账号与数据变更**（Phase 333）：院系管理员→贾哲（#176）；业务数据清空（档案 1464→0），备份 `backend/backups/reset-20261205-100200/`
- 2026-12-04 11:00 · **配置变更**（Phase 317）：写入 4 条审核授权（学院级→李建国；3 个教研室级→各室主任）
- 2026-12-04 07:50 · **配置变更**（Phase 298）：14-2 青年教师岗前培训一览表补 14 个字段（按源表 2022.doc）
- 2026-12-04 07:05 · **配置变更**（Phase 297）：新增 T58 学籍管理制度 / T59 学籍册（成绩册），94 个档案条目
- 2026-12-03 22:30 · **配置变更**（Phase 296）：按文档新增 12 个档案条目（T40-1/T47/T48-1~4/T49-1~2/T50/T52/T53/T54）、T45 改文件上传、新增 3 张表（64 张表 / 92 条目）
- 2026-12-03 16:20 · **配置变更**（Phase 282）：新增 S4-1~S4-4 四张记录表、T23/T24/T26/T28 改为填表类（56→60 张表）
- 2026-12-03 14:48 · **数据重置**（Phase 278）：业务表清空、storage 清空、缓存清空；备份 `backend/backups/reset-20261203-144346/`
- 2026-12-03 09:18 · index-xwo2xAeX.js · Phase 268：批量取消分配（退回未分配池）
- 2026-12-03 09:00 · index-CVNEKyQi.js（db3b7cf7…）· Phase 267：复制上一年档案挪进操作列
- 2026-12-03 08:43 · index-s7gXgyf5.js（357d69d9…）· Phase 266：材料清单加「复制上一年档案」
- 2026-12-03 08:36 · index-pAbFywV2.js（2599b605…）· Phase 265：分页条加「N 条/页」下拉（20/50/100，全站共享 + localStorage 记住）
- 2026-12-02 21:44 · index-0-qCgIwd.js（b4df86f6…）· Phase 264：表格统一分页 20 行/页（表 77 填报页 5–7s → 1.8s）
- 2026-12-02 20:48 · index-DdOJLvRi.js（3ca8ad79…）· Phase 260：材料清单去灰条 + 「当前材料」上移
- 2026-12-02 20:35 · index-D1pDaZtU.js（e7096f27…）· Phase 259：教师「我的档案」默认只看当前学年（下拉仍可切往年 / 清空看全部）
- 2026-12-02 16:48 · index-B81yYfhu.js（db8863f6…）· Phase 256：成员状态移入概览；材料清单下方新增「填入的信息 + 佐证材料」只读内容表
- 2026-12-02 16:37 · index-6NDH7DZJ.js（f7a04025…）· Phase 255：教师「我的档案」对齐项目中心「维护档案」样式（分页 10 条/页 + 间距字号统一）
- 2026-12-02 16:32 · index-BrBG7pFf.js（b0d753da…）· Phase 254：填报页去灰字、按钮靠右、预览归档 PDF 进操作列、历史快照默认全显示
- 2026-12-02 16:17 · index-BjIZ8GoX.js（cb30d0b3…）· Phase 253：单行表序号自动生成（不再给输入框，值恒为 1，PDF 照常印）
- 2026-12-02 16:01 · index-DJK-44HS.js（2cf83802…）· Phase 252：复合表单（79-1/79-2）补上「佐证内容」上传入口（此前被 flatFields 过滤掉），归档 PDF 同步印文件名
- 2026-12-02 15:33 · index-NNZm0T9e.js（a054496f…）· Phase 250：统计分析默认只看当期（档案总数 163 → 77，历年另立一张卡；学年下拉即查看历年）
- 2026-12-02 15:23 · index-CtSJRqIe.js（46f3e334…）· Phase 249：材料预览超时根因=javaldx 顺着 Windows PATH 找 JVM（60s）；清洗 PATH 后 0.6s，前端超时放宽到 120s
- 2026-12-02 14:56 · index-gzWalcjs.js（f53d9264…）· Phase 248：统计分析卡补口径副信息（档案总数 163 = 历年累计 77+86，不是算错）
- 2026-12-02 14:46 · index-Br4w13_K.js（838b4dd4…）· Phase 247：上传类栏目的空材料去掉死按钮（「修改 / 下载」不再渲染，行内只剩「上传文件 / 删除」）
- 2026-12-01 08:03 · index-FCs7hnlU.js（24fae4eb…）· Phase 246：三个管理角色工作台四卡 = 档案中心口径（新增 `/archives/status-summary`；超管「已归档 0」→ 11、学院/主任同源）
- 2026-12-01 07:40 · index-CrGAUP3L.js（4b12049e…）· Phase 245：教师端工作台与档案中心统一口径（同一查询 + 同一合并函数；工作台「已归档」1 → 17）
- 2026-12-01 07:19 · index-DzLzVvlq.js（a8906dd4…）· Phase 244：教师端「档案中心」合并成单面板「我的档案」（四张状态卡 + 学年下拉 + 按学年分组），摘掉「手动上传」按钮
- 2026-12-01 06:40 · index-rM-AwvXU.js（89162662…）· Phase 242 定稿：催办只留顶部一个入口（分组级 / 行内「催办」下线）
- 2026-12-01 06:34 · index-CxiAJYOC.js（9807fa9c…）· Phase 242 第二版：筛选精简为负责人 + 状态
- 2026-12-01 06:23 · index-Cl8P049G.js（8d847fa6…）· Phase 242 初版：四个筛选（负责人/状态/档案类型/来源），11 分钟后按用户裁决精简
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
