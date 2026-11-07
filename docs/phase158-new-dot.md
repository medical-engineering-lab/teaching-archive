# Phase 158：页签「新增」小圆点（推翻 Phase 157 的数字红点）

> 交办口径（用户裁决）：
> **红点 = 自上次查看后出现了新的档案 / 新的待配置项；查看了就消失。**
> 全站统一 `el-badge is-dot` 小圆点，**不再显示任何数字**（5 / 10 / 1 / 2 全部删掉）。

---

## 0. 为什么推翻 Phase 157

Phase 157 把红点定义成「待我处理的数量」，于是要额外维护一个汇总接口
（`GET /maintenance/workbench-summary`）来喂 3 个数字。问题有三：

1. **数字会失真**：`pending_review` / `my_pending` 的口径与列表口径各写一遍，容易不一致
   （TestCenter 里列表已筛掉 `archived`，汇总没筛 → 数字比列表多）。
2. **数字有压力感**：用户明确反馈「不需要看到一堆数字」。
3. **数字和「有没有新东西」是两件事**：看到 10 条待办并不等于「我上次看完了又来了新的」。

Phase 158 只回答一个问题：**你上次看之后，这里有没有多出你没看过的东西。**
看了就灭，再来新的再亮。

`fetchWorkbenchSummary` 接口**保留不删**（后端口径仍可能有用），但**前端不再调用**它。

---

## 1. 红点矩阵（最终版）

| 页签 | 存储 key | 判定依据 | 亮 | 灭 |
|---|---|---|---|---|
| 任务中心 · **项目档案**（主 tab） | `project-main` | 教研：新 `archive_id` **或** 新的待配置项目 | 有新的 | 进入「项目档案」 |
| 　└ **学院的项目档案**（子页签，仅教研） | `project-college` | 新的 `pending_config` id（**集合差集**） | 有新的 | 切到该子页签 |
| 任务中心 · 待我审核 | `review` | 新 `archive_id` | 有新的 | 进入「待我审核」 |
| 任务中心 · 我维护的档案 | `my-maintenance` | 新 `archive_id` | 有新的 | 进入「我维护的档案」 |
| 任务中心 · 维护档案配置 | `maintenance-config` | 新 `archive_id` | 有新的 | 进入「维护档案配置」 |
| 学院端 · 项目档案（`CollegeProjectPanel`） | `college-progress` | 新 `archive_id` **或** 新的待配置 id | 有新的 | 进入「项目档案」 |
| 教师端 · 我维护中的档案 | `teacher-pending` | 新 `archive_id` | 有新的 | 进入该页签 |

**不挂红点**的：

- 「我发布的项目档案」子页签 —— 自己发布的项目自己知道；
  新项目档案的红点落在上级「项目档案」主 tab 上。
  → **没有** `project-mine` 这个 key，代码里也不该出现。
- 教师端「已提交」「已归档」。
- 通知铃铛 —— 仍是**未读数**（另一套口径，不与档案新增合并）。

---

## 2. 存储

```text
localStorage["p158:seen:{userId}:{key}"] = { "maxArchiveId": number, "seenIds": number[] }
```

- **按 userId + 页签隔离**；`userId` 缺失 → 不存储、按首次打开处理（不跨用户串数据）。
- `maxArchiveId` 判「新增档案」；`seenIds` 判「新进入待配置」。
- **只进不退**：`maxArchiveId = max(旧值, 当前最大值)`。
  列表某一刻变短（筛选 / 分页 / 数据回收）不该让更早看过的大 id 被抹掉。
- `maxArchiveIdOf([]) = -1`（不是 0 —— `archive_id` 理论上可能取 0）。
- `archive_id` 为 `null`（孤儿维护项还没生成档案）不参与判定。
- 本轮**不建后端表**、**不做跨设备同步**。

### 三条判定原则

1. **首次打开不算新增**：没有记录 → `readSeen()` 返回 `null` → `hasNew*` 恒 `false`，
   随后 `markSeen` 写基线。基线必须在**真实数据到位后**写（空数组写基线会把全部存量判成新增）。
2. **当前页签的数据不算新增**：正在看的页签里多出来的东西用户已经看见了 → 直接并入已看、不亮。
3. **失败一律不亮**：`localStorage` 不可用（隐私模式 / 配额满 / SSR）按「已看过」处理。
   宁可不提示，也不要每次刷新都亮一堆红点。

### 「学院的项目档案」为什么必须用集合差集

不能用 `maxArchiveId`：项目可能**早就建了、后来才变成 `pending_config`**（id 比基线小），
也可能**看过之后又退回**待配置（id 已记录过）。
所以只能问「当前 pending 集合里有没有 `seenIds` 之外的成员」。

---

## 3. 实现落点

```text
utils/newBadge.ts                 存储与判定（readSeen / writeSeen / markSeen /
                                  absorbSeen / hasNewArchive / hasNewIds / maxArchiveIdOf /
                                  resetSeenForUser）
components/TabDot.vue             全站唯一小圆点（`v-if` 控制渲染，不用 `:hidden`）
views/TaskCenterView.vue          红点账本（唯一知道「哪个页签正被看」的地方）
components/ProjectArchiveBoard.vue   报数：newArchiveMax / pendingConfigIds / focus
components/CollegeProjectPanel.vue   报数：maxArchiveId / pendingConfigIds
components/MyMaintenancePanel.vue    报数：archiveIds
components/MaintenanceConfigPanel.vue 报数：archiveIds
components/TeacherArchiveTabs.vue    自己记账（teacher-pending）
```

### 架构约定：子组件只报数，父组件点灯

子面板 `emit('dot-state', …)` 上报**当前列表的 id 快照**，不自己决定亮不亮 ——
「哪个页签正在被用户查看」只有 `TaskCenterView` 知道。子组件各自计时会打成一团。

```
面板加载完成（loading 归 false）
    └─ emit('dot-state', 快照)
          └─ TaskCenterView.refreshDots()
                ├─ 正在看 → markSeen(并入已看) + 灭灯
                └─ 没在看 → hasNewArchive / hasNewIds → 亮/灭
```

### ⚠️ `el-badge` 的两个坑

1. **`is-dot` 模式不读 `value`**：给了数字也不显示，但代码里留着 `:value="n"` 会误导后人。
2. **`:hidden` 会留下空节点**：`el-badge__content` 仍在 DOM 里，只是不可见 ——
   距离 / 布局 / 无障碍都会受影响。所以 `TabDot` 用 **`v-if`** 控制渲染。

---

## 4. 通知：教师抽屉删除

- 删掉 `NotificationBell` 里的 `el-drawer` / `centerVisible` / `isTeacher` 分支。
- 删掉路由守卫里「教师访问 `/notifications` → 重定向 `/dashboard`」的分支。
- **所有角色**统一进 `/notifications`。

理由：抽屉与通知页是同一份列表的两套外壳，多维护一套必然口径分叉
（Phase 157 已经为此吃过苦头：列表抽成组件后，抽屉还得单独处理样式与高度）。

铃铛角标仍是**未读数**，与页签的「档案新增」小圆点是两回事，**不要合并**。

---

## 5. 测试

`src/phase158NewDot.spec.ts`（54 条）：

| 分组 | 覆盖 |
|---|---|
| 新增档案 | 首次不亮 / 新增亮 / 写入即灭 / 只进不退 / null 过滤 / `archive_id=0` / 空集返回 -1 |
| 新进入待配置 | 差集命中（id 比基线小也亮）/ 全看过不亮 / 退回不重亮 / `mergeIds` 开关 / 去重升序 |
| 隔离与降级 | 按 userId / 按 key / userId 缺失 / 记录损坏 / localStorage 抛错 / `resetSeenForUser` |
| 形态 | `TabDot` 无 `:value`、无 `:hidden`；6 个组件文件都无数字 badge |
| 数据来源 | 6 个 key、无 `project-mine`、四面板 `dot-state`、loading 中不上报、pending 用集合 |
| 通知 | 路由不再重定向教师、铃铛无抽屉、「查看全部」跳同一页、角标仍是未读数 |

`src/phase157NotificationAndDot.spec.ts` 的红点部分已按新口径重写（保留通知部分的契约）。

---

## 6. 验收

- [x] 新建项目档案（`archive_id` 更大）→ 项目档案主 tab 亮
- [x] 进入项目档案 → 灭；刷新不回来
- [x] 新建待配置项目 → 「学院的项目档案」子页签亮
- [x] 已看过的 pending 项目不再亮；**后来**进入 pending 的项目亮
- [x] 「我发布的项目档案」没有 badge
- [x] 所有页签没有数字 badge，只有 `is-dot`
- [x] 教师访问 `/notifications` 不再重定向

---

## 7. 明确不做

1. 不做后端表 / 跨设备同步（只用 `localStorage`）。
2. 不给「我发布的项目档案」加红点。
3. 不把通知未读数并入档案新增（两套口径）。
4. 不做「红点数字」的任何形式（不显示 99+、不显示总数）。
5. 不给「已提交」「已归档」加红点（它们只会变多、不会变少，红点没有意义）。
