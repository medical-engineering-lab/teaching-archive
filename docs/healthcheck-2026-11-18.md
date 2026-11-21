# TAMS 项目体检报告（2026-11-18）

> **体检对象**：`H:/档案`（TAMS 教学档案管理系统，Vue 3 + FastAPI 单仓库前后端）
> **基线提交**：`c59e844`「初始导入：TAMS 教学档案管理系统」（2026-11-07，仓库唯一提交）
> **工作区快照**：体检前 194 个未提交条目（108 修改 / 85 未跟踪 / 1 删除），`git diff --stat` = 109 files changed, +12,155 / −10,125。
> 本报告落盘新增 3 个体检脚本 + 本报告后为 **198** 条目。
> **执行时间**：2026-11-18 16:29 – 16:40（GMT+8）
> **执行环境**：Windows 11 + Git Bash；WSL `Ubuntu-20.04` 运行中；后端测试用**临时审计 venv**（Python 3.13.14，建于 `%TEMP%\tams-hc\venv`，未触碰生产 venv）
> **口径声明（重要）**：本次本地测试**不连真实 PostgreSQL**（`tests/conftest.py` 将 `DATABASE_URL` 指向 `127.0.0.1:1`）。因此本地覆盖率数字只能与冻结基线（60.91%）比较，**不能**与 CI 的 `--cov-fail-under=80` 直接对比。详见 §5。

---

## 1. 结论摘要

**一句话**：**运行中的系统是健康的，代码仓库的门禁是全红的。**

线上服务、部署产物、数据口径三者互相自洽（这是最关键的三个"事实"都对得上）；但任何人此刻 clone 仓库并按 CI 流程验证，后端 3 个 gate 全部失败、后端测试在**收集阶段**就中断，1 个 P0 级构建通道（Docker）会产生白屏站点。

| 维度 | 判定 | 关键依据 |
|---|---|---|
| 运行态 | 🟢 绿 | `/health` = `alive`；`/api/v1/system/health` = `ready`（postgres/redis/storage 全 true）；8088 入口 200；4 个 Celery 队列全部为 0；backend.log `ERROR` = 0 |
| 产物一致性 | 🟢 绿 | 本地产物 / 部署目录 / HTTP 实际响应 **三方 sha256 完全相同**（`0aba15fe…`，`index-BU_bFtWC.js`，47 个 assets） |
| 数据口径 | 🟢 绿 | 档案 167 = 162 归档 + 5 草稿；维护项 27 全 pending；账号 20；授权 4；年度任务 10 / 任务项 45 —— 与 11-18 文档记载**逐项一致** |
| 前端质量与测试 | 🟢 绿（带 1 黄） | `vue-tsc --noEmit` 退出 0；vitest **133 文件 / 1560 用例全绿**（87.86s）；`eslint src` 仅 4 warning、0 error。黄点在 `eslint .` 的 12,718 条（全部来自 `dist-new/`，见 §5.2） |
| 后端测试 | 🔴 红 | 默认执行时 `tests/test_seed_demo.py` **导入失败 → Interrupted → 0 个用例被执行** |
| 后端门禁 | 🔴 红 | `ruff check app tests scripts` = 4 错；`mypy app` = 17 错 / 7 文件；覆盖率 69.04% < CI 门槛 80% |
| 部署通道（Docker） | 🔴 红 | `frontend/dist` 的 `assets/` 目录为 **0 个文件**，而 `frontend/Dockerfile:13` 是 `COPY dist` → 必然白屏 |
| 文档一致性 | 🟡 黄 | `HANDOVER.md` / `DEPLOYED_VERSION.md` / `README.md` 三处版本与进度信息已过期；根 `.env.example` 不存在却被 3 处文档引用 |

### 立即处理 Top 5（按"坏了会怎样"排序）

| # | 问题 | 后果 | 位置 |
|---|---|---|---|
| 1 | `tests/test_seed_demo.py` 导入已被改名的 3 个符号 | 整个后端测试套件无法收集，覆盖率/回归全部失效 | `backend/tests/test_seed_demo.py:9-16` ↔ `backend/scripts/seed_demo.py` |
| 2 | `frontend/dist` 缺 `assets/` | Docker 构建产出白屏站点（当前演示走 WSL 直连 `/opt/tams/dist`，所以没暴露） | `frontend/Dockerfile:13`、`frontend/dist/index.html` |
| 3 | `0066_archive_assign_status` 迁移文件未入库 | 新环境 `alembic upgrade head` 停在 0065，与现库（0066）错配 | `backend/migrations/versions/0066_archive_assign_status.py`（`??` 未跟踪） |
| 4 | `form_docx_source.py:40` 硬编码他机路径 `D:\work\jaioxuedangan\…` | 换机即 7 条测试失败；模板/打印链路无法在干净环境验证 | `backend/scripts/form_docx_source.py:40` |
| 5 | 权限码 `68 → 70`、forms 路由新增 3 个 CRUD 端点，两处断言未同步 | 2 条真实回归被长期掩盖 | `backend/tests/test_bootstrap_data.py`、`backend/tests/test_form_engine.py` |

---

## 2. 体检方法

### 2.1 只读边界

本报告所有结论来自只读操作。**未执行**任何写生产库、改建库、覆盖产物的命令，具体禁令见下表。

| 操作 | 副作用 | 本次处理 |
|---|---|---|
| `git status / diff / log`、`wc`、`grep`、`find`、`du` | 无 | 执行 |
| `npx vue-tsc --noEmit`、`npx eslint`、`npx vitest run` | 无（不落产物） | 执行，日志写入 `%TEMP%` |
| `uv venv` + `uv pip install` | 有（网络/磁盘） | 执行，**建在仓库外的 `%TEMP%\tams-hc\venv`** |
| `pytest --cov` | 有（`__pycache__`/`.pytest_cache`/coverage.json） | 执行，`PYTHONDONTWRITEBYTECODE=1` + `-p no:cacheprovider` + json 输出到 `%TEMP%`；三者均已在 `.gitignore` |
| `curl` 健康探针、`ss`、`pgrep`、`redis-cli llen` | 无 | 执行 |
| `psql -tAc "SELECT …"` | 无 | 执行，脚本内**只允许 SELECT** |
| `alembic heads` / `SELECT version_num` | 无 | 执行，**未执行** `upgrade`/`downgrade` |
| `npm run build` / `vite build` | **重度**：会覆盖 `frontend/dist`（"缺 assets"的证据会被破坏） | **未执行** |
| `alembic upgrade/downgrade` | **重度**：改生产库 | **未执行** |

### 2.2 三处口径必须分开看

1. **生产 venv**：`/opt/tams/venv` = Python **3.11.0**，56 个包，无 pytest/ruff/mypy。只用于 `alembic heads` 与健康探针。
2. **审计 venv**：`%TEMP%\tams-hc\venv` = Python 3.13.14（与 `Dockerfile`/`pyproject.toml`/CI 声明的 3.13 一致），按 `requirements-dev.txt` 装全。
3. **"Python 3.13 声明 vs 生产 3.11 运行"本身就是一条发现**（见 §9 P1-06）。

### 2.3 降级与未验证

未能取到数字的格子一律写「未验证」并指向附录 B，不写 0、不写推测值。

---

## 3. 仓库状态

### 3.1 快照

| 指标 | 值 |
|---|---|
| 分支 / HEAD | `main` → `origin/main`，`c59e844` |
| 提交总数 | **1**（历史被重打包，`HANDOVER.md` 自述"原仓库历史对象损坏"） |
| 未提交条目 | 194（体检前）→ 198（本报告 + 3 个体检脚本） |
| 条目构成 | 108 修改（` M`）/ 85 未跟踪（`??`）/ 1 删除（`D scripts/_probe_project.py`） |
| diff 规模 | 109 files changed, +12,155 / −10,125 |
| 仓库总体积 | 458 MB（`.git` 36 MB、`frontend/node_modules` 318 MB、`backend/fonts` 54 MB、`docs` 9.4 MB） |

### 3.2 未跟踪条目分布（88 项，含本次新增 3 个脚本）

| 扩展名 | 数量 | 说明 |
|---|---|---|
| `.sh` | 54 | 几乎全是 `scripts/_xxx.sh` 一次性诊断/数据手术脚本 |
| `.py` | 17 | `backend/scripts/` 数据重建脚本 + `scripts/verify_*.py` 实测脚本 |
| `.ts` | 7 | `frontend/src/phase209~215*.spec.ts` 新增回归用例 |
| `.txt` / `.dump` / `.mjs` / `.bat` | 2 / 2 / 1 / 1 | 2 个数据库备份 dump、`启动TAMS.bat` 等 |
| 目录（未展开） | 4 | `backups/`、`docs/screenshots/`、`frontend/scripts/`、`scripts/sql/` |

其中 **57 个** 是 `_` 前缀脚本（一次性产物）。按扩展名口径，`frontend/src` 有 81 条改动、`backend/app` 13 条、`backend/scripts` 12 条。

### 3.3 单提交历史的真实代价

只有 1 条提交 + 194 处未提交改动，意味着：`git blame` 全指向同一行、`git bisect` 不可用、任何回滚都是"全有或全无"。这不是风格问题，而是**故障定位能力为零**——本次体检就有两个问题（§5.3 的两条真实回归）恰好卡在这条缝里，无法判断是哪次改动引入的。

---

## 4. 代码质量与技术债

### 4.1 体量

| 部分 | 文件数 | 行数 |
|---|---|---|
| `backend/app`（生产代码） | 139 | **64,695** |
| `backend/tests` | 194 | 73,633 |
| `frontend/src` 生产代码（`.vue` + `.ts`，不含 spec） | — | **39,983**（其中 `.vue` 27,914） |
| `frontend/src` 测试（`*.spec.ts`） | 133 | 28,730 |
| API 端点 | — | **276**（+ `main.py` 顶层 `/health` = 277） |
| 数据表 | — | **44** |
| Alembic 迁移 | — | 67（版本号到 0066） |

> 统计方法注意：`find … -exec wc -l {} +` 在文件数多时会分批输出多个 `total` 行，必须用 `awk` 求和，否则会取到最后一批的小计（本次实测曾误得 `frontend spec = 2,945`，真值 28,730）。

### 4.2 巨型文件（后端 Top 8）

| 行数 | 文件 | 备注 |
|---|---|---|
| **8,513** | `app/services/maintenance_chain_service.py` | 一个文件覆盖词条/学院任务/教研室承接/配置/下发/撤销/项目/工作台 8 个领域 |
| **6,373** | `app/services/archive_entry_service.py` | 材料与年度记录主链 |
| **5,904** | `app/services/archive_service.py` | 档案主链（含 `_to_detail()` 141 行单函数） |
| 2,927 | `app/services/form_pdf_service.py` | 表单渲染 → docx → PDF |
| 2,695 | `app/services/task_service.py` | — |
| 2,364 | `app/services/form_service.py` | — |
| 1,987 | `app/services/user_service.py` | — |
| 1,281 | `app/api/v1/endpoints/maintenance.py` | 54 个端点挤在一个文件 |

### 4.3 巨型文件（前端 Top 8）

| 行数 | 文件 |
|---|---|
| **1,959** | `src/views/ArchivesView.vue` |
| **1,764** | `src/views/TaskCenterView.vue` |
| 1,547 | `src/components/ArchiveEntryContent.vue` |
| 1,445 | `src/components/RichTextEditor.vue` |
| 1,200 | `src/components/TeacherArchiveTabs.vue` |
| 1,197 | `src/components/MaintenanceConfigPanel.vue` |
| 1,139 | `src/components/MyMaintenancePanel.vue` |
| 1,108 | `src/components/ArchiveDetailDrawer.vue` |

前两个都在 `MainLayout.vue` 的 `KEEP_ALIVE_VIEWS` 白名单里 —— **文件名不能改**，否则缓存策略静默失效。

### 4.4 具体债项（带锚点）

1. **审计 helper 复制 12 份**：`grep -rn "def _audit" backend/app` = 12 处，分布在 11 个 service（`form_service.py` 有 2 个）。签名不统一（`operation_type` vs `operation`、`meta` 必填 vs 可空），本质都是同一段 `audit_repository.create_operation_log(...)`。任何一次审计字段变更都要改 12 处，漏一处就丢审计。
2. **4 个已下线端点仍在路由上**：`archives.py:407`、`maintenance.py:576`、`maintenance.py:636`、`maintenance.py:674`。检索口径是 summary 里的 `[deprecated]` 文本，**不是** `deprecated=True`（后者全仓 0 处，容易误判为"没有废弃端点"）。
3. **async 函数里跑同步转换（4 处）**：`form_pdf_service.py` 的 `generate_pdf`(1719)、`generate_pdf_for_revision`(1852)、`generate_attachment_pdf_for_revision`(2022)、`render_empty_pdf`(2165)，分别在第 **1813 / 1925 / 2100 / 2209** 行直接调 `conversion_engine.convert_office()`，而它内部是 `subprocess.run`（`conversion_engine.py:101`）+ LibreOffice。同文件 `render_docx_to_pdf_bytes`(2435) 的 docstring 明确写了"调用方必须用 `asyncio.to_thread` 包起来" —— 说明团队知道这个坑，只是上面 4 处没照做。叠加 uvicorn 单 worker（见 §6.3），一次大文件渲染会阻塞全站请求。
4. **真正的 TODO 债务是 0**：`grep -E "TODO|FIXME|XXX|HACK"` 命中 5 条，**全部** 是 `statistics_service.py` 里的变量名 `_TODOS_PER_TYPE`（"待办每类 5 条"），不是注释。项目改用"Phase N + 日期 + 裁决"式注释替代 TODO，可读性好但体量大。
5. **前端设计令牌缺失**：全仓 172 处硬编码 HEX（`#909399` 29 次、`#f2f3f5` 14、`#ebeef5` 13、`#409eff` 13、`#303133` 12），全局只有 3 个 `--tams-*` 变量。换主题/暗色成本高。
6. **无 i18n、无暗色主题、无移动端适配**：全仓仅 1 条宽度断点（`OrganizationView.vue:738` `@media (max-width: 900px)`），侧栏只支持折叠不支持抽屉。

---

## 5. 测试与覆盖率

### 5.1 前端

| 项 | 结果 |
|---|---|
| 类型检查 `npx vue-tsc --noEmit` | **通过**，退出码 0，无输出 |
| 单元测试 `npx vitest run` | **133 个文件 / 1560 个用例全部通过**，耗时 87.86s（transform 12.44s / collect 348.86s / tests 149.63s） |
| 用例形态 | 53 个 spec 真 `mount()`；**69 个是「源码文本契约式」**（`readFileSync` + 正则断言源码字符串），改注释/改措辞即红 |
| E2E | `frontend/e2e/` 2 条（`main-flow`、`unauthorized`），CI 里仅手动触发 |

### 5.2 `eslint .` 的 12,718 条问题全是误报 —— 但这是个真缺陷

```
npx eslint .        → ✖ 12718 problems (11116 errors, 1602 warnings)
npx eslint src      → ✖ 4 problems (0 errors, 4 warnings)
```

按文件聚合后，**32 个有问题的文件里有 27 个是 `dist-new/assets/*.js`，合计贡献 12,706 条（11,108 error + 1,598 warning）**，前五名就占 12,216 条：

| 错误 | 警告 | 文件 |
|---|---|---|
| 4,317 | 339 | `dist-new/assets/vendor-echarts-Bb6yjXMn.js` |
| 3,933 | 693 | `dist-new/assets/index-BU_bFtWC.js` |
| 1,239 | 320 | `dist-new/assets/pdf.worker.min-DQKKFyKK.js` |
| 1,153 | 51 | `dist-new/assets/RichTextEditor-BJCqkLc1.js` |
| 123 | 48 | `dist-new/assets/TaskCenterView-mNSn6Lwv.js` |

**`src/` 的真实问题数是 0 error / 4 warning**（4 条全在 `views/ConfigCenterView.vue`，其中 1 条是本次 Phase 213 引入的未使用变量 `topicTitleOf`）。剩下的 8 条来自 `scripts/fix-spec-path-encoding.cjs`（一个 CommonJS 小工具，8 条 `no-undef`/`no-unused-vars` 类问题）。

根因：`frontend/eslint.config.js` 的 `ignores` 只写了 `'dist/**'`，**漏了 `dist-new/**`**。CI 是干净 checkout（`dist-new` 未入库），所以 CI 的 lint 是绿的；但**本地任何人跑 `npm run lint` / `fe_gate.cjs` 都会看到 11,116 个 error** —— 一个自我制造的假红灯，会让人对 lint 结果彻底失去信任。修法：把 `'dist-new/**'` 加进 `ignores`（一行）。

### 5.3 后端：默认执行 0 个用例

**第一次（默认命令，完全照 CI 的 `pytest --cov`）**：

```
EXIT=2
ERROR tests/test_seed_demo.py
!!!!! Interrupted: 1 error during collection !!!!!
2 warnings, 1 error in 24.35s
```

```
ImportError: cannot import name '_minimal_docx' from 'scripts.seed_demo'
```

`backend/scripts/seed_demo.py` 今天被改过（`M`，+19 / −11），把 `_minimal_docx` / `_minimal_pdf` / `_minimal_xlsx` 改名成了 `_sample_docx_bytes` / `_sample_pdf` / `_sample_xlsx`，但 `backend/tests/test_seed_demo.py:9-16` 仍在导入旧名（该测试文件**未修改**）。pytest 收集阶段直接 `Interrupted`，**2753 个用例一个都没跑**。

**第二次（`--ignore=tests/test_seed_demo.py`，用于取得真实健康度）**：

```
18 failed, 3025 passed, 198 skipped, 21 warnings in 119.99s
TOTAL   22500   6966   69%
```

> 说明：该次命令的 shell 退出码为 1，但**与测试结果无关** —— 是沙箱的批量删除守卫拦下了 pytest 收尾时清理临时目录（`pytest-of-lxc/garbage-*`，67 个文件 > 阈值 50）抛的 `SystemExit(1)`。测试结果行已完整输出，见附录 A-8。

**18 条失败的四类归因**（逐条核对过断言）：

| 类别 | 条数 | 代表 | 性质 |
|---|---|---|---|
| 需要真实 PostgreSQL | 9 | `test_logs.py` ×4、`test_organization.py` ×2、`test_archives.py`、`test_tasks.py`、`test_users_roles.py`，均为 `ConnectionRefused` | **环境性**（conftest 指向 `127.0.0.1:1`），CI 有真库时不出现 |
| 硬编码他机绝对路径 | 7 | `test_phase174_simsun.py` ×2、`test_phase176_template_layout.py`、`test_phase208_form_pdf_mapping.py` ×3、`test_form_completeness.py` | **可移植性缺陷**（见下） |
| 权限码断言过期 | 1 | `test_bootstrap_data.py::test_permission_count_and_uniqueness`：`assert len(PERMISSIONS) == 68` → `AssertionError: assert 70 == 68` | **真实回归** |
| 路由列表断言过期 | 1 | `test_form_engine.py::test_form_routes_registered` 精确比对 forms 路由列表，未含 Phase 213 新增的 `POST /archive-forms`、`PUT/DELETE /archive-forms/{id}` | **真实回归** |

**硬编码路径的证据**（`backend/scripts/form_docx_source.py:40`）：

```python
DEFAULT_SOURCE_DOCX = Path(r"D:\work\jaioxuedangan\教学档案纵表格式(85).docx")
```

`D:/work/jaioxuedangan` 在本机**不存在**。这 7 条测试因此全部卡在 `Document(str(source))` / `read_text()`。仓库根目录其实有同名文件 `教学档案纵表格式(85).docx`（108 KB），只是默认路径没指向它。

### 5.4 覆盖率：三套口径

| 口径 | 数值 | 语句数 | 说明 |
|---|---|---|---|
| **本次实测**（不含 `test_seed_demo.py`，不连库） | **69.04%** | 22,500（覆盖 15,534 / 缺 6,966） | 真实测出来的 |
| 冻结基线 `backend/tests/coverage_baseline.json` | 60.91% | 19,447（覆盖 11,846） | 2026-10-13 冻结 |
| CI 门槛 `.github/workflows/ci.yml:62` | 80% | — | `--cov-fail-under=80` |

本次比基线 **+8.13 个百分点**，同时语句数从 19,447 涨到 22,500（+3,053）—— 说明新增代码自带测试，方向是对的。但仍低于 CI 门槛 11 个百分点；且注意 **CI 口径更高**（有真库，9 条 ConnectionRefused 用例会跑起来），所以"CI 能否过 80"本次**未验证**（附录 B-2）。

**覆盖最低的 10 个模块**（语句数 > 100）：

| 覆盖率 | 语句 / 缺失 | 文件 |
|---|---|---|
| 19.8% | 126 / 101 | `app/services/academic_year_service.py` |
| 20.3% | 138 / 110 | `app/repositories/task_repository.py` |
| 21.4% | 131 / 103 | `app/repositories/archive_file_repository.py` |
| 23.8% | 105 / 80 | `app/services/maintenance_stats_service.py` |
| 25.9% | 220 / 163 | `app/services/category_service.py` |
| 28.3% | 311 / 223 | `app/services/conversion_service.py` |
| 29.6% | 189 / 133 | `app/repositories/statistics_repository.py` |
| **31.1%** | 106 / 73 | `app/services/auth_service.py` ← 登录锁定/口令策略在这 |
| 33.7% | 181 / 120 | `app/services/statistics_service.py` |
| 41.0% | 222 / 131 | `app/repositories/maintenance_repository.py` |

三个巨型 service：`maintenance_chain_service.py` 58.2%（2,625 语句）、`archive_service.py` 62.4%、`archive_entry_service.py` 85.5%（结构虽大但覆盖最好）。

---

## 6. 部署与产物一致性

### 6.1 三方 sha256 完全一致 🟢

| 来源 | 文件 | sha256 |
|---|---|---|
| ① 本地构建源 `frontend/dist-new/assets/` | `index-BU_bFtWC.js` | `0aba15fe933239d25c257d01ebec9f9acbbe9ad065def95bbf530ba4726bd725` |
| ② 部署目录 `/opt/tams/dist/assets/` | `index-BU_bFtWC.js` | `0aba15fe933239d25c257d01ebec9f9acbbe9ad065def95bbf530ba4726bd725` |
| ③ `curl http://127.0.0.1:8088/assets/…` 实际字节流 | `index-BU_bFtWC.js` | `0aba15fe933239d25c257d01ebec9f9acbbe9ad065def95bbf530ba4726bd725` |

CSS 同理（`index-g3UK-b29.css` = `0fb74bd8…`）。assets 数量 47 vs 47，`diff -rq dist-new /opt/tams/dist` **无任何差异**。资源可达：JS 200 / 1,794,298 字节，CSS 200 / 367,714 字节。

**结论**：当前 WSL 演示环境的"源码 → 产物 → 线上"链条是干净的，可以放心演示。

> 时效说明：上表是 16:40 的快照。当天 16:57 因 Phase 216（筛选栏补「院系档案」组）重新构建部署，三方哈希同步变成 `ddbaa945…` / `index-DKJRc97i.js`（仍为 47 个 assets、仍三方一致）；**次日 11-19 08:38** 因 Phase 217（院系台账铺满 81 + 该字段由「教研室」改名「归属」）再次构建部署，现为 `af2a36f5…` / `index-C_dnSqlc.js`（assets 仍 47、三方仍一致）。
>
> 另注（构建路径变更）：vite 的 `emptyOutDir` 会清空输出目录，而 Windows 侧沙箱的批量删除守卫（阈值 50 文件）会拦下 `dist-new/pdf`（191 个 cmap）的删除，构建在 `prepareOutDir` 阶段直接失败，**只留下一个 assets 被清空的空壳 dist-new**。现改为每次构建输出到全新目录（如 `frontend/dist-p217`），部署用 `scripts/_deploy_dist.sh <目录名>`（脚本已加 index.html / assets 非空自检）。若你现在 curl 出来是别的哈希，先核对本次构建目录的时间，而不是当成产物漂移。

### 6.2 Docker 通道是断的 🔴

```
frontend/dist/            → help/  index.html  pdf/       （assets 数量 = 0）
frontend/dist/index.html  → 引用 assets/index-BVuWkI75.js + assets/index-DLh3ZKkm.css
frontend/Dockerfile:13    → COPY dist /usr/share/nginx/html
```

`dist` 里只有 `help/`(188K)、`pdf/`(2.2M)、`index.html`，**没有 `assets/`**，而 `index.html` 引用的还是另一个构建哈希（`BVuWkI75`）。`docker-compose.prod.yml:107` 构建 `./frontend` 时会产出一个 404 白屏站点。

根因不是"忘了构建"，而是**产物目录名分叉**：`vite build` 默认写 `dist`，团队为规避覆盖改用 `--outDir dist-new`，部署脚本（`scripts/_deploy_dist.sh`）也认 `dist-new`，但 `Dockerfile` 仍写 `dist`，`.gitignore` 两个都忽略了、`eslint.config.js` 只忽略了 `dist`。三处配置各说各话。

### 6.3 运行态

| 项 | 值 |
|---|---|
| `GET /health` | `{"code":0,…,"data":{"status":"alive"}}` |
| `GET /api/v1/system/health` | `status=ready`，`postgres/redis/storage` 全 `true`，`environment=development`，`version=0.1.0` |
| 监听 | `127.0.0.1:5432`、`127.0.0.1:8000`、`0.0.0.0:6379`、`0.0.0.0:8088` |
| uvicorn | **1 个进程**（PID 22560，`--host 127.0.0.1 --port 8000`，**无 `--workers`**） |
| celery worker | 1 个（PID 5171，`--pool=solo -Q document.default,office,image,cleanup`） |
| celery beat | 1 个（PID 5172） |
| 队列积压 | `document.default/office/image/cleanup` 全部 **0** |
| 日志 | `backend.log` 348 KB / ERROR 0 / WARNING 28；`worker.log` 920 KB / ERROR 0；`beat.log` 248 KB；`nginx-error.log` 36 KB |
| 存储 | `/opt/tams/storage` = 18 MB |
| **磁盘** | `/` 251 GB，已用 222 GB，**剩余 17 GB（94%）** |

两点值得记：① **单 worker** 让 §4.4-3 的同步阻塞风险从"理论"变成"必然"——一次 LibreOffice 渲染（约 1 分钟/份）期间全站 API 排队；② **磁盘 94%** 是运营层面的定时炸弹，`storage` 只占 18 MB，说明大头在别处（日志轮转、apt 缓存、旧备份）。

### 6.4 端口口径三处不一致 🟡

| 位置 | 端口 |
|---|---|
| `deployment/wsl-nginx.conf:17` | `listen 8088`（实际生效，已监听） |
| `scripts/start_all.sh:45` | `echo "==> nginx (:8080)"` |
| `scripts/start_all.sh:52` | `curl http://127.0.0.1:8080/health` ← **这条探针必然失败** |
| `scripts/start_all.sh:16` | `CORS_ORIGINS="http://localhost:8080,…"` |

按 `启动TAMS.bat` 跑起来后，脚本最后那句健康检查会报错，容易误判成"服务没起来"。

---

## 7. 数据与迁移

### 7.1 口径复算：与文档逐项一致 🟢

| 指标 | 文档记载（11-18） | 实测 | 结论 |
|---|---|---|---|
| 档案总数（未删） | 167 | **167** | ✅ |
| ├ 归档 | 162 | **162**（全在 ROOM 级教研室） | ✅ |
| └ 草稿 | 5 | **5**（全在 COLLEGE 级「医学信息学系」= 未分配池） | ✅ |
| 维护项 | 27（9×3 全 pending） | **27，status 全 `pending`** | ✅ |
| 账号 | 20 | **20** | ✅ |
| ├ 角色分布 | 2 超管 / 1 学院 / 3 主任 / 14 教师 | **SUPER_ADMIN 2、COLLEGE_ADMIN 1、DEPARTMENT_ADMIN 3、TEACHER 14** | ✅ |
| 审核授权 | 4 | **4** | ✅ |
| 年度任务 / 任务项 | 10 / 45 | **10 / 45** | ✅ |

按教研室分布：`计算机应用教研室 81`、`信息系统教研室 81`、`医学信息学系 5`、`学生部门 0`（学生部门档案已按 11-18 裁决清空）。人员归属：计算机应用 6、信息系统 5、学生部门 6、无部门 3（= 2 超管 + 1 学院管理员）。

> 附带发现：`department_position` 表**0 行**，教师归属实际走 `sys_user.department_id`。该表在模型里有（`department.py`），但当前数据模型下是死表。

### 7.2 迁移：库与版本目录"自洽"，但版本目录没进仓库 🔴

| 项 | 值 |
|---|---|
| 数据库 `alembic_version` | `0066_archive_assign_status` |
| `alembic heads`（版本目录声明） | `0066_archive_assign_status` |
| 迁移文件总数 | 67 |
| `0066_archive_assign_status.py` 入库状态 | **`??` 未跟踪** |

即：**本机库、本机版本目录、运行中的服务三者一致；但仓库不一致。** 任何人 clone 后 `alembic upgrade head` 会停在 `0065_form_field_options`，而依赖 `assign_status` 列的代码（`models/archive.py`、`archive_repository.py` 等 13 条改动）会直接报 `UndefinedColumn`。

历史遗留：`0028` 有两个同号不同链的迁移（`0028_form_instance_cascade.py` / `0028_maintenance_chain.py`），由 `0029_merge_form_and_maintenance.py` 的 tuple `down_revision` 合并 —— 这本身是合法做法，但排查历史时容易困惑。

---

## 8. 安全基线

| 检查项 | 结果 | 判定 |
|---|---|---|
| 密钥/备份入库 | `git ls-files \| grep -iE "\.(dump\|sql\|pem\|key\|p12\|pfx)$"` → 仅 1 条 `scripts/_restore_archives.sql` | 🟢 该文件 490 B，内容是 11 个 archive id 的 `UPDATE … deleted_at = NULL` 回滚脚本，**无口令/无哈希/无密钥** |
| `.env*` 入库 | 仅 `frontend/.env.example`（3 个公开的 `VITE_*` 变量） | 🟢 |
| 工作区明文密钥 | `.env` 500 B（`POSTGRES_PASSWORD`/`JWT_SECRET`/`INITIAL_ADMIN_PASSWORD` 等 9 个键）、`.wsl_admin` 17 B、`.wsl_env` 212 B（`TAMS_PG_PASSWORD`/`TAMS_JWT_SECRET`/`TAMS_REDIS_URL` 等 5 个键） | 🟡 均已被 `.gitignore:1-6` 正确排除，但磁盘明文存在，任何一次误 `git add -f` 就泄漏 |
| 运行期文件入库 | `backend/celerybeat-schedule.db`（12 KB）**已入库** | 🟡 运行态产物混进源码树 |
| 字体入库 | `backend/fonts/` 8 个文件 / 54 MB | 🟡 体积换便携性，作者已权衡（Docker 内需要） |
| CORS / 生产硬化（代码层） | `allow_origins` 走 CSV 白名单非 `*`；生产强制 `COOKIE_SECURE=true`、`JWT_SECRET` ≥32 字符且禁样例值；生产关闭 `/docs` 与 `/openapi.json` | 🟢 |
| CSRF | 双提交令牌（`X-CSRF-Token` vs `tams_csrf` cookie，`hmac.compare_digest`） | 🟢 |
| nginx 安全响应头 | 仅 `location ~ ^/api/v1/files/[0-9]+/content$` 加了 `X-Frame-Options: SAMEORIGIN` + `X-Content-Type-Options: nosniff`；`location /` 与 `/api/` **均无** | 🟡 全站缺 HSTS/nosniff/Referrer-Policy |
| `/storage/` 直读 | `location /storage/ { deny all; return 404; }` | 🟢 |
| `/opt/tams` 目录权限 | `root:root 755`（`/opt/tams`、`dist`、`storage`） | 🟢 但这正是"部署必须 `wsl -u root`"的原因 |
| 演示弱口令 | `1234567890` 硬编码在 `backend/scripts/demo_accounts.py:30`、`seed_full_demo_test_data.py:55`（`Demo@123456`）、并**打印在 `启动TAMS.bat:44-46` 的启动横幅里** | 🟡 演示环境可接受，但横幅打印是坏习惯（截图/录屏即泄漏） |
| 根 `.env.example` | **不存在**，但 `README.md:47` 写 `cp .env.example .env`、`README.md:108` 写「完整样例见 `.env.example`」、`HANDOVER.md:40` 写「环境变量参考根目录 `.env.example`」 | 🟡 新人照 README 第一条命令就失败 |

---

## 9. 技术债优先级表

判据：**P0** = 线上会坏或数据不可信；**P1** = 正确性/可维护性受损，且有明确的"下次一定踩"；**P2** = 体验/规范。

| ID | 级 | 位置 | 问题 | 影响 | 建议动作 |
|---|---|---|---|---|---|
| P0-01 | 🔴 | `backend/tests/test_seed_demo.py:9-16` ↔ `backend/scripts/seed_demo.py` | 导入 `_minimal_docx/_minimal_pdf/_minimal_xlsx`，实际已改名 `_sample_docx_bytes/_sample_pdf/_sample_xlsx` | **后端测试套件整体无法收集，0 用例执行** | 改 3 个导入名（或加兼容别名） |
| P0-02 | 🔴 | `frontend/Dockerfile:13`、`frontend/dist/index.html` | `dist/assets` 为 0 个文件，index.html 仍引用旧哈希 `index-BVuWkI75.js` | Docker 路径必然白屏 | 统一产物目录名为 `dist-new` 并改 `COPY dist-new`，或每次发布前重建 `dist` |
| P0-03 | 🔴 | `backend/migrations/versions/0066_archive_assign_status.py` | 迁移文件未入库（`??`），而库与代码已依赖 `assign_status` | 新环境 `upgrade head` 停 0065 → `UndefinedColumn` | 提交该文件；在 CI 加"heads == 库 version_num"断言 |
| P1-01 | 🟡 | `backend/scripts/form_docx_source.py:40` | 硬编码 `D:\work\jaioxuedangan\…` | 换机后 7 条测试失败，模板链路不可验证 | 改 `os.environ.get("TAMS_FORM_DOCX")` 兜底到仓库根同名文件 |
| P1-02 | 🟡 | `backend/tests/test_bootstrap_data.py` | `assert len(PERMISSIONS) == 68`，实际 70（今天加 `form:manage` 等） | 真实回归被掩盖 | 改为断言 70；更好是断言 `len == len(set)` + DB 行数一致 |
| P1-03 | 🟡 | `backend/tests/test_form_engine.py::test_form_routes_registered` | 精确匹配 forms 路由列表，缺 Phase 213 的 3 个 CRUD 端点 | 新增接口无契约保护 | 补齐 3 条路径，或改断言为"包含"式 |
| P1-04 | 🟡 | `backend/scripts/seed_demo.py:27,34` | `ruff F401` 2 条未使用导入（**该文件已入库**） | CI `ruff check app tests scripts` 必红 | `ruff --fix` |
| P1-05 | 🟡 | `backend/scripts/clear_room_archives.py:165,166` | `ruff F541` 2 条 f-string 无占位符（未入库） | 入库即红 | `ruff --fix` |
| P1-06 | 🟡 | `backend/app/**` 17 处 | `mypy` 17 错 / 7 文件，其中 `form_pdf_service.py:1773` 是 `Archive \| None` 直接取属性（**潜在运行时 AttributeError**） | CI `mypy app` 必红；1773 有真实崩溃风险 | 先修 1773（加 None 守卫），其余 `int(x or 0)` 模式批量清 |
| P1-07 | 🟡 | `frontend/eslint.config.js:5-19` | `ignores` 只有 `dist/**`，缺 `dist-new/**` | 本地 `npm run lint` 报 11,116 个假 error | 加一行 `'dist-new/**'` |
| P1-08 | 🟡 | `backend/app/services/form_pdf_service.py:1813,1925,2100,2209` | async 函数内同步调 `convert_office`（LibreOffice `subprocess.run`）+ 同步 `write_bytes/read_bytes` | 叠加 uvicorn 单 worker，一次渲染阻塞全站 | 包 `asyncio.to_thread`（同文件 2575 行已有正确写法可仿） |
| P1-09 | 🟡 | `backend/app/services/*_service.py` ×11 文件 | `_audit()` 复制 12 份，签名不统一 | 审计字段变更需改 12 处，漏改即丢审计 | 上收为 `core/audit.py` 单一实现 |
| P1-10 | 🟡 | `maintenance_chain_service.py`(8,513) / `archive_entry_service.py`(6,373) / `archive_service.py`(5,904) | 三个巨型 service，最大者 1 文件扛 8 个领域 | 任何改动的影响面不可估 | 按领域拆模块（同一 facade 对外，内部分文件） |
| P1-11 | 🟡 | `frontend/src/views/ArchivesView.vue`(1,959)、`TaskCenterView.vue`(1,764) | 两个近 2000 行页面，且在 `KEEP_ALIVE_VIEWS` 白名单 | 抽组件时改名会静默破坏缓存 | 按区块拆子组件，保留文件名 |
| P1-12 | 🟡 | `HANDOVER.md:5-8`、`DEPLOYED_VERSION.md:3-7` | 写的是 `413fdcd` / `0065` / `index-DftUtyXo.js` / 2026-10-24；实际 `c59e844` / `0066` / `index-BU_bFtWC.js` / 2026-11-18 | 交接信息全错 | 每次发版后由脚本自动改写 |
| P1-13 | 🟡 | `README.md:6` | 「当前进度：Phase 0-15 全部完成」，实际代码到 Phase 215 | 新人严重低估系统范围 | 改为一句话现状 + 指向 `docs/` |
| P1-14 | 🟡 | `README.md:47,108`、`HANDOVER.md:40` | 指向不存在的根 `.env.example` | 照文档第一步就失败 | 建根 `.env.example`（键名不带值） |
| P1-15 | 🟡 | `scripts/start_all.sh:45,52,16` vs `deployment/wsl-nginx.conf:17` | 脚本三处写 8080，nginx 实际 8088 | 启动脚本末尾健康检查必失败 | 统一为 8088 或从配置读 |
| P1-16 | 🟡 | 运行环境 | `Dockerfile`/`pyproject.toml`/CI 都声明 Python **3.13**，生产 venv 实际 **3.11.0** | 本地过、线上行为可能不同（`asyncpg`/`pymupdf` 轮子差异） | 二选一：降声明到 3.11，或升级生产 venv |
| P1-17 | 🟡 | `/` 磁盘 | 已用 94%，剩 17 GB | 备份/日志再涨就有写失败风险 | 清理 + 加磁盘告警 |
| P2-01 | 🟢 | `frontend/src` 全仓 | 172 处硬编码 HEX，全局仅 3 个 CSS 变量 | 换主题/暗色成本高 | 收敛为 `--tams-color-*` |
| P2-02 | 🟢 | `archives.py:407`、`maintenance.py:576/636/674` | 4 个 `[deprecated]` 端点仍在路由表 | 暴露面 + 文档噪音 | 下线或加 `include_in_schema=False` |
| P2-03 | 🟢 | `backend/celerybeat-schedule.db` | 运行期文件入库 | 每次跑 beat 都产生 diff | `git rm --cached` + 加 `.gitignore` |
| P2-04 | 🟢 | `frontend/src` 69 个 `phase*.spec.ts` | 源码文本契约式测试，改注释即红 | 测试脆、维护成本高 | 新增用例改行为断言，存量逐步替换 |
| P2-05 | 🟢 | `backend/scripts/*.py`、`scripts/_*.sh`（57 个） | 一次性脚本堆在工作区未处置 | 194 条未提交里 80% 是噪音 | 分三类：入库 / 加 ignore / 删除 |
| P2-06 | 🟢 | `deployment/wsl-nginx.conf:26-38` | 安全响应头只覆盖 1 个 location | 全站缺 nosniff/Referrer-Policy | 提到 `server` 级 `add_header` |
| P2-07 | 🟢 | 全局 | 无 i18n / 无暗色 / 无移动端（仅 1 条 900px 断点） | 移动端不可用 | 有需求再立项，不是小改 |

### 9.1 处理进展（2026-11-19 更新）

体检当天只诊断不动手；次日做 Phase 217 时顺手清掉两条**与本日工作直接相关**的：

| 编号 | 状态 | 处理方式 |
| --- | --- | --- |
| P1-07（eslint 假红灯） | ✅ **已修** | `eslint.config.js` 的 `ignores` 由 `'dist/**'` 改为 **`'dist*/**`**（覆盖 `dist` / `dist-new` / 新增的 `dist-<时间戳>`）；并给 `**/*.cjs` 补 CommonJS globals、关 `no-require-imports`；`scripts/fix-spec-path-encoding.cjs` 正则里的 `\'` 多余转义一并去掉。**`eslint .` 从 12,718 → 0 error / 4 warning** |
| P0-02 的**本地那一半** | ⚠️ 部分缓解 | 本地产物目录改为每次 `dist-<时间戳>`，并新增 `scripts/rebuild_frontend_p.sh`（类型检查 → 构建 → 部署 → 三方哈希自检）+ `_deploy_dist.sh` 支持指定源目录与非空自检，杜绝"部署空壳目录"；但 `frontend/Dockerfile` 仍写 `dist`、且 `frontend/dist/assets` 依旧为空 —— **Docker 通道依然是断的，P0-02 未解** |

其余 P0-01 / P0-03 / P1-01~P1-06、P1-08 以下均未动，状态如前表。

---

## 10. 建议下一步

### 7 天内（低成本、直接解红）

1. **修 P0-01 + P1-01~P1-07**：这一批全是"改几行"，但修完后后端门禁从"必红"回到"能测"。建议一次提交，标题写清"恢复测试可执行性"。
2. **P0-03 提交 0066 迁移**：单文件入库，风险为零，收益是"新环境能起来"。
3. **P0-02 定产物目录**：推荐 `vite build` 默认写 `dist`，部署脚本文案同步；或保留 `dist-new` 但把 `Dockerfile`/`eslint.config.js`/`.gitignore` 三处一起改。**不要留两套**。
4. ~~**P1-07 一行修 eslint**：加 `'dist-new/**'`~~ → **已于 2026-11-19 修复**，且用的是更宽的 `'dist*/**'`（见 §9.1）。

### 30 天内（结构性）

5. **CI 与本地口径对齐**：现在 CI 阈值 80% / 本地 55% / 基线 60.91% 三套数字并存，建议只留 CI 80% 一套，`pyproject.toml` 的 `fail_under` 直接对齐，删掉 `coverage_baseline.json`。
6. **P1-08 + P1-09**：`asyncio.to_thread` 包 4 处转换（有现成写法可抄）+ `_audit` 上收。这两条直接影响线上可用性，收益大于拆巨型 service。
7. **P1-12~P1-15 文档与脚本口径**：建议写一个 `scripts/sync_version_docs.py`，发版后自动把 commit / alembic head / 前端资源哈希三处写进 `HANDOVER.md` 与 `DEPLOYED_VERSION.md`。
8. **P2-05 清理 57 个一次性脚本**：入库有价值的 `verify_*.py`（它们是可复现的验收证据），其余加 `.gitignore` 或删除。这是把 194 条未提交压到可审计规模的前提。

> 本次**未**修改 `HANDOVER.md` / `DEPLOYED_VERSION.md` / `docs/README.md` —— 按计划只出报告，版本文件的更新留给单独一个 Phase。

---

## 附录 A 实测原始数据

| 编号 | 命令 / 来源 | 关键输出 |
|---|---|---|
| A-1 | `git status --porcelain \| wc -l` | `194`（体检前）；`git status \| cut -c1-2 \| uniq -c` → `1 D / 108 M / 85 ??` |
| A-2 | `git diff --stat \| tail -1` | `109 files changed, 12155 insertions(+), 10125 deletions(-)` |
| A-3 | `git log -1` | `c59e844 \| 2026-11-07 \| 初始导入：TAMS 教学档案管理系统`（仓库仅 1 条提交） |
| A-4 | `find backend/app -name "*.py" \| wc -l` + awk 求和 | `139` 文件 / `64,695` 行；tests：`194` 文件 / `73,633` 行；`def test_` = `2,753` |
| A-5 | 前端 awk 求和 | 生产代码 `39,983`（`.vue` `27,914`）；spec `133` 文件 / `28,730` 行 |
| A-6 | `npx vue-tsc --noEmit` | 无输出，`EXIT=0` |
| A-7 | `npx vitest run --reporter=dot` | `Test Files 133 passed (133)` / `Tests 1560 passed (1560)` / `Duration 87.86s` |
| A-8 | `pytest -q --ignore=tests/test_seed_demo.py --cov=app --cov-fail-under=0` | `18 failed, 3025 passed, 198 skipped in 119.99s`；`TOTAL 22500 6966 69%`；coverage.json `percent_covered = 69.04` |
| A-9 | `pytest -q`（默认，未 ignore） | `ERROR tests/test_seed_demo.py` / `ImportError: cannot import name '_minimal_docx'` / `Interrupted: 1 error during collection` / `1 error in 24.35s` |
| A-10 | `ruff check app tests scripts` | `Found 4 errors`：`clear_room_archives.py:165,166`（F541）、`seed_demo.py:27,34`（F401） |
| A-11 | `mypy app` | `Found 17 errors in 7 files (checked 139 source files)`；分布：task_service 5 / form_pdf_service 3 / archive_service 3 / review_grants 3 / maintenance_chain 1 / form_service 1 / archive_entry 1 |
| A-12 | `eslint .` / `eslint src` | `12718 problems (11116 errors, 1602 warnings)` / `4 problems (0 errors, 4 warnings)` |
| A-13 | `_hc_artifact.sh` | 三方 sha256 相同 `0aba15fe…`；assets `47` vs `47`；`diff -rq` 无输出；JS `200 1794298`、CSS `200 367714`；`dist/assets` = `0`，`dist/index.html` 引用 `index-BVuWkI75.js` |
| A-14 | `/health`、`/api/v1/system/health`、8088、`redis-cli ping` | `alive`；`ready` + `postgres/redis/storage=true`；`8088=200`；`PONG` |
| A-15 | `ss -lntp` / `pgrep -af` | 监听 `5432/8000`（127.0.0.1）、`6379/8088`（0.0.0.0）；uvicorn PID 22560（单进程无 `--workers`）、celery worker 5171（solo）、beat 5172 |
| A-16 | `_hc_runtime.sh` | backend.log 348 KB ERROR 0 WARNING 28；worker.log 920 KB ERROR 0；4 队列全 0；storage 18 MB；`/` 94% 用、剩 17 GB；`/opt/tams/venv` Python **3.11.0**、56 包 |
| A-17 | `_hc_counts.sh` | `0066_archive_assign_status`；archive 167（`archived 162 / draft 5`）；按部门 `计算机应用 81 / 信息系统 81 / 医学信息学系 5`；`maintenance_item pending 27`；`sys_user 20`（SUPER 2 / COLLEGE 1 / DEPARTMENT 3 / TEACHER 14）；`review_grant 4`；任务 `10` / 任务项 `45`；ROOM `3` |
| A-18 | `alembic heads` | `0066_archive_assign_status (head)`；对应文件 `git status` = `??` |
| A-19 | `git ls-files` 安全扫描 | dump/pem/key/p12 **0 条**；唯一 `.sql` = `scripts/_restore_archives.sql`（490 B，无敏感内容）；`.env*` 仅 `frontend/.env.example`；`celerybeat-schedule.db` **已入库** |
| A-20 | 未跟踪分布 | 88 项 = 54 `.sh` + 17 `.py` + 7 `.ts` + 2 `.txt` + 2 `.dump` + 1 `.mjs` + 1 `.bat` + 4 目录；其中 57 个 `_` 前缀一次性脚本 |

## 附录 B 未验证清单

| 编号 | 项 | 原因 | 复现命令 | 对结论的影响 |
|---|---|---|---|---|
| B-1 | 后端测试在**有真库**条件下的结果 | 本地 `conftest.py` 固定 `DATABASE_URL=…@127.0.0.1:1`、`REDIS_URL=127.0.0.1:1`，9 条用例 `ConnectionRefused` | `docker compose -f docker-compose.prod.yml up -d postgres redis` 后重跑 pytest，或直接看 CI | 18 条失败里有 9 条可能转为通过；P0-01 的收集失败**不受影响**（纯 import 问题） |
| B-2 | 覆盖率能否达到 CI 门槛 80% | 同上，本地少跑 9 条集成用例 | CI job `backend` 实际运行 | 本地 69.04% 是**下界**，不能据此断言"CI 会红在覆盖率上" |
| B-3 | Docker 镜像构建后的真实行为 | 按计划未执行 `docker build`（且 docker-desktop 发行版处于 Stopped） | `docker compose -f docker-compose.prod.yml build frontend` | P0-02 的判定基于 `dist/assets` = 0 与 Dockerfile 的 `COPY dist`，属强证据，但未做端到端构建验证 |
| B-4 | 代码重复块数量（此前探查称 420 块 / 54 文件） | 复测需联网装 `jscpd` | `npx jscpd --min-tokens 50 backend/app frontend/src` | 本报告未引用该数字，第 4 章只用可复现的 `grep` 计数 |
| B-5 | E2E 用例结果 | `e2e/` 依赖 `@playwright/test`（未在 devDependencies 列出），CI 仅手动触发 | `npx playwright install --with-deps chromium && npm run test:e2e` | 前端 2 条 E2E 的真实通过情况未知 |

## 附录 C 复现脚本

本次新增 3 个只读脚本（`_hc_` 前缀，与既有 `_diag_*` / `_verify_*` 同规范）：

| 脚本 | 用途 |
|---|---|
| `scripts/_hc_artifact.sh` | 产物三方 sha256 比对 + assets 计数 + 资源可达性 + `dist-new` 与部署目录 `diff` + `frontend/dist` 断链证据 |
| `scripts/_hc_counts.sh` | 数据库口径（严格只读 SELECT）：档案三分、维护项、账号/角色、授权、任务、alembic 版本 |
| `scripts/_hc_runtime.sh` | 运行态：日志体积与 ERROR 计数、Celery 队列积压、磁盘、解释器版本、`/opt/tams` 权限 |

调用方式（Git Bash）：

```bash
MSYS_NO_PATHCONV=1 wsl -d Ubuntu-20.04 -- bash /mnt/h/档案/scripts/_hc_artifact.sh
MSYS_NO_PATHCONV=1 wsl -u root -d Ubuntu-20.04 -- bash /mnt/h/档案/scripts/_hc_counts.sh
MSYS_NO_PATHCONV=1 wsl -d Ubuntu-20.04 -- bash /mnt/h/档案/scripts/_hc_runtime.sh
```
