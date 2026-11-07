# TAMS 剩余工作路线图（Phase 110–118）

> 一句话：**还剩 7 批工作；110（材料状态单写者）已收口，下一批是 118（覆盖率补测，只加测试）。**
> 本文只回答三件事：**还做什么、按什么顺序、边界在哪**。每批的详细方案各自成文。
> 基线（2026-10-13 实测）：Git 分支 `main`，`.gitattributes` 写死 `* -text`，本仓 `core.autocrlf=false`。
> 门禁基线 = 后端 `mypy` 14 errors／5 files、`pytest` 13 failed（本机无 PG） + 1807 passed／10 skipped。
> 每批收口必须跑全量门禁，**`pytest` 与 `vitest` 通过数不得减少**。

## 1. 依赖关系

```
111（锁与幂等）─┐
               ├→ 112（破环）→ 116（数据访问边界）
110（材料状态）─┘

113（文档对账）    随时可做
114（富文本）      独立，与上面都无关
115（编排函数提取）依赖 110
118（覆盖率补测）  独立，只加测试、随时可做
```

## 2. 批次总览

| # | 主题 | 工期 | 状态 |
|---|---|---|---|
| **110** | 材料状态单写者 | 2–3 天 | ✅ **已完成**（`d28be49`） |
| **111** | 锁判据收敛 + 幂等口径 | 3–4 天 | 待开工 |
| **112** | 破环 + 依赖检查脚本 | 2–3 天 | 待开工 |
| **113** | 文档对账与索引重建 | 1 天 | ✅ **已完成** |
| **114** | 富文本：Vditor → Tiptap + PDF 升级 | 约 1 周 | 待开工 |
| **115** | 编排函数提取（configure_project / F1） | 4–6 天 | 待开工 |
| **116** | 立数据访问边界 | 1–2 周 | 待开工 |
| **117** | 前端拆组件 | 待估 | 待开工 |
| **118** | 后端覆盖率盲区收敛（**只加测试**） | 分批 | ▶ **进行中**（Step 4：`maintenance_chain_service`） |

顺序理由：**110 先做** —— 它是唯一**正在产生 bug** 的一项（Phase 109 修的就是它的产品级表现）；
**111 → 112 → 116** 是一条链（锁与幂等先收敛，破环才有意义，边界才立得住）；
**114 独立**，可插空做；**115 依赖 110**；**118 只加测试**，随时可做（不改实现）。

---

## 3. Phase 110 · 材料状态单写者（★ 先做）

一句话：**把材料状态的写入收敛到单一裁决点** —— 现在是两条通道并行，同一语义两处写，谁后跑谁说了算。

- 通道 A：`archive_service.py:3590 _sync_project_items_status()`，**5 个调用点**
  （`:2943`／`:3317`／`:3433`／`:3534`／`:3672`）。
- 通道 B：`archive_entry_service.py` 里 **10 处**直写 `item.status`（实测；交办单写「11 处」）。
- 做法：提炼「档案状态 → 材料状态」为**一个纯函数**；通道 B 的 10 处改为**调用**它；通道 A 内部也调它。
- 边界：**不改行为契约**。判据：`pytest` 通过数不变、`mypy` 不新增、`ruff` 干净。
- 详细方案：[phase110-material-status-single-writer.md](phase110-material-status-single-writer.md)

## 4. Phase 111 · 锁判据收敛 + 幂等口径

一句话：**把并行的锁判据收敛到唯一的 `assert_field_writable`。**

- 现状：`_assert_field_writable` 定义在 `maintenance_chain_service.py:5540`，**6 个调用点**
  （`:5778`／`:5850`／`:5866`／`:5876`／`:5902`／`:6008`）；
  另有 `college_locked`（`:5864` → 用于 `:5930` 的主题范围校验），`:5862-5863` 注释自述「只保留给主题范围校验」。
- ⚠️ **两个必须先定的口径（阻断项）**：
  - **D1**：学院下发、教研室修改过的字段，**能否**被覆盖？
  - **D2**：学院下发但教研室从未动过的字段，**能否**被覆盖？

  这两条决定闸门的语义，**定之前不许动代码**。
- 幂等口径：`幂等` 在 `app/services` 下实测 **58 处**（10 个文件）；唯一性实际由 DB 约束兜底
  （`maintenance.py:194 uq_department_task`、`:260 uq_maintenance_assignment`）。
  要把「靠约束兜底」写成明确口径，而不是散落注释。
- ⚠️ 顺带发现（收敛时**必须一并处理**）：死线默认值有**两个实现** ——
  `maintenance_chain_service.py:969 _deadline_default`（6 个调用点）与
  `archive_entry_service.py:1407 _entry_deadline_default`（4 个调用点）；
  `maintenance_chain_service.py:960-961` 有注释说明两者**故意**不同口径。不处理就会踩回同一个坑。

## 5. Phase 112 · 破环 + 依赖检查脚本

一句话：**先把环变成可观测指标，再拆掉「为破环而存在的延迟导入」。**

⚠️ **实测更正**：**顶层 import 图本就 0 环**（131 模块／643 顶层边，环组数 0）。
环已被**函数内延迟导入**破掉（全仓 340 条延迟边）。真正的债在**完整图**上：
**一个 10 节点 services 环 + 一个 2 节点 `core.auth` ↔ `repositories.identity_repository` 环**。

- 反向引用（`archive_entry_service` → 其它 service 的函数内延迟导入）：实测 **18 条（按导入名）**：
  `form_service` 7（交办单称其中 5 处引用私有函数）／`archive_service` 3／`system_config_service` 3／
  `form_attachment_service` 2／`archive_code_service` 1／`maintenance_chain_service` 1／`form_pdf_service` 1。
- ✅ **工具已落库**：`scripts/_check_deps.py`（零依赖、只读 `ast`；**`_check` 前缀不进部署包** ——
  见 `scripts/make_deploy_package.py:46`），输出四项：**强连通分量**、**反向边清单**、
  **service 直接 `session.*` 计数**、**层级违规**。自检 `backend/tests/test_check_deps.py`（4 例，含**合成反例**）。
- 执行顺序（交办单要求）：**先加锁环断言**（把当前环数钉住），**再动手拆**。
- service 直接 `session.*` 实测：五个大 service = **619**
  （`maintenance_chain_service` 270／`archive_entry_service` 157／`form_service` 68／`archive_service` 65／`task_service` 59）；
  全部 service 合计 **729**（交办单称 614）。

## 6. Phase 113 · 文档对账与索引重建 —— ✅ 已完成

一句话：**给 `docs/` 下 110 份文档各定状态，`README.md` 重建为唯一入口，再立一份《当前口径》。**

- 动因：README 索引停在 2026-10-03、只收录 38 份，而 `docs/` 实有 **110** 份。
- 已完成：README 重建（**114 份全覆盖、113 条链接零悬空**）、**13 份被超越文档加顶部 ⚠️ 指针**、
  新建 [当前口径.md](当前口径.md)（五块口径**每条带代码锚点**）、新建 [上线前检查清单.md](上线前检查清单.md)。
- 方案与实施记录：[phase113-doc-reconciliation.md](phase113-doc-reconciliation.md)

## 7. Phase 114 · 富文本：Vditor → Tiptap + PDF 升级

一句话：**格式口径定为「Markdown 骨架 + 受控内联 HTML」（下划线／颜色／字号）。**

- **不抛弃 Markdown、不换存储格式、存量数据零迁移。**
- 先修两个已查实缺陷：`RICH_TOOLBAR_FORBIDDEN` 里六个 key 在 Vditor 4.0.0 **不存在**；
  Word 粘贴的独立 `<u>` 会原样进字段值、被后端当纯文本印进归档 PDF。
- 后端 `form_pdf_service.py` 从「正则解析 Markdown」升级为「Markdown 骨架 + HTML 白名单 → python-docx」，
  白名单常量集中一处，**零新增依赖**。
- 前端 Vditor → **Tiptap 3.31.4**（官方 `@tiptap/markdown` 稳定且双向）；字号与缩进无官方扩展，
  自写（合计 < 100 行）。`RichTextEditor.vue` 保持外部契约不变，调用方零改动。
- **验收标准是 LibreOffice 渲染出来的 PDF**，不是 Word —— 两家在这些细节上本就有差异。
- 护栏：**能力矩阵测试**（每个能力一段样例 → 渲染 DOCX → 断言 run／paragraph 属性）。
- **不做**：页面设置（页边距／纸张／页眉页脚）、脚注、编辑器内「所见即所得的纸」。

## 8. Phase 115 · 编排函数提取（configure_project / F1）

一句话：**把巨型编排函数里的独立块摘成模块级函数，不改逻辑。**

- `configure_project` 实测 **740 行**；先摘前 130 行（v1）。
- **F1 段 343 行**，🚨 **风险最高，必须独立评审**。
- 依赖 Phase 110（材料状态先收敛，免得在编排里同时改两件事）。

## 9. Phase 116 · 立数据访问边界

一句话：**给 service 直接的 `session.*` 调用划边界。** 依赖 Phase 112。

## 10. Phase 117 · 前端拆组件

Vue 组件**不参与后端 import 环**，随时可开工。

---

## 11. 明确不做

- **不上 ONLYOFFICE / Collabora**：生产机 1.7G 内存／457M 可用／无 swap，官方最低要 2G，装不下。
- **不推倒重写**：会丢掉 2400 多个测试和踩出来的业务口径。
- **不换框架／ORM、不拆微服务。**
- **不做原方案第 8 章「任务中心与栏目解绑」**（6–10 周），除非业务方明确要「执行任务时自主选表」。
- **9/30 方案的 C 类（权限与组织）与 D 类（信息架构与体验）剩余项**：等对账表出来再动 ——
  抽核已发现 5 项实际已修，照旧清单动手会去修不存在的问题。

## 12. 已决但排期在外

用户明确：**开发期不做运维收尾**。三项已记入 [上线前检查清单.md](上线前检查清单.md)：

| 项 | 现状 | 动作 | 前置 |
|---|---|---|---|
| HTTPS | 线上 `http://112.124.62.53`，development 模式，`/docs` 与 `/openapi.json` 对外可见 | 上 HTTPS + 关调试端口 | **先处理 `COOKIE_SECURE`，不然启动即崩** |
| swap | 1.7G 内存／457M 可用／swap 为 0 | 加 2G swapfile | 已提示 OOM 风险，用户决定暂缓 |
| 备份外置 | DB dump 与 `.git` 同盘 | 每周拉一份到 `D:\work\backups` | 无 |

## 13. 编号说明

> **编号按「创建顺序」分配，不代表执行顺序。** 执行顺序见 §1 / §2。

本路线图经过两次重排，留个记录免得后人困惑：

| 工作 | 曾用号 | 现行号 |
|---|---|---|
| 材料清单平表化 | 108 | **108**（不变） |
| 项目档案分桶修复 | 108 → 109 | **109**（不变） |
| 材料状态单写者 | 110 → 112a | **110** |
| 文档对账与索引重建 | 110（已据此提交）→ 113 | **113** |
| 富文本：Vditor → Tiptap | 114 | **114**（不变） |
| 后端覆盖率盲区收敛 | （曾误记 114） | **118** |

「文档对账」一度按 110 落库并已提交（`4cb1b70` / `fd356f6`），后按统一重排改为 **113**；
文档文件名与内部引用已同步改名，**未涉及任何代码与测试**。

**已知执行顺序（与编号无关）**：**114 富文本 → 118 覆盖率 → 115 / 116 结构**。

- **114（富文本）保留历史编号** —— 2026-10-13 v3 §1.3 裁决「不改历史编号」；**覆盖率补测改用 118**
  （已于同日改名并更新全部引用）。
- 覆盖率相关文件同步改名：`phase114-backend-coverage-closure.md` → `phase118-backend-coverage-closure.md`、
  `test_phase114_configure_project.py` → `test_phase118_configure_project.py`
  （`coverage_delta.py` / `docs/README.md` / `phase110-material-status-single-writer.md` 一并更新）。
- ⚠️ 本**文件名** `roadmap-110-117.md` 为历史（起草时只排到 117）；改名会断掉全仓 12 处链接，
  故**保留旧名**，范围以**标题与本表**为准。

## 14. 每批硬约束

1. 开工前 `git add -A && git commit -m "wip: 开批快照"`；收口后提交一次。
2. 改文件一律走字节级写入（文本模式则用 `newline="\n"`）；改完**在独立进程**复核 `CRLF == 0`。
3. 每批收口跑全量门禁，**`pytest` 与 `vitest` 通过数不得减少**。
4. **不擅自部署**；每批结束停下汇报、等确认。
5. 行尾策略**不得改成 `autocrlf=true`** —— 那会把 LF 文件翻成 CRLF，破坏工具链里的 `CRLF == 0` 校验。
6. 每批收口另跑四个**结构 / 覆盖率**检查（**只报告，不作硬门禁**）：
   `scripts/_check_deps.py`（import 环 / 层级违规）、`backend/scripts/_check_cross_entity.py`（跨实体标记 + **标记数量**观察指标）、`backend/scripts/_check_dr_anchors.py`（**DR 守卫锚点反向校验**，2026-10-14 增：DR 里写的 `*.py::test_name` 被删 / 改名会在此暴露）、`backend/scripts/coverage_delta.py`（覆盖率前后对比）。**覆盖率下降要解释**。
