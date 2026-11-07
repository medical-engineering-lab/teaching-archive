# Phase 168：档案级操作从详情抽屉迁到档案卡片

> 2026-10-20 用户裁决。前一阶段（Phase 167）整改的是「下载**内容**」的正确性；
> 本阶段只改「动作**位置**」—— 把档案级的下载 / 删除从详情抽屉搬回卡片，
> 并让教师端「已归档」卡片也能直接下载 / 申请删除。

## 一、为什么改

Phase 152 把「单条档案操作」整体收进了详情抽屉，理由是「列表只负责找到档案」。
实际使用下来代价明显：

```text
下载一份已归档档案 → 点卡片 → 等详情接口 → 找顶部按钮 → 点下载 → 关抽屉
申请删除 → 同上，还要再确认一次
```

这两件事都是「对这份档案」的动作，与「看这份档案的内容」无关，不该先展开详情。
本阶段把它们放回卡片右侧，**详情顶部只保留主操作**（查看内容 / 提交项目 / 审核 /
提交修改…），职责重新变清晰：

| 区域 | 承载 |
| --- | --- |
| 卡片空白区 | 打开详情 |
| 卡片右侧按钮 | 下载 / 删除 /（已删除行）恢复 / 永久删除 |
| 详情顶部 | 唯一主操作（推进档案流程） |

## 二、最终交互

### 管理端档案中心

```text
[维护档案] 发展史                                  [已归档]
编号：M-704 · 栏目：教学活动 · 负责人：王老师 · 2026 · 来源：维护生成
                                                    [下载] [删除]
```

- 点卡片空白 → 打开详情；点按钮 → **不**打开详情（`ArchiveCompactRow` 的操作区已
  `stopPropagation`，禁用按钮不派发 click，两条路径天然隔离）；
- 已删除行（「含已删除」筛选下）→ `[下载] [恢复] [永久删除]`，恢复 / 永久删除仍按
  权限码 `archive:restore` / `archive:purge` 显隐；
- 未删除行且有 `archive:delete` → `[下载] [删除 / 申请删除]`。

### 教师端（只有「已归档」页签）

```text
[项目档案] 1212213132                              [已归档]
项目名：… · 负责人：… · 来源表：… · 归档时间：…
                                                    [下载] [删除]
```

- 「我维护中」「已提交」**不加**这两个按钮：档案还没定稿 / 还在别人手上，
  提交与撤回是详情主操作的事；
- 点卡片空白仍进详情（概览页签）。

## 三、按钮文案规则

### 下载

文案固定「**下载**」（动作码 `data-action="download"`，后端走整档 ZIP）。
不要写「下载整档」—— 用户要的是「这份档案」，不需要在前端强调打包方式。

### 删除

**以后端能力位为准，前端不按角色写死**（不写「教研 = 申请删除」这类判断）：

| 端 | 能力位 | 文案 |
| --- | --- | --- |
| 管理端 | `can_delete = true` | 删除 |
| 管理端 | `can_delete = false` | 申请删除 |
| 教师端 | `delete_mode = 'direct'` | 删除 |
| 教师端 | `delete_mode = 'review'` | 申请删除 |
| 教师端 | `delete_mode = 'deny'` / 缺省 | 不渲染 |

实际落到的角色效果（由后端判据决定，不由前端决定）：

```text
超管 / 学院本院 / 本人草稿           → direct  →「删除」
教研（已配置审核人）                 → review  →「申请删除」
教研（未配置审核人）                 → deny    → 无按钮（避免点了 400）
教师（本人负责，走审核链）            → review  →「申请删除」
无关人员                             → deny    → 无按钮
审核中（含删除审核在跑）              → deny    → 无按钮（接口本就 409）
```

## 四、后端：列表下发能力位

### 管理端 `ArchiveRead`（`GET /archives`）

新增：

```text
can_download: boolean
download_blocked_reason: string | null
```

**来源 = `archive_service.decide_download_archive()`**，与
`GET /archives/{id}/download`、`GET /archives/{id}/bundle-download`、
`POST /archives/batch-download` 的第 1 关**同一函数**：

```text
已软删 → 不可下载（"档案已删除，不可下载"）
draft / rejected → 不可下载（DOWNLOAD_BLOCKED_MESSAGE，与接口 403 同一句）
can_download() 不通过 → 不可下载（"无权下载该档案"）
```

前端不再自己判 `status === 'draft' || 'rejected'`（旧实现的
`archiveDownloadBlocked()` 已删除）。

### 教师端 `MaintenanceItemRead`（`GET /maintenance/mine`）

新增五位：

```text
can_download            整档下载（同 decide_download_archive()）
download_blocked_reason
can_delete              等价于 delete_mode === 'direct'
delete_mode             direct | review | deny
delete_blocked_reason
```

**删除模式 = `archive_service.decide_delete_archive()`**，与
`DELETE /archives/{id}`（`delete_or_request()`）的闸门逐条同源：

```text
1. 状态不在 _DELETABLE_STATUSES      → deny「当前状态的档案不能删除」
2. can_request_delete() 为假          → deny「无权删除该档案」
3. status == submitted                → deny「该档案正在审核流程中，请先完成当前审核」
4. can_delete() 为真                  → direct
5. 其余（有审核人）                    → review
6. 其余（无审核人且非超管）            → deny「未配置审核人，不能申请删除」
```

第 3、6 条是本阶段补的**提前判断**：`delete_or_request()` 在这两种情况下分别抛 409 / 400，
列表若照样显示「申请删除」，用户点下去只会看到一句报错。

### 批量装配：不允许 N+1

`archive_service.batch_archive_capabilities(session, principal, archives, need_delete_mode=)`
是两处列表的**唯一装配入口**：

- 访问上下文走 `_contexts_for()`（授权 / 任务项负责人 / 档案成员各一次查询）；
- 审核人**只对真会落到 `review` 的档案**解析，并按
  `(提交人, 学院, 教研室)` 缓存（与 `list_reviewable_archives` 同一手法）；
- 管理端只需要 `can_delete` + `can_download` → `need_delete_mode=False`，
  不为审核人付查询成本。

教师端由 `maintenance_chain_service._archive_capabilities_map()` 调用：先用
`archive_repository.by_ids()` 按当前页 `archive_id` 集合取档案（**一次查询**，含已删除），
再交给上面那个函数。

## 五、前端：两个共用工具

### `utils/archiveDownload.ts`

```ts
downloadArchiveBundleToFile(archiveId, archiveNo?): Promise<boolean>
```

`downloadArchiveBundle()` → `saveBlob()` → 失败 `notifyError(后端原文)`。
Phase 167 已经在 API 层解包 Blob 错误，所以这里拿到的是业务文案（如
「该档案没有可下载的归档材料：材料 1105 无非空版本」），不是「请求失败」。

### `utils/archiveDelete.ts`

```ts
deleteArchiveWithConfirm({ archiveId, name, canDelete }): Promise<boolean>
```

确认框文案、删除原因（可空）、`deleteArchive()`、成功提示都在这里 ——
管理端与教师端**只决定按钮文案**，执行体完全共用，避免两套文案漂移。

## 六、详情抽屉清理

`ArchiveDetailDrawer.vue` 删除：

```text
extraActions prop
'extra-action' emit
extraActionList + 顶部 v-for 循环
```

`utils/archiveActions.ts` 的 `ArchiveExtraAction` 接口一并删除（无其他消费方）。
顶部现在只剩 `ArchivePrimaryAction`。

## 七、改动清单

| 文件 | 改动 |
| --- | --- |
| `backend/app/schemas/archives.py` | `ArchiveRead.can_download` / `download_blocked_reason` |
| `backend/app/schemas/maintenance.py` | `MaintenanceItemRead` 五个能力位 |
| `backend/app/services/archive_service.py` | `decide_download_archive()` / `decide_delete_archive()` / `batch_archive_capabilities()`；`_DELETABLE_STATUSES`、`DOWNLOAD_BLOCKED_MESSAGE` 提为模块常量 |
| `backend/app/services/maintenance_chain_service.py` | `_archive_capabilities_map()`；`_item_read(capabilities=)` |
| `backend/app/repositories/archive_repository.py` | `by_ids()`（批量取档案，含已删除） |
| `frontend/src/utils/archiveDownload.ts` | 新增（共用下载） |
| `frontend/src/utils/archiveDelete.ts` | 新增（共用删除） |
| `frontend/src/views/ArchivesView.vue` | 卡片 `#actions` + `onRowAction()`；删 `detailExtraActions` / `onDetailExtraAction` / `archiveDownloadBlocked` |
| `frontend/src/components/TeacherArchiveTabs.vue` | 已归档卡片 `#actions` + `onArchivedRowAction()` |
| `frontend/src/components/ArchiveDetailDrawer.vue` | 移除档案级动作 prop / emit / 循环 |
| `frontend/src/utils/archiveActions.ts` | 删除 `ArchiveExtraAction` |
| `frontend/src/api/archives.ts` / `api/maintenance.ts` | 补能力位类型 |
| `backend/tests/test_phase168_card_capabilities.py` | 新增 18 例（纯判据 + 批量无 N+1 + DTO 契约） |
| `frontend/src/phase168ArchiveCardActions.spec.ts` | 新增 18 例（源码守卫 + 两个工具的行为） |

## 八、测试口径

后端（无数据库）：

- `can_download`：归档可下、`draft`/`rejected` 被挡且文案 = `DOWNLOAD_BLOCKED_MESSAGE`、
  越权 / 已删除被挡；
- `delete_mode`：超管与学院本院 `direct`、教研有审核人 `review`、教研无审核人 `deny`、
  审核中 `deny`、无关人员 `deny`、教师本人 `review`；
- `batch_archive_capabilities`：3 份同源档案 → 上下文 1 次、审核人 1 次；
  `need_delete_mode=False` → 审核人 0 次；
- DTO 契约：两处列表都带这几位（默认 `False` / `None`）。

前端：

- 源码守卫：卡片挂 `@action` + `#actions`；四个动作码齐全；抽屉不再有
  `extraActions` / `extra-action` / `extraActionList`；文案只能是「下载」；
  删除文案由 `can_delete` / `delete_mode` 分流；教师端 `#actions` 只出现一次；
- 行为：`downloadArchiveBundleToFile` 成功落盘 / 失败上屏后端原文；
  `deleteArchiveWithConfirm` 直删与申请两套文案、取消不打接口、失败原文上屏。

## 九、不要做

- 不要给「我维护中」「已提交」加下载 / 删除；
- 不要前端按角色写死删除文案（一律读 `can_delete` / `delete_mode`）；
- 不要用「下载整档」作为按钮文案；
- 不要把下载 / 删除再放回详情抽屉；
- 不要让操作按钮冒泡打开详情；
- 不要改 Phase 167 的整档 ZIP 结构与内容选取逻辑；
- 不要改现有下载 / 删除接口的业务逻辑与权限码（本阶段只补列表 DTO 能力位）。
