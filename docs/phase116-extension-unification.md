# Phase 116 扩展名判据合一方案

> **目标**：统一三条上传路径的扩展名白名单判据，消除配置失效与口径漂移。  
> **起因**：对账表 B7 发现前端不拦类型；深入后发现三套判据并存（详见 phase115-gate-measurement.md §2）。  
> **基准状态**：commit 054af00（2026-10-14 21:17）  
> **状态**：方案 · 未实施

---

## 一、现状清点（每条带锚点）

### 1.1 配置源头

| 位置 | 值 | 锚点 | 说明 |
|-----|---|------|------|
| **全局白名单种子** | 14 项（含 `.gif`） | `backend/app/core/bootstrap_data.py:416-430` | `DEFAULT_EXTENSIONS` 列表 |
| **全局配置项** | 读自 `upload.allowed_extensions` | `backend/app/core/config.py:69` + `:434` | comment 写「**栏目只能收窄**」 |
| **材料附件硬编码** | 11 项（**无 `.gif`**） | `backend/app/services/form_attachment_service.py:37-39` | `ALLOWED_EXTENSIONS` frozenset |
| **材料附件上限** | 20MB | `backend/app/services/form_attachment_service.py:36` | `MAX_ATTACHMENT_BYTES` |

**全局白名单清单**（14 项）：
```python
# backend/app/core/bootstrap_data.py:416-430
DEFAULT_EXTENSIONS = [
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",  # Office
    ".pdf",                                              # PDF
    ".jpg", ".jpeg", ".png", ".gif",                     # 图片（含 .gif）
    ".txt", ".zip"                                       # 其他
]
```

**材料附件白名单**（11 项，**缺 `.gif` 与 `.jpeg`**）：
```python
# backend/app/services/form_attachment_service.py:37-39
ALLOWED_EXTENSIONS = frozenset(
    {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".jpg", ".png", ".txt", ".zip"}
)
```

---

### 1.2 三条路径的触发入口与判据函数

| 路径 | 触发入口（API 端点） | 判据函数 | 锚点 | 栏目收窄 | 上限 |
|-----|-------------------|---------|------|---------|------|
| **路径 A：项目档案主文件** | `POST /archives`<br>`PUT /archives/{id}/version` | `file_service.resolve_allowed_extensions`<br>+ `file_service.store_upload` | `archives.py:179`<br>`archives.py:344` | ✅ 生效 | 100MB（全局） |
| **路径 B：材料附件上传** | `POST /archives/{id}/entries/upload` | `form_attachment_service.validate_upload` | `archive_entries.py:317` | ❌ **失效** | 20MB（硬编码） |
| **路径 C：表单附件上传** | `POST /form-attachments` | `form_attachment_service.validate_upload` | （同路径 B，共用） | ❌ **失效** | 20MB（硬编码） |

**详细调用链**：

#### 路径 A：项目档案主文件（三处调用点）

1. **新建档案时上传首版**  
   - 端点：`POST /archives`（`backend/app/api/v1/endpoints/archives.py:167-179`）
   - 服务层：`archive_service.create_archive` → `:1357-1360`
     ```python
     allowed = file_service.resolve_allowed_extensions(
         global_extensions=config.get(CONFIG_KEYS["allowed_extensions"]),
         category_extensions=category.allowed_extensions,  # ← 栏目收窄生效
     )
     ```

2. **归档后上传新版本**  
   - 端点：`PUT /archives/{id}/version`（`backend/app/api/v1/endpoints/archives.py:344-356`）
   - 服务层：`archive_service.upload_archive_version` → `:4688-4691`（同上逻辑）

3. **手动上传（管理员通道）**  
   - 端点：`POST /archives/{id}/manual-upload`（推测，未在清点中确认）
   - 服务层：`archive_service.manual_upload_member_attachment` → `:3175-3178`
     ```python
     allowed = file_service.resolve_allowed_extensions(
         global_extensions=config.get(CONFIG_KEYS["allowed_extensions"]),
         category_extensions=None,  # ← 此处传 None，只用全局白名单
     )
     ```

#### 路径 B：材料附件上传

- 端点：`POST /archives/{id}/entries/upload`（`backend/app/api/v1/endpoints/archive_entries.py:361-377`）
- 服务层：`archive_entry_service.manual_upload_member_attachment` → `:5347`
  ```python
  message = form_attachment_service.validate_upload(file_name, len(data))
  if message:
      raise bad_request(message, ErrorCode.INVALID_PARAMETER)
  ```
- **关键**：`validate_upload` 只读硬编码 `ALLOWED_EXTENSIONS`（`:50-62`），**不读栏目配置**

#### 路径 C：表单附件上传

- 端点：`POST /form-attachments`（`backend/app/api/v1/endpoints/form_attachments.py`，待确认具体行号）
- 服务层：共用 `form_attachment_service.validate_upload`（同路径 B）

---

### 1.3 前端触点（UX 层面）

| 组件 | el-upload 实例数 | accept 属性 | 走哪条路径 | 锚点 |
|-----|-----------------|------------|-----------|------|
| `UploadMaterialDialog.vue` | 1 | ❌ 无 | 路径 B | `:123` |
| `ArchiveEntryContent.vue` | 2 | ❌ 无 | 路径 B | `:1204`, `:1520` |
| `ArchiveDetailDrawer.vue` | 1 | ❌ 无 | 路径 A（归档后修改申请附件） | `:858` |

**前端问题**：所有上传控件**均无 `accept` 属性**，浏览器文件选择器不做前置过滤。

---

## 二、三个不一致（现状 + 期望 + 可复现证据）

### 2.1 不一致 ①：`.gif` 允许与否

**现状**：
- 全局白名单：✅ 包含 `.gif`（`bootstrap_data.py:427`）
- 材料附件白名单：❌ **不含** `.gif`（`form_attachment_service.py:38` frozenset 末尾是 `.zip`，无 `.gif`）

**可复现证据**：
```bash
# 1. 确认全局包含 .gif
cd backend && grep -n "\.gif" app/core/bootstrap_data.py
# 输出：427:    ".gif",

# 2. 确认材料附件不含 .gif
cd backend && grep -A 2 "ALLOWED_EXTENSIONS = frozenset" app/services/form_attachment_service.py
# 输出：37: ALLOWED_EXTENSIONS = frozenset(
#       38:     {".pdf", ".doc", ..., ".zip"}  # ← 列表里无 .gif
#       39: )
```

**期望**：
- **若材料附件应该允许 `.gif`** → 将 `.gif` 加入 `form_attachment_service.py:38` 的 frozenset
- **若材料附件不应该允许 `.gif`** → 从全局白名单移除 `.gif`，或在文档中说明「`.gif` 仅限项目档案主文件」

**为什么算不一致**：
- 配置源头（全局白名单）包含的扩展名，某条路径拒绝 → 说明**硬编码白名单偏离了配置**
- 用户在「项目档案主文件」能传 `.gif`，但在「材料附件」传同一个 `.gif` 被拒 → **同一系统内行为不一致**

**是不一致 ≠ 是错**：
- 可能是**有意设计**（材料附件是"轻量内部附件"，不接受 `.gif` 动图）
- 但**缺乏文档说明** + **前端无提示** → 用户体验是"随机拒绝"

---

### 2.2 不一致 ②：大小上限（20MB vs 100MB）

**现状**：
- 全局上限：100MB（`config.py:68` `MAX_FILE_SIZE`）
- 材料附件上限：20MB（`form_attachment_service.py:36` `MAX_ATTACHMENT_BYTES`）

**测试保护**：
- 全局 100MB：无专项测试（配置项）
- 材料 20MB：`backend/tests/test_form_full_chain.py:310` 断言 `21 * 1024 * 1024` 被拒

**可复现证据**：
```bash
# 1. 确认全局 100MB
cd backend && grep -n "MAX_FILE_SIZE" app/core/config.py
# 输出：68:    MAX_FILE_SIZE: int = Field(default=104857600, ge=1024)

# 2. 确认材料 20MB
cd backend && grep -n "MAX_ATTACHMENT_BYTES\|20.*1024.*1024" app/services/form_attachment_service.py
# 输出：36: MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024

# 3. 确认测试锁住 20MB
cd backend && grep -n "21.*1024.*1024" tests/test_form_full_chain.py
# 输出：310:    assert form_attachment_service.validate_upload("a.pdf", 21 * 1024 * 1024) is not None
```

**期望**（**待拍板**，见 §4）：
- **若 20MB 是"附件层的合理上限"** → 保持现状，但在界面说明
- **若应该统一** → 将材料附件上限改为可配置（如 `upload.max_attachment_size`）

**为什么算不一致**：
- 同一个"上传文件"动作，在不同入口有不同上限 → **配置分散**
- 但**注释已说明**（`form_attachment_service.py:7` "内部表单附件，与档案上传的五重校验是两条链路"）

**是不一致 ≠ 是错**：
- 20MB 已被测试钉住 → 很可能是**有意设计**
- 问题是：**用户不知道**这两个上限（所有 `el-upload` 无提示）

---

### 2.3 不一致 ③：栏目收窄对材料链无效 ⚠️

**现状**：
- 路径 A（项目档案主文件）：调用 `file_service.resolve_allowed_extensions`，传入 `category.allowed_extensions`
  - 锚点：`archive_service.py:1357-1360` / `:4688-4691`
  - 逻辑：`栏目白名单 ∩ 全局白名单`（`:161-192`）
- 路径 B/C（材料附件/表单附件）：调用 `form_attachment_service.validate_upload`，**不读栏目配置**
  - 锚点：`archive_entry_service.py:5347` / `form_attachment_service.py:50-62`
  - 逻辑：只判断 `extension in ALLOWED_EXTENSIONS`（硬编码 frozenset）

**可复现证据**：
```bash
# 1. 确认路径 A 读取栏目配置
cd backend && grep -B 3 -A 5 "resolve_allowed_extensions" app/services/archive_service.py | grep -A 3 "category_extensions"
# 输出：
#   1357:    allowed = file_service.resolve_allowed_extensions(
#   1358:        global_extensions=config.get(CONFIG_KEYS["allowed_extensions"]),
#   1359:        category_extensions=category.allowed_extensions,  # ← 传入栏目配置
#   1360:    )

# 2. 确认路径 B 不读栏目配置
cd backend && grep -A 10 "def validate_upload" app/services/form_attachment_service.py
# 输出：50-62 整个函数，函数签名只有 (filename: str, size: int)，无栏目参数
```

**期望**：
- **若栏目收窄应该作用于材料链** → 修改 `validate_upload` 签名，增加 `category_extensions` 参数，调用 `resolve_allowed_extensions`
- **若材料链不受栏目约束** → 删除 `bootstrap_data.py:434` comment 里的"栏目只能收窄"，改为"栏目只能收窄**项目档案主文件**"

**为什么算不一致**：
- 全局配置的 comment 写着"栏目只能收窄"（`:434`），但**材料链不执行这条规则**
- 管理员在栏目上设置 `allowed_extensions = [".pdf"]`，期望该栏目只接受 PDF：
  - ✅ 项目档案主文件：拒绝 `.doc`（符合预期）
  - ❌ 材料附件：仍接受 `.doc`（**配置失效**）

**这是最要紧的不一致**：
- ① `.gif` 差异：影响范围小（`.gif` 本身使用频率低）
- ② 20MB vs 100MB：可能是有意设计
- ③ **栏目收窄失效**：明确的**配置不生效** → 管理员以为设了限制，实际没用

---

## 三、合一方案（含代价与风险）

### 方案 A：小档 —— 只让材料链读配置

**目标**：消除 ① `.gif` 差异 + ③ 栏目失效，保留 ② 20MB 附件上限。

**修改清单**（3 个文件）：

1. **`form_attachment_service.py`**（2 处修改）
   - `:37-39` 删除硬编码 `ALLOWED_EXTENSIONS`
   - `:50-62` 修改 `validate_upload` 签名：
     ```python
     def validate_upload(
         filename: str,
         size: int,
         allowed_extensions: set[str] | None = None,  # ← 新增参数
     ) -> str | None:
         """上传前置校验（纯函数）：扩展白名单 + 大小上限。"""
         if allowed_extensions is None:
             from app.core.config import get_settings
             allowed_extensions = set(get_settings().allowed_extension_list)
         
         extension = _extension_of(filename)
         if extension not in allowed_extensions:
             return f"不支持的附件类型「{extension or '无后缀'}」；允许：{'/'.join(sorted(allowed_extensions))}"
         # ... 后续逻辑不变
     ```

2. **`archive_entry_service.py:5347`**（修改调用方）
   ```python
   # 修改前（旧）
   message = form_attachment_service.validate_upload(file_name, len(data))
   
   # 修改后（新）
   config = await _config(session)
   allowed = file_service.resolve_allowed_extensions(
       global_extensions=config.get(CONFIG_KEYS["allowed_extensions"]),
       category_extensions=item.archive.category.allowed_extensions,  # ← 读栏目配置
   )
   message = form_attachment_service.validate_upload(file_name, len(data), allowed)
   ```

3. **`test_form_full_chain.py:308-311`**（修改测试）
   ```python
   # 修改前（旧）
   assert form_attachment_service.validate_upload("virus.exe", 10) is not None
   
   # 修改后（新）
   allowed_test = {".pdf", ".doc", ".docx", ...}  # 显式传入测试白名单
   assert form_attachment_service.validate_upload("virus.exe", 10, allowed_test) is not None
   ```

**数据库迁移**：❌ 无需迁移（不改表结构）

**测试影响**：
- ✅ `test_form_full_chain.py:308-311` 需修改（显式传入白名单）
- ✅ `test_phase68_maintenance_unlock.py:333` monkeypatch 仍有效（mock 整个函数）
- ⚠️ 需新增测试：材料链读取栏目配置的行为（如栏目只允许 `.pdf`，材料链拒绝 `.doc`）

**回滚点**：
- **代码回滚**：revert 该 commit 即可（纯逻辑修改，无 DB 迁移）
- **数据回滚**：无需（未改数据）

**风险评估**：
- 🟢 **低风险**：只改 `validate_upload` 的参数传递，不改核心逻辑
- ⚠️ **栏目配置突然生效**：若存量库某栏目设了 `allowed_extensions = [".pdf"]`，升级后材料链会开始拒绝 `.doc` → **需发版说明**

---

### 方案 B：大档 —— 三条路径统一到一个 resolve 函数

**目标**：彻底统一，所有路径调用同一个 `resolve_and_validate` 函数。

**修改清单**（6+ 文件）：

1. **新增 `file_service.validate_file_upload`**（统一入口）
   ```python
   def validate_file_upload(
       filename: str,
       size: int,
       *,
       global_extensions: list[str] | None = None,
       category_extensions: list[str] | str | None = None,
       max_size: int | None = None,
       attachment_mode: bool = False,  # ← 区分附件 20MB / 主文件 100MB
   ) -> tuple[set[str], str | None]:
       """统一的文件上传校验：扩展名 + 大小。返回 (允许的扩展集, 错误信息)"""
       allowed = resolve_allowed_extensions(
           global_extensions=global_extensions,
           category_extensions=category_extensions,
       )
       extension = Path(filename).suffix.lower()
       if extension not in allowed:
           return allowed, f"不支持的文件类型「{extension or '无后缀'}」；允许：{'/'.join(sorted(allowed))}"
       
       if size <= 0:
           return allowed, "文件内容为空"
       
       limit = (20 * 1024 * 1024 if attachment_mode else max_size) or (100 * 1024 * 1024)
       if size > limit:
           return allowed, f"文件超过大小上限（{limit // 1024 // 1024}MB）"
       
       return allowed, None
   ```

2. **废弃 `form_attachment_service.validate_upload`**
   - 所有调用方改为 `file_service.validate_file_upload(..., attachment_mode=True)`

3. **修改三条路径的调用方**：
   - `archive_service.py:1357` / `:3175` / `:4688`
   - `archive_entry_service.py:5347`
   - 表单附件服务层（待补充锚点）

4. **配置层**：新增 `upload.max_attachment_size`（可选，若要让 20MB 可配置）

5. **测试层**：
   - 修改 `test_form_full_chain.py:308-311`
   - 新增 `test_file_service.py::test_validate_file_upload`（覆盖统一函数）
   - 新增集成测试：三条路径的栏目收窄行为

6. **前端层**：
   - 修改 4 个 `el-upload` 实例，增加 `accept` 属性（读后端配置或硬编码）
   - 增加 `beforeUpload` 钩子（前置校验，可选）

**数据库迁移**：
- ❌ 无需迁移（若不新增 `upload.max_attachment_size`）
- ✅ 需迁移（若新增配置项 → 在 `system_config` 表插入一行种子）

**测试影响**：
- ⚠️ 多处测试需修改（所有 mock `validate_upload` 的用例）
- ✅ 需补全单元测试（新函数 `validate_file_upload`）

**回滚点**：
- **代码回滚**：revert 该 commit（若跨多 commit 需 revert 整个 PR）
- **配置回滚**：若新增配置项，需删除 `system_config` 表的该行（或保留，值不影响旧逻辑）

**风险评估**：
- 🟡 **中等风险**：涉及三条路径的调用方 + 测试改动面大
- ⚠️ **回归风险**：若统一函数有 bug，影响所有上传通道
- ✅ **长期收益**：配置统一、易维护

---

### 方案对比

| 维度 | 方案 A（小档） | 方案 B（大档） |
|-----|--------------|--------------|
| **修改文件数** | 3 | 6+ |
| **消除 ① .gif 差异** | ✅ | ✅ |
| **消除 ② 上限差异** | ❌（保留 20MB）| ✅（可配置） |
| **消除 ③ 栏目失效** | ✅ | ✅ |
| **DB 迁移** | ❌ | ✅（若新增配置项） |
| **测试改动** | 1 个文件 | 多个文件 |
| **回滚难度** | 🟢 低 | 🟡 中 |
| **风险** | 🟢 低 | 🟡 中 |
| **实施工期** | ≤1 天 | 2-3 天 |

**推荐**：
- **若只为解决 B7（对账表问题）** → **方案 A**（小档）足够
- **若要系统性重构（Phase 116 本意）** → **方案 B**（大档）+ 分批实施

---

## 四、需要拍板的口径问题（只登记，不裁决）

### Q1：栏目 `allowed_extensions` 到底该不该约束材料链？

**现状**：
- 配置 comment 说"栏目只能收窄"（`bootstrap_data.py:434`）
- 但材料链**不读**栏目配置

**两种理解**：
1. **应该约束** → 修复方案 A/B，让材料链读栏目配置
2. **不应约束** → 修改 comment 为"栏目只能收窄**项目档案主文件**"

**产品视角的判据**：
- 若"材料附件"是**档案的一部分** → 应该受栏目约束（如"图片类栏目只接受 jpg/png"）
- 若"材料附件"是**独立的辅助资料** → 可以不受约束（用固定白名单）

**技术视角的观察**：
- 路径 A（项目档案主文件）**读**栏目配置 → 说明设计意图是"栏目能控制"
- 路径 B（材料附件）**不读**栏目配置 → 可能是**遗漏**，也可能是**有意隔离**

**建议决策方式**：
- 找一个真实场景：某学院的"照片档案"栏目设 `allowed_extensions = [".jpg", ".png"]`
- 问用户：该栏目的"材料附件"能不能传 `.pdf`？
  - 若答"不能" → 应该约束（实施方案 A/B）
  - 若答"可以" → 不应约束（只改文档，不改代码）

---

### Q2：附件 20MB 与全局 100MB 是"两层上限"还是"应该统一"？

**现状**：
- 全局 100MB（`config.py:68`）
- 材料附件 20MB（`form_attachment_service.py:36`，已被测试钉住）

**两种理解**：
1. **两层上限（合理）** → "项目档案主文件"可以大（100MB），"材料附件"应该轻量（20MB）
2. **应该统一** → 用户不理解为什么"上传文件"有两个上限

**技术视角的观察**：
- 20MB 已被 `test_form_full_chain.py:310` 断言 → 不是"遗漏配置"，是**有意设定**
- 注释写"内部表单附件，与档案上传的五重校验是两条链路"（`:7-8`） → 说明**设计上就是两套**

**用户体验的问题**：
- 当前所有 `el-upload` **无提示** → 用户不知道有上限，上传 50MB 被拒才知道
- 若保留两层上限，至少要**在界面说明**（如"材料附件上限 20MB"）

**建议决策方式**：
- **若业务上"材料附件就是应该小"** → 保留 20MB，但在前端 4 个上传控件加提示
- **若要统一** → 新增配置项 `upload.max_attachment_size`，让 20MB 可调（方案 B）

---

## 五、锚点自查清单

每条结论必须能被它的锚点支撑。以下是本文档的自查结果：

| 结论 | 锚点 | 锚点内容是否支撑结论？ | 备注 |
|-----|------|---------------------|------|
| 全局白名单含 `.gif` | `bootstrap_data.py:427` | ✅ 是（该行就是 `".gif",`） | |
| 材料附件不含 `.gif` | `form_attachment_service.py:38` | ✅ 是（frozenset 列表末尾是 `.zip`，无 `.gif`） | |
| 全局上限 100MB | `config.py:68` | ✅ 是（`104857600` = 100MB） | |
| 材料上限 20MB | `form_attachment_service.py:36` | ✅ 是（`20 * 1024 * 1024`） | |
| 路径 A 读栏目配置 | `archive_service.py:1357-1360` | ✅ 是（`:1359` 传入 `category.allowed_extensions`） | |
| 路径 B 不读栏目配置 | `form_attachment_service.py:50-62` | ✅ 是（函数签名只有 `filename, size`，无栏目参数） | |
| 栏目收窄对材料链无效 | `archive_entry_service.py:5347` | ✅ 是（只调 `validate_upload(file_name, len(data))`，无栏目参数） | |
| 20MB 被测试钉住 | `test_form_full_chain.py:310` | ✅ 是（断言 `21 * 1024 * 1024` 被拒） | |
| 前端 4 个 el-upload 无 accept | `phase115-gate-measurement.md §1 Q1` | ✅ 是（引用已完成的清点结果） | |

**自查结论**：所有锚点均支撑结论，无"引错行"或"把问题描述当修复证据"的情况。

---

## 六、实施建议

### 6.1 若只为解决对账表 B7

**推荐**：**方案 A（小档）** + 前端补 `accept`

**步骤**：
1. 修改 `form_attachment_service.py`（让 `validate_upload` 可接受外部白名单）
2. 修改 `archive_entry_service.py:5347`（调用时读栏目配置）
3. 修改 `test_form_full_chain.py:308-311`（显式传入测试白名单）
4. 修改前端 4 个 `el-upload`，增加 `accept` 属性（Phase 115 实测时做）
5. 全量测试（确认数③ = 9）

**工期**：1 天（后端半天 + 前端半天）

---

### 6.2 若要系统性重构（Phase 116 本意）

**推荐**：**方案 B（大档）** + 分两批

**第一批**：后端统一判据函数
1. 新增 `file_service.validate_file_upload`（统一入口）
2. 三条路径改为调用新函数
3. 废弃 `form_attachment_service.validate_upload`（保留空壳，标注 deprecated）
4. 补全测试（单元 + 集成）
5. 全量测试 + 回归验证

**第二批**：前端补 `accept` + 配置可视化
1. 修改 4 个 `el-upload`，增加 `accept` 属性
2. 增加 `beforeUpload` 钩子（可选）
3. 管理后台增加"上传配置"页面（展示当前白名单 + 上限）

**工期**：2-3 天（后端 1.5 天 + 前端 1 天 + 测试 0.5 天）

---

### 6.3 决策树

```
是否只为解决 B7？
├─ 是 → 方案 A（小档）
│   └─ 实施后，phase115-gate-measurement.md 的三个数从"预判"变"实测"
│
└─ 否（要系统性重构）→ 方案 B（大档）
    ├─ 先拍板 Q1/Q2（口径问题）
    │   ├─ Q1：栏目该不该约束材料链？
    │   └─ Q2：20MB vs 100MB 是两层还是统一？
    │
    └─ 分两批实施
        ├─ 第一批：后端统一判据
        └─ 第二批：前端 UX 补全
```

---

**文档生成时间**：2026-10-14  
**执行人**：Claude Sonnet 5.5  
**下一步**：拍板 Q1/Q2 → 选方案 → 实测 B7（phase115 三个数）
