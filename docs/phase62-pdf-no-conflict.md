# Phase 62：表格 PDF 编号冲突（`uq_form_pdf_no`）+ 错误原文外泄

> 触发：2026-10-05 22:49 线上 `http://112.124.62.53/forms/instances/151`「保存并提交审核」→
> 页面上弹出 `sqlalchemy.exc.IntegrityError … duplicate key … This Session's transaction has
> been rolled back … INSERT INTO archive_form_pdf` 原文。
> 状态：**代码已改、门禁已过、未部署**（真机验收见 §4，需部署后执行）。

## 1. 现象与根因

### 1.1 表面现象
提交 400，前端 toast 里出现 SQLAlchemy / asyncpg 原文（含 SQL 语句与绑定参数）。

### 1.2 三层根因

| # | 层 | 事实（代码位置） |
|---|---|---|
| **A** | 编号口径 | `form_pdf_service._next_seq`（原实现）用 **`count(*) + 1`** 算序号。历史序号有空洞（该 (学年, 表号) 现存 1..10、12..16，缺 11）→ `count=15` → 算出 **16**，而 16 已被占用 → INSERT 撞 `uq_form_pdf_no`（`models/form.py:306` 全局唯一索引，编号 `PDF-{学年}-{表号}-{序号:06d}`） |
| **B** | 事务状态 | 唯一键冲突让**整个事务进入 aborted 状态**，同一请求里后续任何 SQL 都只会抛 `PendingRollbackError`（页面文案里那句 “This Session's transaction has been rolled back…” 就是它）——**没有保存点，重试也救不回来** |
| **C** | 错误外泄 | `archive_service._sync_form_pdf_to_archive` 的 per-instance `except Exception` 把异常**本地吞掉**并把 `str(exc)` 塞进 `pdf_error` → `_bootstrap_pdf_version` → `submit_archive` `raise bad_request(pdf_error, INVALID_PARAMETER)` = **400 / 40001**。异常**从未冒到全局处理器**，所以 Phase 61 的 `IntegrityError → 409` 与 500 脱敏**都拦不到它**；前端 `messageForCode` 没有 40001 映射 → 直接透传 fallback（=后端 message） |

### 1.3 空洞（缺 11 号）是怎么来的
`archive` 被 **purge 硬删**时级联删除：`archive_form_instance.archive_id` 与
`archive_form_pdf.instance_id` 都是 `ondelete="CASCADE"`（`models/form.py:187 / 285`）→
该档案的 PDF 行被删 → 该 (学年, 表号) 的计数少 1，但**更大的序号仍然活着** → 下次生成必撞。
（次数越多空洞越多，所以线上「稳定复现」。）

## 2. 修复（本 Phase 只做这三件事，不动接口/字段/业务口径）

### 2.1 编号口径：`count + 1` → **同前缀 `max(序号) + 1`**
`backend/app/services/form_pdf_service.py`

```python
def _pdf_no_prefix(*, year: int, form_no: str) -> str:
    return f"PDF-{year}-{sanitize_filename_part(form_no)}-"

async def _next_seq(session: AsyncSession, *, year: int, form_no: str) -> int:
    prefix = _pdf_no_prefix(year=year, form_no=form_no)
    stmt = select(
        func.max(func.cast(func.substr(ArchiveFormPdf.pdf_no, len(prefix) + 1), Integer))
    ).where(func.left(ArchiveFormPdf.pdf_no, len(prefix)) == prefix)
    return int((await session.execute(stmt)).scalar_one() or 0) + 1
```

要点：
- 与唯一键**同口径**（按编号前缀取最大后缀），有空洞也不会再算出已占用的号；
- 用 `left(...) = prefix` 而不是 `LIKE prefix%`（`form_no` 里若出现 `_`，LIKE 会当通配符误命中别的表号）；
- 与同库其它序号生成一致（`version_no` / `item_no` / `archive_form_instance.seq` 早已是 `func.max(...) + 1`）。

### 2.2 并发自愈：**保存点内插入 + 重算重试**
`form_pdf_service._insert_form_pdf`（新增，`generate_pdf` 的登记段改调它）：

```python
for _ in range(PDF_NO_MAX_ATTEMPTS):           # 5 次
    pdf = ArchiveFormPdf(pdf_no=build_pdf_no(..., seq=await _next_seq(...)), ...)
    try:
        async with session.begin_nested():     # ★ 关键：保存点
            session.add(pdf)
            await session.flush()
    except IntegrityError as exc:
        if not is_unique_violation(exc):       # 非唯一键（外键/CHECK）原样抛
            raise
        continue                               # 回滚到保存点 → 连接可用 → 重算再试
    return pdf
raise conflict("PDF 编号生成冲突，请稍后重试", ErrorCode.DUPLICATE_KEY)
```

- **保存点是可重试的前提**：直接 `continue` 时事务已 aborted，之后全是 `PendingRollbackError`；
- 并发同号：晚到的那次撞唯一键 → 回滚到保存点 → 重算（此时能看到对方已提交的号）→ 拿到下一个空号；
- 反复失败 → 抛业务冲突 **409 语义（40901）**，文案安全（不含编号细节与驱动原文）。

### 2.3 脱敏：内部异常 → 安全文案
`backend/app/core/errors.py` 新增两个纯函数（单一出口，避免每处各写一遍驱动属性判断）：

```python
def is_unique_violation(exc) -> bool:            # pgcode（psycopg2） or sqlstate（asyncpg）
def safe_failure_text(exc, *, subject="操作") -> str:
    # 业务异常（文案由本仓库撰写）→ 原样保留；唯一键冲突 / 其他 → 固定人话
```

替换的取值点（原来的 `str(exc)` / `str(exc)[:120]` / `str(exc)[:200]`）：

| 文件 | 位置 | 原做法 | 现做法 |
|---|---|---|---|
| `archive_service.py` | `_sync_form_pdf_to_archive` per-instance catch | `str(exc)[:120]` | `safe_failure_text(exc, subject="PDF")` + 结果**按文案去重**再 `；` 拼接 |
| `archive_service.py` | 提交/审核/改版审核三处 `except`（原 `str(exc)[:200]`） | 原文 | 同上 |
| `archive_service.py` | `_bootstrap_pdf_version` 的 `except BusinessError` | `str(exc)` | `exc.message` |
| `task_service.py` | 审核通过自动归档 `archive_error` / 逐实例 `pdf_error` | 原文 | 同上（+ 去重） |
| `core/exceptions.py` | `handle_unexpected_error` 的 `data.detail` | 非生产环境放 `str(exc)` | **彻底移除**（`data` 恒为 `None`） |

> `handle_integrity_error` 的判定改用共享的 `is_unique_violation()`，行为不变（仍 23505 → 409/40901）。

### 2.4 前端
**零改动**。新文案都是固定中文；按项目口径「400 的 message 在信封顶层直接透传」，
`messageForCode` **不加** 40001 的固定文案（否则会覆盖后端更具体的提示）。

## 3. 测试

`backend/tests/test_phase62_pdf_no_conflict.py`（新增 **10** 条，全部不依赖 PostgreSQL）：

| 用例 | 断言 |
|---|---|
| `test_next_seq_uses_max_not_count` | max=16（count 只有 15）→ 下一个 **17**；SQL 里必须是 `max(` + `left(`，**不能有 `count(`** |
| `test_next_seq_starts_at_one_when_prefix_unused` | 前缀无历史 → 1 |
| `test_pdf_no_prefix_matches_build_pdf_no` | 前缀口径与 `build_pdf_no` 一致 |
| `test_insert_pdf_retries_after_unique_violation` | 第一次撞号 → 保存点回滚 → 重算取到 **17**；`begin_nested` 调用 2 次 |
| `test_insert_pdf_gives_up_with_safe_business_conflict` | 反复撞号 → 40901 语义、文案安全、尝试次数 = 上限 |
| `test_insert_pdf_reraises_non_unique_integrity_error` | 外键（23503）→ 原样抛，不重试 |
| `test_sync_continues_after_one_instance_fails` | 一份表失败不影响其余表继续生成；`pdf_error` 安全 |
| `test_pdf_error_from_sync_has_no_db_details` | 多份全失败 → 文案安全且**去重**（同一原因只说一次） |
| `test_bootstrap_pdf_version_surfaces_safe_text` | 提交 400 的 message 来源已是安全文案 |
| `test_safe_failure_text_hides_raw_db_details` | 业务异常文案保留；其余按类型给人话 |

配套改动（旧测试是安全网，**先红后改**）：
- `tests/test_form_pdf.py`：`_seq` 桩签名 `form_id` → `form_no`；`FakeSession` 补 `begin_nested()`。
- `tests/test_tasks.py::test_review_approve_survives_pdf_failure`：断言从「含 LibreOffice 原文」
  改为「等于安全文案、且**不含**原文」。
- `tests/test_phase61_restore_conflict.py`：500 用例追加 `body["data"] is None`。

门禁（2026-10-05）：

| 项 | 结果 |
|---|---|
| 后端 ruff | 全绿 |
| 后端 mypy | **19**（与基线一致，新增 0） |
| 后端 pytest | **638 passed**（628 + 10）+ 9 条本机无 PG 环境红 + 10 skipped |
| 前端（零改动，回归确认） | vue-tsc 0 / eslint 0 / vitest **37 files · 198 tests** / build 成功 26.59s |

## 4. 真机验收（**待部署后执行**；本机无 PostgreSQL / 无 `DEPLOY_PWD`，未执行）

> 部署：`make_deploy_package.py` → 上传解包 → `up -d --build backend worker beat frontend`
> → **★ `docker compose restart nginx`** → `home/health 200`。

**4.1 序号不再重号（psql）**
```sql
-- 取该 (学年, 表号) 的现状：应有空洞也不能重号
SELECT count(*) AS cnt,
       max(right(pdf_no, 6)::int) AS max_seq,
       count(DISTINCT right(pdf_no, 6)) AS distinct_seq
FROM archive_form_pdf p JOIN archive_form_instance i ON i.id = p.instance_id
WHERE i.year = :year AND i.form_id = :form_id;

-- 提交前先看「下一个号是否已被占用」（模拟 _next_seq 的结果）
SELECT :next_seq AS will_use,
       EXISTS (SELECT 1 FROM archive_form_pdf
               WHERE pdf_no = 'PDF-' || :year || '-' || :form_no || '-' || lpad(:next_seq::text, 6, '0')) AS taken;
```
`will_use = max_seq + 1` 且 `taken = false` 才算通过（`cnt` 与 `max_seq` 不等正是空洞的证据）。

**4.2 单次提交（HTTP）**
用「负责人」账号 cookie 提交档案：期望 **2xx**，响应里**不含**
`sqlalchemy` / `asyncpg` / `duplicate key` / `INSERT INTO` / `PendingRollbackError`；
随后复查 psql：新增行的 `pdf_no` 后缀 = 新的 `max_seq`，无重复、无重号。

**4.3 并发同号（HTTP + psql）**
同一档案同时发两个提交（`curl ... &` 两条）：
- 两者都不得 500；
- 生成的 `pdf_no` **互不相同**；
- `SELECT pdf_no, count(*) FROM archive_form_pdf GROUP BY pdf_no HAVING count(*) > 1;` 必须**空**。

**4.4 400 文案（故障注入，可选）**
人为制造冲突（把某个已存在的 `pdf_no` 强行占用 / 直接灌一条同号行）后提交 → 400 文案必须是
「PDF 编号冲突，系统已自动重试；若仍失败请刷新后重试」这类**固定中文**，且不含任何内部原文。

**4.5 回归**
`scripts/_verify_restore409.py`（Phase 61）与 `scripts/_verify_sse_p60.py`（Phase 60）各跑一遍，
确认本轮脱敏与编号改动没有影响既有链路。

## 5. 风险与边界

| 项 | 说明 |
|---|---|
| 序号可能跳跃 | 并发/空洞下 `max+1` 会跳号（如 16 被占则直接取 17）。**这是唯一键本来就该有的语义**，编号不承诺连续 |
| `begin_nested()` 的前提 | 调用方必须已在事务中（本链路成立：提交/审核都跑在请求事务里） |
| 其它约束错误不再吞 | 非 23505 的 `IntegrityError` 原样上抛 → 由全局处理器映射（409/40900 或 500 恒定文案），**仍不回显原文** |
| 查询开销 | `max(cast(substr(...)))` 走不到唯一索引（表达式），是全表扫；`archive_form_pdf` 量级是"每份归档 PDF 一行"（百/千级），可接受。若将来到十万级，改为「编号序列表 / DB 序列」 |
| 未改的东西 | 未动 `uq_form_pdf_no`（仍是全局唯一索引）、未改接口/字段/错误码语义、未动前端 |
