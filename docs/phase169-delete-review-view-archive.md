# Phase 169：删除审核弹窗的「查看档案」入口

> 日期：2026-10-20　基线：`5d0b21f`（Phase 168 之后）　范围：**只改前端一个视图**

## 1. 问题

`frontend/src/views/TaskCenterView.vue` 的审核弹窗里，删除申请是一个独立分支：

```vue
<section v-if="isDeleteReview" class="review-block">  <!-- 只有一段删除说明 -->
<section v-else class="review-block">                 <!-- 材料清单被跳过 -->
```

于是审核人**只看得到「档案号 + 档案名」**，看不到任何材料内容，就要点「通过」把
整个档案删掉 —— 这是流程缺口，不是界面偏好问题。

## 2. 目标与边界

只在**删除申请**审核弹窗里增加一个入口：

```text
查看档案  →  新标签页 /archives?archive_id=<id>&tab=content
```

- 当前审核弹窗**保持打开**（审核结论、退回原因都还在）；
- **不改**「通过 / 退回」的接口与判定；
- **不把**材料清单重新塞回删除审核弹窗（本轮刻意不让弹窗变重）。

## 3. 实现落点

### 3.1 `viewArchiveForReview()`（脚本）

放在 `openArchiveReview` 之后：

```ts
function viewArchiveForReview(): void {
  const archiveId = archiveReviewTarget.value?.id
  if (!archiveId) return
  const href = router.resolve({
    path: '/archives',
    query: { archive_id: String(archiveId), tab: 'content' },
  }).href
  const opened = window.open(href, '_blank')
  if (!opened) {
    ElMessage.warning('浏览器阻止了新标签页，请允许弹窗后重试')
    return
  }
  opened.opener = null
}
```

三点说明：

1. **用 `router.resolve` 而不是 `router.push`**：`push` 会让当前页跳走，审核弹窗的
   状态（结论 / 退回原因）随之丢失 —— 审核人只是想看完材料再回来决定。
2. **深链复用档案中心既有入口**：`/archives?archive_id=…&tab=content`
   （Phase 55 / 161），`tab=content` 直接落「材料清单」页签，管理端 / 教师端都认。
3. **⚠️ 不在 windowFeatures 里写 `noopener`**：带 `noopener` 时 `window.open()`
   按规范**永远返回 `null`**（Chrome / Firefox / Safari 一致），「被拦截」与
   「打开成功」再也分不出来 —— 每次点击都会误报「浏览器阻止了新标签页」。
   安全性由 `opened.opener = null` 手动兜住（与 `noopener` 等价）；同源地址不需要
   `noreferrer`。返回值因此才有意义：`null` 才是真被拦。

### 3.2 模板

删除申请区块末尾加一行操作 + 一句说明（不新增区块、不动结论区）：

```vue
<div class="review-delete-actions">
  <el-button link type="primary" @click="viewArchiveForReview">查看档案</el-button>
  <span class="review-delete-hint">在新标签页查看档案内容和材料，审核弹窗会保留。</span>
</div>
```

样式 `.review-delete-actions` / `.review-delete-hint` 跟在 `.review-delete-note` 之后。

## 4. 测试

新增 `frontend/src/phase169DeleteReviewViewArchive.spec.ts`（18 例），逐条对齐验收点：

| 验收点 | 断言 |
|---|---|
| 删除审核才显示 | 按钮在 `<section v-if="isDeleteReview">` 内；`isDeleteReview` 只认 `ARCHIVE_DELETE` |
| 材料清单区块不重复给入口 | `<section v-else>` 不含「查看档案」 |
| 新标签页 + 深链 | `router.resolve` + `path: '/archives'` + `archive_id` + `tab: 'content'` + `window.open(href, '_blank')` |
| 不是当前页跳转 | 函数体内无 `router.push` / `router.replace` |
| 审核弹窗保持打开 | 函数体不碰 `archiveReviewVisible`；整页只有 `submitArchiveReview` 会置 `false` |
| 无 id 不调用 | `if (!archiveId) return` 且位于 `window.open` 之前 |
| 被拦截要提示 | `if (!opened)` → `ElMessage.warning(...)`，且在 `opened.opener` 之前 |
| 结论逻辑原样 | `submitArchiveReview` 仍调 `reviewArchiveRecord`，无 `window.open` |

**改向 3 个既有守卫**（`window.open` 全禁止 → 只放行这一处）：

- `phase156PreviewUnification.spec.ts`（两处：调用点「三种非弹窗做法」+ 全仓守卫）；
- `phase155MaterialPreview.spec.ts`（「两处都不再 `window.open`」）；
- `phase101ReviewDialogDetail.spec.ts`（审核弹窗不再有 `window.open` 预览通道）。

统一口径：先把 `window.open(href, '_blank')` 这一处精确摘掉，再要求**其余位置零残留** ——
守卫原本要钉的是「不许用 `window.open` 做预览」（`window.open(blob)` / Office 原件开新页），
这个同源 URL 跳转不属于预览通道。

## 5. 门禁

- `vue-tsc --noEmit`：exit 0
- `eslint src`：0 error（3 条 warning 是 `ArchiveOverviewTab.vue` 预存在的未使用变量）
- `vitest run`：**107 files / 1218 tests passed**
- `vite build`：通过

本改造不涉及后端，无迁移、无后端测试。

## 6. 手工验收

1. 用审核人账号进「项目中心 → 待我审核」，找一条**删除申请**（`review_kind = ARCHIVE_DELETE`）；
2. 点「审核」打开弹窗 → 点「查看档案」；
3. 新标签页打开档案中心，落在**材料清单**页签（`?tab=content`），材料可预览 / 下载；
4. 回到原标签页：**审核弹窗仍在**，结论未变，可直接「通过」或「退回」。
