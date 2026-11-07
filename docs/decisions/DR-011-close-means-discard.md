> **Phase 191 状态：** 本文涉及的旧删除/代操作/草稿物理丢弃契约已被 Phase 191 取代。

# DR-011 · 抽屉的关闭 = 放弃（确认框的 ✕ / Esc = 取消）

- **状态**：**现行有效**（2026-10-17 用户裁决 = 方案 A）；
  ⚠️ **§12 已收回本 DR 的一条**：确认框上的 ✕ / Esc 由「放弃」**回退为「取消」**（Phase 139）——
  抽屉的 X / Esc 仍**弹**确认框，但只有按钮才删
- **反转眼**：Phase 133「抽屉 X·Esc = 继续」——本 DR **反转**该条（仅限本 DR 覆盖的两个确认框）；
  Phase 139 再退回「确认框 ✕ / Esc = 取消」（§12）
- **生效范围**：**两个宿主**共用的两处关闭钩子 —— `ArchivesView::onDrawerBeforeClose`（手工档）
  与 `ArchiveDetailDrawer::onBeforeClose`（「修改中」档）；抽屉壳的改动对 `ArchivesView`
  与 `MyMaintenancePanel` 两个实例同时生效
- **零后端**：后端判据（`_discard_guard_reason` / `_can_discard_draft` / `can_discard_amend`）一字未动

---

## 1. 撞车在哪

两个「关闭前确认」此前都把 **X / Esc** 当成「**继续**」：

| 场景 | 确认 | 取消 | X / Esc（改前） |
|---|---|---|---|
| 手工档（未提交草稿） | 「放弃并离开」 | 「继续填写」 | **继续填写**（不关、不删） |
| 「修改中」档（归档后修改未提交） | 「提交本次修改」 | 「废弃本次修改」 | **继续修改**（不关、不弃） |

问题：**确认框本身就是「要不要丢」的决策点**。用户已经按下关闭、并且已经看到「这份档案还没有提交 /
本轮修改还未提交」这句话，此时再按 X / Esc 的语义是**「我不想走这个流程了」**，
而不是「我刚才其实想继续编辑」。前者被静默当成后者，等于**弹窗白弹**——
用户被迫再点一次「继续填写 / 继续修改」才能表达「我确实要关」。

## 2. 裁决 A（采纳）

**抽屉的 X / Esc 照旧弹确认框；确认框上的 X / Esc = 放弃。**

- 「抽屉的 X / Esc」→ **仍然**触发 `before-close`（拦截、弹框）——**不**变成「直接丢」；
- 「确认框上的 X / Esc」→ 与「放弃」**同一分支**。

> ⚠️ **§12 已收回本节的「确认框 X / Esc = 放弃」**（Phase 139，2026-10-17 用户实测）：确认框上的
> ✕ / Esc 现为**取消**（=「继续填写」/「继续修改」），**只有按钮才删**；抽屉的 X / Esc 仍**弹**确认框。
> 下面 §3 的代码片段是 Phase 137 当时的样子，**以 §12 为准**（§12 有完整的三层语义表）。

## 3. 两处落点

### 3.1 手工档（`can_discard_draft === true`）—— `ArchivesView::onDrawerBeforeClose`

`ElMessageBox.confirm` 的 `catch (action)` 由「一律 `return`（继续填写）」改为：

```text
catch (action) {
  if (action !== 'close') return      // 取消（「继续填写」）= 留在详情、不删
}
                                      // close 不 return ⇒ 落到下面
await discardDraftArchive(archiveId)  // 与「放弃并离开」**同一条**分支
ElMessage.success('已放弃该草稿'); await load(); done()
```

- **文案一字未改**：title「档案尚未提交」/ message / 「放弃并离开」/「继续填写」逐字保留
  （只改行为，不改字）；
- 丢弃失败 → `notifyError` 且 **不关抽屉**（保住「绝不静默关闭」）；
- 覆盖：教师端「我的档案」+ 学院端「档案中心」（同一个 `ArchivesView`）。

### 3.2 「修改中」档（`has_pending_amend && can_submit_amend`）—— `ArchiveDetailDrawer::onBeforeClose`

**确认框改成两个按钮，并移除「提交本次修改」**：

| 出口 | 改前 | 改后 |
|---|---|---|
| 确认 | 提交本次修改 | **废弃本次修改** |
| 取消 | 废弃本次修改 | **继续修改** |
| X / Esc | 继续修改（不关） | **废弃本次修改并关闭**（与确认同分支） |
| 灰罩点击 | 关闭 = 继续修改 | **不关闭**（`closeOnClickModal: false`） |

文案：`本轮修改还未提交。关闭将放弃本轮修改，内容会回滚到修改前。`（title 仍为「有未提交的修改」）

行为：`catch (action)` → `if (action !== 'close') return`，随后与确认**共用**一条
`if (await onDiscardAmend()) done()`；废弃失败**不关抽屉**（留详情重试）。

## 4. 为什么必须重排按钮、并且移除「提交本次修改」

两个理由，缺一不可：

1. **`ElMessageBox` 只有两个按钮**。要把「X / Esc = 废弃」加进来，就必须有第三个语义出口；
   若把「确认」继续留给「提交」，那确认框里**再没有「继续」出口** ——
   用户想「我改主意了，继续编辑」只能去按 X / Esc，而 X / Esc 已经被判给「废弃」。
   所以**取消**必须改成「继续修改」。
2. **关闭流程只承载「留 / 弃」**。提交是**有后果的正向操作**（进审核 / 免审直接生效），
   它的位置在**抽屉右上角主按钮**（`resolvePrimaryAction` → `submit_amend`）。
   把「提交」塞在「关闭前确认」里，等于让用户在「我要关掉它」的心理预期下撞上一个
   「提交并进审核」的大按钮 —— 这是把两类意图混在同一个弹窗里。移除后，关闭弹窗的语义
   收敛为一句：**要么留下，要么放弃**。

> 副作用：`onSubmitAmendFromDetail(confirmed = true)` 这条「外层已确认」的复用入口**不再有调用方**
> （提交只走主按钮，`confirmed` 取默认 `false`）。参数**保留不动**（不改主按钮调用形态），
> 仅把 docstring 改准。

## 5. 为什么两个确认框都加 `closeOnClickModal: false`

Element Plus 的 `ElMessageBox.confirm` **默认** `closeOnClickModal: true` —— 点一下灰罩就关闭，
产生的正是 `'close'`。在本 DR 之前那等于「继续」，**无副作用**；现在它等于
**「放弃 + 物理丢弃」**（手工档连记录都不留）。代价太高，故两个框都**显式关掉**：
误点背景不再等价于一次不可撤销的删除。

## 6. 明确**未采纳**：方案 B（抽屉 X / Esc 直接丢、不弹）

- **物理删不可撤销**：手工档的丢弃是**物理删除且不留记录**（Phase 96 §3 口径），
  抽屉一层就丢 = 用户误按一次 Esc 就没了，且后台没有回收站可捞；
- **Esc 误触率最高**：Esc 是「退出当前焦点」的通用肌肉记忆（关输入框、关下拉、退出全屏…），
  把它直接绑到「物理删除」上，是把最高频的误触手势接到最低容错的动作上；
- 确认框是**唯一**能把「这一步会丢东西」讲清楚的位置（message 里写明了后果）——
  去掉它等于把不可逆操作做成静默。

## 7. 与 Phase 133 的关系（**本 DR 反转该条**）

| Phase | 口径 | 现状 |
|---|---|---|
| Phase 96 §3 | 未提交草稿关闭 → 弹确认 → 确认即物理丢弃 | 仍有效 |
| Phase 133 | 确认框的「X / Esc = 继续」（防误删） | **本 DR 反转**：X / Esc = 放弃 |
| Phase 102 §5 | 「修改中」关闭三选（提交 / 废弃 / 继续） | 三选降为两选（留 / 弃）；提交移交主按钮 |

**没有反转的部分**：抽屉自身的 X / Esc **仍然会拦截并弹确认框**；「取消」仍然是**安全侧**
（留在详情、什么都不做）；失败仍然不关闭。

## 8. 不变式（本批不许动）

1. 后端判据一字不改（`_discard_guard_reason` / `_can_discard_draft` / `can_discard_amend`）；
2. 手工档 message / title / 两个按钮文字**逐字不变**；
3. 「丢弃 / 废弃失败 → 不关闭、报错」不变；
4. 不新增第三个按钮（`ElMessageBox` 只有两个，第三义由 X / Esc 承担）；
5. 抽屉的 X / Esc **不**做成「直接丢」（方案 B 未采纳）。

## 9. 守卫测试

主守卫 = `frontend/src/phase137CloseMeansDiscard.spec.ts`（**前端锚点必须写全路径**，裸 `::` 只认 `test_` 标识符）：

- **手工档（源码契约）** —— `ArchivesView` 无挂载测试台，沿用本仓 `source('./views/ArchivesView.vue')` 惯例：
  - `Phase 191 已废止该锚点` —— 闸门（`catch { return false }`）在丢弃之前（✕ / Esc 走不到删除）
  - `Phase 191 已废止该锚点` —— **唯一**删除入口（正向保留）
  - `Phase 191 已废止该锚点` —— 失败分支不放行
  - `Phase 191 已废止该锚点` —— `closeOnClickModal: false`
- **「修改中」（真实挂载 + 假 `ElMessageBox.confirm` 三种结局）**：
  - `frontend/src/phase137CloseMeansDiscard.spec.ts::④ 确认框 ✕ / Esc` —— Phase 139 起 = 取消（不废弃 / 不关）
  - `frontend/src/phase137CloseMeansDiscard.spec.ts::⑤ cancel（「继续修改」）`
  - `frontend/src/phase137CloseMeansDiscard.spec.ts::⑥ 确认（「废弃本次修改」）`
  - `frontend/src/phase137CloseMeansDiscard.spec.ts::两按钮：取消 =「继续修改」`
  - `frontend/src/phase137CloseMeansDiscard.spec.ts::⑦ 既非手工草稿`

**旧守卫反向钉**（不是删断言）：`frontend/src/phase96DraftDiscard.spec.ts` 与
`frontend/src/phase102DeleteAmendWorkflow.spec.ts` —— 前者原本钉 `if (action !== 'close') return`（关切换语义），
Phase 139 起改为**断言它已消失**（`expect(...).not.toContain(...)`）+ `distinguishCancelAndClose` 已移除；
后者把「取消 = 废弃」「确认 = 提交」两条正向断言**反过来**钉，并显式断言
`onSubmitAmendFromDetail(true)` 已不在关闭流程里。

## 10. 登记（本批**不做**）

- **`MyMaintenancePanel` 的抽屉实例没传 `beforeClose`** ⇒ 从「维护配置面板」打开手工草稿时
  既不弹、也丢不了。它不是手工档的入口，本批不动；若将来有人从那里打开手工档，
  行为会与档案中心不一致（已知差异，非缺陷）。
- 「修改中」档的「提交」入口**只剩**右上角主按钮 —— 若某宿主没渲染主操作条
  （`ArchivePrimaryAction`），该档在此宿主里将**无法**提交。当前两个宿主都渲染，无此问题。

## 11. 覆盖补全：离开页面 / 路由（Phase 138）

> **本节是同一裁决的覆盖补全，不另开 DR。** 2026-10-17 用户实测：建档后打开详情抽屉，
> 点浏览器**后退**（或点左侧菜单），那份「从未提交的手工草稿」**留下来了** ——
> 上面 §3 的关闭钩子**一次都没跑**。

### 11.1 为什么 `before-close` 覆盖不到卸载

抽屉是**组件状态**，不是路由：`ArchivesView::openDetail` / `openDetailById` 只设
`detailArchiveId` + `detailVisible`，**不 push 路由、不改 query**。于是：

| 动作 | 会发生什么 | §3 的钩子 |
|---|---|---|
| 点抽屉 X / Esc / 遮罩 | `el-dialog` 触发 `before-close` | ✅ 跑 |
| 浏览器后退 / 点左侧菜单 | **路由离开** → `ArchivesView` 卸载 → 抽屉随组件销毁 | ❌ 一次都不跑 |
| F5 / 关标签页 | 整页卸载（浏览器甚至不允许在卸载时发异步请求） | ❌ 一次都不跑 |

⇒ 结论：`before-close` **只覆盖「用户主动关抽屉」**，覆盖不了「页面被带走」。

### 11.2 补法：两个出口，共用**同一个**判定

新增 `ArchiveDetailDrawer::canClose(): Promise<boolean>`（`true` = 放行），
三个出口都走它 —— 确认框因此**只会弹一次**：

1. `el-dialog` 的 `before-close` → `onBeforeClose(done)` = `if (await canClose()) done()`；
2. **`onBeforeRouteLeave`** → 直接 `return canClose()`：返回 `false` 即**取消导航**（地址栏回弹）；
   与仓库既有范式同源（`FormFillView` 的 `onBeforeRouteLeave`）；
3. `beforeunload`（F5 / 关标签页）→ **不走 `canClose`**，只做原生提示（见 11.4）。

判定顺序逐条照搬原 `onBeforeClose`，只是把 `done()` 换成 `return true`：
提交/废弃进行中 → `false`；「修改中」→ §3.2 的两按钮确认框（取消 = 继续修改 ⇒ `false`，
确认 或 X·Esc ⇒ 废弃成功才 `true`）；其余 → 透传宿主；宿主没传 → `true`。

### 11.3 props 契约升级：`beforeClose` → `beforeCloseAsync`

| | 旧（Phase 96 §3.4） | 新（Phase 138） |
|---|---|---|
| 形状 | `beforeClose?: (done: () => void, canDiscardDraft: boolean) => void` | `beforeCloseAsync?: (canDiscardDraft: boolean) => Promise<boolean>` |
| 宿主能否得知「放不放行」 | ❌ `done()` **无法 await** | ✅ 返回值就是答案 |

**理由**：`onBeforeRouteLeave` 必须**同步拿到 boolean** 才能取消导航；回调式的 `done()`
在守卫里等于「弹了框、然后不知道结果」。只有 `ArchivesView` 传这个 prop
（`MyMaintenancePanel` 不传）⇒ **直接替换，不保留两套契约**（并存必然漂移）。

`ArchivesView::beforeCloseAsync` 的逻辑与文案**逐字保留** §3.1，只把 `done()` 换成
`return true`；`catch` 里 `action !== 'close'` ⇒ `return false`（**连导航一起取消**）；
丢弃失败 ⇒ `notifyError` + `return false`（**不静默放行**，否则导航会穿过一个失败的丢弃）。

### 11.4 已知差异：F5 / 关标签页后草稿**仍在**

`beforeunload` 里**只能** `preventDefault()`（浏览器弹出自己的确认），**不能丢弃**：
卸载期间页面已在销毁，异步请求发不出去 —— 用户点「离开」后草稿留在库里。

**为什么不建议 `sendBeacon` 补**：
- 它没有回执，**成功 / 失败都不知道**；
- 本 DR 的丢弃是**物理删除、不留记录**（§3.1）—— 一个「可能没送到、也可能重复送」的
  请求绑在不可逆操作上，误删风险远大于收益；
- 卸载期间页面状态不可信（`detail` 可能已被父级改过），拼不出可靠的判定。

⇒ **登记为已知差异，不修**。要真正堵住只能改成「草稿有服务端 TTL 自动清理」这类后端方案，
不在本 DR 范围内。

### 11.5 不变式（Phase 138 追加）

1. `canClose` 是**唯一**的确认点 —— 路由守卫里**不许**再弹第二遍确认；
2. **`!props.visible` 直接放行**：`detail` 在关抽屉后**不清空**（避免关闭动画闪空），
   所以「上次开过的手工草稿」会残留在里面。若只按 `detail` 判，关掉抽屉再点菜单会
   **再弹一次**「档案尚未提交」，而那次丢弃必然失败（档案已删）⇒ **导航被永久卡住**；
3. `beforeunload` **只提示、不丢弃**（11.4），且同样受第 2 条约束（抽屉没开不打断刷新）；
4. 手工档确认框的 title / message / 按钮文字**仍逐字不变**（§3.1）；
5. 零后端：判定仍只读后端能力位（`can_discard_draft` / `can_submit_amend`）。

### 11.6 守卫测试

主守卫 = `frontend/src/phase138RouteLeaveGuard.spec.ts`（**部分 mock `vue-router`**：
`importOriginal` 保住其余导出，只把 `onBeforeRouteLeave` 换成「收进数组」的桩，
然后**手动调用**守卫、断言**返回值** —— 断言的是「导航真的被取消」，不是「没报错」）：

- `frontend/src/phase138RouteLeaveGuard.spec.ts::① 没打开任何档案`
- `Phase 191 已废止该锚点` —— 已关 + 残留草稿仍放行
- `Phase 191 已废止该锚点` —— **导航被取消**
- `Phase 191 已废止该锚点`
- `Phase 191 已废止该锚点`
- `frontend/src/phase138RouteLeaveGuard.spec.ts::④ 确认框「取消」（继续修改）` —— 不废弃
- `frontend/src/phase138RouteLeaveGuard.spec.ts::⑤ 确认框 ✕ / Esc（Phase 139 起 = 取消）` —— 守卫返回 false（导航被取消）
- `frontend/src/phase138RouteLeaveGuard.spec.ts::⑥ 废弃失败`
- `frontend/src/phase138RouteLeaveGuard.spec.ts::⑦` —— 提交 / 废弃进行中
- `Phase 191 已废止该锚点`
- `Phase 191 已废止该锚点`
- `Phase 191 已废止该锚点` —— 不打断刷新
- `frontend/src/phase138RouteLeaveGuard.spec.ts::⑪ 卸载后监听器被移除`
- `Phase 191 已废止该锚点` —— 抽屉自己的 `before-close` 回归

**旧守卫反向钉**（不是删断言）：
- `frontend/src/phase96DraftDiscard.spec.ts` —— `:before-close="onDrawerBeforeClose"` ⇒
  `:before-close-async="beforeCloseAsync"`，并显式断言旧名已消失；
- `frontend/src/phase102DeleteAmendWorkflow.spec.ts` —— `if (await onDiscardAmend()) done()` ⇒
  `return await onDiscardAmend()`；
- `frontend/src/phase137CloseMeansDiscard.spec.ts` —— 手工档的「关抽屉」从 `done()` 改钉
  `return true`；`⑦` 因 `onBeforeClose` 变成异步判定，补一拍 `flushPromises()` 后再断言 `done`。

### 11.7 覆盖范围（登记）

- `ArchivesView` 的两个入口（教师端「我的档案」+ 学院端「档案中心」）**都被覆盖**；
- `MyMaintenancePanel` 仍不传 `beforeCloseAsync` ⇒ 从「维护配置面板」打开**手工档**时不拦
  （那里没有手工档入口）；但**「修改中」档在它下面同样被拦** —— 逻辑在抽屉里，这是期望的；
- 浏览器**强杀进程** / 断网后关闭标签页 ⇒ 无从拦截，草稿仍在（11.4 的极端版本，登记即可）。

## 12. 反转的反转：确认框的 ✕ / Esc = 取消（Phase 139）

**用户实测（2026-10-17）**：点确认框**右上角的 ✕ 也直接撤档** —— 不对。✕ 的通用语义是**取消**，
而这条路径是**物理删、不可撤销**；Phase 137 把 `distinguishCancelAndClose` 开着、并在 `catch` 里
把 `'close'` 当放弃，**过激**，本批回退。**方案 B（抽屉 X / Esc 直接丢）仍未采纳**（§6 不变）。

### 12.1 三层语义（别混）

| 动作 | 语义 | 后果 |
|---|---|---|
| **抽屉**的 X / Esc | **唤出**确认框 | 什么都不删；用户还可以在确认框里选「继续」 |
| **确认框**的 ✕ / Esc | **取消**（=「继续填写」/「继续修改」） | 不删、不关，且**取消导航**（留在原地） |
| **按钮**（「放弃并离开」/「废弃本次修改」） | **放弃** | 执行物理删除 / 回滚本轮修改；成功才关 / 放行 |

### 12.2 改法（两处，都只是「关掉区分」）

1. `ArchivesView::beforeCloseAsync`（手工档）：删 `distinguishCancelAndClose: true`；`catch` 一律
   `return false`（不再有 `if (action !== 'close')` 分支）；
2. `ArchiveDetailDrawer::canClose`（「修改中」）：同上；「废弃本次修改」按钮仍
   `return await onDiscardAmend()`。

**逐字未动**：title / message / 两个按钮文字 / `closeOnClickModal: false` / 判定顺序
（`!props.visible` 早退 → 提交中 → 「修改中」→ 透传宿主）—— 三条早退与透传**一行不动**。

### 12.3 保留（本批**不**收回的三条）

- `closeOnClickModal: false`：点灰罩**不**关闭 —— 这条确认框承载不可撤销的删除，误点背景不该等于「放弃」；
- **离开页面 / 路由**（§11）：后退 / 点菜单仍走 `onBeforeRouteLeave`，**可取消导航**；
- **`beforeunload`**（F5 / 关标签页）：仍只**原生提示**，不自动丢弃（§11.4 的已知差异不变）。

⇒ 净效果：Phase 137 + 138 的**拦截全在**（抽屉 X / Esc 弹确认、灰罩不关、修改中两按钮、提交移出关闭流程、
路由离开与 beforeunload 拦截），只把「确认框 ✕ / Esc」的语义从「放弃」改回「取消」。

### 12.4 不变式

1. **只有按钮才删** —— 任何「关掉对话框 = 删除」的写法都不许再出现（`catch` 一律 `return false`）；
2. 两处 `catch` **不再绑定 `action`** —— 绑它就会有人再写 `if (action === 'close')` 分支；
3. 抽屉 X / Esc **仍弹**确认框（不退回「直接关」）；
4. 灰罩仍不关闭、失败仍在原地报错、`canClose` 仍是**唯一**确认点（路由守卫里不再弹第二次）。

### 12.5 守卫测试

- `Phase 191 已废止该锚点` —— 手工档：闸门（`catch { return false }`）在丢弃之前、`distinguishCancelAndClose` 已移除；
- `Phase 191 已废止该锚点` —— `done()` 只在 `canClose()` 放行时调；
- `frontend/src/phase139ConfirmCloseMeansCancel.spec.ts::✕ / Esc（` —— 「修改中」真实挂载：✕ ⇒ 不废弃、不 `done()`
- `Phase 191 已废止该锚点` —— 旧「✕ = 放弃」用例**反向钉**
- `frontend/src/phase138RouteLeaveGuard.spec.ts::⑤ 确认框 ✕ / Esc（Phase 139 起 = 取消）` —— 路由守卫**返回 false**（导航被取消）
