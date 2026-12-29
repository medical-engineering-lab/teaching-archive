"""Phase 346（2026-12-09）：档案检查打分 —— 后端契约测试。

用户原话：

> 增加一类用户，名称为档案检查，具体的职责是审查院系和教研室档案打分，
> 并对打分结果进行统计，评价结果为：完整规范A，较完整B，不完整C，无D

为什么是「源码契约」而不是接口测试：本项目 `tests/conftest.py` 把
`DATABASE_URL` 指到 `127.0.0.1:1`（**故意的**，逼接口测试不许碰真库），
而打分/统计全是要读写库的，接口级验证放在
`backend/scripts/_e2e_archive_check.py`（跑真服务）里做。这里只锁**不依赖数据库**的约定：

1. 四档 + 中文名（后端唯一真源）；
2. 「一份档案一条有效结论」靠部分唯一索引，不靠服务层自觉；
3. 统计分母**排除已作废**（否则合格率被自己的作废档案拉低）；
4. 路由注册顺序 —— `/archives/{archive_id}` 会吞掉同层的固定段路径。
"""

from __future__ import annotations

import re
from pathlib import Path

from app.models.archive_check import CHECK_LEVEL_LABELS, CHECK_LEVELS

APP = Path(__file__).resolve().parents[1] / "app"


def _read(rel: str) -> str:
    return (APP / rel).read_text(encoding="utf-8").replace("\r\n", "\n")


def test_four_levels_and_labels() -> None:
    assert CHECK_LEVELS == ("A", "B", "C", "D")
    assert CHECK_LEVEL_LABELS == {
        "A": "完整规范",
        "B": "较完整",
        "C": "不完整",
        "D": "无",
    }


def test_score_table_has_partial_unique_index() -> None:
    """一份档案只允许一条**未删除**的结论 —— 统计口径才不会重复计数。"""
    source = _read("models/archive_check.py")
    assert '"uq_archive_check_score_active"' in source
    assert 'unique=True' in source
    assert 'postgresql_where=text("deleted_at IS NULL")' in source


def test_statistics_excludes_void_archives() -> None:
    """已作废档案不进分母（「该做没做」与「不做了」是两件事）。"""
    source = _read("services/archive_check_service.py")
    match = re.search(r"_COUNTED_STATUSES = \((.*?)\)", source, re.S)
    assert match, "找不到统计用的状态白名单"
    block = match.group(1)
    assert "ArchiveStatus.DRAFT" in block
    assert "ArchiveStatus.ARCHIVED" in block
    assert "ArchiveStatus.VOID" not in block


def test_check_router_registered_before_archives() -> None:
    """`/archives/{archive_id}` 会把同层固定段吞成 422，检查路由必须排在前面。"""
    source = _read("api/v1/router.py")
    assert source.index("archive_check.router") < source.index("archives.router")


def test_endpoints_wrap_success_envelope() -> None:
    """本项目所有接口都返回 `ApiResponse` 信封，直接 return 裸对象会 50000 校验失败。"""
    source = _read("api/v1/endpoints/archive_check.py")
    assert source.count("return success(") >= 5
    assert "return await archive_check_service" not in source


def test_scoring_never_touches_archive_state() -> None:
    """检查只写评分表：服务里不该出现改 archive 状态 / 生成版本 / 写审核流水。

    ⚠️ 两个坑都踩过：
    ① 不能简单禁 `ArchiveStatus.ARCHIVED` —— 统计的**分母白名单**里就写着它
       （已归档档案也算"该做"）。真正要禁的是**赋值**与**插入版本/审核行**。
    ② 不能按裸词查 `review_record` —— 模块 docstring 里就写着「为什么不复用
       review_record」，源码契约测试分不清代码与注释（本仓已踩过多次）。
       所以只查**导入**与**构造调用**这种代码形态。
    """
    source = _read("services/archive_check_service.py")
    for forbidden in ("archive.status =", "ArchiveVersion(", "ReviewRecord("):
        assert forbidden not in source, forbidden
    assert "from app.models.review import" not in source
    # 确认没有 `row.status = ...` 这类给档案赋状态的写法
    assert not re.search(r"^\s*\w*archive\w*\.status\s*=", source, re.M)


# --------------------------------------------------------------------------- #
# 回归：检查员必须能读「他要打分的那份材料」
#
# 用户实景（2026-12-09 截图）：T02 档案里明明有 6 行历届负责人数据，点「查看内容」
# 却弹「该档案下还没有材料」，右上角红条「无权限访问该资源」。
# 根因：材料读取 (`can_read_entry`) 与在线表格实例 (`_assert_instance_visible`)
# 两处闸门都只认维护链的管理位（maintenance:view_department / override / configure），
# 检查员一个都没有 → 档案行能看见、内容读不出来。
# 下面用桩对象直接调判定函数，不依赖数据库（conftest 把库指到 127.0.0.1:1）。
# --------------------------------------------------------------------------- #


class _StubPrincipal:
    """够 `can_read_entry` 用的最小 Principal。"""

    def __init__(self, *, permissions: set[str], college_id: int | None = 1, department_id=None):
        self.is_super = False
        self.user_id = 999
        self.college_id = college_id
        self.department_id = department_id
        self.scope_exception_org_ids: tuple[int, ...] = ()
        self.data_scope = "COLLEGE"
        self.permissions = permissions

    def has_permission(self, *codes: str, require_all: bool = True) -> bool:
        if not codes:
            return True
        return set(codes) <= self.permissions if require_all else bool(set(codes) & self.permissions)


def _archive(**over):
    from types import SimpleNamespace

    base = dict(
        id=500,
        name="T02 院系、教研室历届负责人",
        archive_type="PROJECT",
        status="draft",
        uploader_id=1,
        responsible_user_id=1,
        college_id=1,
        department_id=2,
        maintenance_item_id=None,
        project_id=10,
    )
    base.update(over)
    return SimpleNamespace(**base)


def _item(**over):
    from types import SimpleNamespace

    base = dict(
        id=800,
        archive_id=500,
        user_id=1,
        college_id=1,
        department_id=2,
        status="draft",
        title="T02 院系、教研室历届负责人",
    )
    base.update(over)
    return SimpleNamespace(**base)


def test_inspector_can_read_materials_in_own_college() -> None:
    from app.services import archive_entry_service as aes

    inspector = _StubPrincipal(permissions={"archive:view", "archive:check"})
    assert aes.can_read_entry(inspector, _item(), _archive()) is True


def test_inspector_cannot_read_other_college_materials() -> None:
    """只读不等于越权：外院的档案仍然读不到。"""
    from app.services import archive_entry_service as aes

    inspector = _StubPrincipal(permissions={"archive:view", "archive:check"}, college_id=9)
    assert aes.can_read_entry(inspector, _item(), _archive(college_id=1)) is False


def test_plain_viewer_still_cannot_read_materials() -> None:
    """反向断言：只有 `archive:view`（没有 `archive:check`）的人依旧读不到。"""
    from app.services import archive_entry_service as aes

    viewer = _StubPrincipal(permissions={"archive:view"})
    assert aes.can_read_entry(viewer, _item(), _archive()) is False
