# -*- coding: utf-8 -*-
"""Phase 129（DR-008）：归档件「按当前内容渲染的视图」——渲染 + 缓存 + 并发闸。

口径见 `docs/decisions/DR-008-archive-artifact-rendered-view.md`：

- 归档件不再是"提交时生成的**固定快照**"，而是"**按当前内容即时渲染的视图**"
  （`form_pdf_service.render_instance_pdf`，产物只进 Redis 缓存）；
- **不变式**：缓存 key 必须覆盖**全部**渲染输入（尤其 `content` 哈希）——
  漏掉任一输入 = "内容改了预览不变"，那是本批最严重的错；
- 并发闸：同时最多 `MAX_CONCURRENT_SOFFICE` 个 soffice（实测 221MB/次 vs 可用 ~505MB）；
- 存量（149 条 `archive_form_pdf` / 27 条 `revision.pdf_version_id` / 118 条 `archive_file`
  里的 pdf）**只读保留**，新数据不再写这三处。

本文件逐条对应交办的六条断言：
a) 内容变了 → 预览跟着变（**本批核心**）  b) 内容没变 → 命中缓存（不再跑 soffice）
c) 并发闸生效（同时 3 个请求 → 只有 1 个真正进入渲染）  d) 新提交不产生 pdf 文件
e) 存量仍可读  f) 反向断言：缓存 key 必须包含 content 哈希

本机无 PostgreSQL（`conftest.py` 指向不可用端口）→ 全部用打桩 session + monkeypatch，
不碰 `soffice`（那是 5s / 221MB 的真转换，本文件只验**编排**：key / 缓存 / 闸 / 不落库）。
"""

from __future__ import annotations

import asyncio
import datetime as dt
import inspect
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.services import archive_entry_service as aes
from app.services import form_pdf_service, pdf_render_cache

INSTANCE_ID = 187
VERSION_ID = 8800


# --------------------------------------------------------------------------- #
# 打桩基建
# --------------------------------------------------------------------------- #
def _principal() -> Principal:
    """「看得见一切」的主体 —— 可见性校验不是本文件被测对象（另有专门用例覆盖）。"""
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
    """替换模块级 `cache_get` / `cache_set`（`get_or_render` 走全局名查找）。"""

    async def _get(key: str) -> bytes | None:
        return await cache.get(key)

    async def _set(key: str, data: bytes) -> None:
        await cache.set(key, data)

    monkeypatch.setattr(pdf_render_cache, "cache_get", _get)
    monkeypatch.setattr(pdf_render_cache, "cache_set", _set)


def _inputs(
    content: Any,
    *,
    version_id: int = VERSION_ID,
    meta: Any = None,
    manifest: Any = None,
) -> dict[str, Any]:
    """`load_instance_render_inputs` 的返回形状（字段与实现一一对应）。"""
    return {
        "instance": SimpleNamespace(id=INSTANCE_ID, year=2026, term=0),
        "form": SimpleNamespace(form_no="19", name="表19", form_type="doc"),
        "version": SimpleNamespace(id=version_id),
        "item": SimpleNamespace(id=771),
        "fields": [],
        "content": content,
        "meta": meta if meta is not None else {"year_label": "2026-2027"},
        "manifest": manifest if manifest is not None else [],
        "template_bytes": None,
        "file_name": "19-表19.pdf",
        "moment": dt.datetime(2026, 10, 15, 12, 0, 0),
    }


class _Rows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = list(rows)

    def scalars(self) -> "_Rows":
        return self

    def all(self) -> list[Any]:
        return list(self._rows)


class _Session:
    """只为 `instance_render_view(include_history=True)` 的存量查询服务。"""

    def __init__(self, rows: list[Any] | None = None) -> None:
        self._rows = list(rows or [])
        self.executes = 0

    async def execute(self, stmt: Any) -> _Rows:  # noqa: ARG002
        self.executes += 1
        return _Rows(self._rows)


def _legacy_pdf(**overrides: Any) -> Any:
    """存量 `archive_form_pdf` 行（只用到 `pdf_read` 读的那几列）。"""
    values: dict[str, Any] = {
        "id": 901,
        "instance_id": INSTANCE_ID,
        "version_id": VERSION_ID,
        "pdf_no": "PDF-2026-19-1-000001",
        "file_name": "19-表19-第一版.pdf",
        "file_hash": "deadbeef",
        "file_size": 123456,
        "generated_by": 7,
        "generated_at": dt.datetime(2026, 9, 1, 9, 0, 0),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _patch_read_path(
    monkeypatch: pytest.MonkeyPatch, state: dict[str, Any], cache: _MemoryCache
) -> list[Any]:
    """把渲染编排的**外部依赖**换成打桩，并记录"跑了几次真转换"。"""
    _install_cache(monkeypatch, cache)
    pdf_render_cache.reset_render_state()

    async def _load(session: Any, *, principal: Any, instance_id: int) -> dict[str, Any]:  # noqa: ARG001
        return _inputs(state["content"], meta=state.get("meta"), manifest=state.get("manifest"))

    async def _timeout(session: Any) -> int:  # noqa: ARG001
        return 180

    monkeypatch.setattr(form_pdf_service, "load_instance_render_inputs", _load)
    monkeypatch.setattr(form_pdf_service, "_conversion_timeout", _timeout)

    def _build(**kwargs: Any) -> bytes:
        # 让 DOCX 字节**随内容变** → 才能验证"内容变了产物也不同"
        return b"docx:" + repr(kwargs["content"]).encode("utf-8")

    conversions: list[bytes] = []

    def _convert(docx_bytes: bytes, *, timeout: int) -> bytes:  # noqa: ARG001
        conversions.append(docx_bytes)
        return b"%PDF-1.4 " + docx_bytes

    monkeypatch.setattr(form_pdf_service, "build_form_docx_bytes", _build)
    monkeypatch.setattr(form_pdf_service, "render_docx_to_pdf_bytes", _convert)
    return conversions


# =========================================================================== #
# a) 内容变了 → 预览跟着变（本批核心）
# =========================================================================== #
@pytest.mark.asyncio
async def test_content_change_rerenders(monkeypatch: pytest.MonkeyPatch) -> None:
    """**断言 a**：同一实例，内容不变 → 命中缓存不再渲染；**内容一变 → 必须重新渲染**。"""
    cache = _MemoryCache()
    state: dict[str, Any] = {"content": {"rows": [{"title": "第一版"}]}}
    conversions = _patch_read_path(monkeypatch, state, cache)

    first, file_name, hit1 = await form_pdf_service.render_instance_pdf(
        None, principal=_principal(), instance_id=INSTANCE_ID  # type: ignore[arg-type]
    )
    assert hit1 is False
    assert conversions == [b"docx:" + repr({"rows": [{"title": "第一版"}]}).encode("utf-8")]
    assert file_name == "19-表19.pdf"

    again, _, hit2 = await form_pdf_service.render_instance_pdf(
        None, principal=_principal(), instance_id=INSTANCE_ID  # type: ignore[arg-type]
    )
    assert hit2 is True
    assert again == first
    assert len(conversions) == 1  # 内容没变 → **不再跑 soffice**

    # —— 本批要解决的问题：改了内容，预览必须跟着变 ——
    state["content"] = {"rows": [{"title": "第二版"}]}
    third, _, hit3 = await form_pdf_service.render_instance_pdf(
        None, principal=_principal(), instance_id=INSTANCE_ID  # type: ignore[arg-type]
    )
    assert hit3 is False
    assert third != first
    assert len(conversions) == 2  # key 变了 → 重新渲染


@pytest.mark.asyncio
async def test_meta_and_manifest_changes_rerender(monkeypatch: pytest.MonkeyPatch) -> None:
    """**断言 a 的延伸**：学年/学期（meta）与附件清单（manifest）变了，也必须重新渲染。"""
    cache = _MemoryCache()
    state: dict[str, Any] = {"content": {"rows": []}, "meta": {"year_label": "2026-2027"}}
    conversions = _patch_read_path(monkeypatch, state, cache)

    async def _render() -> tuple[bytes, str, bool]:
        return await form_pdf_service.render_instance_pdf(
            None, principal=_principal(), instance_id=INSTANCE_ID  # type: ignore[arg-type]
        )

    await _render()
    assert len(conversions) == 1
    await _render()
    assert len(conversions) == 1  # 没变

    state["meta"] = {"year_label": "2027-2028"}
    await _render()
    assert len(conversions) == 2  # meta 进 key

    state["manifest"] = [{"id": 5, "file_name": "成绩单.pdf", "size": 10, "field_key": "a"}]
    await _render()
    assert len(conversions) == 3  # 附件清单进 key


# =========================================================================== #
# b) 内容没变 → 命中缓存
# =========================================================================== #
@pytest.mark.asyncio
async def test_same_key_hits_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """**断言 b**：同 key 第二次调用**不跑渲染**（runner 打桩断言没被调）。"""
    cache = _MemoryCache()
    _install_cache(monkeypatch, cache)
    pdf_render_cache.reset_render_state()
    calls: list[str] = []

    async def _render() -> bytes:
        calls.append("render")
        return b"%PDF-1.4 cached"

    first, hit1 = await pdf_render_cache.get_or_render(key="k-same", render=_render)
    second, hit2 = await pdf_render_cache.get_or_render(key="k-same", render=_render)

    assert (first, hit1) == (b"%PDF-1.4 cached", False)
    assert (second, hit2) == (b"%PDF-1.4 cached", True)
    assert calls == ["render"]  # 第二次命中缓存 → 渲染一次都没跑
    assert cache.sets == 1


# =========================================================================== #
# c) 并发闸生效
# =========================================================================== #
@pytest.mark.asyncio
async def test_concurrency_gate_limits_simultaneous_renders(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**断言 c**：三个请求同时进来 —— 同 key 只渲染 1 次；不同 key 也**串行**跑（峰并发 = 闸值）。"""
    cache = _MemoryCache()
    _install_cache(monkeypatch, cache)
    pdf_render_cache.reset_render_state()

    live = 0
    peak = 0
    lock = asyncio.Lock()

    async def _render(tag: bytes) -> bytes:
        nonlocal live, peak
        async with lock:
            live += 1
            peak = max(peak, live)
        await asyncio.sleep(0.02)
        async with lock:
            live -= 1
        return b"%PDF-1.4 " + tag

    # ① 同 key 三并发 → 只有 1 个真正进渲染，另外两个"等闸后命中"
    same = await asyncio.gather(
        *[
            pdf_render_cache.get_or_render(key="k-gate", render=lambda: _render(b"same"))
            for _ in range(3)
        ]
    )
    assert peak == 1
    assert [r[1] for r in same] == [False, True, True]
    assert {r[0] for r in same} == {b"%PDF-1.4 same"}

    # ② 不同 key 三并发 → 都渲染（3 次），但**峰并发仍只能 1**（闸真的在挡）
    peak = 0
    diff = await asyncio.gather(
        *[
            pdf_render_cache.get_or_render(
                key=f"k-gate-{i}", render=lambda i=i: _render(b"diff%d" % i)
            )
            for i in range(3)
        ]
    )
    assert [r[1] for r in diff] == [False, False, False]
    assert peak == pdf_render_cache.MAX_CONCURRENT_SOFFICE == 1

    # ③ 闸只在"未命中"时占用：已缓存再并发 → 一次渲染都不发生
    peak = 0
    hits = await asyncio.gather(
        *[
            pdf_render_cache.get_or_render(key="k-gate", render=lambda: _render(b"never"))
            for _ in range(3)
        ]
    )
    assert [r[1] for r in hits] == [True, True, True]
    assert peak == 0


def test_semaphore_is_per_event_loop() -> None:
    """闸按事件循环各一份（生产单 loop 一份 → 等价于全局 1；测试跨 loop 不互相污染）。"""
    assert pdf_render_cache.MAX_CONCURRENT_SOFFICE == 1
    src = inspect.getsource(pdf_render_cache._get_semaphore)
    assert "get_running_loop" in src and "_semaphores" in src


# =========================================================================== #
# d) 新提交不产生 pdf 文件
# =========================================================================== #
def test_read_path_never_writes_archive_tables() -> None:
    """**断言 d（读路径侧）**：渲染入口**只读** —— 不写 `archive_file` / `archive_version` /
    `archive_form_pdf`，也不写存储对象。"""
    src = inspect.getsource(form_pdf_service.render_instance_pdf)
    for banned in (
        "session.add",
        "ArchiveFormPdf",
        "generate_pdf(",
        "generate_pdf_for_revision(",
        "generate_attachment_pdf_for_revision(",
        "put_stream",
        "upload",
    ):
        assert banned not in src, f"读路径不该出现 {banned!r}"

    # 渲染只是"DOCX → soffice → PDF"，落库是写路径的事
    convert_src = inspect.getsource(form_pdf_service.render_docx_to_pdf_bytes)
    assert "conversion_engine.convert_office" in convert_src
    assert "session" not in convert_src


@pytest.mark.asyncio
async def test_render_instance_pdf_returns_bytes_without_persisting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**断言 d（行为侧）**：渲染返回 `(bytes, 文件名, 是否命中)`，全程**没有** session 写入。"""
    cache = _MemoryCache()
    state: dict[str, Any] = {"content": {"rows": [{"title": "x"}]}}
    _patch_read_path(monkeypatch, state, cache)
    session = _Session()
    data, file_name, hit = await form_pdf_service.render_instance_pdf(
        session, principal=_principal(), instance_id=INSTANCE_ID  # type: ignore[arg-type]
    )
    assert data.startswith(b"%PDF-1.4")
    assert file_name == "19-表19.pdf"
    assert hit is False
    assert session.executes == 0  # 渲染入口一次查询都没发（输入已由 loader 提供）


def test_submit_no_longer_writes_pdf_version(monkeypatch: pytest.MonkeyPatch) -> None:
    """**断言 d（写路径侧）**：`record_entry_revision` 即使收 `generate_pdf=True` 也不产 PDF。"""
    item = SimpleNamespace(id=771, form_id=88, form_version_id=8800, form_instance_id=None)
    archive = SimpleNamespace(id=161, name="档案", current_version_id=None)
    seen: dict[str, Any] = {}

    async def boom(*args: Any, **kwargs: Any) -> Any:
        seen["called"] = True
        raise AssertionError("Phase 129：提交不再生成 PDF")

    monkeypatch.setattr(form_pdf_service, "generate_pdf_for_revision", boom)
    monkeypatch.setattr(form_pdf_service, "generate_attachment_pdf_for_revision", boom)

    async def _ensure_no(session: Any, item: Any) -> None:  # noqa: ARG001
        return None

    async def _content(session: Any, item: Any) -> dict[str, Any]:  # noqa: ARG001
        return {}

    async def _manifest(session: Any, *, item: Any) -> list[Any]:  # noqa: ARG001
        return []

    async def _next_no(session: Any, item_id: int) -> int:  # noqa: ARG001
        return 1

    async def _audit(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(aes, "ensure_entry_no", _ensure_no)
    monkeypatch.setattr(aes, "_current_content", _content)
    monkeypatch.setattr(aes, "_build_attachment_manifest", _manifest)
    monkeypatch.setattr(aes, "_next_revision_no", _next_no)
    monkeypatch.setattr(aes, "_audit", _audit)

    class _Sess:
        def __init__(self) -> None:
            self.added: list[Any] = []

        def add(self, obj: Any) -> None:
            obj.id = 5001
            self.added.append(obj)

        async def flush(self) -> None:
            return None

    revision = asyncio.run(
        aes.record_entry_revision(
            _Sess(),  # type: ignore[arg-type]
            principal=_principal(),
            item=item,  # type: ignore[arg-type]
            archive=archive,  # type: ignore[arg-type]
            content={},
            change_type=aes.CHANGE_SUBMIT,
            generate_pdf=True,
        )
    )
    assert seen == {}
    assert revision.pdf_version_id is None
    assert archive.current_version_id is None


# =========================================================================== #
# e) 存量仍可读
# =========================================================================== #
@pytest.mark.asyncio
async def test_history_rows_still_readable(monkeypatch: pytest.MonkeyPatch) -> None:
    """**断言 e**：存量 `archive_form_pdf` 行默认不显示、但 `?include_history=1` 可查、字段完好。"""
    cache = _MemoryCache()
    _install_cache(monkeypatch, cache)
    pdf_render_cache.reset_render_state()

    async def _load(session: Any, *, principal: Any, instance_id: int) -> dict[str, Any]:  # noqa: ARG001
        return _inputs({"rows": []})

    monkeypatch.setattr(form_pdf_service, "load_instance_render_inputs", _load)

    legacy = _legacy_pdf()
    view = await form_pdf_service.instance_render_view(
        _Session([legacy]),  # type: ignore[arg-type]
        principal=_principal(),
        instance_id=INSTANCE_ID,
        include_history=True,
    )
    assert len(view) == 2
    assert view[0]["virtual"] is True and view[0]["pdf_no"] is None
    assert view[0]["instance_id"] == INSTANCE_ID
    assert view[1]["virtual"] is False
    assert view[1]["pdf_no"] == "PDF-2026-19-1-000001"
    assert view[1]["file_name"] == "19-表19-第一版.pdf"
    assert view[1]["file_size"] == 123456
    assert view[1]["file_hash"] == "deadbeef"

    # 默认（不传 include_history）→ 只有"当前内容"那一条（存量不淹没默认列表）
    default_view = await form_pdf_service.instance_render_view(
        _Session([legacy]),  # type: ignore[arg-type]
        principal=_principal(),
        instance_id=INSTANCE_ID,
    )
    assert len(default_view) == 1 and default_view[0]["virtual"] is True


def test_legacy_unlink_logic_kept() -> None:
    """**断言 e（不变式）**：删版本前"先解链 `pdf_version_id`"的逻辑**保留不动**。"""
    src = inspect.getsource(aes.hard_delete_version)
    assert "ArchiveRevision.pdf_version_id == version_id" in src
    assert ".values(pdf_version_id=None)" in src


def test_legacy_write_paths_still_present() -> None:
    """存量回溯所需的三个老入口**保留**（回退/兼容），只是新数据不再走。"""
    for name in (
        "generate_pdf",
        "generate_pdf_for_revision",
        "generate_attachment_pdf_for_revision",
        "pdf_for_download",
        "render_empty_pdf",
    ):
        assert callable(getattr(form_pdf_service, name)), name


# =========================================================================== #
# f) 反向断言：缓存 key 必须包含 content 哈希
# =========================================================================== #
def test_render_key_covers_all_inputs() -> None:
    """**断言 f**：任一渲染输入变了，key 必变；且**内容哈希必须参与 key**。"""
    base: dict[str, Any] = {
        "kind": "form-instance",
        "scope_id": INSTANCE_ID,
        "version_id": VERSION_ID,
        "content": {"rows": [{"title": "v1"}]},
        "meta": {"year_label": "2026-2027"},
        "manifest": [{"id": 5, "file_name": "a.pdf"}],
    }
    key = pdf_render_cache.build_render_key(**base)
    assert key.startswith(pdf_render_cache.CACHE_PREFIX)

    # ① 内容变 → key 变（本批核心不变式）
    assert (
        pdf_render_cache.build_render_key(**{**base, "content": {"rows": [{"title": "v2"}]}})
        != key
    )
    # ② 其余输入也都要覆盖
    assert (
        pdf_render_cache.build_render_key(**{**base, "meta": {"year_label": "2027-2028"}}) != key
    )
    assert pdf_render_cache.build_render_key(**{**base, "manifest": []}) != key
    assert pdf_render_cache.build_render_key(**{**base, "version_id": VERSION_ID + 1}) != key
    assert pdf_render_cache.build_render_key(**{**base, "scope_id": INSTANCE_ID + 1}) != key
    assert pdf_render_cache.build_render_key(**{**base, "kind": "entry-attachment"}) != key
    assert pdf_render_cache.build_render_key(**{**base, "version_id": None}) != key
    # ③ 换内容里的**深层**值也要变（不是只比顶层 id）
    assert (
        pdf_render_cache.build_render_key(
            **{**base, "content": {"rows": [{"title": "v1", "n": 1}]}}
        )
        != key
    )
    # ④ dict 顺序无关（稳定摘要）→ 相同内容必得同 key
    assert (
        pdf_render_cache.build_render_key(
            **{
                **base,
                "content": {"rows": [{"title": "v1"}]},
                "meta": {"year_label": "2026-2027"},
            }
        )
        == key
    )

    # ⑤ 源码契约：content 的摘要**必须**进 key（防被简化成"只按 id 生成 key"）
    src = inspect.getsource(pdf_render_cache.build_render_key)
    assert '"content": _digest(' in src
    instance_key_src = inspect.getsource(form_pdf_service.instance_render_key)
    assert 'content=inputs["content"]' in instance_key_src
    assert 'manifest=inputs["manifest"]' in instance_key_src

    # ⑥ TTL 与命名空间（用户裁决 24h；带版本号便于整体失效）
    assert pdf_render_cache.CACHE_TTL_SECONDS == 24 * 60 * 60
    assert pdf_render_cache.CACHE_PREFIX.startswith("tams:pdfrender:v")


def test_redis_binary_client_is_used() -> None:
    """二进制 PDF 缓存**必须**走 bytes 模式客户端（默认客户端会按 utf-8 解码损坏字节）。"""
    from app.core import redis as redis_core

    src = inspect.getsource(pdf_render_cache)
    assert "get_redis_bytes" in src
    assert "get_redis(" not in src.replace("get_redis_bytes(", "")
    assert callable(redis_core.get_redis_bytes)
    client_src = inspect.getsource(redis_core.get_redis_bytes)
    assert "decode_responses=False" in client_src


# =========================================================================== #
# 端点：新增两条按实例的渲染路由，老端点保留可回退
# =========================================================================== #
def _routes() -> set[tuple[str, tuple[str, ...]]]:
    from app.api.v1.endpoints import forms as forms_api

    return {(r.path, tuple(sorted(r.methods))) for r in forms_api.router.routes}


def test_render_endpoints_registered_and_legacy_kept() -> None:
    routes = _routes()
    assert ("/archive-forms/instances/{instance_id}/pdf/render", ("GET",)) in routes
    assert ("/archive-forms/instances/{instance_id}/pdf/download", ("GET",)) in routes
    # 老端点保留（回退用）：GET 列表 / POST 生成
    assert ("/archive-forms/instances/{instance_id}/pdf", ("GET",)) in routes
    assert ("/archive-forms/instances/{instance_id}/pdf", ("POST",)) in routes
    # 新端点路径与老端点**不撞名**（否则路由匹配顺序决定行为，太脆）
    assert "/archive-forms/instances/{instance_id}/pdf/render" != (
        "/archive-forms/instances/{instance_id}/pdf"
    )


@pytest.mark.asyncio
async def test_inline_and_download_endpoints_stream_same_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """两条端点同源（都调 `render_instance_pdf`），只有 `Content-Disposition` 不同。"""
    from app.api.v1.endpoints import forms as forms_api

    calls: list[int] = []

    async def _render(session: Any, *, principal: Any, instance_id: int) -> tuple[bytes, str, bool]:  # noqa: ARG001
        calls.append(int(instance_id))
        return b"%PDF-1.4 streamed", "19-表19.pdf", True

    monkeypatch.setattr(form_pdf_service, "render_instance_pdf", _render)

    inline = await forms_api.render_form_pdf_inline(
        instance_id=INSTANCE_ID, session=None, principal=_principal()  # type: ignore[arg-type]
    )
    assert inline.media_type == "application/pdf"
    assert inline.headers["content-disposition"].startswith("inline; filename*=UTF-8''")
    assert b"".join([chunk async for chunk in inline.body_iterator]) == b"%PDF-1.4 streamed"

    attachment = await forms_api.download_form_pdf_rendered(
        instance_id=INSTANCE_ID, session=None, principal=_principal()  # type: ignore[arg-type]
    )
    assert attachment.headers["content-disposition"].startswith("attachment; filename*=UTF-8''")
    assert b"".join([chunk async for chunk in attachment.body_iterator]) == b"%PDF-1.4 streamed"
    assert calls == [INSTANCE_ID, INSTANCE_ID]


def test_list_endpoint_exposes_include_history_flag() -> None:
    """列表端点带 `include_history` 开关（默认 False → 只给"当前内容"那一条）。"""
    from app.api.v1.endpoints import forms as forms_api

    src = inspect.getsource(forms_api.list_form_pdfs)
    assert "include_history" in src
    assert "list_pdfs" in src
