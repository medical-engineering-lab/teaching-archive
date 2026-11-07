"""Phase 23 阶段六 6.1 守卫：表格库 表↔主题多对多（form_catalog_topic）。

覆盖：主题校验纯函数（存在/未删/必须顶层/去重保序）、替换服务的桩测试、
list_forms 的主题装配。沿用项目测试风格：服务内部助手打桩，桩必须是 async。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.repositories import form_catalog_repository
from app.services import form_service


def _principal() -> Principal:
    return Principal(
        user_id=1,
        username="admin",
        real_name="管理员",
        college_id=None,
        department_id=None,
        roles=("SUPER_ADMIN",),
    )


def _category(cid: int, *, level: int = 1, deleted: bool = False) -> SimpleNamespace:
    return SimpleNamespace(id=cid, name=f"主题{cid}", code=f"S{cid}", level=level, deleted_at=None if not deleted else SimpleNamespace())


def test_validate_topic_ids_ok_and_dedupe() -> None:
    categories = {1: _category(1), 2: _category(2)}
    assert form_service.validate_topic_ids(categories, [1, 2, 1]) == [1, 2]


def test_validate_topic_ids_rejects_sub_level() -> None:
    categories = {9: _category(9, level=2)}
    with pytest.raises(BusinessError) as exc:
        form_service.validate_topic_ids(categories, [9])
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


def test_validate_topic_ids_rejects_deleted_and_missing() -> None:
    deleted = _category(3)
    deleted.deleted_at = object()
    categories = {3: deleted}
    with pytest.raises(BusinessError):
        form_service.validate_topic_ids(categories, [3])
    with pytest.raises(BusinessError):
        form_service.validate_topic_ids({}, [404])


def test_replace_form_topics_replaces_and_audits(monkeypatch) -> None:
    principal = _principal()
    form = SimpleNamespace(id=7, form_no="T01", name="表一")
    audits: list[dict] = []

    async def _exists(session, fid):  # noqa: ANN001, ANN202
        return form if fid == 7 else None

    async def _cats(session, ids):  # noqa: ANN001, ANN202
        return {i: _category(i) for i in ids}

    replaced: list[tuple[int, list[int]]] = []

    async def _replace(session, fid, ids):  # noqa: ANN001, ANN202
        replaced.append((fid, list(ids)))

    async def _list(session, fid):  # noqa: ANN001, ANN202
        return [_category(i) for i in replaced[-1][1]] if replaced else []

    async def _audit(session, **kwargs):  # noqa: ANN001, ANN202
        audits.append(kwargs)

    monkeypatch.setattr(form_catalog_repository, "get_form", _exists)
    monkeypatch.setattr(form_catalog_repository, "get_categories_by_ids", _cats)
    monkeypatch.setattr(form_catalog_repository, "replace_topics", _replace)
    monkeypatch.setattr(form_catalog_repository, "list_topics_for_form", _list)
    monkeypatch.setattr(form_service, "_audit_topics", _audit)

    out = asyncio.run(
        form_service.replace_form_topics(
            object(), principal=principal, form_id=7, topic_ids=[2, 1, 2], meta={}
        )
    )
    assert replaced == [(7, [2, 1])]  # 去重保序（保留输入首现顺序）
    assert [t.id for t in out] == [2, 1]
    assert len(audits) == 1

    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            form_service.replace_form_topics(
                object(), principal=principal, form_id=404, topic_ids=[1], meta={}
            )
        )
    assert exc.value.code == int(ErrorCode.NOT_FOUND)


# --------------------------- 6.8① 绑表清单口径 --------------------------- #
def test_compute_counts_by_checklist_basic() -> None:
    """应提交份数 = Σcopies × 有效项数；完成按清单已完成份数计。"""
    from app.services.task_service import ChecklistItemState, compute_counts_by_checklist

    states = [
        ChecklistItemState(item_status="completed", deadline=None, copies_sum=3, done_count=3),
        ChecklistItemState(item_status="pending", deadline=None, copies_sum=3, done_count=1),
    ]
    agg = compute_counts_by_checklist(states)
    assert agg.required == 6
    assert agg.completed == 4
    assert agg.pending == 2
    assert agg.reviewing == 0
    assert agg.submitted == agg.reviewing + agg.completed


def test_compute_counts_by_checklist_buckets_and_terminal() -> None:
    """未完成份数跟随任务项状态桶；终态任务项不计。"""
    from app.services.task_service import ChecklistItemState, compute_counts_by_checklist

    states = [
        ChecklistItemState(item_status="reviewing", deadline=None, copies_sum=2, done_count=0),
        ChecklistItemState(item_status="rejected", deadline=None, copies_sum=2, done_count=0),
        ChecklistItemState(item_status="overdue", deadline=None, copies_sum=2, done_count=0),
        ChecklistItemState(item_status="waived", deadline=None, copies_sum=5, done_count=5),
    ]
    agg = compute_counts_by_checklist(states)
    assert agg.required == 6
    assert agg.completed == 0
    assert agg.reviewing == 2
    assert agg.rejected == 2
    assert agg.overdue == 2
    assert agg.pending == 0


# ------------------- 8.12 增补：清单预设按整套清单聚合 ------------------- #
def test_checklist_presets_group_by_whole_checklist() -> None:
    """BUG C 回归：一个绑 2 张表的任务只产出 1 个含 2 张表的预设（不按单表拆分）。"""
    import asyncio
    from datetime import datetime, UTC
    from types import SimpleNamespace

    from app.services.task_service import list_checklist_presets

    def row(task_id, fid, copies, form_no):
        return (
            SimpleNamespace(form_id=fid, copies=copies, sort=0),
            SimpleNamespace(form_no=form_no, name=f"表{form_no}"),
            SimpleNamespace(
                id=task_id, topic_id=4, created_at=datetime(2026, 9, 30, tzinfo=UTC)
            ),
        )

    rows = [
        row(12, 15, 1, "1"),          # 任务 12：单表清单
        row(13, 10, 1, "10"),         # 任务 13：两表清单
        row(13, 11, 1, "11"),
        row(14, 10, 1, "10"),         # 任务 14：与 13 同一套 → 去重合并
        row(14, 11, 1, "11"),
    ]

    class _Result:
        def __init__(self, r): self._r = r
        def all(self): return self._r

    class _Session:
        def __init__(self, r): self._r = r
        async def execute(self, _stmt): return _Result(self._r)

    result = asyncio.run(list_checklist_presets(_Session(rows)))

    # 任务 13/14 同一套两表清单 → 1 个预设（usage=2）；任务 12 → 1 个（usage=1）
    assert result["total"] == 2, f"应聚合为 2 个预设，实际 {result['total']}"
    two_form = next(p for p in result["items"] if len(p["forms"]) == 2)
    assert two_form["usage_count"] == 2
    assert {f["form_id"] for f in two_form["forms"]} == {10, 11}
    # 使用次数 DESC 排序：两表预设在前
    assert result["items"][0]["usage_count"] == 2
