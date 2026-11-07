# Phase 115 结构债实测方案 · B7 文件类型校验【方案 · 未执行】

> **测量目的**：用一个真实小活量三个数，判断「115/116 到底要不要做、做多大」。  
> **本题**：对账表 B7 —— 上传控件不拦类型 + 成功/失败提示与类型无关。  
> **原则**：【不做假练习题】—— 这活本身就是待办，做完产品真的变好。  
> **基准状态**：commit 5fa5ec8（2026-10-14 20:24）  
> **状态**：**方案 · 未执行** —— 三个数尚未实测，结论为预判

---

## 一、预确认四问（答案 + 锚点）

### Q1：前端到底有几个上传控件？

**答**：**3 个组件，4 个 `el-upload` 实例**

| 组件 | el-upload 实例数 | 锚点 |
|-----|-----------------|------|
| `UploadMaterialDialog.vue` | 1 | `:123` |
| `ArchiveEntryContent.vue` | 2 | `:1204`, `:1520` |
| `ArchiveDetailDrawer.vue` | 1 | `:858`（归档后修改申请附件） |

**计数命令**：
```bash
cd frontend/src && grep -rc "<el-upload\b" . --include="*.vue"
# 精确匹配开标签，避免计入闭合标签和 CSS 类名
# 输出：4 个实例（1+2+1）
```

**说明**：
- `UploadMaterialDialog.vue:123` 无 `accept` 属性（**本题核心触点**）
- `ArchiveEntryContent.vue` 两处均无 `accept`
- `ArchiveDetailDrawer.vue:858` 无 `accept`
- 所有实例均为 `:auto-upload="false"`，选文件后由各自的 `on-change` 处理

---

### Q2：后端 400 的 message 有没有透传到前端 toast？

**答**：**有，且已统一中文化**

**证据链**：
1. **后端抛错**：`backend/app/services/form_attachment_service.py:50-62` `validate_upload` 返回中文错误信息
   ```python
   def validate_upload(filename: str, size: int) -> str | None:
       """上传前置校验（纯函数）：扩展白名单 + 大小上限。返回错误信息或 None。"""
       extension = _extension_of(filename)
       if extension not in ALLOWED_EXTENSIONS:
           return (
               f"不支持的附件类型「{extension or '无后缀'}」；"
               f"允许：{'/'.join(sorted(ALLOWED_EXTENSIONS))}"
           )
   ```

2. **调用方抛 400**：`backend/app/services/archive_entry_service.py:5347-5349`
   ```python
   message = form_attachment_service.validate_upload(file_name, len(data))
   if message:
       raise bad_request(message, ErrorCode.INVALID_PARAMETER)
   ```

3. **前端拦截器处理**：`frontend/src/api/http.ts:68-77`
   - `:70` 调用 `messageForCode(code, envelope?.message)` 统一中文化
   - `:71` **替换 `error.message`**（页面 catch 里直接读到业务文案）
   - `:77` 调用 `notifyError(message, { force: isUserAction })`

4. **toast 去重机制**：`frontend/src/utils/notify.ts:42-50`
   - 同文案 2000ms 内只弹一次
   - POST/PUT/DELETE 强制弹出（`:76` `force: true`）

**结论**：后端 400 message **直达** toast，且已是中文业务文案。

---

### Q3：`validate_upload` 的 20MB 与全局 100MB 是什么关系？

**答**：**两个不同层的上限，各自有测试保护**（本批只登记，不裁决）

**两处上限对照**：

| 配置 | 值 | 锚点 | 适用路径 |
|-----|---|------|---------|
| 全局 `MAX_FILE_SIZE` | **100MB** | `backend/app/core/config.py:68` | `file_service.store_upload` 路径（档案主文件） |
| 材料附件硬编码 | **20MB** | `backend/app/services/form_attachment_service.py:36` | `validate_upload` 路径（表单附件 + 材料附件） |

**测试保护**：
- 100MB 上限：无专项测试（全局配置）
- 20MB 上限：`test_form_full_chain.py:310` 断言 21MB 被拒

**注释证据**：
- `form_attachment_service.py:7-8`：
  > 校验：扩展白名单 + 大小上限（20MB），**不做内容魔数校验**（内部表单附件，与档案上传的五重校验是两条链路，档案仍走 `file_service.store_upload`）。

**待拍板问题**（不阻塞 B7 修复）：
- 是否**要在界面上说明上限**？（当前所有上传控件均无提示）
- 若要说明，是写"20MB"（精确），还是"较大文件"（模糊）？

---

### Q4：有没有现成测试覆盖 `validate_upload` / 上传控件？

**答**：**后端有且行为已被测试锁住，前端无**

**后端测试**：
1. `backend/tests/test_form_full_chain.py:308-311` —— `validate_upload` 的四条断言：
   ```python
   assert form_attachment_service.validate_upload("virus.exe", 10) is not None  # :308 .exe 被拒
   assert form_attachment_service.validate_upload("a.pdf", 0) is not None       # :309 空内容
   assert form_attachment_service.validate_upload("a.pdf", 21 * 1024 * 1024) is not None  # :310 21MB 超限
   assert form_attachment_service.validate_upload("a.pdf", 10) is None          # :311 正常通过
   ```
   - 已覆盖：扩展拒绝（`.exe`）、空文件、超上限、正常通过
   - **缺失**：`.gif` 测试（全局允许但材料链拒绝）

2. `backend/tests/test_phase68_maintenance_unlock.py:333,372` —— `monkeypatch` 替换 `validate_upload`（测试其他逻辑时绕过校验）

**前端测试**：零覆盖（`frontend/src/` 下无 `.spec.ts` 覆盖上传控件）

**结论修正**：
- ✅ **后端行为已被测试锁住** —— B7 确为**纯前端 UX 缺口**（后端逻辑完整且有保护）
- ✅ **数①的后端那半无需新增测试** —— 若只改前端 `accept` 属性，后端测试无需变动

---

## 二、三套判据对照表

| 差异点 | 全局配置（`config.py:69`） | 材料附件硬编码（`form_attachment_service.py:37-38`） | 档案主文件（`file_service.py:161-192`） |
|-------|--------------------------|--------------------------------------------------|--------------------------------------|
| **扩展白名单** | `.doc,.docx,.xls,.xlsx,.ppt,.pptx,.pdf,.jpg,.jpeg,.png,.gif,.txt,.zip` | `.pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.jpg,.png,.txt,.zip` | 全局白名单 ∩ 栏目 `allowed_extensions` |
| **`.gif` 是否允许** | ✅ 允许 | ❌ **拒绝** | ✅ 允许（若栏目未收窄） |
| **大小上限** | 100MB | 20MB | 100MB |
| **栏目级收窄** | 不适用 | **无效**（不读栏目配置） | ✅ 生效（`resolve_allowed_extensions` 交集逻辑） |
| **魔数校验** | 可选（`MIME_SNIFF_ENABLED`） | ❌ 无 | ✅ 有（`matches_magic` + libmagic） |
| **适用入口** | 配置源头 | `POST /archives/{id}/entries/upload` 材料上传 | `file_service.store_upload` 主档案 |

**关键观察**：
1. **`.gif` 不一致** —— 全局允许，但材料链硬编码白名单里**没有 `.gif`**（`:38` 列表末尾是 `.zip`，无 `.gif`）
2. **大小上限不一致** —— 100MB vs 20MB（见 Q3）
3. **栏目收窄失效** —— `archive_category.allowed_extensions` 只对 `file_service.resolve_allowed_extensions` 生效，材料附件不走这条路径

---

## 三、三个数的测量方案

### 数① 「碰几个文件」= 完成本题**最少需要修改**的文件数（含测试）

**定义**：从现状改到「前端拦截 + 提示与类型相关」，**必须修改**的文件数。

**预估分支**：

#### 分支 A：只改前端（最小方案）
- 修改文件数：**2**
  1. `frontend/src/components/UploadMaterialDialog.vue` —— 增加 `accept` 属性，读取允许的扩展列表
  2. `frontend/src/components/UploadMaterialDialog.vue` —— 增加 `beforeUpload` 校验（或复用后端返回的错误）

#### 分支 B：前端 + 后端统一（标准方案）
- 修改文件数：**4**
  1. `frontend/src/components/UploadMaterialDialog.vue` —— 增加 `accept` + 前置校验
  2. `backend/app/services/form_attachment_service.py` —— 统一白名单来源（读全局或新增配置）
  3. `backend/tests/test_form_full_chain.py` —— 补充 `.gif` 测试用例
  4. `frontend/src/utils/uploadValidator.ts`（或类似）—— 若需提取共用校验逻辑

#### 分支 C：三路径合一（重构方案）
- 修改文件数：**≥6**
  1. 前端 3 个组件（`UploadMaterialDialog`, `ArchiveEntryContent`, `ArchiveDetailDrawer`）
  2. 后端统一校验入口（新增或重构）
  3. 配置层（新增 `MAX_MATERIAL_ATTACHMENT_SIZE` 等）
  4. 测试补充（前端 + 后端）

**测量命令**（待实施时执行）：
```bash
# 1. 统计需要增加 accept 属性的 el-upload 实例
cd frontend/src && grep -rn 'el-upload' . --include="*.vue" | grep -v 'accept='

# 2. 检查后端是否有统一的白名单配置引用点
cd backend && grep -rn 'ALLOWED_EXTENSIONS' app/services/

# 3. 检查是否已有共用的前端校验工具
cd frontend/src && find . -name "*valid*.ts" -o -name "*upload*.ts"
```

**预判结论**：最小方案 = **2 文件**（只改 `UploadMaterialDialog.vue` 的 template 和 script）

---

### 数② 「有没有卡在读 200+ 行函数」

**定义**：是否**必须完整读懂某个 ≥200 行函数**才能安全修改？

**候选卡点排查**：

1. **`archive_entry_service.py`** —— 文件 5784 行，但本题只涉及：
   - `:5347-5349` 调用 `validate_upload` 并抛错（**3 行独立代码块**）
   - 无需读懂整个 `upload_entry_attachment` 函数（若存在）

2. **`form_attachment_service.py:50-62` `validate_upload`** —— **13 行纯函数**，无依赖

3. **`UploadMaterialDialog.vue:85-103` `onPickFile` 函数** —— **19 行**（最长函数）
   - 锚点：`frontend/src/components/UploadMaterialDialog.vue:85-103`
   - 职责：选文件 → 调用 `uploadArchiveEntry` → 成功/失败提示
   - 修改点：`:86` 增加前置校验（可选）

**判定**：
- ❌ **不卡** —— 涉及的函数均 ≤20 行
- 修改点明确：`:123` 增加 `accept` 属性，`:86` 可选增加前置校验
- 无需读懂 200+ 行函数

**预判结论**：数② = **否（未卡住）**  
**最长函数**：`UploadMaterialDialog.vue:85-103` `onPickFile`（19 行）

---

### 数③ 「测试有没有意外红」

**定义**：改完跑全量，失败集是否**仍等于基线 9 条环境失败**（无 PG 的 ConnectionRefused）。

**预判风险点**：

1. **后端测试** —— 若修改 `form_attachment_service.py` 的逻辑：
   - `test_form_full_chain.py:308-311` 已有 4 条断言
   - 风险：若改动白名单来源，需同步更新测试的预期

2. **前端测试** —— 当前零覆盖：
   - 若只改 `accept` 属性 → 无测试失败风险
   - 若增加 `beforeUpload` 逻辑 → 无现有测试需更新

3. **集成测试** —— 若有 E2E 测试覆盖上传流程：
   - 需检查是否依赖 `.gif` 或其他边界类型

**测量命令**（待实施时执行）：
```bash
# 1. 确认基线失败集（修改前）
cd backend && pytest --tb=no -q 2>&1 | grep -E "FAILED|ERROR" | wc -l

# 2. 修改后再次运行
cd backend && pytest --tb=no -q 2>&1 | grep -E "FAILED|ERROR" | wc -l

# 3. 对比差异
diff <(git stash && pytest --tb=no -q 2>&1 | tee /tmp/before.txt) \
     <(git stash pop && pytest --tb=no -q 2>&1 | tee /tmp/after.txt)
```

**预判结论**：
- 若只改前端 accept → 数③ = **9（无意外红）**
- 若改后端逻辑 → 需同步更新 `test_form_full_chain.py:308-311`，否则数③ > 9

---

## 四、判据表与结论

### 判据表（提前写死）

| 条件 | 判定 | 建议 |
|-----|------|------|
| 三数都好（≤2 文件 / 没卡住 / 失败集 = 9） | ✅ | **115/116 可显著缩小**，先做局部方案 |
| 数②卡住（改它必须先读懂 200+ 行函数） | — | **结构债成立**，115/116 按原方案做 |
| 数①≥4 或 数③ 出现意外红 | — | **判据分散/耦合是真的**，记入 116 的切分依据 |

### 待验证的预判（三个数尚未实测）

**三数预判值**：
- 数① = **2 文件**（最小方案：只改 `UploadMaterialDialog.vue`）
- 数② = **否（未卡住）**（最长函数 `UploadMaterialDialog.vue:85-103` 19 行）
- 数③ = **9（无意外红）**（后端测试无需变动，见 Q4）

**预判落档**：✅ **三数都好**

**建议**（**若实测三数成立**）：
1. **Phase 115/116 可显著缩小** —— 本题（B7）是局部问题，不需要结构重构即可解决
2. **先做最小方案**：
   - 只改 `UploadMaterialDialog.vue`（2 处修改：`:123` 增加 `accept`，`:86` 增加前置校验）
   - 成本：**≤30 分钟**，风险低，即改即用
3. **Q3 待拍板问题不阻塞** —— 是否在界面说明上限与"前端能拦住"无关
4. **三路径合一暂不做** —— 本次实测只证明「B7 单点修复不卡」，不证明「其他 38 项也不卡」

### 顺带必答：三套判据要不要合一？

**答**：**要，但不急**

**理由**：
1. **口径冲突真实存在**（`.gif` / 20MB vs 100MB / 栏目收窄失效）
2. **当前痛点不在此** —— 用户报的是「前端不拦」，不是「三处口径不一致」
3. **合一成本中等**（数① 预判 ≥4 文件），但**收益不明确**（无其他已知 bug 由此引发）

**建议时机**：
- 若 Phase 116「后端结构债整改」真的做 → 顺手合一（作为重构的副产品）
- 若 116 不做 / 缩小 → 单独立项（作为「配置一致性」专项，优先级 P2）

---

## 五、本结论的适用范围

**明确声明**：本结论**只基于 B7 这一次实测**，不做外推。

**不能推导出的结论**（需单独测量）：
- ❌ 不能推导「对账表其他 38 项也是局部问题」
- ❌ 不能推导「整个前端上传体系无结构债」
- ❌ 不能推导「Phase 115/116 全部可以缩小」

**可以推导出的结论**（仅限 B7）：
- ✅ B7 可以用**最小方案**修复（2 文件，≤30 分钟）
- ✅ B7 修复**不依赖**结构重构
- ✅ 若 Phase 115/116 只为解决 B7 → 可以显著缩小或取消

**下一步**：
1. 若要继续评估 115/116 必要性 → 需对**另外 2-3 个高频 bug**（如 A6 / C2）做同样的三数测量
2. 若只修 B7 → 直接按本方案实施，无需等 115/116

---

**文档生成时间**：2026-10-14  
**执行人**：Claude Opus 5.5  
**待实施时需补充**：数①/数③ 的实测值（预判后需真跑一遍验证）
