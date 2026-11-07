# -*- coding: utf-8 -*-
"""Phase 134：历史版本预览改「按该版本内容实时渲染 PDF」。

口径见 `docs/phase134-history-version-pdf.md`（§8.1 合并发生在 **DOCX 层**；§9 落点；
§10 断言 a–f）：

- 与 Phase 129 / DR-008 **同一条原则**（归档件 = 渲染出来的**视图**，不是落库快照），
  区别只在**内容来源**：这里是 `archive_revision.content_json`（该版本快照），
  Phase 129 是 `archive_form_data.content`（当前内容）；
- 材料级 revision（`maintenance_item_id` 非空）→ **单段**渲染；
- 档案级 revision（`maintenance_item_id IS NULL`，聚合 `{ "<instance_id>": {…} }`）→
  逐实例分段 → **DOCX 层合并**（零新依赖）→ 只跑 **1 次** soffice；
- **不变式**：缓存 key 必须覆盖**全部**渲染输入（尤其每段 content / 表版本 / meta / 附件清单）。

本机无 PostgreSQL（`conftest.py` 指向不可用端口）→ 全部打桩：**真**跑 python-docx 生成
分段与合并（合并逻辑必须真跑，否则测不出「分段齐全 / 顺序 / 分页符」），
只把 `soffice` 那一步换成记账假转换（真实转换 5.14s / 峰值 221MB）。
"""

from __future__ import annotations

import inspect
import io
from types import SimpleNamespace
from typing import Any

import pytest
from docx import Document
from docx.oxml.ns import qn

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import ArchiveRevision
from app.repositories import user_repository
from app.services import archive_entry_service as aes
from app.services import form_pdf_service, form_service, pdf_render_cache

ENTRY_ID = 701
ARCHIVE_ID = 151
INSTANCE_ID = 187
VERSION_ID = 8800
REVISION_ID = 91


# --------------------------------------------------------------------------- #
# 打桩基建
# --------------------------------------------------------------------------- #
def _principal() -> Principal:
    """「看得见一切」的主体 —— 可见性校验另有专门用例覆盖。"""
    return Principal(
        user_id=9,
        username="u9",
        real_name="用户9",
        college_id=1,
        department_id=3,
        is_super=True,
    )


class _MemoryCache:
    """进程内假缓存：语义与 Redis 版一致（`get` 未命中返回 None）。"""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}
        self.sets = 0

    async def get(self, key: str) -> bytes | None:
        return self.data.get(key)

    async def set(self, key: str, data: bytes) -> None:
        self.sets += 1
        self.data[key] = data


def _install_cache(monkeypatch: pytest.MonkeyPatch, cache: _MemoryCache) -> None:
    async def _get(key: str) -> bytes | None:
        return await cache.get(key)

    async def _set(key: str, data: bytes) -> None:
        await cache.set(key, data)

    monkeypatch.setattr(pdf_render_cache, "cache_get", _get)
    monkeypatch.setattr(pdf_render_cache, "cache_set", _set)


class _Result:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = list(rows)

    def scalars(self) -> "_Result":
        return self

    def all(self) -> list[Any]:
        return list(self._rows)


class _Session:
    """打桩 session：**只服务读路径** —— 任何写库调用当场炸（这就是断言 d 的行为侧）。"""

    def __init__(
        self, objects: dict[Any, Any] | None = None, rows: list[Any] | None = None
    ) -> None:
        self._objects = dict(objects or {})
        self._rows = list(rows or [])
        self.gets = 0
        self.executes = 0

    async def get(self, model: Any, pk: Any) -> Any:
        self.gets += 1
        return self._objects.get((model, pk))

    async def execute(self, stmt: Any) -> _Result:
        self.executes += 1
        head = str(stmt).lstrip().upper()[:6]
        assert not head.startswith(("INSERT", "UPDATE", "DELETE")), (
            f"读路径不得写库：{str(stmt)[:80]}"
        )
        # 队列用尽后**复用最后一条**：渲染入口每次调用都会重建输入（含查询），
        # 调用次数由用例决定，不该让「第 N 次查询」变成空结果。
        if len(self._rows) > 1:
            return _Result(self._rows.pop(0))
        return _Result(self._rows[0] if self._rows else [])

    def add(self, *args: Any, **kwargs: Any) -> None:
        raise AssertionError("读路径不得写库（add）")

    def add_all(self, *args: Any, **kwargs: Any) -> None:
        raise AssertionError("读路径不得写库（add_all）")

    def delete(self, *args: Any, **kwargs: Any) -> None:
        raise AssertionError("读路径不得写库（delete）")

    async def flush(self, *args: Any, **kwargs: Any) -> None:
        raise AssertionError("读路径不得写库（flush）")

    async def commit(self) -> None:
        raise AssertionError("读路径不得写库（commit）")


class _Driver:
    """存储驱动记账桩：读路径**不得**落对象（`puts` 必须恒为 0）。"""

    def __init__(self) -> None:
        self.opens = 0
        self.puts = 0

    def open_stream(self, key: str) -> list[bytes]:  # noqa: ARG002
        self.opens += 1
        return [b""]

    def put_stream(self, *args: Any, **kwargs: Any) -> None:
        self.puts += 1


def _instance(instance_id: int, *, state: dict[str, Any]) -> Any:
    return SimpleNamespace(
        id=instance_id,
        form_id=3,
        version_id=state["version_id"],
        year=state["year"],
        term=1,
        member_user_id=9,
        college_id=1,
        department_id=3,
        task_item_id=None,
    )


def _revision(**overrides: Any) -> Any:
    values: dict[str, Any] = {
        "id": REVISION_ID,
        "archive_id": ARCHIVE_ID,
        "maintenance_item_id": ENTRY_ID,
        "revision_no": 1,
        "change_type": "submit",
        "note": None,
        "content_json": {"rows": [{"title": "历史版本内容"}]},
        "attachment_manifest_json": [],
        "pdf_version_id": None,
        "created_by": 9,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _state(**overrides: Any) -> dict[str, Any]:
    state: dict[str, Any] = {
        "version_id": VERSION_ID,
        "year": 2026,
        "manifest": [],
        "current_content": {"rows": [{"title": "当前内容"}]},
    }
    state.update(overrides)
    return state


def _patch_render(
    monkeypatch: pytest.MonkeyPatch, cache: _MemoryCache, state: dict[str, Any]
) -> tuple[list[bytes], _Driver]:
    """把渲染编排的**叶子依赖**换成打桩，并记录「跑了几次真转换」。

    DOCX 用**真** python-docx 产出 —— `merge_docx_bytes` 的分段 / 顺序 / 分页符都要真验。
    """
    _install_cache(monkeypatch, cache)
    pdf_render_cache.reset_render_state()
    driver = _Driver()
    monkeypatch.setattr(form_pdf_service, "get_storage_driver", lambda: driver)

    async def _timeout(session: Any) -> int:  # noqa: ARG001
        return 180

    monkeypatch.setattr(form_pdf_service, "_conversion_timeout", _timeout)

    async def _manifest(session: Any, instance_id: int) -> list[Any]:  # noqa: ARG001
        return list(state["manifest"])

    monkeypatch.setattr(form_pdf_service, "_instance_attachment_manifest", _manifest)

    async def _fields(session: Any, version_id: int) -> list[Any]:  # noqa: ARG001
        return [SimpleNamespace(id=1, key="a", label="字段A", field_type="text")]

    monkeypatch.setattr(form_service, "_fields_of", _fields)

    async def _labels(session: Any, ids: list[int]) -> dict[int, tuple[Any, Any]]:  # noqa: ARG001
        return {int(i): ("u", "张三") for i in ids}

    monkeypatch.setattr(user_repository, "user_labels", _labels)

    async def _orgs(session: Any, ids: list[int]) -> dict[int, str]:  # noqa: ARG001
        return {int(i): f"组织{i}" for i in ids}

    monkeypatch.setattr(user_repository, "names_for_departments", _orgs)

    conversions: list[bytes] = []

    def _build(**kwargs: Any) -> bytes:
        doc = Document()
        doc.add_paragraph(f"SEG:{kwargs['form_no']}:{kwargs['content']}")
        buffer = io.BytesIO()
        doc.save(buffer)
        return buffer.getvalue()

    def _convert(docx_bytes: bytes, *, timeout: int) -> bytes:  # noqa: ARG001
        conversions.append(docx_bytes)
        return b"%PDF-1.4 " + docx_bytes

    monkeypatch.setattr(form_pdf_service, "build_form_docx_bytes", _build)
    monkeypatch.setattr(form_pdf_service, "render_docx_to_pdf_bytes", _convert)
    return conversions, driver


def _patch_instance(monkeypatch: pytest.MonkeyPatch, state: dict[str, Any]) -> None:
    async def _load_instance(session: Any, instance_id: int) -> tuple[Any, ...]:  # noqa: ARG001
        iid = int(instance_id)
        instance = _instance(iid, state=state)
        form = SimpleNamespace(id=3, form_no=f"F{iid}", name=f"表{iid}", form_type="doc")
        version = SimpleNamespace(id=state["version_id"], template_path=None)
        task_item = SimpleNamespace(id=771, responsible_user_id=9)
        data = SimpleNamespace(content=state["current_content"])
        return instance, form, version, task_item, data

    monkeypatch.setattr(form_service, "_load_instance", _load_instance)


def _patch_entry(monkeypatch: pytest.MonkeyPatch, *, allowed: bool = True) -> None:
    item = SimpleNamespace(
        id=ENTRY_ID,
        archive_id=ARCHIVE_ID,
        form_id=3,
        form_version_id=VERSION_ID,
        form_instance_id=INSTANCE_ID,
    )
    archive = SimpleNamespace(id=ARCHIVE_ID, name="维护档案")

    async def _load_entry(session: Any, entry_id: int) -> tuple[Any, Any]:  # noqa: ARG001
        return item, archive

    def _can_read(principal: Any, i: Any, a: Any) -> bool:  # noqa: ARG001
        return allowed

    monkeypatch.setattr(aes, "_load_entry", _load_entry)
    monkeypatch.setattr(aes, "can_read_entry", _can_read)


def _patch_archive(
    monkeypatch: pytest.MonkeyPatch, *, allowed: bool = True, name: str = "项目档案"
) -> None:
    archive = SimpleNamespace(id=ARCHIVE_ID, name=name)

    async def _load_archive(session: Any, archive_id: int) -> Any:  # noqa: ARG001
        return archive

    async def _read_ok(session: Any, principal: Any, arc: Any) -> bool:  # noqa: ARG001
        return allowed

    monkeypatch.setattr(aes, "_load_archive", _load_archive)
    monkeypatch.setattr(aes, "_archive_revision_read_ok", _read_ok)


def _texts(docx_bytes: bytes) -> list[str]:
    return [p.text for p in Document(io.BytesIO(docx_bytes)).paragraphs]


def _page_break_count(docx_bytes: bytes) -> int:
    body = Document(io.BytesIO(docx_bytes)).element.body
    return sum(1 for br in body.findall(".//" + qn("w:br")) if br.get(qn("w:type")) == "page")


# =========================================================================== #
# a) 材料级：内容取**该版本快照**，不是当前内容
# =========================================================================== #
@pytest.mark.asyncio
async def test_entry_revision_uses_snapshot_not_current_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**断言 a**：材料级 revision **单段**渲染，内容取 `revision.content_json`。

    反例（本用例的反面）：若误用 `archive_form_data.content`（当前内容），
    「看历史版本」就会显示成当前版本 —— 这正是本批要修的问题。
    """
    cache = _MemoryCache()
    state = _state(current_content={"rows": [{"title": "当前内容"}]})
    conversions, driver = _patch_render(monkeypatch, cache, state)
    _patch_instance(monkeypatch, state)
    _patch_entry(monkeypatch)
    revision = _revision(content_json={"rows": [{"title": "历史版本内容"}]})
    session = _Session({(ArchiveRevision, REVISION_ID): revision})

    data, file_name, hit = await form_pdf_service.render_revision_pdf(
        session, principal=_principal(), revision_id=REVISION_ID
    )

    assert hit is False
    assert data.startswith(b"%PDF-1.4")
    assert len(conversions) == 1  # 单段 → 一次转换
    body = "\n".join(_texts(conversions[0]))
    assert "历史版本内容" in body
    assert "当前内容" not in body
    assert file_name.endswith("_历史版本1.pdf")
    assert driver.puts == 0  # 读路径不落对象


# =========================================================================== #
# b) 档案级（聚合）：分段齐全 + 与聚合口径同序 + 只跑 1 次转换
# =========================================================================== #
@pytest.mark.asyncio
async def test_archive_revision_merges_all_segments_in_aggregate_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**断言 b**：档案级（聚合）revision → **分段齐全**，顺序与
    `archive_aggregate_content`（`MaintenanceItem.id.asc()`）**同序**；N 段**只跑 1 次** soffice
    （这正是「合并放在 DOCX 层」的意义）。"""
    cache = _MemoryCache()
    conversions, _driver = _patch_render(monkeypatch, cache, _state())
    _patch_instance(monkeypatch, _state())
    _patch_archive(monkeypatch, name="项目档案")
    # 内容是 dict（JSONB 不保序）→ 顺序只能按材料重建；这里**故意**与键序相反
    revision = _revision(
        maintenance_item_id=None,
        revision_no=3,
        content_json={"188": {"rows": [{"t": "B"}]}, "187": {"rows": [{"t": "A"}]}},
    )
    session = _Session({(ArchiveRevision, REVISION_ID): revision}, rows=[[187, 188]])

    data, file_name, hit = await form_pdf_service.render_revision_pdf(
        session, principal=_principal(), revision_id=REVISION_ID
    )

    assert hit is False
    assert data.startswith(b"%PDF-1.4")
    assert len(conversions) == 1  # ⚠️ N 段只跑一次转换
    seg_lines = [t for t in _texts(conversions[0]) if t.startswith("SEG:")]
    assert len(seg_lines) == 2  # 两段都在（分段齐全）
    assert seg_lines[0].startswith("SEG:F187")
    assert seg_lines[1].startswith("SEG:F188")
    # 段间插了分页符；节属性只保留一份
    assert _page_break_count(conversions[0]) == 1
    merged_body = Document(io.BytesIO(conversions[0])).element.body
    assert len(merged_body.findall(qn("w:sectPr"))) == 1
    assert file_name == "项目档案_历史版本3.pdf"


@pytest.mark.asyncio
async def test_archive_revision_skips_stale_instance_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**断言 b 的反例**：聚合内容里**已不属于该档案**的实例键不渲染（不留空段、不报错）。

    （键 999 在内容里，但该档案现存材料只有 187 → 只出一段。）
    """
    cache = _MemoryCache()
    conversions, _driver = _patch_render(monkeypatch, cache, _state())
    _patch_instance(monkeypatch, _state())
    _patch_archive(monkeypatch)
    revision = _revision(
        maintenance_item_id=None, content_json={"187": {"a": 1}, "999": {"a": 2}}
    )
    session = _Session({(ArchiveRevision, REVISION_ID): revision}, rows=[[187]])

    _data, _name, _hit = await form_pdf_service.render_revision_pdf(
        session, principal=_principal(), revision_id=REVISION_ID
    )
    seg_lines = [t for t in _texts(conversions[0]) if t.startswith("SEG:")]
    assert len(seg_lines) == 1
    assert seg_lines[0].startswith("SEG:F187")


@pytest.mark.asyncio
async def test_archive_revision_without_content_is_bad_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**断言 b 的边界**：聚合内容为空 → 400（不是 500、不是空 PDF）。"""
    cache = _MemoryCache()
    _patch_render(monkeypatch, cache, _state())
    _patch_archive(monkeypatch)
    revision = _revision(maintenance_item_id=None, content_json={})
    session = _Session({(ArchiveRevision, REVISION_ID): revision}, rows=[[]])

    with pytest.raises(BusinessError) as exc:
        await form_pdf_service.render_revision_pdf(
            session, principal=_principal(), revision_id=REVISION_ID
        )
    assert exc.value.code == int(ErrorCode.BAD_REQUEST)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_entry_revision_without_form_instance_is_bad_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """材料级但该材料**没有在线表格**（仅附件材料）→ 400，别静默出一份空 PDF。"""
    cache = _MemoryCache()
    _patch_render(monkeypatch, cache, _state())
    _patch_instance(monkeypatch, _state())
    item = SimpleNamespace(
        id=ENTRY_ID,
        archive_id=ARCHIVE_ID,
        form_id=None,
        form_version_id=None,
        form_instance_id=None,
    )
    archive = SimpleNamespace(id=ARCHIVE_ID, name="维护档案")

    async def _load_entry(session: Any, entry_id: int) -> tuple[Any, Any]:  # noqa: ARG001
        return item, archive

    monkeypatch.setattr(aes, "_load_entry", _load_entry)
    monkeypatch.setattr(aes, "can_read_entry", lambda *a, **k: True)  # noqa: ARG005
    session = _Session({(ArchiveRevision, REVISION_ID): _revision()})

    with pytest.raises(BusinessError) as exc:
        await form_pdf_service.render_revision_pdf(
            session, principal=_principal(), revision_id=REVISION_ID
        )
    assert exc.value.code == int(ErrorCode.BAD_REQUEST)


# =========================================================================== #
# c) 缓存：同版本第二次命中；key 覆盖**全部**渲染输入
# =========================================================================== #
@pytest.mark.asyncio
async def test_revision_cache_hit_and_key_covers_every_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**断言 c**：同 revision 第二次 → `cache_hit=True` 且**不再跑转换**；
    任一项输入变了（content / 表版本 / meta / 附件清单）→ **必须重渲**。"""
    cache = _MemoryCache()
    state = _state()
    conversions, _driver = _patch_render(monkeypatch, cache, state)
    _patch_instance(monkeypatch, state)
    _patch_entry(monkeypatch)
    revision = _revision(content_json={"rows": [{"t": "v1"}]})
    session = _Session({(ArchiveRevision, REVISION_ID): revision})

    async def render() -> tuple[bytes, str, bool]:
        return await form_pdf_service.render_revision_pdf(
            session, principal=_principal(), revision_id=REVISION_ID
        )

    await render()
    assert len(conversions) == 1
    _data, _name, hit = await render()
    assert hit is True
    assert len(conversions) == 1  # 没变 → 不再跑 soffice

    # ① 内容变了 → 重渲（漏了 content 哈希就是「改了内容预览不变」）
    revision.content_json = {"rows": [{"t": "v2"}]}
    _data, _name, hit = await render()
    assert hit is False
    assert len(conversions) == 2

    # ② 表版本变了 → 重渲（字段规格进 key）
    state["version_id"] = VERSION_ID + 1
    _data, _name, hit = await render()
    assert hit is False
    assert len(conversions) == 3

    # ③ meta 变了（学年）→ 重渲
    state["year"] = 2027
    _data, _name, hit = await render()
    assert hit is False
    assert len(conversions) == 4

    # ④ 附件清单变了 → 重渲
    state["manifest"] = [{"id": 5, "field_key": "a", "file_name": "a.pdf", "size": 10}]
    _data, _name, hit = await render()
    assert hit is False
    assert len(conversions) == 5

    # ⑤ 再点一次（都没变）→ 命中
    _data, _name, hit = await render()
    assert hit is True
    assert len(conversions) == 5


@pytest.mark.asyncio
async def test_archive_revision_key_covers_every_segment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**断言 c 的聚合版**：只要**任一段**的内容变了 → 整份必须重渲。

    （漏掉某一段的 content 就是「改了某张表，整档预览不变」。）
    """
    cache = _MemoryCache()
    state = _state()
    conversions, _driver = _patch_render(monkeypatch, cache, state)
    _patch_instance(monkeypatch, state)
    _patch_archive(monkeypatch)
    revision = _revision(
        maintenance_item_id=None, content_json={"187": {"a": 1}, "188": {"b": 2}}
    )
    session = _Session({(ArchiveRevision, REVISION_ID): revision}, rows=[[187, 188]])

    async def render() -> tuple[bytes, str, bool]:
        return await form_pdf_service.render_revision_pdf(
            session, principal=_principal(), revision_id=REVISION_ID
        )

    await render()
    _data, _name, hit = await render()
    assert hit is True
    assert len(conversions) == 1

    # 只改**第二段**的内容
    revision.content_json = {"187": {"a": 1}, "188": {"b": 999}}
    _data, _name, hit = await render()
    assert hit is False
    assert len(conversions) == 2


# =========================================================================== #
# d) 只读：不写任何表 / 不写存储对象
# =========================================================================== #
@pytest.mark.asyncio
async def test_revision_render_writes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """**断言 d**：全程零写库（`_Session` 对任何写调用都会抛）+ 零落对象。"""
    cache = _MemoryCache()
    state = _state()
    conversions, driver = _patch_render(monkeypatch, cache, state)
    _patch_instance(monkeypatch, state)
    _patch_entry(monkeypatch)
    session = _Session({(ArchiveRevision, REVISION_ID): _revision()})

    await form_pdf_service.render_revision_pdf(
        session, principal=_principal(), revision_id=REVISION_ID
    )

    assert session.gets == 1  # 只按 id 取了一条 revision
    assert session.executes == 0  # 渲染入口没有再发查询（输入由 loader 提供）
    assert driver.puts == 0
    assert driver.opens == 0  # 无模板 → 连读都没有
    assert len(conversions) == 1


# =========================================================================== #
# e) 权限：不可读 → 403（不误拒）；不存在 → 404
# =========================================================================== #
@pytest.mark.asyncio
async def test_entry_revision_forbidden_when_not_readable(monkeypatch: pytest.MonkeyPatch) -> None:
    """**断言 e**：材料级不可读 → `40302 DATA_SCOPE_DENIED`，且**拒绝前不渲染**。"""
    cache = _MemoryCache()
    conversions, _driver = _patch_render(monkeypatch, cache, _state())
    _patch_instance(monkeypatch, _state())
    _patch_entry(monkeypatch, allowed=False)
    session = _Session({(ArchiveRevision, REVISION_ID): _revision()})

    with pytest.raises(BusinessError) as exc:
        await form_pdf_service.render_revision_pdf(
            session, principal=_principal(), revision_id=REVISION_ID
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
    assert exc.value.status_code == 403
    assert conversions == []


@pytest.mark.asyncio
async def test_archive_revision_forbidden_when_out_of_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**断言 e**：档案级超出范围 → `40302`（用的是整档读权那条判据）。"""
    cache = _MemoryCache()
    conversions, _driver = _patch_render(monkeypatch, cache, _state())
    _patch_archive(monkeypatch, allowed=False)
    session = _Session({(ArchiveRevision, REVISION_ID): _revision(maintenance_item_id=None)})

    with pytest.raises(BusinessError) as exc:
        await form_pdf_service.render_revision_pdf(
            session, principal=_principal(), revision_id=REVISION_ID
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
    assert exc.value.status_code == 403
    assert conversions == []


@pytest.mark.asyncio
async def test_missing_revision_is_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    """**断言 e 的边界**：revision 不存在 → 404 `VERSION_NOT_FOUND`（不是 500）。"""
    cache = _MemoryCache()
    _patch_render(monkeypatch, cache, _state())
    session = _Session({})

    with pytest.raises(BusinessError) as exc:
        await form_pdf_service.render_revision_pdf(
            session, principal=_principal(), revision_id=REVISION_ID
        )
    assert exc.value.code == int(ErrorCode.VERSION_NOT_FOUND)
    assert exc.value.status_code == 404


# =========================================================================== #
# f) 反向守卫：读路径不得复用写路径；合并是纯函数
# =========================================================================== #
def test_revision_read_path_never_uses_write_path() -> None:
    """**断言 f**：源码审查 —— 新读路径**不落库、不落对象、不复用写路径**。"""
    for func in (
        form_pdf_service.render_revision_pdf,
        form_pdf_service._entry_revision_segments,
        form_pdf_service._archive_revision_segments,  # noqa: SLF001
    ):
        src = inspect.getsource(func)
        for banned in (
            "session.add",
            "session.flush",
            "ArchiveFormPdf(",
            "generate_pdf(",
            "generate_pdf_for_revision(",
            "put_stream(",
            "build_object_key(",
        ):
            assert banned not in src, f"{func.__name__} 不该出现 {banned!r}"

    # 合并是纯函数：不碰 session、不碰存储
    merge_src = inspect.getsource(form_pdf_service.merge_docx_bytes)
    assert "session" not in merge_src
    assert "put_stream" not in merge_src


def test_merge_docx_bytes_keeps_order_and_inserts_page_break() -> None:
    """`merge_docx_bytes`：顺序保持、段间一个分页符、`sectPr` 只保留一份、单份原样返回。"""

    def _part(text: str) -> bytes:
        doc = Document()
        doc.add_paragraph(text)
        buffer = io.BytesIO()
        doc.save(buffer)
        return buffer.getvalue()

    merged = form_pdf_service.merge_docx_bytes([_part("甲"), _part("乙"), _part("丙")])
    assert [t for t in _texts(merged) if t] == ["甲", "乙", "丙"]
    assert _page_break_count(merged) == 2
    assert len(Document(io.BytesIO(merged)).element.body.findall(qn("w:sectPr"))) == 1

    # 单份 → 原样返回（不做无谓往返）
    single = _part("只有一份")
    assert form_pdf_service.merge_docx_bytes([single]) is single

    with pytest.raises(BusinessError) as exc:
        form_pdf_service.merge_docx_bytes([])
    assert exc.value.code == int(ErrorCode.BAD_REQUEST)


def test_revision_render_key_changes_with_every_segment() -> None:
    """`revision_render_key`：段数 / 段内容 / 段版本 / meta / 附件清单 任一变化 → key 必须变。"""
    base = {
        "instance": SimpleNamespace(id=187),
        "version": SimpleNamespace(id=VERSION_ID),
        "content": {"a": 1},
        "meta": {"year_label": "2026-2027"},
        "manifest": [],
    }
    other = {
        "instance": SimpleNamespace(id=188),
        "version": SimpleNamespace(id=VERSION_ID),
        "content": {"b": 2},
        "meta": {"year_label": "2026-2027"},
        "manifest": [],
    }

    key1 = form_pdf_service.revision_render_key(revision_id=REVISION_ID, segments=[base])
    assert key1 == form_pdf_service.revision_render_key(
        revision_id=REVISION_ID,
        segments=[{**base, "content": {"a": 1}}],
    )
    # 段数变
    assert key1 != form_pdf_service.revision_render_key(
        revision_id=REVISION_ID, segments=[base, other]
    )
    # 内容变
    assert key1 != form_pdf_service.revision_render_key(
        revision_id=REVISION_ID, segments=[{**base, "content": {"a": 2}}]
    )
    # 表版本变
    assert key1 != form_pdf_service.revision_render_key(
        revision_id=REVISION_ID,
        segments=[{**base, "version": SimpleNamespace(id=VERSION_ID + 1)}],
    )
    # meta 变
    assert key1 != form_pdf_service.revision_render_key(
        revision_id=REVISION_ID,
        segments=[{**base, "meta": {"year_label": "2027-2028"}}],
    )
    # 附件清单变
    assert key1 != form_pdf_service.revision_render_key(
        revision_id=REVISION_ID,
        segments=[{**base, "manifest": [{"id": 1, "file_name": "x.pdf", "size": 1}]}],
    )
    # 换一条 revision
    assert key1 != form_pdf_service.revision_render_key(
        revision_id=REVISION_ID + 1, segments=[base]
    )
