"""档案编号生成（Phase 37 建立 · Phase 39 按「主题 = 栏目」修正）。

编号规则（需求方口径）：

```text
维护档案      M-{学院编号}-{教研编号}-{表格/主题编号}-{学年编号}-{工号}
项目档案      P-{学院编号}-{教研编号}-{表格/主题编号}-{学年编号}-{工号}

学年编号：第一学期 = {year}01；第二学期 = {year}02；全学年 = {year}00
表格/主题编号：有表用「主题编号-表内序号」（如 S1-1）；无表用主题编号（如 S1）
后续序号：仅当**同一个人 / 同一学年 / 同一主题 / 同一表格（或无表时的同一主题）**
          且都属于**项目档案**时，才追加 .I / .II / .III
```

**Phase 39 关键修正（原 BUG：不同栏目却出 .I）**

`archive_form` 一张表可被多个栏目（主题）引用（`form_catalog_topic` 多对多），
旧实现只按表自身的 `theme_code/theme_seq`（取最小主题）拼编号，
于是「同一张表选了不同栏目」会得到相同前缀 → 被误判为重复 → 加了 .I。

修法：**主题就是栏目**。表格编号改为按「**档案所选栏目所属的主题**」现算
（`form_display_no(..., category_id=...)`）——
同一张表在不同主题下得到不同编号（S1-3 / S2-5），前缀天然区分栏目，不会再误加后缀。

约束：

- 编号**由后端统一生成**（`generate_archive_no` 是唯一入口，页面不得拼编号）；
- **并发防重**：生成时查重 + `uq_archive_no` 唯一索引兜底，PostgreSQL 下再取一把
  事务级 advisory lock（失败静默降级，锁只是优化）；
- **旧编号不回溯**：本服务只服务新建，已有档案的 `archive_no` 一律不动。
"""

from __future__ import annotations

from typing import Any, Iterable

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ErrorCode, bad_request
from app.models.category import ArchiveCategory
from app.models.department import Department
from app.models.form import ArchiveForm
from app.models.user import User as SysUser

# 罗马数字后缀（.I 起，够用且可读；超出后不再追加，直接报错提示人工处理）
_ROMAN = (
    "I",
    "II",
    "III",
    "IV",
    "V",
    "VI",
    "VII",
    "VIII",
    "IX",
    "X",
    "XI",
    "XII",
    "XIII",
    "XIV",
    "XV",
    "XVI",
    "XVII",
    "XVIII",
    "XIX",
    "XX",
    "XXI",
    "XXII",
    "XXIII",
    "XXIV",
    "XXV",
    "XXVI",
    "XXVII",
    "XXVIII",
    "XXIX",
    "XXX",
    "XXXI",
    "XXXII",
    "XXXIII",
    "XXXIV",
    "XXXV",
    "XXXVI",
    "XXXVII",
    "XXXVIII",
    "XXXIX",
    "XL",
)

#: 同一编号前缀最多追加多少个 `.I/.II/…` 后缀。
#:
#: 原值 20（I–XX）。2026-11-18 提到 40：院系级台账（`department_id = college_id`，
#: 负责人固定为学院管理员）要覆盖 81 个叶栏目，而 **S4 主题下就有 26 个叶栏目** ——
#: 同一人 × 同一主题 × 同一学年需要 26 个槽位，20 不够。教研室台账不受影响
#: （负责人平摊给本室 5–6 位教师，每桶只有 4–6 个）。
#: 这个上限的本意是「别无限追加」，不是「业务上最多 20 份」，放宽不改变语义。
MAX_SUFFIX_TRIES = 40

# 编号种类：M = 维护档案，P = 项目档案
KIND_MAINTENANCE = "M"
KIND_PROJECT = "P"


def build_year_code(year: int, term: int | None) -> str:
    """学年编号：第一学期 `{year}01`、第二学期 `{year}02`、全学年 `{year}00`。"""
    t = int(term or 0)
    suffix = "01" if t == 1 else "02" if t == 2 else "00"
    return f"{int(year)}{suffix}"


async def _org_code(session: AsyncSession, dept_id: Any) -> str:
    """组织编号：优先取 `department.code`，缺失时退化为补零 id（不阻塞建档）。"""
    if not dept_id:
        return "00"
    code = await session.scalar(select(Department.code).where(Department.id == int(dept_id)))
    if code:
        return str(code)
    return f"{int(dept_id):02d}"


async def _employee_no(session: AsyncSession, user_id: Any) -> str:
    """工号：取 `sys_user.employee_no`，缺失时退化为 id。"""
    if not user_id:
        return "0000"
    no = await session.scalar(select(SysUser.employee_no).where(SysUser.id == int(user_id)))
    return str(no) if no else str(int(user_id))


# --------------------------------------------------------------------------- #
# 主题（= 栏目）：**编号按主题生成，不按表生成**
# --------------------------------------------------------------------------- #
def build_theme_catalog(rows: Iterable[tuple[int, str]]) -> dict[str, str]:
    """`[(节点 id, 节点名)]` → `{主题名: S{n}}`（**纯函数**，编号口径唯一真源）。

    - **按名称去重**：同名主题只拿一个编号（修复 `S1 基本建设 / S2 基本建设 /
      S3 基本建设` 这类"每张表一个主题"的重复分组）；
    - 顺序：按该名称下**最小节点 id**（与迁移 0038 的 `MIN(c.id)` 一致）；
    - 空白名称跳过。
    """
    first_id: dict[str, int] = {}
    for node_id, name in rows:
        cleaned = str(name).strip()
        if cleaned:
            first_id.setdefault(cleaned, int(node_id))
    ordered = sorted(first_id.items(), key=lambda kv: kv[1])
    return {name: f"S{index + 1}" for index, (name, _node_id) in enumerate(ordered)}


async def _theme_catalog(session: AsyncSession) -> dict[str, str]:
    """主题目录：**一级主题名称 → `S{n}`**。"""
    rows = (
        await session.execute(
            select(ArchiveCategory.id, ArchiveCategory.name)
            .where(ArchiveCategory.level == 1, ArchiveCategory.deleted_at.is_(None))
            .order_by(ArchiveCategory.id)
        )
    ).all()
    return build_theme_catalog([(int(r[0]), str(r[1])) for r in rows])


async def _root_category(session: AsyncSession, node_id: int) -> ArchiveCategory | None:
    """沿父链走到最顶层节点（主题 = 顶层栏目）。"""
    node = await session.get(ArchiveCategory, int(node_id))
    if node is None:
        return None
    seen: set[int] = set()
    while node.parent_id and int(node.parent_id) not in seen:
        seen.add(int(node.id))
        parent = await session.get(ArchiveCategory, int(node.parent_id))
        if parent is None or parent.deleted_at is not None:
            break
        node = parent
    return node


async def topic_id_of_category(session: AsyncSession, category_id: Any) -> int | None:
    """栏目 → 所属**主题**节点 id（主题 = 栏目树顶层节点）。"""
    if not category_id:
        return None
    root = await _root_category(session, int(category_id))
    return int(root.id) if root is not None else None


async def theme_code_of_topic(session: AsyncSession, topic_id: Any) -> str | None:
    """主题节点 → `S{n}`（**按主题名称**分配：同一名称永远同一个编号）。"""
    if not topic_id:
        return None
    root = await _root_category(session, int(topic_id))
    if root is None:
        return None
    catalog = await _theme_catalog(session)
    return catalog.get(str(root.name).strip())


async def theme_code_for_category(session: AsyncSession, category_id: int | None) -> str | None:
    """主题编号：档案所选栏目 → 沿父链到顶层主题 → `S{n}`（按名称去重）。"""
    topic_id = await topic_id_of_category(session, category_id)
    return await theme_code_of_topic(session, topic_id)


async def form_display_no(
    session: AsyncSession, form_id: int | None, *, category_id: Any = None
) -> str | None:
    """表格编号 `S{n}-{seq}`（**取库内回填值**，不再按栏目现算）。

    迁移 0038 起 `theme_code` / `theme_seq` **按主题**回填：同一主题的所有表共享
    一个 `S` 编号，`theme_seq` 是主题内序号，并有 `uq_form_theme_seq` 唯一索引兜底
    （不同主题前缀天然不同，同主题内序号唯一 → 编号键唯一，不会再误加 `.I`）。
    编号只此一份真源，运行时不再重复推导——避免与回填口径漂移
    （旧实现按栏目现算，库里有多个同名一级节点时就变成"每张表一个主题"）。
    """
    if not form_id:
        return None
    form = await session.get(ArchiveForm, int(form_id))
    if form is None:
        return None
    return form.display_no


# --------------------------------------------------------------------------- #
# 编号生成
# --------------------------------------------------------------------------- #
async def _occupied(session: AsyncSession, archive_no: str) -> bool:
    from app.repositories import archive_repository

    existing = await archive_repository.find_active_by_archive_no(session, archive_no)
    return existing is not None


async def _lock_prefix(session: AsyncSession, prefix: str) -> None:
    """PostgreSQL 事务级 advisory lock：同一编号前缀的生成串行化（非 PG 环境跳过）。

    锁只是**并发优化**，不是功能必需：`uq_archive_no` 唯一索引仍是最终兜底。
    因此这里任何异常都必须**静默跳过**，绝不能把编号生成这类核心写路径带崩成 500。
    """
    try:
        bind = session.get_bind()
        if bind is None or getattr(bind.dialect, "name", "") != "postgresql":
            return
        key = abs(hash(prefix)) % (2**31)
        await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})
    except Exception:  # noqa: BLE001 - 锁失败不影响正确性，唯一索引兜底
        return


async def generate_archive_no(
    session: AsyncSession,
    *,
    kind: str,
    college_id: Any,
    department_id: Any,
    year: int,
    term: int | None,
    user_id: Any,
    form_id: int | None = None,
    category_id: Any = None,
    theme_code: str | None = None,
    allow_suffix: bool = False,
) -> str:
    """生成档案编号（`kind`：`M` 维护档案 / `P` 项目档案）——**编号生成的唯一入口**。

    - 「表格/主题编号」：有表 → 按 `category_id` 所属主题现算表格编号；无表 → 用主题编号；
    - `allow_suffix=False`（维护档案默认）时不追加 `.I`：同人同学年同表本就不该有第二份，
      撞号说明是重复建档，直接报明确错误而不是偷偷加后缀；
    - `allow_suffix=True`（项目档案，以及 Phase 162「提交后的维护新周期」）时才按
      `.I/.II` 追加，且因为前缀已含主题，**不同栏目不会共用前缀**，
      不会再出现「不同栏目误加 .I」。
    """
    prefix_kind = KIND_PROJECT if str(kind).upper().startswith("P") else KIND_MAINTENANCE
    display = await form_display_no(session, form_id, category_id=category_id) if form_id else None
    tail_code = display or (theme_code or "").strip()
    if not tail_code:
        raise bad_request(
            "无法生成档案编号：缺少表格编号或主题编号（请检查该表是否已归属主题）",
            ErrorCode.INVALID_PARAMETER,
        )
    base = "-".join(
        [
            prefix_kind,
            await _org_code(session, college_id),
            await _org_code(session, department_id),
            tail_code,
            build_year_code(int(year), term),
            await _employee_no(session, user_id),
        ]
    )

    await _lock_prefix(session, base)
    if not await _occupied(session, base):
        return base
    if not allow_suffix:
        raise bad_request(
            f"档案编号 {base} 已存在：同一人、同一学年、同一栏目下同一张表只能建一份档案",
            ErrorCode.DUPLICATE_KEY,
        )
    for roman in _ROMAN[:MAX_SUFFIX_TRIES]:
        candidate = f"{base}.{roman}"
        if not await _occupied(session, candidate):
            return candidate
    raise bad_request("编号生成失败（后缀已用尽），请重试", ErrorCode.INVALID_PARAMETER)


__all__ = [
    "KIND_MAINTENANCE",
    "KIND_PROJECT",
    "build_theme_catalog",
    "build_year_code",
    "form_display_no",
    "generate_archive_no",
    "theme_code_for_category",
    "theme_code_of_topic",
    "topic_id_of_category",
]
