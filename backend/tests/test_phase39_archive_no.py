"""Phase 39 测试：档案编号规则（M-/P- 前缀、学年编号、.I 后缀收紧）。

方案见 `docs/phase39-archive-no-and-theme.md`。

本机没有 PostgreSQL，所以这里把「取组织编号 / 工号 / 表格编号 / 占用查询」全部打桩，
只验证 `generate_archive_no` 的**拼装规则与后缀判定**——这正是「不同栏目误加 .I」的病灶所在。
真实库的端到端（主题回填、栏目过滤）留给集成环境。
"""

from __future__ import annotations

import pytest

from app.core.errors import BusinessError, ErrorCode
from app.services import archive_code_service as code

# 本模块的用例是 async（项目统一用 pytest-asyncio 的 asyncio 标记）
pytestmark = pytest.mark.asyncio


# --------------------------------------------------------------------------- #
# 学年编号
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("term", "expected"),
    [(1, "202601"), (2, "202602"), (0, "202600"), (None, "202600")],
)
async def test_build_year_code(term: int | None, expected: str) -> None:
    assert code.build_year_code(2026, term) == expected


# --------------------------------------------------------------------------- #
# 拼装规则（打桩掉 DB 依赖）
# --------------------------------------------------------------------------- #
@pytest.fixture()
def _stub_io(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_org(session: object, dept_id: object) -> str:
        return {1: "C01", 2: "R02"}.get(int(dept_id), "00")  # type: ignore[arg-type]

    async def fake_emp(session: object, user_id: object) -> str:
        return "1001"

    async def fake_display(session: object, form_id: object, *, category_id: object = None) -> str:
        # 表格编号按「所选栏目 → 主题」现算：不同栏目 → 不同编号（此处固定返回便于断言）
        return "S1-1"

    monkeypatch.setattr(code, "_org_code", fake_org)
    monkeypatch.setattr(code, "_employee_no", fake_emp)
    monkeypatch.setattr(code, "form_display_no", fake_display)


async def _gen(**kwargs: object) -> str:
    params: dict[str, object] = {
        "kind": code.KIND_MAINTENANCE,
        "college_id": 1,
        "department_id": 2,
        "year": 2026,
        "term": 1,
        "user_id": 9,
        "form_id": 55,
        "category_id": 7,
    }
    params.update(kwargs)
    return await code.generate_archive_no(object(), **params)  # type: ignore[arg-type]


async def test_maintenance_prefix_is_m(_stub_io: None, monkeypatch: pytest.MonkeyPatch) -> None:
    async def not_occupied(session: object, archive_no: str) -> bool:
        return False

    monkeypatch.setattr(code, "_occupied", not_occupied)
    no = await _gen()
    assert no.startswith("M-")
    assert no == "M-C01-R02-S1-1-202601-1001"


async def test_project_prefix_is_p(_stub_io: None, monkeypatch: pytest.MonkeyPatch) -> None:
    async def not_occupied(session: object, archive_no: str) -> bool:
        return False

    monkeypatch.setattr(code, "_occupied", not_occupied)
    no = await _gen(kind=code.KIND_PROJECT, allow_suffix=True)
    assert no.startswith("P-")
    assert no == "P-C01-R02-S1-1-202601-1001"


async def test_maintenance_collision_raises_instead_of_suffix(
    _stub_io: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """维护档案撞号 = 重复建档：**不允许**偷偷加 .I，直接抛明确错误。"""

    async def always_occupied(session: object, archive_no: str) -> bool:
        return True

    monkeypatch.setattr(code, "_occupied", always_occupied)
    with pytest.raises(BusinessError) as exc:
        await _gen()
    assert exc.value.code == ErrorCode.DUPLICATE_KEY


async def test_maintenance_collision_appends_suffix_for_new_cycle(
    _stub_io: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Phase 162：维护档案撞号**默认**仍 400，但「提交后的新周期」显式允许 `.I`。

    新周期用的是同一个人、同一学年、同一张表 —— 编号前缀必然相同，所以必须靠
    `allow_suffix=True` 才建得出来；默认口径（首次建档）一个字没松。
    """
    base = "M-C01-R02-S1-1-202601-1001"
    taken = {base}

    async def occupied(session: object, archive_no: str) -> bool:
        return archive_no in taken

    monkeypatch.setattr(code, "_occupied", occupied)
    assert await _gen(allow_suffix=True) == f"{base}.I"


async def test_maintenance_new_cycle_second_collision_uses_roman_ii(
    _stub_io: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """base 与 `.I` 都被占（已提交两轮）→ 第三个周期拿 `.II`，旧编号一个不改。"""
    base = "M-C01-R02-S1-1-202601-1001"
    taken = {base, f"{base}.I"}

    async def occupied(session: object, archive_no: str) -> bool:
        return archive_no in taken

    monkeypatch.setattr(code, "_occupied", occupied)
    assert await _gen(allow_suffix=True) == f"{base}.II"


async def test_project_collision_appends_roman_suffix(
    _stub_io: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = "P-C01-R02-S1-1-202601-1001"
    taken = {base, f"{base}.I"}

    async def occupied(session: object, archive_no: str) -> bool:
        return archive_no in taken

    monkeypatch.setattr(code, "_occupied", occupied)
    assert await _gen(kind=code.KIND_PROJECT, allow_suffix=True) == f"{base}.II"


async def test_different_topic_gets_different_prefix(
    _stub_io: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**核心回归**：不同栏目（主题）→ 前缀不同 → 不会因为冲突而误加 .I。"""

    async def display_by_category(
        session: object, form_id: object, *, category_id: object = None
    ) -> str:
        return {7: "S1-1", 8: "S2-1"}[int(category_id)]  # type: ignore[arg-type]

    monkeypatch.setattr(code, "form_display_no", display_by_category)
    occupied: set[str] = set()

    async def occupied_fn(session: object, archive_no: str) -> bool:
        return archive_no in occupied

    monkeypatch.setattr(code, "_occupied", occupied_fn)

    first = await _gen(kind=code.KIND_PROJECT, allow_suffix=True, category_id=7)
    occupied.add(first)
    second = await _gen(kind=code.KIND_PROJECT, allow_suffix=True, category_id=8)

    assert first == "P-C01-R02-S1-1-202601-1001"
    assert second == "P-C01-R02-S2-1-202601-1001"
    assert not second.endswith(".I")  # ← 换栏目不该被当成"重复"而加后缀
