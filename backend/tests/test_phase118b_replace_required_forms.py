# -*- coding: utf-8 -*-
"""Phase 118-B · 覆盖率补测：`task_service.replace_required_forms`（整体替换应提交清单）。

**只加测试，不改 `app/` 实现**（见 `docs/phase118b-task-service-coverage.md` §2）。

`replace_required_forms`（`:1702-1791`，29 语句，起点 **3.4%**）是「管理者把任务应提交清单
整体替换」的管理动作。8.12 关键规则：**已有实例的清单项不可删除**（需先撤回对应提交）；
可新增、可改份数。本文件按**四段**覆盖：

1. **守卫面**：重复 `form_id` → 400（DR-003 点1，2026-10-14 裁决）；`status != 1` 的
   表单（不存在/停用）→ 400。
2. **冲突面**：被移除的旧清单项若已有 `ArchiveFormInstance` → `409`，**整批中止不落库**
   （8.12 规则，有依据），且文案**带表号表名**（DR-003 点2，2026-10-14 裁决：改实现
   把查表集合扩为保留项 ∪ 现有项；「不存在/停用 → 400」校验仍只走 items 的 form_ids）。
3. **主路**：删旧行、按 `(sort, form_id)` 排序加新行、审计 `required_forms_update`。
4. **返回面**：经真实 `list_required_forms_for_task` 回读新清单（done 恒 False）。

**桩纪律**（交办 §2）：`_get_task` / `_ensure_task_scope` / `_audit` /
`list_required_forms_for_task` 全部跑**真实实现**，只换 `task_repository`、`audit_repository`
这些**边界**；`session.execute` 用队列桩喂行（表单查、旧清单查、实例查、收尾回读）。
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import DataScope, OperationType
from app.repositories import audit_repository, task_repository
from app.schemas.tasks import RequiredFormItem
from app.services import task_service

COLLEGE = 10
DEPARTMENT = 20
TASK_ID = 5
ADMIN = 1


# --------------------------------------------------------------------------- #
# 主体 / 实体
# --------------------------------------------------------------------------- #
def _principal() -> Principal:
    return Principal(
        user_id=ADMIN,
        username="admin",
        real_name="管理员",
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        roles=("DEPARTMENT_ADMIN",),
        permissions=frozenset(),
        data_scope=DataScope.DEPARTMENT,
        is_super=False,
    )


def _task(**kw: Any) -> Any:
    base: dict[str, Any] = {
        "id": TASK_ID,
        "year": 2026,
        "term": 0,
        "category_id": 7,
        "topic_id": 7,
        "college_id": COLLEGE,
        "department_id": DEPARTMENT,
        "status": "pending",
        "kind": "ANNUAL",
        "bind_mode": "NONE",
        "allow_extra": True,
        "requirement": None,
        "deadline": None,
        "required_count": 0,
        "submitted_count": 0,
        "completed_count": 0,
        "reviewing_count": 0,
        "rejected_count": 0,
        "overdue_count": 0,
        "pending_count": 0,
        "completion_rate": Decimal("0"),
        "updated_at": None,
    }
    base.update(kw)
    return SimpleNamespace(**base)


def _form(fid: int, *, form_no: str, name: str, status: int = 1) -> Any:
    return SimpleNamespace(id=fid, form_no=form_no, name=name, status=status)


def _item(form_id: int, copies: int = 1, sort: int = 0) -> RequiredFormItem:
    return RequiredFormItem(form_id=form_id, copies=copies, sort=sort)


def _required_row(fid: int, *, copies: int = 1, sort: int = 0) -> Any:
    return SimpleNamespace(id=100 + fid, task_id=TASK_ID, form_id=fid, copies=copies, sort=sort)


# --------------------------------------------------------------------------- #
# 会话桩：`execute` 按队列吐行
# --------------------------------------------------------------------------- #
class _Result:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def scalars(self) -> _Result:
        return self

    def all(self) -> list[Any]:
        return list(self._rows)

    def scalar_one_or_none(self) -> Any:
        return self._rows[0] if self._rows else None

    def first(self) -> Any:
        return self._rows[0] if self._rows else None

    def __iter__(self) -> Any:
        return iter(self._rows)


class _Session:
    def __init__(self, exec_queue: list[Any] | None = None) -> None:
        self._exec = list(exec_queue or [])
        self.flushes = 0
        self.added: list[Any] = []

    async def execute(self, stmt: Any) -> _Result:  # noqa: ARG002
        if not self._exec:
            # 「少给」会红：队列被耗尽后还继续 execute，说明调用方少给了结果。
            raise AssertionError("session.execute 调用次数超过队列长度（少给了结果）")
        row = self._exec.pop(0)
        if isinstance(row, BaseException):
            raise row
        return _Result(row)

    def assert_consumed(self) -> None:
        # 「多给」会假绿：队列有剩余未消费，说明某个本该 consume 结果的分支没走到。
        assert not self._exec, (
            f"session.execute 队列还剩 {len(self._exec)} 个结果未消费（多给了）"
        )

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushes += 1


class _Ctx:
    def __init__(self) -> None:
        self.task: Any = _task()
        self.form_map: dict[int, Any] = {
            1: _form(1, form_no="JG-01", name="教学计划"),
            2: _form(2, form_no="JG-02", name="教学大纲"),
        }
        # 现有清单：form 1（保留）、form 2（保留）、form 3（将被移除且无实例）
        self.existing: list[Any] = [
            _required_row(1),
            _required_row(2),
            _required_row(3),
        ]
        self.list_items_result: list[Any] = [SimpleNamespace(id=11), SimpleNamespace(id=12)]
        # 移除项是否已有实例（key = form_id）→ 是否返回实例行
        self.used_forms: set[int] = set()
        self.readback: list[Any] = []  # 收尾回读的新清单行 [(entry, form), ...]
        self.audits: list[dict[str, Any]] = []


def _patch(monkeypatch: pytest.MonkeyPatch, ctx: _Ctx | None = None) -> _Ctx:
    ctx = ctx or _Ctx()

    async def _get_task(session: Any, tid: int) -> Any:  # noqa: ARG001
        return ctx.task

    async def _list_items(session: Any, tid: int) -> list[Any]:  # noqa: ARG001
        return ctx.list_items_result

    async def _audit_log(session: Any, **kw: Any) -> None:  # noqa: ARG001
        ctx.audits.append(kw)

    monkeypatch.setattr(task_repository, "get_task_by_id", _get_task)
    monkeypatch.setattr(task_repository, "list_items", _list_items)
    monkeypatch.setattr(audit_repository, "create_operation_log", _audit_log)
    return ctx


async def _call(
    session: _Session,
    *,
    items: list[RequiredFormItem],
    principal: Principal | None = None,
    ctx: _Ctx | None = None,
) -> Any:
    return await task_service.replace_required_forms(
        session,  # type: ignore[arg-type]
        principal=principal or _principal(),
        task_id=TASK_ID,
        items=items,
        meta={},
    )


# =========================================================================== #
# §1 守卫面
# =========================================================================== #
@pytest.mark.asyncio
async def test_missing_or_disabled_form_400(monkeypatch: pytest.MonkeyPatch) -> None:
    """提交的 form_id 不存在或 `status != 1` → 400，且**不删任何旧行**。"""
    ctx = _patch(monkeypatch)
    # 只有 form 1 有效；form 9 不存在
    q: list[Any] = [
        list(ctx.existing),  # 旧清单查（先于表单查）
        [ctx.form_map[1]],  # 表单查（items 只认 form 1）
    ]
    sess = _Session(q)

    with pytest.raises(BusinessError) as exc:
        await _call(sess, items=[_item(1), _item(9)])

    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "表单不存在或已停用" in exc.value.message
    assert sess.added == []  # 校验没过，一行都没加
    sess.assert_consumed()


@pytest.mark.asyncio
async def test_disabled_form_rejected_even_if_id_known(monkeypatch: pytest.MonkeyPatch) -> None:
    """form 存在但 `status==0`（停用）→ 同样 400。"""
    ctx = _patch(monkeypatch)
    ctx.form_map[2] = _form(2, form_no="JG-02", name="教学大纲", status=0)
    sess = _Session([
        list(ctx.existing),  # 旧清单查（先于表单查）
        [ctx.form_map[1]],  # status==1 只剩 form 1
    ])

    with pytest.raises(BusinessError) as exc:
        await _call(sess, items=[_item(2)])

    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    sess.assert_consumed()


@pytest.mark.asyncio
async def test_replace_required_forms_rejects_duplicate_form_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """重复提交同一 `form_id` → 400（`docs/decisions/DR-003` 点1，2026-10-14 裁决）。

    依据（DR-003 裁决补记①）：`TaskRequiredForm.copies` 字段就是「份数」的表达方式；
    重复行是协议误用，不隐式合并（会掩盖客户端 bug）、不加多行。
    唯一性校验在**查表之前** → 队列必须为空（多给会被 `assert_consumed` 抓住）。
    """
    _patch(monkeypatch)  # 装桩（400 抛在校验唯一性处，用不到 ctx）
    sess = _Session()  # 校验先于任何 execute → 队列必须为空

    with pytest.raises(BusinessError) as exc:
        await _call(sess, items=[_item(1), _item(1, copies=2)])

    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "同一张表只能出现一次" in exc.value.message
    assert "copies" in exc.value.message
    assert sess.added == []  # 校验没过，一行都没加
    sess.assert_consumed()


# =========================================================================== #
# §2 冲突面：已有实例的项不可删除
# =========================================================================== #
@pytest.mark.asyncio
async def test_removing_form_with_instance_409(monkeypatch: pytest.MonkeyPatch) -> None:
    """被移除的旧清单项已有提交实例 → `409`，**整批不落库**（8.12 规则，有依据）。

    文案**必须带表号表名**（`docs/decisions/DR-003` 点2，2026-10-14 裁决：
    死分支证明作者本意就是显示名字；拒绝类文案要给用户可判断的信息）。
    依据（DR-003 裁决补记②）：改实现把查表集合扩为「保留项 ∪ 现有项」——
    被移除项也能取到表单名；但「不存在/停用 → 400」校验仍只走 items 的 form_ids。
    """
    ctx = _patch(monkeypatch)
    # form 3 将被移除（不在新 items 里），且它已有实例
    ctx.used_forms = {3}
    ctx.form_map[3] = _form(3, form_no="JG-03", name="教学进度表")
    q: list[Any] = [
        list(ctx.existing),  # 旧清单查（先于表单查）：1、2、3
        # 表单查（查表集合 = items {1,2} ∪ 现有 {1,2,3}）：三个都能取到名字
        [ctx.form_map[1], ctx.form_map[2], ctx.form_map[3]],
        [SimpleNamespace(id=999)],  # form 3 查实例 → 命中
    ]
    sess = _Session(q)

    with pytest.raises(BusinessError) as exc:
        await _call(sess, items=[_item(1), _item(2)])

    assert exc.value.code == int(ErrorCode.CONFLICT)
    assert "不可删除" in exc.value.message
    assert "JG-03 教学进度表" in exc.value.message  # 文案带表号表名，不是裸 id
    assert sess.added == []  # 冲突 → 一条都没写
    sess.assert_consumed()


# =========================================================================== #
# §3 主路：删旧 + 加新 + 审计
# =========================================================================== #
@pytest.mark.asyncio
async def test_replace_writes_sorted_rows_and_audits(monkeypatch: pytest.MonkeyPatch) -> None:
    """整体替换：删全部旧行、按 `(sort, form_id)` 排序加新行、审计留痕。"""
    ctx = _patch(monkeypatch)
    ctx.readback = [
        (_required_row(2, sort=0), ctx.form_map[2]),
        (_required_row(1, sort=1), ctx.form_map[1]),
    ]
    q: list[Any] = [
        list(ctx.existing),  # 旧清单查（先于表单查）
        [ctx.form_map[1], ctx.form_map[2]],  # 表单查（items ∪ 现有）
        None,  # form 3 移除，查实例 → 无
        [],  # delete
        ctx.readback,  # 回读（已按 sort 排）
    ]
    sess = _Session(q)

    # 提交顺序故意打乱，验证实现会按 (sort, form_id) 重排
    await _call(sess, items=[_item(1, sort=1), _item(2, sort=0)])

    assert [a.form_id for a in sess.added] == [2, 1]  # sort 0 在前
    assert [a.sort for a in sess.added] == [0, 1]
    assert all(a.created_by == ADMIN for a in sess.added)
    assert sess.flushes == 1

    audit = ctx.audits[0]
    assert audit["operation_type"] == OperationType.UPDATE
    assert audit["target_id"] == TASK_ID
    assert audit["target_name"] == f"任务 {TASK_ID} 应提交清单"
    assert audit["detail"] == {
        "action": "required_forms_update",
        "form_ids": [1, 2],
    }
    sess.assert_consumed()


@pytest.mark.asyncio
async def test_replace_returns_new_checklist(monkeypatch: pytest.MonkeyPatch) -> None:
    """返回新清单（经真实 `list_required_forms_for_task`，done 恒 False）。"""
    ctx = _patch(monkeypatch)
    ctx.readback = [
        (_required_row(1, copies=2, sort=1), ctx.form_map[1]),
    ]
    q: list[Any] = [
        list(ctx.existing),  # 旧清单查（先于表单查）
        [ctx.form_map[1]],  # 表单查（items ∪ 现有；桩只喂回读用得到的行）
        None,  # form 2 移除查实例
        None,  # form 3 移除查实例
        [],
        ctx.readback,
    ]
    sess = _Session(q)

    out = await _call(sess, items=[_item(1, copies=2, sort=1)])

    assert len(out) == 1
    read = out[0]
    assert read.form_id == 1
    assert read.form_no == "JG-01"
    assert read.form_name == "教学计划"
    assert read.copies == 2
    assert read.sort == 1
    assert read.done is False  # item_id=None → done 恒 False
    sess.assert_consumed()
