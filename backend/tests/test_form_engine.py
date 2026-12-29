"""表单引擎测试（Phase 18）。

无需数据库：内容校验与可编辑判定为纯函数；服务流转通过 FakeSession + monkeypatch
验证权限/锁定/自动建实例；提交前置放宽验证「档案或表单其一即可」。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from app.core.auth import Principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import DataScope, FormFieldType, FormType
from app.models.form import ArchiveForm
from app.schemas.forms import DraftSaveRequest
from app.services import form_service


def _principal(
    user_id: int = 7,
    scope: DataScope = DataScope.DEPARTMENT,
    roles: tuple[str, ...] = ("DEPARTMENT_ADMIN",),
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name="用户",
        college_id=10,
        department_id=20,
        roles=roles,
        permissions=frozenset(ROLE_PERMISSIONS.get(roles[0], ALL_PERMISSION_CODES)),
        data_scope=scope,
    )


def _repeating_specs() -> list[form_service.FieldSpec]:
    return [
        form_service.FieldSpec("name", "姓名", str(FormFieldType.TEXT), True, ()),
        form_service.FieldSpec("course", "课程", str(FormFieldType.TEXT), True, ()),
        form_service.FieldSpec("theory_hours", "理论学时", str(FormFieldType.NUMBER), False, ()),
        form_service.FieldSpec(
            "teaching_mode", "授课形式", str(FormFieldType.SELECT), False, ("理论", "实验", "理论/实验")
        ),
    ]


def _form_orm() -> ArchiveForm:
    return ArchiveForm(
        id=9,
        form_no="18-1",
        name="教师任课情况",
        form_type=str(FormType.SEMESTER_TABLE),
        form_frequency="semester",
        status=1,
    )


class _Scalars:
    def __init__(self, value: Any) -> None:
        self._value = value

    def all(self) -> Any:
        return self._value or []

    def first(self) -> Any:
        # Phase 64：`archive_entry_service.entry_for_instance` 用 `.scalars().first()`
        # 反查维护档案年度记录；这里一律「没查到」→ 走非维护档案的原逻辑。
        return None


class FakeResult:
    def __init__(self, value: Any) -> None:
        self._value = value

    def scalar_one_or_none(self) -> Any:
        return self._value

    def scalars(self) -> _Scalars:
        # 2026-10-03：`open_instance` / `submit_block_reason` 改用 `.scalars().all()`。
        return _Scalars(self._value)


class FakeSession:
    """按 FROM 子句片段匹配返回值的假会话（顺序敏感：具体表在前，通用在后）。"""

    def __init__(self, results: list[tuple[str, Any]] | None = None) -> None:
        self._results = results or []
        self._store: dict[tuple[type, int], Any] = {}
        self.added: list[Any] = []
        self.flushed = 0

    async def execute(self, sql: Any) -> FakeResult:
        sql_text = str(sql)
        for pattern, value in self._results:
            if pattern in sql_text:
                return FakeResult(value)
        return FakeResult(None)

    async def get(self, model: type, pk: int) -> Any:
        """2026-10-03：`submit_block_reason` 逐实例回查表单（`session.get`）。"""
        return self._store.get((model, pk))

    async def scalar(self, _sql: Any) -> Any:
        """附件计数等标量查询：桩里一律视为无附件。"""
        return None

    def add(self, obj: Any) -> None:
        # 模拟数据库 Identity：插入后回填自增主键
        if getattr(obj, "id", None) is None:
            obj.id = 500 + len(self.added)
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1


@pytest.mark.asyncio
async def test_open_archive_instance_rejects_foreign_form(monkeypatch) -> None:
    """2026-10-05：多张表可指定编辑哪张，但**必须是本档案下的实例**（防越权打开别人的表）。"""
    from types import SimpleNamespace

    from app.models.form import ArchiveFormInstance
    from app.services import archive_service as archive_service_module

    async def fake_ensure(session, *, principal, archive_id):  # noqa: ANN001, ANN202, ARG001
        return SimpleNamespace(id=archive_id, task_item_id=None)

    # 实例属于别的档案（archive_id=999）→ 必须拒绝
    foreign = SimpleNamespace(id=77, archive_id=999, deleted_at=None)
    session = FakeSession()
    session._store[(ArchiveFormInstance, 77)] = foreign

    async def fake_get(model, pk):  # noqa: ANN001, ANN202
        return session._store.get((model, pk))

    monkeypatch.setattr(
        archive_service_module, "ensure_can_edit_archive", fake_ensure
    )
    async def fake_archive(session, archive_id):
        return SimpleNamespace(id=archive_id, task_item_id=None)

    monkeypatch.setattr(archive_service_module, "_get_archive", fake_archive)
    monkeypatch.setattr(session, "get", fake_get)

    with pytest.raises(BusinessError) as exc:
        await form_service.open_archive_instance(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=10,
            form_instance_id=77,
        )
    assert "不属于本档案" in str(exc.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("own", [True, False])
async def test_open_owned_material_without_whole_archive_edit(monkeypatch, own):
    from app.models.archive import Archive
    from app.models.form import ArchiveFormInstance, ArchiveFormVersion
    from app.services import archive_service

    archive = SimpleNamespace(id=10, task_item_id=None, archive_type="PROJECT")
    instance = SimpleNamespace(
        id=77, archive_id=10, deleted_at=None, form_id=5, version_id=6,
        member_user_id=7 if own else 8, task_item_id=None,
    )
    session = FakeSession()

    async def fake_get(model, pk):
        return {
            (Archive, 10): archive,
            (ArchiveFormInstance, 77): instance,
            (ArchiveFormVersion, 6): SimpleNamespace(id=6),
        }.get((model, pk))

    async def fake_archive(session, archive_id):
        return archive

    async def fake_form(session, form_id):
        return SimpleNamespace(id=5)

    async def fake_member(*args, **kwargs):
        return SimpleNamespace(role="CONTRIBUTOR")

    async def fake_read(*args):
        return "owned-instance"

    async def deny_archive_edit(*args, **kwargs):
        raise AssertionError("Material opening must use instance permissions")

    monkeypatch.setattr(session, "get", fake_get)
    monkeypatch.setattr(archive_service, "_get_archive", fake_archive)
    monkeypatch.setattr(archive_service, "ensure_can_edit_archive", deny_archive_edit)
    monkeypatch.setattr(form_service, "_get_form_or_404", fake_form)
    monkeypatch.setattr(form_service, "_project_member_row", fake_member)
    monkeypatch.setattr(form_service, "_instance_read", fake_read)
    principal = _principal(roles=("TEACHER",), scope=DataScope.SELF)
    if own:
        assert await form_service.open_archive_instance(
            session, principal=principal, archive_id=10, form_instance_id=77
        ) == "owned-instance"
    else:
        with pytest.raises(BusinessError):
            await form_service.open_archive_instance(
                session, principal=principal, archive_id=10, form_instance_id=77
            )


def make_task() -> SimpleNamespace:
    return SimpleNamespace(
        id=5,
        year=2026,
        term=1,
        college_id=10,
        department_id=20,
        category_id=33,
        topic_id=None,
        bind_mode="SPECIFIED",
    )


# --------------------------------------------------------------------------- #
# 纯函数：内容校验
# --------------------------------------------------------------------------- #
def test_validate_repeating_rows() -> None:
    specs = _repeating_specs()
    content = {
        "rows": [
            {"name": "张三", "course": "药剂学", "theory_hours": 48, "teaching_mode": "理论"},
            {"name": "李四", "course": "药理学", "theory_hours": "54", "teaching_mode": "实验"},
        ]
    }
    # 草稿宽松：数字字符串可放行（Number 可 float 转换）
    assert form_service.validate_content(specs, str(FormType.SEMESTER_TABLE), content, strict=False) == []
    # 提交严格：必填都在 → 通过
    assert form_service.validate_content(specs, str(FormType.SEMESTER_TABLE), content, strict=True) == []


def test_validate_rejects_bad_values_and_missing_required() -> None:
    specs = _repeating_specs()
    content = {
        "rows": [
            {"name": "", "course": "药剂学", "theory_hours": "abc", "teaching_mode": "线上"},
        ]
    }
    errors = form_service.validate_content(specs, str(FormType.SEMESTER_TABLE), content, strict=True)
    joined = "；".join(errors)
    assert "理论学时」必须是数字" in joined
    assert "授课形式」必须是以下选项之一" in joined
    assert any("姓名」为必填项" in e for e in errors)


def test_validate_structure_and_row_limit() -> None:
    specs = _repeating_specs()
    errors = form_service.validate_content(specs, str(FormType.REPEATING), {"rows": "x"}, strict=False)
    assert errors and "rows 必须是数组" in errors[0]

    big = {"rows": [{} for _ in range(form_service.MAX_ROWS + 1)]}
    errors = form_service.validate_content(specs, str(FormType.REPEATING), big, strict=False)
    assert any("行数超过上限" in e for e in errors)

    errors = form_service.validate_content(specs, str(FormType.REPEATING), {"rows": []}, strict=True)
    assert any("至少填写一行" in e for e in errors)


def test_validate_flat_form_types() -> None:
    specs = [
        form_service.FieldSpec("content_text", "正文", str(FormFieldType.TEXTAREA), True, ()),
        form_service.FieldSpec("fill_date", "日期", str(FormFieldType.DATE), False, ()),
    ]
    assert (
        form_service.validate_content(
            specs, str(FormType.DOC), {"content_text": "从建院写起…", "fill_date": "2026-09-01"}, strict=True
        )
        == []
    )
    errors = form_service.validate_content(
        specs, str(FormType.DOC), {"content_text": "", "fill_date": "2026/09/01"}, strict=True
    )
    joined = "；".join(errors)
    assert "正文」为必填项" in joined
    assert "日期」必须是日期" in joined


def test_has_content_and_editable() -> None:
    assert form_service.has_content(str(FormType.SEMESTER_TABLE), {"rows": [{}]}) is True
    assert form_service.has_content(str(FormType.SEMESTER_TABLE), {"rows": []}) is False
    assert form_service.has_content(str(FormType.DOC), {"body": " "}) is False
    assert form_service.has_content(str(FormType.DOC), {"body": "x"}) is True
    assert form_service.has_content(str(FormType.DOC), None) is False
    # 可编辑 = 任务项 pending/overdue/rejected（与提交前置一致）
    assert form_service.is_editable("pending") is True
    assert form_service.is_editable("overdue") is True
    assert form_service.is_editable("rejected") is True
    for locked in ("submitted", "reviewing", "completed", "waived", "cancelled"):
        assert form_service.is_editable(locked) is False


def test_task_item_status_enum_covers_editable() -> None:
    """可编辑状态必须真实存在于任务项状态枚举（防手滑写错状态名）。"""
    from app.models.enums import TaskItemStatus

    valid = {str(v) for v in TaskItemStatus}
    assert set(form_service.EDITABLE_ITEM_STATUSES) <= valid


# --------------------------------------------------------------------------- #
# 服务流转
# --------------------------------------------------------------------------- #
def test_save_draft_locked_item_conflicts(monkeypatch) -> None:
    item = SimpleNamespace(task_id=5, status="reviewing", responsible_user_id=7)

    async def _load(session, instance_id):  # noqa: ANN001, ANN202
        return (
            SimpleNamespace(id=1, form_id=1, version_id=1, task_item_id=1),
            SimpleNamespace(form_type="semester_table"),
            SimpleNamespace(id=1),
            item,
            None,
        )

    async def _task(session, task_id):  # noqa: ANN001, ANN202
        return make_task()

    monkeypatch.setattr(form_service, "_load_instance", _load)
    monkeypatch.setattr(form_service.task_repository, "get_task_by_id", _task)

    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            form_service.save_draft(
                FakeSession(),
                principal=_principal(user_id=7),
                instance_id=1,
                payload=DraftSaveRequest(content={"rows": []}),
            )
        )
    assert exc.value.status_code == 409
    assert "锁定" in exc.value.message


def test_save_draft_requires_owner_or_manage(monkeypatch) -> None:
    item = SimpleNamespace(task_id=5, status="pending", responsible_user_id=7)

    async def _load(session, instance_id):  # noqa: ANN001, ANN202
        return (
            SimpleNamespace(id=1, form_id=1, version_id=1, task_item_id=1),
            SimpleNamespace(form_type="semester_table"),
            SimpleNamespace(id=1),
            item,
            None,
        )

    async def _task(session, task_id):  # noqa: ANN001, ANN202
        return make_task()

    async def _fields(session, version_id):  # noqa: ANN001, ANN202
        return []

    monkeypatch.setattr(form_service, "_load_instance", _load)
    monkeypatch.setattr(form_service.task_repository, "get_task_by_id", _task)
    monkeypatch.setattr(form_service, "_fields_of", _fields)

    # 教师本人（SELF，无 task:manage）可以保存自己的
    teacher = _principal(user_id=7, scope=DataScope.SELF, roles=("TEACHER",))
    session = FakeSession()
    result = asyncio.run(
        form_service.save_draft(
            session, principal=teacher, instance_id=1, payload=DraftSaveRequest(content={"rows": []})
        )
    )
    assert result.editable is True
    assert session.flushed == 1 and len(session.added) == 1  # 新建数据行

    # 别人（教师，非负责人、无 task:manage）→ 403
    other = _principal(user_id=8, scope=DataScope.SELF, roles=("TEACHER",))
    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            form_service.save_draft(
                FakeSession(),
                principal=other,
                instance_id=1,
                payload=DraftSaveRequest(content={"rows": []}),
            )
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


class _AccessSession:
    def __init__(self, archive: Any, owner_id: int | None = None) -> None:
        self.archive = archive
        self.owner_id = owner_id

    async def get(self, _model: Any, _key: int) -> Any:
        return self.archive

    async def execute(self, _stmt: Any) -> Any:
        # Phase 71：维护档案分支会查年度记录（entry_for_instance）——返回空结果即可
        class _Empty:
            def scalars(self) -> "_Empty":
                return self

            def first(self) -> None:
                return None

            def scalar_one_or_none(self) -> None:
                return None

        return _Empty()

    async def scalar(self, _stmt: Any) -> int | None:
        return self.owner_id


def test_instance_visibility_per_member_and_project_owner() -> None:
    archive = SimpleNamespace(id=1, archive_type="PROJECT", status="draft")
    session = _AccessSession(archive)
    instance = SimpleNamespace(archive_id=1, task_item_id=None, member_user_id=7)

    # 本人可读写自己的实例
    asyncio.run(
        form_service._assert_instance_visible(
            session,
            principal=_principal(user_id=7),
            instance=instance,
            for_write=True,
        )
    )

    # 项目 OWNER 可读他人实例，但不能改他人实例
    instance.member_user_id = 9
    session.owner_id = 1
    owner = _principal(user_id=8, roles=("TEACHER",))
    asyncio.run(
        form_service._assert_instance_visible(
            session,
            principal=owner,
            instance=instance,
        )
    )
    with pytest.raises(BusinessError) as exc:
        asyncio.run(
            form_service._assert_instance_visible(
                session,
                principal=owner,
                instance=instance,
                for_write=True,
            )
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)


def test_instance_visibility_maintenance_admin_is_read_only() -> None:
    archive = SimpleNamespace(id=1, archive_type="MAINTENANCE", status="draft")
    session = _AccessSession(archive)
    # Phase 71：维护档案分支会按实例反查年度记录（entry_for_instance），实例需要 id
    instance = SimpleNamespace(id=2, archive_id=1, task_item_id=None, member_user_id=99)
    admin = _principal(user_id=8)

    asyncio.run(
        form_service._assert_instance_visible(
            session,
            principal=admin,
            instance=instance,
        )
    )
    with pytest.raises(BusinessError):
        asyncio.run(
            form_service._assert_instance_visible(
                session,
                principal=admin,
                instance=instance,
                for_write=True,
            )
        )


def test_open_instance_auto_creates(monkeypatch) -> None:
    """打开即建实例：按栏目绑定表单，锁定当前启用版本，冗余学年/学期/组织/填报人。"""
    async def _item(session, task_item_id):  # noqa: ANN001, ANN202
        return SimpleNamespace(id=task_item_id, task_id=5, deleted_at=None, responsible_user_id=7, status="pending")

    async def _task(session, task_id):  # noqa: ANN001, ANN202
        return make_task()

    async def _scope(session, principal, task):  # noqa: ANN001, ANN202
        return None

    async def _version(session, form_id):  # noqa: ANN001, ANN202
        return SimpleNamespace(id=99, version_no=1, status=1, effective_year=None, template_path=None)

    async def _fields(session, version_id):  # noqa: ANN001, ANN202
        return []

    monkeypatch.setattr(form_service, "_get_item", _item)
    monkeypatch.setattr(form_service.task_repository, "get_task_by_id", _task)
    monkeypatch.setattr(form_service.task_service, "ensure_task_scope", _scope)
    monkeypatch.setattr(form_service, "_active_version", _version)
    monkeypatch.setattr(form_service, "_fields_of", _fields)

    # 顺序敏感：实例/数据查询的 FROM 片段在前，通用 archive_form 在后
    session = FakeSession(
        [
            ("FROM archive_form_instance", None),
            ("FROM archive_form_data", None),
            ("FROM archive_form", _form_orm()),
        ]
    )
    result = asyncio.run(
        form_service.open_instance(session, principal=_principal(user_id=7), task_item_id=1)
    )
    assert len(session.added) == 1
    instance = session.added[0]
    assert instance.form_id == 9 and instance.version_id == 99
    assert instance.year == 2026 and instance.term == 1
    assert instance.college_id == 10 and instance.department_id == 20
    assert instance.created_by == 7
    assert result.form.form_no == "18-1"
    assert result.editable is True


def test_submit_block_reason_paths(monkeypatch) -> None:
    task = make_task()
    item = SimpleNamespace(id=1, task_id=5)

    # 1) 栏目未配置表单 → 沿用原口径
    reason = asyncio.run(form_service.submit_block_reason(FakeSession(), task=task, item=item))
    # Phase 18 放宽：无档案也可走在线表单通道，故文案为「或填写在线表单」
    assert reason == "请先上传档案或填写在线表单再提交"

    # 2) 有表单配置但无实例 → 二者其一
    session = FakeSession([
        ("FROM archive_form_instance", []),
        ("FROM archive_form_data", []),
        ("FROM archive_form", _form_orm()),
    ])
    reason = asyncio.run(form_service.submit_block_reason(session, task=task, item=item))
    assert reason == "请先上传档案或填写在线表单再提交"

    # 3) 有实例有内容但缺必填 → 严格校验点名
    async def _fields(session, version_id):  # noqa: ANN001, ANN202
        return [
            SimpleNamespace(
                key=s.key,
                label=s.label,
                field_type=s.field_type,
                required=s.required,
                options={"choices": list(s.choices)} if s.choices else None,
                sort_order=i,
            )
            for i, s in enumerate(_repeating_specs(), start=1)
        ]

    monkeypatch.setattr(form_service, "_fields_of", _fields)
    session = FakeSession(
        [
            ("FROM archive_form_instance", [SimpleNamespace(id=1, version_id=99, form_id=9)]),
            ("FROM archive_form_data", SimpleNamespace(content={"rows": [{"name": "", "course": ""}]})),
            ("FROM archive_form", _form_orm()),
        ]
    )
    session._store[(ArchiveForm, 9)] = _form_orm()
    reason = asyncio.run(form_service.submit_block_reason(session, task=task, item=item))
    assert reason is not None and "表单尚未填写完整" in reason
    assert "姓名」为必填项" in reason


def test_form_routes_registered() -> None:
    from app.api.v1.endpoints import forms

    # 按 (方法, 路径) 严格比对（集合语义不关心注册顺序，但顺序另有专门断言）。
    routes = [(tuple(sorted(r.methods)), r.path) for r in forms.router.routes]
    assert routes == [
        (("GET",), "/archive-forms"),
        # 阶段六 6.1：主题 GET/PUT
        (("GET",), "/archive-forms/{form_id}/topics"),
        (("PUT",), "/archive-forms/{form_id}/topics"),
        (("POST",), "/archive-forms"),
        (("PUT",), "/archive-forms/{form_id}"),
        (("DELETE",), "/archive-forms/{form_id}"),
        # Phase 92 §H：删除 `/archive-forms/instances/{instance_id}/add-form`
        (("GET",), "/archive-forms/task-items/{task_item_id}/instance"),
        # 2026-10-01：审核端只读查看全部实例（选表多表 / copies 多份）
        (("GET",), "/archive-forms/task-items/{task_item_id}/instances"),
        (("POST",), "/archive-forms/task-items/{task_item_id}/instance-for-form"),
        # 2026-10-05：删除空白表（DELETE）
        (("DELETE",), "/archive-forms/instances/{instance_id}"),
        # 2026-10-05：本人同档案全部表实例（只读查看，Phase 92 §H 起不再用于「新增表格」）
        (("GET",), "/archive-forms/instances/{instance_id}/siblings"),
        (("GET",), "/archive-forms/instances/{instance_id}"),
        (("PUT",), "/archive-forms/instances/{instance_id}/draft"),
        (("GET",), "/archive-forms/pdfs/{pdf_id}/download"),
        (("POST",), "/archive-forms/instances/{instance_id}/pdf"),
        (("GET",), "/archive-forms/instances/{instance_id}/pdf"),
        # Phase 129（DR-008）：归档件改「按当前内容即时渲染」→ 预览 / 下载两条
        (("GET",), "/archive-forms/instances/{instance_id}/pdf/render"),
        (("GET",), "/archive-forms/instances/{instance_id}/pdf/download"),
        # Phase 134：历史版本预览（按 revision 快照即时渲染）
        (("GET",), "/archive-forms/revisions/{revision_id}/pdf/render"),
        (("GET",), "/archive-forms/{form_id}/empty-pdf"),
        # 2026-12-05（表格配置「改表格」）：整表字段覆盖生成新版本 / 真删未被引用的表格。
        # 注册在 `GET /archive-forms/{form_id}` 之前（静态段优先），当时漏了同步本清单。
        (("PUT",), "/archive-forms/{form_id}/fields"),
        (("DELETE",), "/archive-forms/{form_id}/purge"),
        (("GET",), "/archive-forms/{form_id}"),
        # Phase 241：表格「附件列」佐证 PDF（上传 / 删除 / 读取）
        (("POST",), "/archive-forms/instances/{instance_id}/field-attachments"),
        (("DELETE",), "/archive-forms/field-attachments/{attachment_id}"),
        (("GET",), "/archive-forms/field-attachments/{attachment_id}/file"),
    ]

    paths = [r.path for r in forms.router.routes]
    # Phase 154：**旧「任务附件」挂载**在接口层彻底消失（不是禁用、不是 403）。
    # Phase 241 只放开「表格字段的佐证」这一条通道（`field-attachments`），
    # 它不挂材料、不批量、没有 `preview-pdf`，不是旧通道的复活。
    legacy_attachment_paths = [
        path for path in paths if "attachments" in path and "field-attachments" not in path
    ]
    assert legacy_attachment_paths == [], legacy_attachment_paths
    assert not any(
        "attachment_id" in path for path in paths if "field-attachments" not in path
    ), paths

    # 静态前缀路由必须在 **GET** catch-all `/archive-forms/{form_id}` 之前注册。
    # （`PUT/DELETE /archive-forms/{form_id}` 注册得更早，路径同名不同方法，
    #   不能用 `paths.index` 取第一个同名项。）
    get_catch_all = next(
        index
        for index, route in enumerate(forms.router.routes)
        if route.path == "/archive-forms/{form_id}" and "GET" in route.methods
    )
    assert paths.index("/archive-forms/instances/{instance_id}/pdf") < get_catch_all


# --------------------------------------------------------------------------- #
# Phase 22.6：矩阵自动计算
# --------------------------------------------------------------------------- #
def test_compute_matrix_cells_sum_and_percent() -> None:
    """表19 规则：合计列 = 各职称列之和；% 列 = 主列/合计。用户只填基础数字。"""
    options = {
        "auto_compute": True,
        "columns": ["正高职-人数", "正高职-%", "副高职-人数", "副高职-%", "合计"],
        "rows": ["理论课", "实验实习", "合计"],
    }
    cells = {
        "理论课__正高职-人数": "10",
        "理论课__副高职-人数": "20",
        "实验实习__正高职-人数": "5",
        "实验实习__副高职-人数": "5",
    }
    result = form_service.compute_matrix_cells(options, cells)
    assert result["理论课__合计"] == "30"
    assert result["实验实习__合计"] == "10"
    assert result["理论课__正高职-%"] == "33.3"
    # 非自动计算表原样返回
    assert form_service.compute_matrix_cells({"columns": [], "rows": []}, cells) == cells


def test_compute_matrix_cells_table11_total() -> None:
    """表11：合计列 = 三个年龄段之和；示例数据不参与（空格跳过）。"""
    options = {
        "auto_compute": True,
        "columns": ["合计", "50岁以上", "35-50岁", "35岁以下"],
        "rows": ["初级职称"],
    }
    result = form_service.compute_matrix_cells(
        options, {"初级职称__50岁以上": "2", "初级职称__35-50岁": "3", "初级职称__35岁以下": "5"}
    )
    assert result["初级职称__合计"] == "10"
