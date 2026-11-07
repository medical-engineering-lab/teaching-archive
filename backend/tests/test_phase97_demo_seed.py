"""Phase 97 §5.3 脚本 `seed_three_year_demo_archives.py` （**Phase 124 阶段 2 已改造为「走服务层建档入口」**）。

`scripts/` 不进 pytest 收集路径，故按文件路径加载脚本。覆盖：

  1. **计划**（纯函数）：3 学年 × 50 份 = **150 份**；每学年 25 维护 + 25 项目；材料 300 / 成员 225；
  2. **两条实测约束**（都不是风格问题，是线上 FK / 判重实证）：
     ① 同一学年内 (教研室, 表) 唯一 —— 否则 `generate_archive_no(allow_suffix=False)` 撞号 400；
     ② 跨学年 (负责人, 表) 唯一 —— 否则 `create_assignments` 判为「已存在」直接跳过，第 2/3 学年建不出档案；
  3. **幂等**：维护档案按 `series_key`、项目档案按 `archive_no` 命中即 skip；复跑不新增；
  4. **dry-run 不写库 / `--apply` 每条只写一次 / 单条失败 → 退出码 1**；
  5. **清理走软删**（只置 `deleted_at`，**绝不硬删**）；
  6. **边界**：`--apply` 非默认；无 `session.delete(` / `DELETE FROM`；**不得回退成直插 `Archive(...)`**。
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_SCRIPT_PATH = (
    Path(__file__).resolve().parents[1] / "scripts" / "seed_three_year_demo_archives.py"
)


@pytest.fixture(scope="module")
def script() -> ModuleType:
    """按文件路径加载脚本（含 `@dataclass`，须先登记 `sys.modules`）。"""
    spec = importlib.util.spec_from_file_location("seed_three_year_demo_archives", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _rooms(script: ModuleType, count: int = 7, users: int = 4) -> list[Any]:
    """造 `count` 个教研室，每室 `users` 人（默认 7 室 × 4 人 —— 与线上实测同形）。"""
    return [
        script.RoomInfo(
            room_id=10 + i,
            room_name=f"教研室{i}",
            college_id=100 + i,
            college_name=f"学院{i}",
            user_ids=tuple(range(1000 + i * 10, 1000 + i * 10 + users)),
        )
        for i in range(count)
    ]


def _forms(script: ModuleType, count: int = 25) -> list[Any]:
    return [
        script.FormInfo(form_id=200 + i, name=f"表{i}", category_id=300 + i)
        for i in range(count)
    ]


# --------------------------------------------------------------------------- 纯函数：挑选


def test_pick_years_takes_last_span(script: ModuleType) -> None:
    """学年取**最后 3 个已配置学年**（线上只有 2025/2026/2027，不能按今年硬算）。"""
    assert script.pick_years([2025, 2026, 2027]) == [2025, 2026, 2027]
    assert script.pick_years([2024, 2025, 2026, 2027]) == [2025, 2026, 2027]
    assert script.pick_years([2026]) == [2026]
    assert script.YEARS_SPAN == 3


def test_pick_rooms_requires_min_users(script: ModuleType) -> None:
    """只有「在职用户 ≥ 3」的教研室才可用（项目要 3 人同室；维护要跨学年换人）。"""
    rooms = _rooms(script, count=3, users=4)
    rooms.append(
        script.RoomInfo(room_id=99, room_name="独苗", college_id=1, college_name="院", user_ids=(7,))
    )
    picked = script.pick_rooms(rooms)
    assert [r.room_id for r in picked] == [10, 11, 12]
    assert script.MIN_ROOM_USERS == 3


def test_pick_forms_takes_head(script: ModuleType) -> None:
    """表池取表目录前 25 张（**每年同一批**，便于按学年横向对比）。"""
    forms = _forms(script, count=81)
    picked = script.pick_forms(forms)
    assert [f.form_id for f in picked] == [200 + i for i in range(25)]
    assert script.FORM_POOL_SIZE == 25


# --------------------------------------------------------------------------- 计划：规模


def test_plan_scale(script: ModuleType) -> None:
    """3 学年 × 50 份 = 150 档案；材料 25×1×3 + 25×3×3 = **300**；成员 225。"""
    plan = script.build_plan([2025, 2026, 2027], _rooms(script), _forms(script))
    assert len(plan) == 150
    assert script.PER_YEAR == 50
    assert script.MAINT_PER_YEAR == 25
    assert script.PROJ_PER_YEAR == 25
    assert script.PROJECT_MEMBERS == 3

    for year in (2025, 2026, 2027):
        rows = [p for p in plan if p.year == year]
        assert len(rows) == 50
        assert len([p for p in rows if p.kind == script.KIND_MAINTENANCE]) == 25
        assert len([p for p in rows if p.kind == script.KIND_PROJECT]) == 25

    materials = sum(
        1 if p.kind == script.KIND_MAINTENANCE else len(p.member_user_ids) for p in plan
    )
    assert materials == 300
    members = sum(len(p.member_user_ids) for p in plan if p.kind == script.KIND_PROJECT)
    assert members == 225


def test_plan_third_year_exists(script: ModuleType) -> None:
    """每学年档案数一致（50/50/50）—— 供「按学年横向对比」。"""
    plan = script.build_plan([2025, 2026, 2027], _rooms(script), _forms(script))
    counts = {y: len([p for p in plan if p.year == y]) for y in (2025, 2026, 2027)}
    assert counts == {2025: 50, 2026: 50, 2027: 50}


# --------------------------------------------------------------------------- 计划：两条实测约束


def test_same_year_room_form_unique(script: ModuleType) -> None:
    """① 同一学年内 (教研室, 表) 唯一 —— 否则维护档案编号会撞（`allow_suffix=False` → 400）。"""
    plan = script.build_plan([2025, 2026, 2027], _rooms(script), _forms(script))
    for year in (2025, 2026, 2027):
        pairs = [
            (p.room_id, p.form_id)
            for p in plan
            if p.year == year and p.kind == script.KIND_MAINTENANCE
        ]
        assert len(set(pairs)) == len(pairs) == 25


def test_cross_year_owner_form_unique(script: ModuleType) -> None:
    """② 跨学年 (负责人, 表) 唯一 —— 否则 `create_assignments` 判「已存在」直接跳过。"""
    plan = script.build_plan([2025, 2026, 2027], _rooms(script), _forms(script))
    pairs = [
        (p.owner_user_id, p.form_id)
        for p in plan
        if p.kind == script.KIND_MAINTENANCE
    ]
    assert len(set(pairs)) == len(pairs) == 75


def test_maintenance_keys_unique(script: ModuleType) -> None:
    """维护档案的幂等键（series_key）全局唯一；项目档案 series_key 为空、编号唯一。"""
    plan = script.build_plan([2025, 2026, 2027], _rooms(script), _forms(script))
    keys = [p.series_key for p in plan if p.kind == script.KIND_MAINTENANCE]
    assert len(set(keys)) == len(keys) == 75
    assert all(p.series_key.startswith("MAINT:") for p in plan if p.kind == script.KIND_MAINTENANCE)
    assert all(p.series_key == "" for p in plan if p.kind == script.KIND_PROJECT)
    numbers = [p.archive_no for p in plan if p.kind == script.KIND_PROJECT]
    assert len(set(numbers)) == len(numbers) == 75


def test_project_members_same_room_and_distinct(script: ModuleType) -> None:
    """项目档案 3 名成员**同室且互不相同**（逐表逐人；同室才能落同一组织）。"""
    rooms = {r.room_id: r for r in _rooms(script)}
    plan = script.build_plan([2025, 2026, 2027], list(rooms.values()), _forms(script))
    for p in plan:
        if p.kind != script.KIND_PROJECT:
            continue
        assert len(p.member_user_ids) == 3
        assert len(set(p.member_user_ids)) == 3
        assert set(p.member_user_ids) <= set(rooms[p.room_id].user_ids)
        assert p.owner_user_id == p.member_user_ids[0]


# --------------------------------------------------------------------------- 判据 / 幂等


def test_is_demo_archive_no(script: ModuleType) -> None:
    """项目档案编号的前缀判据 = `DEMO-`（维护档案编号由服务层生成 `M-…`）。"""
    assert script.PREFIX == "DEMO-"
    assert script.is_demo_archive_no("DEMO-P-2025-01") is True
    assert script.is_demo_archive_no("M-C-JX-RJ-S1-2-202500-3") is False
    assert script.is_demo_archive_no(None) is False


def test_all_project_numbers_carry_prefix(script: ModuleType) -> None:
    """计划里每一条项目档案编号都必须命中前缀判据。"""
    plan = script.build_plan([2025, 2026, 2027], _rooms(script), _forms(script))
    numbers = [p.archive_no for p in plan if p.kind == script.KIND_PROJECT]
    assert all(script.is_demo_archive_no(n) for n in numbers)


def test_decide_creates_when_absent(script: ModuleType) -> None:
    plan = script.build_plan([2025], _rooms(script), _forms(script))
    action, reason = script.decide(plan[0], set())
    assert action == script.ACTION_CREATE
    assert "新建" in reason


def test_decide_skips_when_existing(script: ModuleType) -> None:
    """幂等：幂等键已在（未软删）集合 → skip（维护用 series_key、项目用 archive_no）。"""
    plan = script.build_plan([2025], _rooms(script), _forms(script))
    maint = next(p for p in plan if p.kind == script.KIND_MAINTENANCE)
    project = next(p for p in plan if p.kind == script.KIND_PROJECT)
    assert script.decide(maint, {maint.series_key})[0] == script.ACTION_SKIP
    assert script.decide(project, {project.archive_no})[0] == script.ACTION_SKIP
    assert "幂等" in script.decide(maint, {maint.series_key})[1]


def test_second_run_creates_nothing(script: ModuleType) -> None:
    """**幂等实证**：第二次跑时 existing 含全部键 → 全部 skip。"""
    plan = script.build_plan([2025, 2026, 2027], _rooms(script), _forms(script))
    existing = {p.series_key or p.archive_no for p in plan}
    assert {script.decide(p, existing)[0] for p in plan} == {script.ACTION_SKIP}


# --------------------------------------------------------------------------- run()：dry-run / apply


class _Result:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return self._rows


class _ArchiveRow:
    def __init__(self) -> None:
        self.deleted_at: Any = None


class _Row:
    """模拟 SQLAlchemy `Row`（支持属性访问）。"""

    def __init__(self, id_: int, archive_no: str) -> None:
        self.id = id_
        self.archive_no = archive_no


class _FakeSession:
    def __init__(self, rows: list[Any] | None = None, archive: _ArchiveRow | None = None) -> None:
        self._rows = rows or []
        self._archive = archive
        self.commits = 0

    async def rollback(self) -> None:
        return None

    async def commit(self) -> None:
        self.commits += 1

    async def execute(self, _stmt: Any) -> _Result:
        return _Result(self._rows)

    async def get(self, _model: Any, _pk: Any) -> Any:
        return self._archive

    async def scalar(self, _stmt: Any) -> Any:
        return None


class _FakeCtx:
    def __init__(self, session: _FakeSession) -> None:
        self._session = session

    async def __aenter__(self) -> _FakeSession:
        return self._session

    async def __aexit__(self, *exc: object) -> bool:
        return False


class _FakeFactory:
    def __init__(self, session: _FakeSession) -> None:
        self._session = session

    def __call__(self) -> _FakeCtx:
        return _FakeCtx(self._session)


def _stub_reads(script: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    """把「只读上下文」全部换成固定值（脚本不再碰库）。"""

    async def fake_years(_session: Any) -> list[int]:
        return [2025, 2026, 2027]

    async def fake_rooms(_session: Any) -> list[Any]:
        return _rooms(script)

    async def fake_forms(_session: Any) -> list[Any]:
        return _forms(script)

    async def fake_super(_session: Any, _override: Any) -> int:
        return 4

    async def fake_existing(_session: Any, _plan: Any) -> set[str]:
        return set()

    async def fake_audit(*_a: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(script, "load_academic_years", fake_years)
    monkeypatch.setattr(script, "load_rooms", fake_rooms)
    monkeypatch.setattr(script, "load_forms", fake_forms)
    monkeypatch.setattr(script, "resolve_super_user_id", fake_super)
    monkeypatch.setattr(script, "_existing_keys", fake_existing)
    monkeypatch.setattr(script, "_audit", fake_audit)

    async def fake_principal(_session: Any, uid: int) -> Any:
        """`_super_principal` 现在走 `identity_repository` 真加载 → 用例里必须桩掉。

        为什么不是「测试迁就实现」：**加载链本身**已由
        `test_super_principal_is_loaded_not_hand_rolled` 单独钉住；
        这几条测的是 **apply 循环**（各条只写一次 / 单条失败 → rc=1），
        不该被一条 DB 加载拖住。
        """
        return script.Principal(
            user_id=int(uid),
            username="seed-demo",
            real_name="seed-demo",
            college_id=None,
            department_id=None,
            is_super=True,
        )

    monkeypatch.setattr(script, "_super_principal", fake_principal)
    # 项目建档之间那个**秒级让路**在用例里置 0 —— 它绕行的是服务层缺陷，
    # 与 apply 循环的正确性无关；真跑 75 次 sleep 会把本文件拖慢 ~80s。
    # ⚠️ 常量**本身**由 `test_project_spacing_workaround_pinned` 单独钉住，不是不管。
    monkeypatch.setattr(script, "PROJECT_SPACING_SECONDS", 0)


def test_dry_run_does_not_write(script: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    """dry-run（默认）**绝不**调建档入口 → 未写库；退出码 0。"""
    _stub_reads(script, monkeypatch)
    calls: list[Any] = []

    async def fake_maintenance(_s: Any, _p: Any, row: Any) -> Any:
        calls.append(row)
        return True, "x", 1

    monkeypatch.setattr(script, "apply_maintenance", fake_maintenance)
    session = _FakeSession()
    rc = asyncio.run(
        script.run(
            apply=False,
            cleanup=False,
            years_override=None,
            principal_user_id=None,
            factory=_FakeFactory(session),
        )
    )
    assert calls == []
    assert session.commits == 0
    assert rc == 0


def test_apply_writes_each_archive_once(script: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    """`--apply` → 150 条目标**各**调一次建档入口（维护 75 / 项目 75）。"""
    _stub_reads(script, monkeypatch)
    maint: list[Any] = []
    proj: list[Any] = []

    async def fake_maintenance(_s: Any, _p: Any, row: Any) -> Any:
        maint.append(row)
        return True, "maintenance", 11

    async def fake_project(_s: Any, _p: Any, row: Any) -> Any:
        proj.append(row)
        return True, "project", 22

    monkeypatch.setattr(script, "apply_maintenance", fake_maintenance)
    monkeypatch.setattr(script, "apply_project", fake_project)
    rc = asyncio.run(
        script.run(
            apply=True,
            cleanup=False,
            years_override=None,
            principal_user_id=None,
            factory=_FakeFactory(_FakeSession()),
        )
    )
    assert len(maint) == 75
    assert len(proj) == 75
    assert rc == 0


def test_apply_failure_returns_nonzero(script: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    """`--apply` 单条失败 → 退出码 1（该条回滚、其余继续）。"""
    _stub_reads(script, monkeypatch)

    async def fake_maintenance(_s: Any, _p: Any, _row: Any) -> Any:
        raise RuntimeError("撞唯一键")

    async def fake_project(_s: Any, _p: Any, _row: Any) -> Any:
        return True, "project", 22

    monkeypatch.setattr(script, "apply_maintenance", fake_maintenance)
    monkeypatch.setattr(script, "apply_project", fake_project)
    rc = asyncio.run(
        script.run(
            apply=True,
            cleanup=False,
            years_override=None,
            principal_user_id=None,
            factory=_FakeFactory(_FakeSession()),
        )
    )
    assert rc == 1


def test_cleanup_only_soft_deletes(script: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    """`--cleanup` 只对未软删的档案置 `deleted_at`（**软删**，行还在）。"""
    _stub_reads(script, monkeypatch)
    archive = _ArchiveRow()
    session = _FakeSession(rows=[_Row(11, "DEMO-P-2025-01")], archive=archive)
    rc = asyncio.run(
        script.run(
            apply=False,
            cleanup=True,
            years_override=None,
            principal_user_id=None,
            factory=_FakeFactory(session),
        )
    )
    assert rc == 0
    assert archive.deleted_at is not None
    assert session.commits == 1


# --------------------------------------------------------------------------- 源码边界


def test_script_never_hard_deletes() -> None:
    """边界：**绝不硬删**（无 `session.delete(` / `DELETE FROM`）。"""
    src = _SCRIPT_PATH.read_text(encoding="utf-8")
    assert "session.delete(" not in src
    assert "DELETE FROM" not in src
    assert "archive.deleted_at = dt.datetime.now(dt.UTC)" in src


def test_script_is_not_empty_shell_anymore() -> None:
    """**回归守卫**：不得回退成「直插 `Archive(...)` 建空壳」—— 必须走服务层建档入口。

    只查**代码**（剔掉模块 docstring —— 它正好在解释「为什么不能这么干」）。
    """
    import re

    src = _SCRIPT_PATH.read_text(encoding="utf-8")
    code = re.sub(r'""".*?"""', "", src, flags=re.S)
    # 负向后视排除 `PlannedArchive(` 这类同后缀的名字，只留 `Archive(` 构造
    assert re.search(r"(?<![A-Za-z_])Archive\(", code) is None
    assert "maintenance_chain_service" in code
    assert "create_assignments" in code
    assert "configure_project" in code
    assert "create_project" in code


def test_apply_not_default() -> None:
    """`--apply` 非默认；`--cleanup` 是独立开关。"""
    src = _SCRIPT_PATH.read_text(encoding="utf-8")
    assert "parser.set_defaults(apply=False)" in src
    assert '"--cleanup"' in src


def test_constants_pinned(script: ModuleType) -> None:
    """口径常量写死（供演示 / 识别 / 幂等）。"""
    assert script.PREFIX == "DEMO-"
    assert script.MIN_ROOM_USERS == 3
    assert script.PROJECT_MEMBERS == 3
    assert script.SEED_OPERATION == "seed_demo_archive"
    assert script.CLEANUP_OPERATION == "cleanup_demo_archive"

# --------------------------------------------------------------------------- #
# 2026-10-16 线上首跑修掉的两处**真缺陷**（此前 doc 写了「线上 dry-run 未执行」，
# 所以一直没暴露）。守卫放在这里，防止再退回去。
# --------------------------------------------------------------------------- #


def test_script_app_imports_all_resolve(script: ModuleType) -> None:
    """脚本里每条 `from app.X import Y` 都必须能真 import 出来。

    线上首跑踩的坑：`from app.models.role import Role` —— **`app.models.role` 这个模块不存在**
    （`Role` / `UserRole` 都在 `app.models.user` 里），脚本一跑就
    `ModuleNotFoundError`。本机 pytest 也抓不到它：**测试是按文件路径加载脚本的，而那句
    import 写在函数体里**（延迟导入），dry-run 之前不会执行到。
    ⇒ 这条用 AST 静态取出全部 `app.*` 导入并逐个真 import，比"跑一遍"更早、也更稳。
    """
    import ast
    import importlib

    tree = ast.parse(_SCRIPT_PATH.read_text(encoding="utf-8"))
    checked = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        module = node.module or ""
        if not module.startswith("app"):
            continue
        mod = importlib.import_module(module)  # 模块不存在 → 这里直接红
        for alias in node.names:
            assert hasattr(mod, alias.name), f"{module} 里没有 {alias.name}"
            checked += 1
    assert checked >= 8, f"只检查到 {checked} 条 app.* 导入，太少 —— 脚本结构变了？"


def test_super_principal_is_loaded_not_hand_rolled() -> None:
    """超管主体**必须照请求链加载**，不许手搓。

    线上首跑踩的坑（第二处）：脚本原本 `Principal(..., is_super=True)` 手搓主体，
    **没给 `data_scope`** —— 而它的默认值是 `SELF`，于是 `archive_service._validate_responsible`
    的 `data_scope == ALL` 分支过不去，**项目档案 25/25 全部**
    `BusinessError: 负责人超出数据范围`。
    ⇒ 钉两件事：① 脚本里**不许**再出现 `is_super=True` 字面量；
    ② 必须走 `build_principal`（真实链：`identity_repository` → `build_principal`，
    由角色推出 `data_scope`：`SUPER_ADMIN → ALL`）。
    """
    import ast

    source = _SCRIPT_PATH.read_text(encoding="utf-8")
    # ⚠️ 必须查 **AST 真代码**，不能查字符串：本函数上面的 docstring 就写着
    # `Principal(..., is_super=True)`（讲的就是这个坑），字符串检查会自己命中自己。
    tree = ast.parse(source)
    hand_rolled = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        for kw in node.keywords
        if kw.arg == "is_super"
        and isinstance(kw.value, ast.Constant)
        and kw.value.value is True
    ]
    assert hand_rolled == [], "不许手搓超管主体（data_scope 会漏成默认 SELF）"
    assert "build_principal" in source, "主体必须由 build_principal 从角色推出"
    assert "get_user_with_roles_permissions" in source, "要带角色/权限加载，否则推不出 data_scope"


def test_project_spacing_workaround_pinned(script: ModuleType) -> None:
    """项目建档的**秒级让路**不许被悄悄删掉 —— 它绕行的是服务层的真缺陷。

    `maintenance_chain_service.create_project`（`:4346`）把批次号写成
    `PRJ-{学年}-{学院}-{int(now.timestamp())}`，而 `task_batch.batch_no` 有 UNIQUE 约束
    ⇒ **同一秒内建两个同院项目必撞**（线上首跑实测：75 份项目档里 **40 份**
    `IntegrityError: uq_task_batch_no`）。
    服务层没修之前，这个常量就是脚本能批量建档的唯一前提。
    """
    spacing = getattr(script, "PROJECT_SPACING_SECONDS", None)
    assert spacing is not None, "PROJECT_SPACING_SECONDS 被删了？"
    assert spacing >= 1.0, f"间隔 {spacing}s 不足以跨过秒级边界"
    source = _SCRIPT_PATH.read_text(encoding="utf-8")
    assert "uq_task_batch_no" in source, "绕行理由必须留在源码里（否则后人不知道为啥要 sleep）"
